#!/bin/sh
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.10 이상이 필요합니다."
  echo "https://www.python.org/downloads/ 에서 설치한 뒤 다시 실행하세요."
  printf "Enter를 누르면 닫힙니다..."
  read -r _
  exit 1
fi

exec python3 -u run_local.py "$@"
