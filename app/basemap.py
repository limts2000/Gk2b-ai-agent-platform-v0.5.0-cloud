"""VWorld white/gray basemap for the local prototype.

Design:
- The browser never sees the VWorld API key. It requests tiles from the
  local server proxy (``/api/basemap/vworld/gray/{z}/{y}/{x}.png``).
- The server injects ``VWORLD_API_KEY`` from the environment or
  ``.env.local`` and caches downloaded tiles under ``data/tile-cache`` so
  repeat views are served locally and can work offline afterwards.
- Without a key (or offline with an empty cache) the UI falls back to the
  built-in simplified East Asia coastline map.
"""
from __future__ import annotations

import os
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    from local_config import ROOT, env_path, load_env_local
except ImportError:  # package import in tests
    from app.local_config import ROOT, env_path, load_env_local

ALLOWED_LAYERS = {"gray", "white"}
ATTRIBUTION = "공간정보 오픈플랫폼(브이월드)"


class BasemapError(RuntimeError):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def basemap_config() -> dict:
    load_env_local()
    layer = os.environ.get("VWORLD_LAYER", "gray").strip() or "gray"
    if layer not in ALLOWED_LAYERS:
        layer = "gray"
    return {
        "provider": "vworld",
        "layer": layer,
        "layer_label": "브이월드 백지도",
        "configured": bool(os.environ.get("VWORLD_API_KEY", "").strip()),
        "attribution": ATTRIBUTION,
        "tile_url_template": f"/api/basemap/vworld/{layer}/{{z}}/{{y}}/{{x}}.png",
        "cache_enabled": True,
        "fallback": "동아시아 단순 해안선 배경지도",
        "setup_hint": (
            "브이월드에서 WMTS/TMS API 인증키를 발급받아 .env.local에 "
            "VWORLD_API_KEY=... 로 넣으면 백지도가 표시됩니다."
        ),
    }


def tile_cache_dir() -> Path:
    load_env_local()
    return env_path("VWORLD_TILE_CACHE_DIR", ROOT / "data" / "tile-cache")


def _cache_path(layer: str, z: int, y: int, x: int) -> Path:
    return tile_cache_dir() / "vworld" / layer / str(z) / str(y) / f"{x}.png"


def _cache_ttl_seconds() -> float:
    try:
        days = float(os.environ.get("VWORLD_CACHE_TTL_DAYS", "30"))
    except ValueError:
        days = 30.0
    return max(0.0, days) * 86_400


def validate_tile(layer: str, z: int, y: int, x: int) -> None:
    if layer not in ALLOWED_LAYERS:
        raise BasemapError(f"지원하지 않는 배경지도 레이어입니다: {layer}", 400)
    if not (6 <= z <= 18):
        raise BasemapError("브이월드 백지도 줌 레벨은 6~18입니다.", 400)
    limit = 2 ** z
    if not (0 <= x < limit and 0 <= y < limit):
        raise BasemapError("타일 좌표가 범위를 벗어났습니다.", 400)


def fetch_vworld_tile(layer: str, z: int, y: int, x: int) -> tuple[bytes, str]:
    """Return (png_bytes, source) where source is cache|vworld|stale-cache."""
    validate_tile(layer, z, y, x)
    load_env_local()
    cache = _cache_path(layer, z, y, x)
    if cache.exists() and time.time() - cache.stat().st_mtime <= _cache_ttl_seconds():
        return cache.read_bytes(), "cache"

    api_key = os.environ.get("VWORLD_API_KEY", "").strip()
    if not api_key:
        if cache.exists():
            return cache.read_bytes(), "stale-cache"
        raise BasemapError(
            "VWORLD_API_KEY가 설정되지 않았습니다. .env.local에 브이월드 인증키를 넣어주세요.",
            503,
        )

    # WMTS order is {z}/{tileRow=y}/{tileCol=x}. The key stays server-side
    # and is never logged or returned to the browser.
    url = f"https://api.vworld.kr/req/wmts/1.0.0/{api_key}/{layer}/{z}/{y}/{x}.png"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "GK2B-Local-Prototype/0.3 (+local basemap cache)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            content_type = response.headers.get_content_type()
            body = response.read(2_000_000)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if cache.exists():
            return cache.read_bytes(), "stale-cache"
        raise BasemapError(f"브이월드 타일을 가져오지 못했습니다: {exc.__class__.__name__}", 502) from exc

    if content_type != "image/png" or not body.startswith(b"\x89PNG"):
        if cache.exists():
            return cache.read_bytes(), "stale-cache"
        raise BasemapError(
            "브이월드 응답이 PNG 타일이 아닙니다. 인증키·도메인·레이어 설정을 확인하세요.",
            502,
        )

    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_bytes(body)
    tmp.replace(cache)
    return body, "vworld"
