"""Platform user-statistics database (local SQLite, production-ready schema).

Local prototype: SQLite file created automatically under ``data/``.
Cloud: set ``DATABASE_URL=postgresql://...`` and the same tables/views are
used in PostgreSQL (``db/schema_postgres.sql``), shared by every replica.
Install ``requirements-cloud.txt`` (psycopg) for that backend.

Privacy rule: raw query text is never stored. Only a SHA-256 hash and the
query length are kept, together with tenant/product/region/intent metadata.
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

try:
    from local_config import ROOT, env_path, load_env_local
    from settings import env_float, env_int, env_str
except ImportError:
    from app.local_config import ROOT, env_path, load_env_local
    from app.settings import env_float, env_int, env_str

KST = timezone(timedelta(hours=9))
_LOCK = threading.Lock()          # serialises SQLite writers only
_INIT_DONE: set[str] = set()
_POOL = None
_POOL_URL = None
_DB_RETRY_AT = 0.0                 # monotonic time before which PostgreSQL is not retried
PG_SCHEMA = ROOT / "db" / "schema_postgres.sql"
PG_LOCK_ID = 727_001               # advisory lock: one replica migrates at a time

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS platform_users (
    user_id       TEXT PRIMARY KEY,
    tenant        TEXT NOT NULL DEFAULT 'public',
    display_name  TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS usage_events (
    event_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at   TEXT NOT NULL,
    stat_date     TEXT NOT NULL,
    user_id       TEXT REFERENCES platform_users(user_id),
    tenant        TEXT NOT NULL DEFAULT 'public',
    session_id    TEXT,
    event_type    TEXT NOT NULL DEFAULT 'chat_query',
    product_code  TEXT,
    region_name   TEXT,
    intent        TEXT,
    success       INTEGER NOT NULL DEFAULT 1,
    response_ms   INTEGER,
    query_length  INTEGER,
    query_hash    TEXT,
    error_code    TEXT
);
CREATE INDEX IF NOT EXISTS idx_usage_events_date
    ON usage_events(stat_date, tenant);
CREATE INDEX IF NOT EXISTS idx_usage_events_product
    ON usage_events(product_code, stat_date);
CREATE INDEX IF NOT EXISTS idx_usage_events_user
    ON usage_events(user_id, stat_date);

CREATE TABLE IF NOT EXISTS daily_user_stats (
    stat_date         TEXT NOT NULL,
    tenant            TEXT NOT NULL,
    user_id           TEXT NOT NULL,
    request_count     INTEGER NOT NULL DEFAULT 0,
    success_count     INTEGER NOT NULL DEFAULT 0,
    error_count       INTEGER NOT NULL DEFAULT 0,
    total_response_ms INTEGER NOT NULL DEFAULT 0,
    last_seen_at      TEXT NOT NULL,
    PRIMARY KEY (stat_date, tenant, user_id)
);

CREATE TABLE IF NOT EXISTS product_daily_stats (
    stat_date     TEXT NOT NULL,
    product_code  TEXT NOT NULL,
    region_name   TEXT NOT NULL DEFAULT '',
    request_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    error_count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (stat_date, product_code, region_name)
);

CREATE VIEW IF NOT EXISTS v_daily_platform_stats AS
SELECT stat_date,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       COUNT(DISTINCT session_id) AS sessions,
       SUM(success) AS success_count,
       COUNT(*) - SUM(success) AS error_count,
       ROUND(AVG(response_ms), 1) AS avg_response_ms
FROM usage_events
GROUP BY stat_date;

CREATE VIEW IF NOT EXISTS v_tenant_stats AS
SELECT tenant,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       SUM(success) AS success_count,
       COUNT(*) - SUM(success) AS error_count,
       ROUND(AVG(response_ms), 1) AS avg_response_ms,
       MAX(occurred_at) AS last_used_at
FROM usage_events
GROUP BY tenant;

CREATE VIEW IF NOT EXISTS v_product_stats AS
SELECT COALESCE(product_code, 'UNKNOWN') AS product_code,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       SUM(success) AS success_count,
       MAX(occurred_at) AS last_used_at
FROM usage_events
GROUP BY COALESCE(product_code, 'UNKNOWN');

CREATE VIEW IF NOT EXISTS v_region_stats AS
SELECT COALESCE(region_name, '미지정') AS region_name,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       MAX(occurred_at) AS last_used_at
FROM usage_events
GROUP BY COALESCE(region_name, '미지정');
"""


