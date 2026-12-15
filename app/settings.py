"""Runtime settings, read from environment variables at call time.

Two deployment profiles:

* ``GK2B_ENV=local`` (default) - personal PC prototype. The client may pick
  its own tenant and the statistics API is open. Bind to 127.0.0.1 only.
* ``GK2B_ENV=cloud`` - public/shared deployment. Identity comes only from a
  verified credential (API key / JWT) or, for anonymous visitors, from a
  hashed client IP. Client-supplied ``tenant`` / ``user_id`` are ignored.

Values are read lazily (not at import) so tests and containers can change
the environment without re-importing modules.
"""
from __future__ import annotations

import os

TRUE = {"1", "true", "yes", "on"}


def env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in TRUE


def env_int(name: str, default: int, minimum: int | None = None,
            maximum: int | None = None) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        value = default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def is_cloud() -> bool:
    return env_str("GK2B_ENV", "local").lower() == "cloud"


def data_mode() -> str:
    """Honest data labelling. ``demo`` until a live NOSC connector exists."""
    return "demo"


def cloud_config_warnings() -> list[str]:
    """Return human-readable problems with a cloud configuration."""
    warnings: list[str] = []
    if not is_cloud():
        return warnings
    if not env_str("DATABASE_URL"):
        warnings.append(
            "DATABASE_URL 미설정: 사용량 통계가 파드 로컬 SQLite에 저장되어 "
            "다중 replica에서 분산·유실됩니다.")
    if not env_str("GK2B_ANON_SALT"):
        warnings.append(
            "GK2B_ANON_SALT 미설정: 익명 사용자 식별자가 파드마다 달라 "
            "사용자 수 통계가 부풀려집니다.")
    if env_str("GK2B_JWT_SECRET") and len(env_str("GK2B_JWT_SECRET")) < 32:
        warnings.append("GK2B_JWT_SECRET은 32자 이상이어야 합니다.")
    if not (env_str("GK2B_API_KEYS") or env_str("GK2B_JWT_SECRET")):
        warnings.append(
            "인증 수단(GK2B_API_KEYS / GK2B_JWT_SECRET)이 없어 모든 요청이 "
            "익명(일반 국민) 등급으로만 처리됩니다.")
    if not env_str("GK2B_ADMIN_TOKENS") and not env_str("GK2B_API_KEYS"):
        warnings.append("관리자 자격이 없어 /metrics 와 상세 통계를 조회할 수 없습니다.")
    return warnings
