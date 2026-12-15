#!/usr/bin/env python3
"""Print a platform user-statistics report from the local DB.

Usage:
    python scripts/stats_report.py [--days 30]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from usage_stats import stats_summary  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="플랫폼 사용자 통계 리포트")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    print(json.dumps(stats_summary(days=args.days), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
