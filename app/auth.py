"""Authentication and tenant resolution.

Local profile (``GK2B_ENV=local``): the prototype behaviour is kept - the
browser chooses its tenant and everything is reachable (loopback only).

Cloud profile (``GK2B_ENV=cloud``):

* ``Authorization: Bearer <token>`` or ``X-API-Key`` is verified.
  - API key: SHA-256 of the key is compared (constant time) with entries in
    ``GK2B_API_KEYS`` = ``sha256hex:tenant:user_id[:role],...``.
    Generate entries with ``scripts/make_api_key.py``. Plain keys are never
    stored in configuration.
  - JWT (HS256) when ``GK2B_JWT_SECRET`` is set. Required claims: ``exp``;
    ``iss``/``aud`` are enforced when ``GK2B_JWT_ISSUER``/``GK2B_JWT_AUDIENCE``
    are set. ``tenant`` and ``role`` claims map to platform tenant/role.
    For asymmetric OIDC (RS256) terminate token validation at the API
    Gateway and forward a gateway-issued HS256 token or API key.
* A request without credentials is *anonymous*: tenant ``public``, identity
  = keyed hash of the client IP (raw IPs are never stored).
* An invalid credential is rejected with 401 - it never silently degrades
  to anonymous.
* Client-supplied ``tenant`` / ``user_id`` fields are ignored, which closes
  the tenant-spoofing hole of the prototype.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass

try:
    from settings import env_bool, env_str, is_cloud
except ImportError:  # package import
    from app.settings import env_bool, env_str, is_cloud

VALID_ROLES = {"user", "admin"}
_PROCESS_SALT = secrets.token_hex(16)  # fallback when GK2B_ANON_SALT is unset


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Identity:
    user_id: str
    tenant: str
    role: str = "user"
    method: str = "anonymous"   # anonymous | apikey | jwt | local

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def authenticated(self) -> bool:
        return self.method in ("apikey", "jwt")


def _b64url_decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def parse_api_keys(raw: str) -> list[tuple[str, str, str, str]]:
    """``sha256hex:tenant:user_id[:role]`` entries, comma/newline separated."""
    entries = []
    for chunk in raw.replace("\n", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(":")
        if len(parts) < 3:
            continue
        digest, tenant, user = parts[0].lower(), parts[1], parts[2]
        role = parts[3] if len(parts) > 3 and parts[3] in VALID_ROLES else "user"
        if len(digest) == 64:
            entries.append((digest, tenant, user, role))
    return entries


def _extract_credential(headers) -> str | None:
    auth = headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    key = headers.get("X-API-Key", "").strip()
    return key or None


def verify_jwt_hs256(token: str, secret: str, issuer: str = "", audience: str = "",
                     now: float | None = None) -> dict:
    if len(token) > 4096:
        raise AuthError("토큰이 너무 깁니다.")
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url_decode(head_b64))
        claims = json.loads(_b64url_decode(body_b64))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:  # malformed
        raise AuthError("잘못된 토큰 형식입니다.") from exc
    if header.get("alg") != "HS256":      # rejects alg=none and algorithm confusion
        raise AuthError("지원하지 않는 토큰 알고리즘입니다.")
    expected = hmac.new(secret.encode(), f"{head_b64}.{body_b64}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(expected, signature):
        raise AuthError("토큰 서명이 올바르지 않습니다.")
    now = time.time() if now is None else now
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp <= now:
        raise AuthError("토큰이 만료되었거나 exp 클레임이 없습니다.")
    nbf = claims.get("nbf")
    if isinstance(nbf, (int, float)) and nbf > now + 30:
        raise AuthError("아직 유효하지 않은 토큰입니다.")
    if issuer and claims.get("iss") != issuer:
        raise AuthError("토큰 발급자(iss)가 올바르지 않습니다.")
    if audience:
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        if audience not in auds:
            raise AuthError("토큰 대상(aud)이 올바르지 않습니다.")
    return claims


def anonymous_id(client_ip: str) -> str:
    salt = env_str("GK2B_ANON_SALT") or _PROCESS_SALT
    digest = hmac.new(salt.encode(), client_ip.encode(), hashlib.sha256).hexdigest()
    return f"anon-{digest[:16]}"


def authenticate(headers, client_ip: str, tenants: dict, *, payload_tenant: str = "public",
                 payload_user: str = "") -> Identity:
    """Resolve the caller's identity. ``tenants`` is the valid tenant map."""
    if not is_cloud():
        tenant = payload_tenant if payload_tenant in tenants else "public"
        return Identity(user_id=(payload_user or "anonymous")[:128], tenant=tenant,
                        role="admin", method="local")

    credential = _extract_credential(headers)
    if credential is None:
        if not env_bool("GK2B_ALLOW_ANONYMOUS", True):
            raise AuthError("인증이 필요합니다.")
        return Identity(user_id=anonymous_id(client_ip), tenant="public",
                        role="user", method="anonymous")

    # JWT first when it looks like one and a secret is configured.
    secret = env_str("GK2B_JWT_SECRET")
    if secret and credential.count(".") == 2:
        claims = verify_jwt_hs256(
            credential, secret,
            issuer=env_str("GK2B_JWT_ISSUER"), audience=env_str("GK2B_JWT_AUDIENCE"))
        tenant = str(claims.get("tenant", "public"))
        if tenant not in tenants:
            raise AuthError(f"허용되지 않은 tenant 클레임입니다: {tenant}", 403)
        role = "admin" if claims.get("role") == "admin" else "user"
        sub = str(claims.get("sub") or "").strip()
        if not sub:
            raise AuthError("sub 클레임이 필요합니다.")
        return Identity(user_id=f"jwt-{sub}"[:128], tenant=tenant, role=role, method="jwt")

    digest = hash_api_key(credential)
    entries = parse_api_keys(env_str("GK2B_API_KEYS")) + [
        (d.strip().lower(), "agency", "admin-token", "admin")
        for d in env_str("GK2B_ADMIN_TOKENS").split(",") if len(d.strip()) == 64
    ]
    match = None
    for entry in entries:                      # no early exit: constant-ish time
        if hmac.compare_digest(entry[0], digest) and match is None:
            match = entry
    if match is None:
        raise AuthError("유효하지 않은 API 키입니다.")
    _, tenant, user, role = match
    if tenant not in tenants:
        raise AuthError(f"API 키에 설정된 tenant가 올바르지 않습니다: {tenant}", 403)
    return Identity(user_id=f"key-{user}"[:128], tenant=tenant, role=role, method="apikey")