def stats_db_path() -> Path:
    load_env_local()
    return env_path("GK2B_STATS_DB", ROOT / "data" / "gk2b_usage.sqlite3")


def database_url() -> str:
    load_env_local()
    return env_str("DATABASE_URL")


def using_postgres(db_path: Path | None = None) -> bool:
    """PostgreSQL is used when DATABASE_URL is set and no explicit SQLite path is given."""
    return db_path is None and database_url().startswith(("postgres://", "postgresql://"))


def backend_name(db_path: Path | None = None) -> str:
    return "postgresql" if using_postgres(db_path) else "sqlite"


def describe_target(db_path: Path | None = None) -> str:
    """Safe-to-log description (never includes credentials)."""
    if using_postgres(db_path):
        url = database_url()
        host = url.split("@", 1)[-1].split("?", 1)[0]
        return f"postgresql://{host}"
    return str(db_path or stats_db_path())


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or stats_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


class _Db:
    """Tiny adapter so the same SQL (``?`` placeholders) runs on both backends."""

    def __init__(self, raw, pg: bool):
        self.raw, self.pg = raw, pg

    def execute(self, sql: str, params: tuple = ()):
        if self.pg:
            sql = sql.replace("?", "%s")
        return self.raw.execute(sql, params)

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        return [_jsonable(dict(r)) for r in self.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple = ()) -> dict | None:
        row = self.execute(sql, params).fetchone()
        return _jsonable(dict(row)) if row is not None else None


def _jsonable(row: dict) -> dict:
    for key, value in row.items():
        if isinstance(value, Decimal):
            row[key] = float(value)
        elif isinstance(value, (datetime, date)):
            row[key] = value.isoformat()
    return row


def _pg_pool():
    """Lazily create one connection pool per process (psycopg_pool if installed)."""
    global _POOL, _POOL_URL
    url = database_url()
    if _POOL is not None and _POOL_URL == url:
        return _POOL
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - environment specific
        raise RuntimeError(
            "PostgreSQL을 쓰려면 requirements-cloud.txt(psycopg)를 설치하세요.") from exc
    try:
        from psycopg_pool import ConnectionPool
        _POOL = ConnectionPool(
            url, min_size=env_int("GK2B_DB_POOL_MIN", 1, 1, 50),
            max_size=env_int("GK2B_DB_POOL_MAX", 10, 1, 100),
            timeout=env_float("GK2B_DB_CONNECT_TIMEOUT", 2.0),   # default 30 s would stall requests
            check=ConnectionPool.check_connection,               # drop dead connections after a DB restart
            kwargs={"row_factory": dict_row, "connect_timeout": 5,
                    "client_encoding": "utf8"}, open=False)
        _POOL.open(wait=False)             # never block start-up/requests on an unreachable DB
    except ImportError:
        _POOL = ("direct", psycopg, dict_row)
    _POOL_URL = url
    return _POOL


class DatabaseUnavailable(RuntimeError):
    """PostgreSQL is unreachable. Raised immediately while the breaker is open."""


def _trip_breaker() -> None:
    global _DB_RETRY_AT
    _DB_RETRY_AT = time.monotonic() + env_float("GK2B_DB_RETRY_SECONDS", 5.0)


@contextmanager
def session(db_path: Path | None = None):
    """Yield a ``_Db``; commit on success, roll back on error.

    PostgreSQL has a fail-fast circuit breaker: after a connection failure,
    calls raise ``DatabaseUnavailable`` immediately for ``GK2B_DB_RETRY_SECONDS``
    instead of making every request wait for a connection timeout.
    """
    if using_postgres(db_path):
        if time.monotonic() < _DB_RETRY_AT:
            raise DatabaseUnavailable("PostgreSQL 연결 재시도 대기 중")
        try:
            pool = _pg_pool()
            if isinstance(pool, tuple):          # no psycopg_pool: one connection per call
                _, psycopg, dict_row = pool
                with psycopg.connect(database_url(), row_factory=dict_row, connect_timeout=5,
                                     client_encoding="utf8") as conn:
                    yield _Db(conn, True)
            else:
                with pool.connection() as conn:   # commits/rolls back on exit
                    yield _Db(conn, True)
        except Exception as exc:
            if _is_connection_error(exc):
                _trip_breaker()
                raise DatabaseUnavailable(exc.__class__.__name__) from exc
            raise
        return
    path = db_path or stats_db_path()
    with _LOCK:
        conn = connect(path)
        try:
            yield _Db(conn, False)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _is_connection_error(exc: BaseException) -> bool:
    names = {c.__name__ for c in type(exc).__mro__}
    return bool(names & {"OperationalError", "PoolTimeout", "InterfaceError", "PoolClosed"})


