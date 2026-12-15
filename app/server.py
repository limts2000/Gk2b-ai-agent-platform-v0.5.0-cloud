"""GK-2B AI Agent platform server (v0.5.0, cloud-ready).

Python standard library only for the core; PostgreSQL support needs
``requirements-cloud.txt`` (psycopg). Defaults stay safe for a personal PC
(``GK2B_ENV=local``, bound to 127.0.0.1). For a public/shared deployment set
``GK2B_ENV=cloud`` - see ``docs/cloud_deployment_guide.md``.

Cloud-readiness features
------------------------
* identity from verified API key / JWT / hashed IP - never from the request body
* per-user RPM + shared daily quota (enforced, 429 + Retry-After)
* nonce-based CSP (no ``unsafe-inline`` scripts), HSTS, strict headers
* ``/healthz`` (liveness), ``/readyz`` (DB + draining), ``/metrics`` (admin)
* JSON access logs with request id; query text and raw IPs are never logged
* bounded concurrency (503 instead of unbounded threads), socket timeouts
* SIGTERM -> drain -> graceful stop (Kubernetes rolling updates)
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import signal
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:  # Running as ``python app/server.py`` or via run_local.py.
    import metrics
    from agent_core import ARCHITECTURE, CATALOG, REGIONS, TENANTS, Quota, answer_query, east_asia_demo_grid
    from auth import AuthError, authenticate
    from basemap import BasemapError, basemap_config, fetch_vworld_tile
    from llm_client import llm_enabled, polish_answer
    from local_config import load_env_local
    from ratelimit import SlidingWindowLimiter
    from settings import cloud_config_warnings, data_mode, env_bool, env_float, env_int, is_cloud
    from usage_stats import (DatabaseUnavailable, backend_name, describe_target, init_stats_db, ping,
                             record_usage_event, stats_summary, user_daily_success)
except ImportError:  # Imported as a package/module in tests.
    from app import metrics
    from app.agent_core import ARCHITECTURE, CATALOG, REGIONS, TENANTS, Quota, answer_query, east_asia_demo_grid
    from app.auth import AuthError, authenticate
    from app.basemap import BasemapError, basemap_config, fetch_vworld_tile
    from app.llm_client import llm_enabled, polish_answer
    from app.local_config import load_env_local
    from app.ratelimit import SlidingWindowLimiter
    from app.settings import cloud_config_warnings, data_mode, env_bool, env_float, env_int, is_cloud
    from app.usage_stats import (DatabaseUnavailable, backend_name, describe_target, init_stats_db, ping,
                                 record_usage_event, stats_summary, user_daily_success)

VERSION = "0.5.0"
STATIC = Path(__file__).resolve().parent / "static"
QUOTA = Quota()
TILE_LIMITER = SlidingWindowLimiter(window=60.0)
MAX_BODY_BYTES = 16_384
TILE_RE = re.compile(r"^/api/basemap/vworld/(gray|white)/(\d+)/(\d+)/(\d+)\.png$")
STATS_PATHS = ("/api/stats/summary", "/api/stats/daily", "/api/stats/products", "/api/stats/tenants")

SHUTTING_DOWN = threading.Event()
_INFLIGHT = None            # BoundedSemaphore, created in create_server()
_INDEX_CACHE: dict = {}


def log_json(level: str, event: str, **fields) -> None:
    """One JSON object per line on stdout (collected by the cluster log agent)."""
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "level": level, "event": event, **fields}
    print(json.dumps(record, ensure_ascii=False), flush=True)


def _record_usage(**kwargs) -> None:
    """Statistics must never break the user-facing response."""
    try:
        record_usage_event(**kwargs)
    except Exception as exc:  # DB down/locked/full
        metrics.count_event("usage_record_failed")
        log_json("warning", "usage_record_failed", error=exc.__class__.__name__)


def _route_label(path: str) -> str:
    """Low-cardinality route label for metrics."""
    if TILE_RE.match(path):
        return "/api/basemap/vworld/{layer}/{z}/{y}/{x}.png"
    return path if path in {
        "/", "/index.html", "/health", "/healthz", "/readyz", "/metrics", "/api/me",
        "/api/catalog", "/api/architecture", "/api/demo/east-asia-grid",
        "/api/basemap/config", "/api/chat", *STATS_PATHS} else "other"


def _client_ip(peer: str, xff: str) -> str:
    """Real client IP. ``X-Forwarded-For`` is trusted only for the configured
    number of proxy hops (``GK2B_TRUSTED_PROXIES``); otherwise it is ignored so
    clients cannot forge it to dodge per-IP limits."""
    hops = env_int("GK2B_TRUSTED_PROXIES", 0, 0, 10)
    if hops and xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if len(parts) >= hops:
            candidate = parts[-hops]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    return peer


def _index_html(nonce: str) -> bytes | None:
    index = STATIC / "index.html"
    if not index.exists():
        return None
    mtime = index.stat().st_mtime
    if _INDEX_CACHE.get("mtime") != mtime:
        _INDEX_CACHE.update(mtime=mtime, text=index.read_text(encoding="utf-8"))
    text = _INDEX_CACHE["text"]
    return (text.replace("<script>", f'<script nonce="{nonce}">')
                .replace("<style>", f'<style nonce="{nonce}">')).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = f"GK2B/{VERSION}"
    timeout = 15  # socket timeout: slow-client / slowloris protection

    # ---- response helpers -------------------------------------------------
    def _send(self, body: bytes, content_type: str, status: int = 200,
              cache_control: str = "no-store", nonce: str | None = None,
              extra_headers: dict | None = None) -> None:
        self._status = status
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Request-Id", getattr(self, "_rid", "-"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "geolocation=(), camera=(), microphone=(), payment=()")
        if nonce:
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "style-src-attr 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        else:
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if is_cloud() and (self.headers.get("X-Forwarded-Proto", "") == "https"
                           or env_bool("GK2B_FORCE_HSTS", False)):
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj: dict, status: int = 200, extra_headers: dict | None = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(body, "application/json; charset=utf-8", status, extra_headers=extra_headers)

    # ---- plumbing ---------------------------------------------------------
    def _begin(self) -> str:
        self._t0 = time.perf_counter()
        self._rid = self.headers.get("X-Request-Id", "")[:64] or uuid.uuid4().hex[:16]
        self._status = 0
        self.client_ip = _client_ip(self.client_address[0], self.headers.get("X-Forwarded-For", ""))
        return urlparse(self.path).path

    def _finish(self, path: str) -> None:
        elapsed = time.perf_counter() - self._t0
        metrics.observe_request(_route_label(path), self.command, self._status or 500, elapsed)
        if path not in ("/healthz", "/readyz"):        # keep probe noise out of the logs
            client = hashlib.sha256(self.client_ip.encode()).hexdigest()[:10]
            log_json("info", "access", rid=self._rid, method=self.command, path=path,
                     status=self._status, ms=round(elapsed * 1000, 1), client=client)

    def _guarded(self, handler) -> None:
        path = self._begin()
        heavy = path.startswith("/api/") and path not in ("/api/me", "/api/architecture")
        acquired = False
        try:
            if heavy and _INFLIGHT is not None:
                acquired = _INFLIGHT.acquire(blocking=False)
                if not acquired:
                    metrics.count_event("overloaded")
                    return self._json({"ok": False, "error": "서버가 혼잡합니다. 잠시 후 다시 시도해 주세요."},
                                      503, {"Retry-After": "2"})
            handler(path)
        except AuthError as exc:
            extra = {"WWW-Authenticate": 'Bearer realm="gk2b"'} if exc.status == 401 else None
            self._json({"ok": False, "error": str(exc)}, exc.status, extra)
        except DatabaseUnavailable:
            metrics.count_event("db_unavailable")
            self._json({"ok": False, "error": "데이터베이스에 일시적으로 연결할 수 없습니다.",
                        "request_id": self._rid}, 503, {"Retry-After": "5"})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self._status = self._status or 499
        except Exception as exc:  # never leak stack traces to clients
            log_json("error", "unhandled", rid=self._rid, path=path, error=exc.__class__.__name__)
            metrics.count_event("unhandled_error")
            if not self._status:
                self._json({"ok": False, "error": "내부 오류가 발생했습니다.", "request_id": self._rid}, 500)
        finally:
            if acquired:
                _INFLIGHT.release()
            self._finish(path)

    def _identity(self, payload: dict | None = None):
        payload = payload or {}
        return authenticate(
            self.headers, self.client_ip, TENANTS,
            payload_tenant=str(payload.get("tenant", "public")).strip() or "public",
            payload_user=str(payload.get("user_id") or self.headers.get("X-User-Id") or ""))

    def _require_admin(self):
        ident = self._identity()
        if not ident.is_admin:
            raise AuthError("관리자 권한이 필요합니다.", 403 if ident.authenticated else 401)
        return ident

    # ---- GET ---------------------------------------------------------------
    def do_GET(self) -> None:
        self._guarded(self._get)

    do_HEAD = do_GET

    def _get(self, path: str) -> None:
        if path == "/healthz":                       # liveness: process is up
            return self._json({"status": "ok"})
        if path == "/readyz":                        # readiness: can serve traffic
            if SHUTTING_DOWN.is_set():
                return self._json({"status": "draining"}, 503)
            if not ping():
                return self._json({"status": "database_unavailable"}, 503)
            return self._json({"status": "ready"})
        if path == "/health":
            cfg = basemap_config()
            return self._json({
                "status": "ok", "service": "gk2b-ai-agent", "version": VERSION,
                "mode": "platform", "env": "cloud" if is_cloud() else "local",
                "data_mode": data_mode(),
                "external_llm_connected": llm_enabled(),
                "live_nosc_data_connected": False,
                "basemap": {"provider": cfg["provider"], "layer": cfg["layer"],
                            "configured": cfg["configured"]},
                "stats_backend": backend_name(),
            })
        if path == "/metrics":
            self._require_admin()
            return self._send(metrics.render().encode(), "text/plain; version=0.0.4; charset=utf-8")
        if path == "/api/me":
            ident = self._identity()
            return self._json({
                "env": "cloud" if is_cloud() else "local", "tenant": ident.tenant,
                "tenant_label": TENANTS[ident.tenant]["label"], "role": ident.role,
                "authenticated": ident.authenticated,
                "tenant_selectable": not is_cloud(), "data_mode": data_mode(),
                "limits": {"rpm": TENANTS[ident.tenant]["rpm"],
                           "daily_quota": TENANTS[ident.tenant]["daily_quota"]},
            })
        if path == "/api/catalog":
            return self._json({"products": CATALOG})
        if path == "/api/architecture":
            return self._json(ARCHITECTURE)
        if path == "/api/demo/east-asia-grid":
            query = parse_qs(urlparse(self.path).query)
            product = query.get("product", ["CHL"])[0]
            region = query.get("region", [None])[0]
            if product not in {p["code"] for p in CATALOG}:
                return self._json({"error": f"알 수 없는 product입니다: {product}"}, 400)
            if region is not None and region not in REGIONS:
                return self._json({"error": f"알 수 없는 region입니다: {region}"}, 400)
            return self._json(east_asia_demo_grid(product, region_name=region))
        if path == "/api/basemap/config":
            return self._json(basemap_config())
        tile_match = TILE_RE.match(path)
        if tile_match:
            return self._tile(*tile_match.groups())
        if path in STATS_PATHS:
            return self._stats(path)
        if path == "/favicon.ico":
            return self._send(b"", "image/x-icon", 204)
        if path in ("/", "/index.html"):
            nonce = secrets.token_urlsafe(16)
            body = _index_html(nonce)
            if body is None:
                return self._json({"error": "static/index.html이 없습니다."}, 500)
            return self._send(body, "text/html; charset=utf-8", nonce=nonce)
        return self._json({"error": "not found"}, 404)

    def _tile(self, layer: str, z: str, y: str, x: str) -> None:
        # The VWorld key has its own quota: stop one client from burning it.
        allowed, _, retry = TILE_LIMITER.hit(self.client_ip, env_int("GK2B_TILE_RPM", 600, 10))
        if not allowed:
            metrics.count_event("tile_rate_limited")
            return self._json({"error": "타일 요청이 너무 많습니다."}, 429, {"Retry-After": str(retry)})
        try:
            body, source = fetch_vworld_tile(layer, int(z), int(y), int(x))
        except BasemapError as exc:
            return self._json({"error": str(exc), "basemap": basemap_config()}, exc.status)
        metrics.count_event(f"tile_{source.replace('-', '_')}")
        self._send(body, "image/png", 200, cache_control="public, max-age=86400")

    def _stats(self, path: str) -> None:
        ident = self._identity()
        query = parse_qs(urlparse(self.path).query)
        try:
            days = int(query.get("days", ["30"])[0])
        except ValueError:
            return self._json({"error": "days는 정수여야 합니다."}, 400)
        if path == "/api/stats/tenants" and not ident.is_admin:
            raise AuthError("관리자 권한이 필요합니다.", 403 if ident.authenticated else 401)
        summary = stats_summary(days=days, detailed=ident.is_admin)
        if path.endswith("/daily"):
            return self._json({"days": summary["days"], "daily": summary["daily"]})
        if path.endswith("/products"):
            return self._json({"products": summary["products"], "regions": summary["regions"]})
        if path.endswith("/tenants"):
            return self._json({"tenants": summary["tenants"]})
        return self._json(summary)

    # ---- POST --------------------------------------------------------------
    def do_POST(self) -> None:
        self._guarded(self._post)

    def _post(self, path: str) -> None:
        if path != "/api/chat":
            return self._json({"ok": False, "error": "not found"}, 404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._json({"ok": False, "error": "잘못된 Content-Length입니다."}, 400)
        if length <= 0 or length > MAX_BODY_BYTES:
            return self._json({"ok": False, "error": "요청 본문 크기가 올바르지 않습니다."}, 413)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._json({"ok": False, "error": "invalid JSON"}, 400)
        if not isinstance(payload, dict):
            return self._json({"ok": False, "error": "JSON 객체가 필요합니다."}, 400)

        started = time.perf_counter()
        ident = self._identity(payload)                    # 401/403 raised here
        tenant, user_id = ident.tenant, ident.user_id
        message = str(payload.get("message", "")).strip()
        session_id = str(payload.get("session_id") or self.headers.get("X-Session-Id") or "")

        def fail(error: str, status: int, error_code: str):
            _record_usage(
                tenant=tenant, user_id=user_id, session_id=session_id, success=False,
                response_ms=int((time.perf_counter() - started) * 1000),
                query=message or None, error_code=error_code)
            return self._json({"ok": False, "error": error, "request_id": self._rid}, status)

        if not message:
            return fail("message가 필요합니다.", 400, "empty_message")
        if len(message) > 2000:
            return fail("message가 너무 깁니다(최대 2000자).", 400, "message_too_long")

        try:
            daily_used = user_daily_success(user_id, tenant)
        except Exception as exc:        # DB hiccup: fail open for availability, but count it
            daily_used = None
            metrics.count_event("daily_quota_check_failed")
            log_json("warning", "daily_quota_check_failed", error=exc.__class__.__name__)

        result = answer_query(message, tenant=tenant, quota=QUOTA,
                              subject=user_id, daily_used=daily_used)
        result["request_id"] = self._rid
        if result.get("ok"):
            result["tenant"] = tenant
            if result.get("intent") != "guidance":
                result["answer"], llm_meta = polish_answer(
                    result["answer"], message, result.get("intent", ""))
                if llm_meta["used"]:
                    result["trace"].append({
                        "step": "LLM 문장 다듬기 (vLLM)",
                        "detail": f"model={llm_meta['model']} · 숫자·데모 표기 검증 통과"})
                elif llm_meta["reason"] != "disabled":
                    result["trace"].append({
                        "step": "LLM 문장 다듬기 (건너뜀)",
                        "detail": f"{llm_meta['reason']} · 도구 결과 원문을 사용"})
        else:
            metrics.count_event("quota_rejected")

        quota_code = (result.get("quota") or {}).get("code", "quota_exceeded")
        _record_usage(
            tenant=tenant, user_id=user_id, session_id=session_id,
            product_code=result.get("series_product_code"),
            region_name=(result.get("region") or {}).get("name"),
            intent=result.get("intent"), success=bool(result.get("ok")),
            response_ms=int((time.perf_counter() - started) * 1000),
            query=message, error_code=None if result.get("ok") else quota_code)
        if result.get("ok"):
            return self._json(result, 200)
        return self._json(result, 429, {"Retry-After": str(result.get("retry_after", 1))})

    # ---- logging -----------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # replaced by the structured access log
        return

    def log_error(self, fmt: str, *args) -> None:
        log_json("warning", "http_error", detail=(fmt % args)[:200])


class Server(ThreadingHTTPServer):
    daemon_threads = False      # let in-flight requests finish on shutdown
    block_on_close = True
    allow_reuse_address = True
    request_queue_size = 128


def create_server(host: str = "127.0.0.1", port: int = 8080) -> Server:
    global _INFLIGHT
    load_env_local()
    warnings = cloud_config_warnings()
    for warning in warnings:
        log_json("warning", "config", detail=warning)
    if env_bool("GK2B_STRICT_CONFIG", False) and warnings:
        raise RuntimeError("GK2B_STRICT_CONFIG=1: " + "; ".join(warnings))
    try:
        init_stats_db()  # create user-statistics tables on first run
    except DatabaseUnavailable as exc:
        # Start anyway: /readyz stays 503 (no traffic) and the schema is created on first success.
        log_json("warning", "stats_db_init_deferred", error=str(exc))
    _INFLIGHT = threading.BoundedSemaphore(env_int("GK2B_MAX_INFLIGHT", 64, 1, 2000))
    SHUTTING_DOWN.clear()
    return Server((host, port), Handler)


def _install_signal_handlers(server: Server) -> None:
    """SIGTERM (Kubernetes) -> readiness fails -> wait for LB to drain -> stop."""
    def drain_and_stop() -> None:
        SHUTTING_DOWN.set()
        delay = env_float("GK2B_SHUTDOWN_DELAY", 5.0)
        log_json("info", "draining", delay=delay)
        time.sleep(delay)
        server.shutdown()

    def handler(signum, _frame) -> None:
        if not SHUTTING_DOWN.is_set():
            threading.Thread(target=drain_and_stop, daemon=True).start()

    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    server = create_server(host, port)
    log_json("info", "start", version=VERSION, env="cloud" if is_cloud() else "local",
             host=host, port=port, stats=describe_target(), data_mode=data_mode())
    _install_signal_handlers(server)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        log_json("info", "stopped")


if __name__ == "__main__":
    main()
