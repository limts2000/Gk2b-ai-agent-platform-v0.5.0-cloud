#!/usr/bin/env python3
"""Delete per-user usage rows older than the retention period (PIPA log retention).

    python scripts/purge_stats.py                # GK2B_RETENTION_DAYS (default 365)
    python scripts/purge_stats.py --days 180

Runs as the Kubernetes CronJob ``stats-retention`` (see deploy/k8s/platform.yaml).
Non-personal aggregates (product_daily_stats) are kept.
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from usage_stats import purge_old_events  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--days", type=int, default=int(os.environ.get("GK2B_RETENTION_DAYS", "365")))
args = parser.parse_args()
print(json.dumps(purge_old_events(args.days), ensure_ascii=False))
