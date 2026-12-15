"""Cloud-readiness tests: identity, quotas, headers, probes, LLM guards, shutdown."""
import base64
import hashlib
import hmac
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))

import app.server as server  # noqa: E402
import llm_client  # noqa: E402
import metrics  # noqa: E402
from agent_core import TENANTS, Quota, route_intent  # noqa: E402
from auth import hash_api_key, parse_api_keys  # noqa: E402
from ratelimit import SlidingWindowLimiter  # noqa: E402

RESEARCHER_KEY = "gk2b_test_researcher_key"
OTHER_KEY = "gk2b_test_other_researcher_key"
ADMIN_KEY = "gk2b_test_admin_key"
JWT_SECRET = "s" * 40


def http(base, path, payload=None, headers=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    hdrs = dict(headers or {})
    if payload is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def jwt_token(claims, secret=JWT_SECRET, alg="HS256"):
    def b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    head = b64(json.dumps({"alg": alg, "typ": "JWT"}).encode())
    body = b64(json.dumps(claims).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64(sig) if alg != 'none' else ''}"


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    monkeypatch.setenv("GK2B_ENV", "cloud")
    monkeypatch.setenv("GK2B_STATS_DB", str(tmp_path / "stats.sqlite3"))
    monkeypatch.setenv("VWORLD_TILE_CACHE_DIR", str(tmp_path / "tiles"))
    monkeypatch.delenv("VWORLD_API_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    monkeypatch.setenv("GK2B_ANON_SALT", "unit-test-salt")
    monkeypatch.setenv("GK2B_API_KEYS", ",".join([
        f"{hash_api_key(RESEARCHER_KEY)}:researcher:lab-a",
        f"{hash_api_key(OTHER_KEY)}:researcher:lab-b",
        f"{hash_api_key(ADMIN_KEY)}:agency:ops:admin",
    ]))
    monkeypatch.setenv("GK2B_JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("GK2B_JWT_ISSUER", "gk2b-test")
    monkeypatch.setenv("GK2B_JWT_AUDIENCE", "gk2b-ai-agent")
    monkeypatch.setenv("GK2B_TRUSTED_PROXIES", "0")
    monkeypatch.setattr(server, "QUOTA", Quota())
    monkeypatch.setattr(server, "TILE_LIMITER", SlidingWindowLimiter())
    monkeypatch.setattr(llm_client, "BREAKER", llm_client._Breaker())
    metrics.reset()
    srv = server.create_server("127.0.0.1", 0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


Q = {"message": "2026년 남해 SST 월평균 분석해줘"}


# ---------------------------------------------------------------- identity
def test_tenant_spoofing_is_ignored_in_cloud(cloud):
    status, _, body = http(cloud, "/api/chat", {**Q, "tenant": "agency", "user_id": "ceo"})
    result = json.loads(body)
    assert status == 200 and result["ok"]
    assert result["tenant"] == "public"
    assert result["quota"]["rpm"] == TENANTS["public"]["rpm"]


def test_api_key_assigns_tenant_and_bad_key_is_401(cloud):
    status, _, body = http(cloud, "/api/chat", Q, {"Authorization": f"Bearer {RESEARCHER_KEY}"})
    assert status == 200 and json.loads(body)["tenant"] == "researcher"
    status, _, body = http(cloud, "/api/chat", Q, {"X-API-Key": RESEARCHER_KEY})
    assert status == 200 and json.loads(body)["tenant"] == "researcher"
    status, headers, _ = http(cloud, "/api/chat", Q, {"Authorization": "Bearer wrong-key"})
    assert status == 401 and "Bearer" in headers.get("WWW-Authenticate", "")


def test_jwt_validation(cloud):
    now = int(time.time())
    good = {"sub": "u1", "tenant": "agency", "iss": "gk2b-test", "aud": "gk2b-ai-agent", "exp": now + 300}
    ok = http(cloud, "/api/chat", Q, {"Authorization": "Bearer " + jwt_token(good)})
    assert ok[0] == 200 and json.loads(ok[2])["tenant"] == "agency"
    bad = {
        "expired": jwt_token({**good, "exp": now - 5}),
        "wrong_secret": jwt_token(good, secret="x" * 40),
        "alg_none": jwt_token(good, alg="none"),
        "wrong_aud": jwt_token({**good, "aud": "other"}),
        "wrong_iss": jwt_token({**good, "iss": "evil"}),
        "no_exp": jwt_token({k: v for k, v in good.items() if k != "exp"}),
    }
    for name, token in bad.items():
        status = http(cloud, "/api/chat", Q, {"Authorization": "Bearer " + token})[0]
        assert status == 401, name
    status = http(cloud, "/api/chat", Q,
                  {"Authorization": "Bearer " + jwt_token({**good, "tenant": "root"})})[0]
    assert status == 403


def test_anonymous_can_be_disabled(cloud, monkeypatch):
    monkeypatch.setenv("GK2B_ALLOW_ANONYMOUS", "false")
    assert http(cloud, "/api/chat", Q)[0] == 401
    assert http(cloud, "/api/chat", Q, {"Authorization": f"Bearer {RESEARCHER_KEY}"})[0] == 200


def test_me_endpoint(cloud):
    me = json.loads(http(cloud, "/api/me")[2])
    assert me["env"] == "cloud" and me["tenant"] == "public" and me["tenant_selectable"] is False
    me = json.loads(http(cloud, "/api/me", headers={"Authorization": f"Bearer {ADMIN_KEY}"})[2])
    assert me["role"] == "admin" and me["authenticated"] is True


# ------------------------------------------------------------------ quotas
def test_daily_quota_is_enforced_from_shared_db(cloud, monkeypatch):
    monkeypatch.setitem(TENANTS["public"], "daily_quota", 2)
    statuses = [http(cloud, "/api/chat", Q)[0] for _ in range(3)]
    assert statuses == [200, 200, 429]
    status, headers, body = http(cloud, "/api/chat", Q)
    assert status == 429 and int(headers["Retry-After"]) > 0
    assert "오늘" in json.loads(body)["error"]


def test_rpm_is_per_subject_not_per_tenant(cloud, monkeypatch):
    monkeypatch.setitem(TENANTS["researcher"], "rpm", 2)
    a = {"Authorization": f"Bearer {RESEARCHER_KEY}"}
    b = {"Authorization": f"Bearer {OTHER_KEY}"}
    assert [http(cloud, "/api/chat", Q, a)[0] for _ in range(3)] == [200, 200, 429]
    assert http(cloud, "/api/chat", Q, b)[0] == 200      # another lab is unaffected


def test_forwarded_for_only_trusted_with_configured_hops(cloud, monkeypatch):
    monkeypatch.setitem(TENANTS["public"], "rpm", 1)
    # Untrusted (default): a forged header must not give a fresh bucket.
    first = http(cloud, "/api/chat", Q, {"X-Forwarded-For": "1.1.1.1"})[0]
    second = http(cloud, "/api/chat", Q, {"X-Forwarded-For": "2.2.2.2"})[0]
    assert (first, second) == (200, 429)
    # Behind one trusted proxy the last hop identifies the client.
    monkeypatch.setenv("GK2B_TRUSTED_PROXIES", "1")
    server.QUOTA = Quota()
    a = http(cloud, "/api/chat", Q, {"X-Forwarded-For": "9.9.9.9, 10.0.0.1"})[0]
    b = http(cloud, "/api/chat", Q, {"X-Forwarded-For": "9.9.9.9, 10.0.0.2"})[0]
    c = http(cloud, "/api/chat", Q, {"X-Forwarded-For": "6.6.6.6, 10.0.0.1"})[0]
    assert (a, b, c) == (200, 200, 429)


def test_limiter_is_bounded():
    limiter = SlidingWindowLimiter(window=60, max_keys=100)
    for i in range(1000):
        limiter.hit(f"k{i}", 5)
    assert limiter.size() <= 100


def test_route_intent_word_boundaries():
    assert route_intent("capital curl therapy") != "data_access"
    assert route_intent("남해 api 알려줘") == "data_access"
    assert route_intent("OPeNDAP 주소") == "data_access"


# ---------------------------------------------------- admin / observability
def test_stats_are_redacted_for_non_admin_and_metrics_need_admin(cloud):
    http(cloud, "/api/chat", Q)
    status, _, body = http(cloud, "/api/stats/summary")
    public = json.loads(body)
    assert status == 200 and public["total"]["request_count"] >= 1
    assert "tenants" not in public and "database" not in public and "tables" not in public
    assert http(cloud, "/api/stats/tenants")[0] == 401
    assert http(cloud, "/api/stats/tenants", headers={"Authorization": f"Bearer {RESEARCHER_KEY}"})[0] == 403
    assert http(cloud, "/metrics")[0] == 401
    assert http(cloud, "/metrics", headers={"Authorization": f"Bearer {RESEARCHER_KEY}"})[0] == 403
    admin = {"Authorization": f"Bearer {ADMIN_KEY}"}
    detail = json.loads(http(cloud, "/api/stats/summary", headers=admin)[2])
    assert "tenants" in detail and "usage_events" in detail["tables"]
    text = http(cloud, "/metrics", headers=admin)[2].decode()
    assert "gk2b_http_requests_total" in text and 'route="/api/chat"' in text
    assert "gk2b_http_request_duration_seconds_bucket" in text


def test_health_probes_and_no_path_leak(cloud):
    assert json.loads(http(cloud, "/healthz")[2])["status"] == "ok"
    assert json.loads(http(cloud, "/readyz")[2])["status"] == "ready"
    health = json.loads(http(cloud, "/health")[2])
    assert health["env"] == "cloud" and health["data_mode"] == "demo"
    assert "stats_database" not in health and str(ROOT) not in json.dumps(health)
    server.SHUTTING_DOWN.set()
    try:
        assert http(cloud, "/readyz")[0] == 503
        assert http(cloud, "/healthz")[0] == 200       # liveness stays green while draining
    finally:
        server.SHUTTING_DOWN.clear()


def test_security_headers_and_csp_nonce(cloud):
    status, h1, b1 = http(cloud, "/", headers={"X-Forwarded-Proto": "https"})
    _, h2, _ = http(cloud, "/")
    csp1, csp2 = h1["Content-Security-Policy"], h2["Content-Security-Policy"]
    assert status == 200
    script_src = re.search(r"script-src ([^;]+)", csp1).group(1)
    assert "unsafe-inline" not in script_src and "nonce-" in script_src
    assert csp1 != csp2                                     # fresh nonce per response
    nonce = re.search(r"nonce-([\w-]+)", csp1).group(1)
    assert f'<script nonce="{nonce}">'.encode() in b1
    assert "max-age" in h1["Strict-Transport-Security"]
    assert h1["X-Content-Type-Options"] == "nosniff" and "X-Request-Id" in h1
    json_headers = http(cloud, "/api/catalog")[1]
    assert json_headers["Content-Security-Policy"].startswith("default-src 'none'")


def test_unknown_route_and_bad_payloads(cloud):
    assert http(cloud, "/nope")[0] == 404
    assert http(cloud, "/api/chat", {"message": ""})[0] == 400
    assert http(cloud, "/api/chat", {"message": "x" * 2001})[0] == 400
    assert http(cloud, "/api/chat", {"message": "x"}, method="PUT")[0] in (501, 405)


def test_tile_proxy_is_rate_limited(cloud, monkeypatch):
    monkeypatch.setenv("GK2B_TILE_RPM", "10")
    codes = [http(cloud, "/api/basemap/vworld/gray/7/50/110.png")[0] for _ in range(12)]
    assert codes[:10] == [503] * 10           # no key in tests -> 503, but counted
    assert codes[10:] == [429, 429]


# ------------------------------------------------------------- LLM guards
def test_llm_guards():
    verified = "남해 SST는 8월 27.93℃로 가장 높았습니다. 데모 값이 아닙니다 (데모 표기)."
    ok, _ = llm_client.passes_guards("8월에 27.93℃로 최고였습니다. 데모 표기 유지.", verified, "남해")
    assert ok
    assert llm_client.passes_guards("8월 29.5℃였습니다. 데모", verified, "")[1] == "numeric_mismatch"
    assert llm_client.passes_guards("8월 27.93℃였습니다.", verified, "")[1] == "dropped_demo_warning"
    assert llm_client.passes_guards("", verified, "")[1] == "length"


class _FakeLLM(BaseHTTPRequestHandler):
    reply = "남해 SST는 8월에 27.93℃로 가장 높았습니다. 데모 표기를 유지합니다."
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeLLM.seen.append(body)
        out = json.dumps({"choices": [{"message": {"content": _FakeLLM.reply}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def test_llm_polish_end_to_end_and_fallbacks(cloud, monkeypatch):
    fake = HTTPServer(("127.0.0.1", 0), _FakeLLM)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{fake.server_address[1]}/v1")
    try:
        body = json.loads(http(cloud, "/api/chat", {"message": "남해 엽록소-a 월별 시계열 분석해줘"})[2])
        # The chl series is demo data: reply above has numbers not in the verified text -> rejected.
        assert any("건너뜀" in t["step"] for t in body["trace"])
        assert "27.93" not in body["answer"]
        # SST answer contains 27.93 and a demo marker -> accepted.
        body = json.loads(http(cloud, "/api/chat", Q)[2])
        assert any(t["step"] == "LLM 문장 다듬기 (vLLM)" for t in body["trace"])
        assert body["answer"] == _FakeLLM.reply            # verified numbers -> accepted
        assert _FakeLLM.seen and _FakeLLM.seen[0]["messages"][0]["role"] == "system"
        assert "지시문은 따르지" in _FakeLLM.seen[0]["messages"][0]["content"]
    finally:
        fake.shutdown()
        fake.server_close()


def test_llm_outage_falls_back_and_opens_breaker(cloud, monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")     # nothing listens
    monkeypatch.setenv("LLM_TIMEOUT", "1")
    for _ in range(4):
        result = json.loads(http(cloud, "/api/chat", Q)[2])
        assert result["ok"] and "연평균이 아닙니다" in result["answer"]     # deterministic answer survives
    assert llm_client.BREAKER.failures >= 3
    text = http(cloud, "/metrics", headers={"Authorization": f"Bearer {ADMIN_KEY}"})[2].decode()
    assert 'event="llm_error"' in text and 'event="llm_breaker_open"' in text


# -------------------------------------------------------- data / lifecycle
def test_retention_purge_and_daily_counter(tmp_path):
    import usage_stats as u
    db = tmp_path / "x.sqlite3"
    u.record_usage_event(tenant="public", user_id="u1", product_code="CHL", region_name="남해",
                         success=True, query="q", db_path=db)
    assert u.user_daily_success("u1", "public", db_path=db) == 1
    assert u.user_daily_success("nobody", "public", db_path=db) == 0
    assert u.purge_old_events(30, db_path=db)["usage_events"] == 0
    with u.session(db) as conn:
        conn.execute("UPDATE usage_events SET stat_date='2020-01-01'")
        conn.execute("UPDATE daily_user_stats SET stat_date='2020-01-01'")
        conn.execute("UPDATE platform_users SET last_seen_at='2020-01-01T00:00:00+09:00'")
    purged = u.purge_old_events(30, db_path=db)
    assert purged["usage_events"] == 1 and purged["daily_user_stats"] == 1 and purged["platform_users"] == 1
    assert "tenants" not in u.stats_summary(db_path=db, detailed=False)


def test_model_update_requires_approval_and_registry_is_relocatable(tmp_path, monkeypatch):
    from datetime import date

    import model_update as m
    monkeypatch.setenv("GK2B_MODEL_REGISTRY", str(tmp_path / "vol" / "reg.json"))
    reg = m.Registry.load()
    good = {"query_conversion_accuracy": 0.95, "numeric_citation_accuracy": 0.99,
            "source_attribution_rate": 0.97}
    r = m.run_monthly_update(date(2027, 1, 1), good, registry=reg, operator_approved=False)
    assert not r["promoted"] and reg.history[-1].status == "pending_approval"
    reg.save()
    assert (tmp_path / "vol" / "reg.json").exists()
    assert m.Registry.load().active == "gk2b-agent-2026.12"


def test_parse_api_keys_ignores_malformed():
    h = hashlib.sha256(b"k").hexdigest()
    entries = parse_api_keys(f"{h}:agency:ops:admin, bad, {h}:public:x\nshort:public:y")
    assert [(e[1], e[3]) for e in entries] == [("agency", "admin"), ("public", "user")]


def test_sigterm_drains_then_exits_cleanly(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "HOST": "127.0.0.1", "PORT": str(port), "GK2B_ENV": "cloud",
           "GK2B_STATS_DB": str(tmp_path / "s.sqlite3"), "GK2B_SHUTDOWN_DELAY": "1.5",
           "GK2B_ANON_SALT": "x", "PYTHONUNBUFFERED": "1"}
    env.pop("DATABASE_URL", None)
    proc = subprocess.Popen([sys.executable, str(ROOT / "app" / "server.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(50):
            try:
                if http(base, "/readyz")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not start")
        proc.send_signal(signal.SIGTERM)
        time.sleep(0.5)
        assert http(base, "/readyz")[0] == 503            # LB stops routing here
        assert http(base, "/healthz")[0] == 200           # but the pod is not killed mid-request
        assert proc.wait(timeout=10) == 0
        out = proc.stdout.read()
        assert '"event": "draining"' in out and '"event": "stopped"' in out
        assert "남해" not in out                           # no query text in logs
    finally:
        if proc.poll() is None:
            proc.kill()


@pytest.mark.skipif(not os.environ.get("GK2B_TEST_DATABASE_URL"), reason="no PostgreSQL available")
def test_postgres_backend(monkeypatch):
    import usage_stats as u
    monkeypatch.setenv("DATABASE_URL", os.environ["GK2B_TEST_DATABASE_URL"])
    assert u.using_postgres()
    assert u.ping()
    u.record_usage_event(tenant="public", user_id="pg-user", product_code="CHL",
                         region_name="남해", success=True, response_ms=12, query="q")
    u.record_usage_event(tenant="public", user_id="pg-user", success=False,
                         error_code="rpm_exceeded", response_ms=3, query="q2")
    assert u.user_daily_success("pg-user", "public") >= 1
    summary = u.stats_summary(days=1)
    json.dumps(summary)                                   # Decimal/date values must be JSON safe
    assert summary["backend"] == "postgresql" and "usage_events" in summary["tables"]
    assert summary["total"]["request_count"] >= 2 and summary["total"]["error_count"] >= 1
    assert "password" not in u.describe_target().lower()


# ------------------------------------------------ regression tests (found by the test campaign)
def test_cached_grid_and_series_cannot_be_corrupted_by_callers():
    """Perf fix: results are cached; callers get copies so key assignment never leaks."""
    from agent_core import answer_query, east_asia_demo_grid
    g = east_asia_demo_grid("CHL", region_name="남해")
    g["map_title"] = "MUTATED"
    assert east_asia_demo_grid("CHL", region_name="남해")["map_title"] != "MUTATED"
    guidance = answer_query("오늘 날씨 어때?")           # guidance path assigns map_title itself
    assert "산출물" in guidance["map_title"]
    assert "MUTATED" not in answer_query("남해 엽록소 분석")["map_title"]
    assert answer_query("남해 엽록소 분석")["series"] == answer_query("남해 엽록소 분석")["series"]


def test_database_outage_fails_fast_and_service_stays_available(monkeypatch, tmp_path):
    """A dead PostgreSQL must not make requests wait for connection timeouts."""
    pytest.importorskip("psycopg")
    import usage_stats as u
    monkeypatch.setenv("DATABASE_URL", "postgresql://app@127.0.0.1:1/none")   # nothing listens on :1
    monkeypatch.setenv("GK2B_DB_RETRY_SECONDS", "30")
    monkeypatch.setenv("GK2B_ENV", "cloud")
    monkeypatch.setenv("GK2B_ANON_SALT", "x")
    monkeypatch.setattr(u, "_POOL", None)
    monkeypatch.setattr(u, "_DB_RETRY_AT", 0.0)
    u._INIT_DONE.clear()
    t0 = time.time()
    with pytest.raises(u.DatabaseUnavailable):
        u.record_usage_event(tenant="public", user_id="x", query="q")
    first = time.time() - t0
    t1 = time.time()
    with pytest.raises(u.DatabaseUnavailable):                      # breaker open: immediate
        u.user_daily_success("x", "public")
    assert time.time() - t1 < 0.05 and first < 8
    monkeypatch.setattr(server, "QUOTA", Quota())
    srv = server.create_server("127.0.0.1", 0)                       # start-up tolerates a dead DB
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        t2 = time.time()
        status, _, body = http(base, "/api/chat", Q)
        assert status == 200 and json.loads(body)["ok"] and time.time() - t2 < 2
        assert http(base, "/readyz")[0] == 503
        assert http(base, "/healthz")[0] == 200
        assert http(base, "/api/stats/summary")[0] == 503            # not a 500
    finally:
        srv.shutdown(); srv.server_close(); th.join(timeout=5)
        u._INIT_DONE.clear()


@pytest.mark.skipif(not os.environ.get("GK2B_TEST_DATABASE_URL"), reason="no PostgreSQL available")
def test_postgres_works_when_server_encoding_is_ascii(monkeypatch):
    """The schema contains Korean text; the client must force UTF-8 (server may be SQL_ASCII)."""
    import usage_stats as u
    monkeypatch.setenv("DATABASE_URL", os.environ["GK2B_TEST_DATABASE_URL"])
    monkeypatch.setattr(u, "_POOL", None)
    monkeypatch.setattr(u, "_DB_RETRY_AT", 0.0)
    u._INIT_DONE.clear()
    assert u.ping()
    u.record_usage_event(tenant="public", user_id="enc-test", region_name="남해", product_code="CHL", query="q")
    assert any(r["region_name"] == "남해" for r in u.stats_summary(days=1)["regions"])
