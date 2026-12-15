import json
import os
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))

from app.server import create_server  # noqa: E402


def request(base, path, payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=5) as response:
        return response.status, response.headers.get_content_type(), response.read()


def test_local_server_endpoints():
    tmp = tempfile.mkdtemp()
    os.environ["GK2B_STATS_DB"] = str(Path(tmp) / "stats.sqlite3")
    os.environ["VWORLD_TILE_CACHE_DIR"] = str(Path(tmp) / "tile-cache")
    os.environ.pop("VWORLD_API_KEY", None)
    server = create_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, content_type, body = request(base, "/")
        assert status == 200 and content_type == "text/html"
        assert "천리안위성 2B호 AI Agent" in body.decode("utf-8")

        status, _, body = request(base, "/health")
        health = json.loads(body)
        assert status == 200 and health["status"] == "ok"
        assert health["mode"] == "platform"

        status, _, body = request(
            base,
            "/api/chat",
            {"message": "2026년 남해 SST 월평균 분석해줘", "tenant": "researcher"},
        )
        result = json.loads(body)
        assert status == 200 and result["ok"]
        assert result["series"][7]["mean"] == 27.93
        assert result["grid_is_demo"] is True

        # Guidance fallback: unrelated query must not become an L1B analysis.
        status, _, body = request(
            base, "/api/chat",
            {"message": "오늘 날씨 어때?", "tenant": "researcher",
             "user_id": "anon-test", "session_id": "session-test"},
        )
        guidance = json.loads(body)
        assert status == 200 and guidance["intent"] == "guidance"
        assert guidance["needs_clarification"] is True

        # Basemap config: no key in tests -> fallback mode, key never exposed.
        status, _, body = request(base, "/api/basemap/config")
        basemap = json.loads(body)
        assert status == 200 and basemap["layer"] == "gray"
        assert basemap["configured"] is False
        assert "VWORLD_API_KEY" not in body.decode("utf-8").replace(
            "VWORLD_API_KEY가", "").replace("VWORLD_API_KEY=", "")

        # User statistics were recorded for both chat calls.
        status, _, body = request(base, "/api/stats/summary?days=30")
        stats = json.loads(body)
        assert status == 200 and stats["total"]["request_count"] >= 2
        assert "usage_events" in stats["tables"]

        status, _, body = request(base, "/api/demo/east-asia-grid")
        grid = json.loads(body)
        assert status == 200 and grid["is_demo"] is True
        assert 0 < grid["stats"]["ocean_ratio"] < 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
