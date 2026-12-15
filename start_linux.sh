#!/bin/sh
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.10 이상이 필요합니다."
  exit 1
fi

exec python3 -u run_local.py "$@"
