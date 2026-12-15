-- GK-2B AI Agent platform user statistics (local SQLite)
-- Auto-created by app/usage_stats.py; this file is for inspection/manual setup.
-- Raw query text is never stored (hash + length only).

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
