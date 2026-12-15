#!/usr/bin/env python3
"""One-command launcher for the GK-2B AI Agent platform.

Examples:
    python run_local.py
    python run_local.py --port 8090
    python run_local.py --no-browser
    python run_local.py --host 0.0.0.0   # only if LAN access is intended
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_DIR = ROOT / "app"
sys.path.insert(0, str(APP_DIR))

from basemap import basemap_config  # noqa: E402
from local_config import load_env_local  # noqa: E402
from server import create_server  # noqa: E402
from usage_stats import stats_db_path  # noqa: E402


def find_available_port(host: str, preferred: int, attempts: int = 30) -> int:
    """Return the preferred port, or the next available one."""
    bind_host = "" if host == "0.0.0.0" else host
    for port in range(preferred, preferred + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((bind_host, port))
            except OSError:
                continue
            return port
    raise RuntimeError(
        f"{preferred}부터 {preferred + attempts - 1}까지 사용 가능한 포트를 찾지 못했습니다. "
        "--port 옵션으로 다른 포트를 지정하세요."
    )


def main() -> int:
    if sys.version_info < (3, 10):
        print("Python 3.10 이상이 필요합니다. https://www.python.org/downloads/")
        return 2

    # Make Korean console output reliable on Windows.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", line_buffering=True)  # type: ignore[attr-defined]
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="천리안위성 2B호 AI Agent 플랫폼")
    parser.add_argument("--host", default="127.0.0.1",
                        help="기본값 127.0.0.1(이 PC에서만 접속). LAN 공개 시에만 0.0.0.0 사용")
    parser.add_argument("--port", type=int, default=8080, help="기본 포트 8080")
    parser.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않음")
    parser.add_argument("--strict-port", action="store_true",
                        help="지정한 포트가 사용 중이면 다른 포트로 바꾸지 않고 종료")
    args = parser.parse_args()

    if not (1 <= args.port <= 65535):
        parser.error("--port는 1~65535 범위여야 합니다.")

    load_env_local()
    port = args.port if args.strict_port else find_available_port(args.host, args.port)
    try:
        server = create_server(args.host, port)
    except OSError as exc:
        print(f"서버를 시작하지 못했습니다: {exc}")
        print("다른 프로그램이 포트를 사용 중이면 --port 8090처럼 바꿔 실행하세요.")
        return 1

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "") else args.host
    url = f"http://{display_host}:{port}"
    print("=" * 64)
    print("천리안위성 2B호 AI Agent 플랫폼")
    print(f"실행 주소: {url}")
    if port != args.port:
        print(f"안내: {args.port} 포트가 사용 중이라 {port} 포트로 실행합니다.")
    if args.host == "0.0.0.0":
        print("주의: 같은 네트워크의 다른 기기에서도 접속할 수 있는 상태입니다.")
    cfg = basemap_config()
    if cfg["configured"]:
        print("배경지도: 브이월드 백지도(로컬 타일 캐시 사용)")
    else:
        print("배경지도: 브이월드 인증키 없음 — 동아시아 단순 해안선으로 표시")
        print("          백지도를 쓰려면 .env.local.example을 .env.local로 복사해 키를 넣으세요.")
    print(f"사용자 통계 DB: {stats_db_path()}")
    print("종료: 이 창에서 Ctrl+C")
    print("=" * 64)

    if not args.no_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n종료합니다.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
