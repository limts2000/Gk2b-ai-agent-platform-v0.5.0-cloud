#!/usr/bin/env python3
"""Generate an API key and the matching GK2B_API_KEYS config entry.

    python scripts/make_api_key.py --tenant researcher --user lab-kim
    python scripts/make_api_key.py --tenant agency --user kma --role admin

Give the printed KEY to the caller once. Put only the printed ENTRY into the
secret manager value ``GK2B_API_KEYS`` (comma separated for several keys).
The plain key is not stored anywhere on the server.
"""
import argparse
import hashlib
import secrets

parser = argparse.ArgumentParser()
parser.add_argument("--tenant", choices=["public", "researcher", "agency"], required=True)
parser.add_argument("--user", required=True, help="식별용 이름(영문·숫자·-)")
parser.add_argument("--role", choices=["user", "admin"], default="user")
args = parser.parse_args()

key = "gk2b_" + secrets.token_urlsafe(32)
digest = hashlib.sha256(key.encode()).hexdigest()
print(f"KEY   (발급 대상에게 1회만 전달): {key}")
print(f"ENTRY (GK2B_API_KEYS에 추가):     {digest}:{args.tenant}:{args.user}:{args.role}")