def init_stats_db(db_path: Path | None = None) -> str:
    """Create tables/views once per process and target. Safe to call repeatedly."""
    target = describe_target(db_path)
    if target in _INIT_DONE:
        return target
    if using_postgres(db_path):
        script = PG_SCHEMA.read_text(encoding="utf-8")
        with session(db_path) as db:
            # Transaction-scoped lock: replicas starting together migrate one at a time
            # and the lock is released automatically on commit/rollback.
            db.raw.execute(f"SELECT pg_advisory_xact_lock({PG_LOCK_ID})")
            db.raw.execute(script)
    else:
        path = db_path or stats_db_path()
        with _LOCK:
            conn = connect(path)
            try:
                conn.executescript(SCHEMA_SQL)
                conn.commit()
            finally:
                conn.close()
    _INIT_DONE.add(target)
    return target


def ping(db_path: Path | None = None) -> bool:
    """Cheap readiness probe for the statistics database."""
    try:
        init_stats_db(db_path)
        with session(db_path) as db:
            db.execute("SELECT 1").fetchone()
        return True
    except Exception:
        return False


def _now() -> datetime:
    return datetime.now(KST)


def record_usage_event(
    *,
    tenant: str = "public",
    user_id: str | None = None,
    session_id: str | None = None,
    event_type: str = "chat_query",
    product_code: str | None = None,
    region_name: str | None = None,
    intent: str | None = None,
    success: bool = True,
    response_ms: int | None = None,
    query: str | None = None,
    error_code: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Record one usage event and update daily aggregate tables."""
    init_stats_db(db_path)
    now = _now()
    occurred_at = now.isoformat(timespec="seconds")
    stat_date = now.date().isoformat()
    clean_user = (user_id or "anonymous").strip()[:128] or "anonymous"
    clean_session = (session_id or "").strip()[:128] or None
    query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest() if query else None
    pg = using_postgres(db_path)
    ok_flag = bool(success) if pg else (1 if success else 0)

    with session(db_path) as db:
        db.execute(
            """
            INSERT INTO platform_users(user_id, tenant, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                tenant = excluded.tenant,
                last_seen_at = excluded.last_seen_at,
                is_active = TRUE
            """,
            (clean_user, tenant, occurred_at, occurred_at),
        )
        sql = """
            INSERT INTO usage_events(
                occurred_at, stat_date, user_id, tenant, session_id, event_type,
                product_code, region_name, intent, success, response_ms,
                query_length, query_hash, error_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
        params = (
            occurred_at, stat_date, clean_user, tenant, clean_session, event_type,
            product_code, region_name, intent, ok_flag, response_ms,
            len(query) if query else None, query_hash, error_code,
        )
        if pg:
            event_id = int(db.one(sql + " RETURNING event_id", params)["event_id"])
        else:
            event_id = int(db.execute(sql, params).lastrowid)
        db.execute(
            """
            INSERT INTO daily_user_stats(
                stat_date, tenant, user_id, request_count, success_count,
                error_count, total_response_ms, last_seen_at
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(stat_date, tenant, user_id) DO UPDATE SET
                request_count = daily_user_stats.request_count + 1,
                success_count = daily_user_stats.success_count + excluded.success_count,
                error_count = daily_user_stats.error_count + excluded.error_count,
                total_response_ms = daily_user_stats.total_response_ms + excluded.total_response_ms,
                last_seen_at = excluded.last_seen_at
            """,
            (stat_date, tenant, clean_user, 1 if success else 0,
             0 if success else 1, response_ms or 0, occurred_at),
        )
        if product_code:
            db.execute(
                """
                INSERT INTO product_daily_stats(
                    stat_date, product_code, region_name,
                    request_count, success_count, error_count
                ) VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(stat_date, product_code, region_name) DO UPDATE SET
                    request_count = product_daily_stats.request_count + 1,
                    success_count = product_daily_stats.success_count + excluded.success_count,
                    error_count = product_daily_stats.error_count + excluded.error_count
                """,
                (stat_date, product_code, region_name or "",
                 1 if success else 0, 0 if success else 1),
            )
        return event_id


def user_daily_success(user_id: str, tenant: str, db_path: Path | None = None) -> int:
    """Successful requests today for one user: the shared (cross-replica) daily quota counter."""
    init_stats_db(db_path)
    with session(db_path) as db:
        row = db.one(
            "SELECT success_count FROM daily_user_stats "
            "WHERE stat_date = ? AND tenant = ? AND user_id = ?",
            (_now().date().isoformat(), tenant, user_id[:128]),
        )
    return int(row["success_count"]) if row else 0


def purge_old_events(retention_days: int, db_path: Path | None = None) -> dict:
    """Delete personal-level usage rows older than ``retention_days`` (PIPA log retention).

    Non-personal aggregates (``product_daily_stats``) are kept.
    """
    retention_days = max(1, int(retention_days))
    init_stats_db(db_path)
    cutoff = (_now().date() - timedelta(days=retention_days)).isoformat()
    with session(db_path) as db:
        events = db.execute("DELETE FROM usage_events WHERE stat_date < ?", (cutoff,)).rowcount
        daily = db.execute("DELETE FROM daily_user_stats WHERE stat_date < ?", (cutoff,)).rowcount
        users = db.execute(
            "DELETE FROM platform_users WHERE last_seen_at < ? AND user_id NOT IN "
            "(SELECT DISTINCT user_id FROM usage_events WHERE user_id IS NOT NULL)",
            (cutoff,),
        ).rowcount
    return {"cutoff": cutoff, "usage_events": events, "daily_user_stats": daily,
            "platform_users": users}


def stats_summary(days: int = 30, db_path: Path | None = None, detailed: bool = True) -> dict:
    """Return dashboard-ready user statistics for the last ``days`` days.

    ``detailed=False`` omits tenant breakdown, table names and database
    location (use it for non-admin callers).
    """
    days = max(1, min(int(days), 365))
    init_stats_db(db_path)
    since = (_now().date() - timedelta(days=days - 1)).isoformat()
    with session(db_path) as db:
        total = db.one(
            """
            SELECT COUNT(*) AS request_count,
                   COUNT(DISTINCT user_id) AS unique_users,
                   COUNT(DISTINCT session_id) AS sessions,
                   COALESCE(SUM(CASE WHEN success THEN 1 ELSE 0 END), 0) AS success_count,
                   COUNT(*) - COALESCE(SUM(CASE WHEN success THEN 1 ELSE 0 END), 0) AS error_count,
                   ROUND(AVG(response_ms), 1) AS avg_response_ms
            FROM usage_events WHERE stat_date >= ?
            """,
            (since,),
        ) or {}
        daily = db.rows(
            "SELECT * FROM v_daily_platform_stats WHERE stat_date >= ? ORDER BY stat_date",
            (since,),
        )
        products = db.rows("SELECT * FROM v_product_stats ORDER BY request_count DESC")
        regions = db.rows("SELECT * FROM v_region_stats ORDER BY request_count DESC")
        tenants, tables = [], []
        if detailed:
            tenants = db.rows("SELECT * FROM v_tenant_stats ORDER BY request_count DESC")
            if db.pg:
                tables = [r["table_name"] for r in db.rows(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema() ORDER BY table_name")]
            else:
                tables = [r["name"] for r in db.rows(
                    "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    requests = total.get("request_count") or 0
    total["success_rate"] = (
        round((total.get("success_count") or 0) / requests * 100, 1) if requests else None
    )
    result = {
        "days": days,
        "since": since,
        "total": total,
        "daily": daily,
        "products": products,
        "regions": regions,
        "backend": backend_name(db_path),
        "privacy_note": "원문 질의는 저장하지 않고 해시와 길이만 저장합니다.",
    }
    if detailed:
        result.update({"database": describe_target(db_path), "tables": tables,
                       "tenants": tenants})
    return result
