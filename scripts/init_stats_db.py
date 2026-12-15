#!/usr/bin/env python3
"""Create the user-statistics DB tables (SQLite, or PostgreSQL when DATABASE_URL is set).

Usage:
    python scripts/init_stats_db.py
    python scripts/init_stats_db.py --db data/gk2b_usage.sqlite3
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from usage_stats import init_stats_db, stats_summary  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="사용자 통계 DB 테이블 생성")
    parser.add_argument("--db", help="SQLite 파일 경로(기본: data/gk2b_usage.sqlite3)")
    args = parser.parse_args()
    db_path = Path(args.db) if args.db else None
    target = init_stats_db(db_path)      # SQLite file, or PostgreSQL when DATABASE_URL is set
    names = stats_summary(days=1, db_path=db_path)["tables"]
    print(f"통계 DB 준비 완료: {target}")
    print("테이블/뷰:", ", ".join(names))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
