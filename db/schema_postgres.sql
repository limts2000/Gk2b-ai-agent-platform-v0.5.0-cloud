-- GK-2B AI Agent platform user statistics (production PostgreSQL target)
-- Same table/view names as the local SQLite schema so dashboards and
-- queries can move from prototype to production unchanged.
-- Raw query text is never stored (SHA-256 hash + length only).

CREATE TABLE IF NOT EXISTS platform_users (
    user_id       TEXT PRIMARY KEY,
    tenant        TEXT NOT NULL DEFAULT 'public',
    display_name  TEXT,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_active     BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS usage_events (
    event_id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    stat_date     DATE NOT NULL DEFAULT CURRENT_DATE,
    user_id       TEXT REFERENCES platform_users(user_id),
    tenant        TEXT NOT NULL DEFAULT 'public',
    session_id    TEXT,
    event_type    TEXT NOT NULL DEFAULT 'chat_query',
    product_code  TEXT,
    region_name   TEXT,
    intent        TEXT,
    success       BOOLEAN NOT NULL DEFAULT TRUE,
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
    stat_date         DATE NOT NULL,
    tenant            TEXT NOT NULL,
    user_id           TEXT NOT NULL,
    request_count     INTEGER NOT NULL DEFAULT 0,
    success_count     INTEGER NOT NULL DEFAULT 0,
    error_count       INTEGER NOT NULL DEFAULT 0,
    total_response_ms BIGINT NOT NULL DEFAULT 0,
    last_seen_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (stat_date, tenant, user_id)
);

CREATE TABLE IF NOT EXISTS product_daily_stats (
    stat_date     DATE NOT NULL,
    product_code  TEXT NOT NULL,
    region_name   TEXT NOT NULL DEFAULT '',
    request_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    error_count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (stat_date, product_code, region_name)
);

CREATE OR REPLACE VIEW v_daily_platform_stats AS
SELECT stat_date,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       COUNT(DISTINCT session_id) AS sessions,
       COUNT(*) FILTER (WHERE success) AS success_count,
       COUNT(*) FILTER (WHERE NOT success) AS error_count,
       ROUND(AVG(response_ms)::numeric, 1) AS avg_response_ms
FROM usage_events
GROUP BY stat_date;

CREATE OR REPLACE VIEW v_tenant_stats AS
SELECT tenant,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       COUNT(*) FILTER (WHERE success) AS success_count,
       COUNT(*) FILTER (WHERE NOT success) AS error_count,
       ROUND(AVG(response_ms)::numeric, 1) AS avg_response_ms,
       MAX(occurred_at) AS last_used_at
FROM usage_events
GROUP BY tenant;

CREATE OR REPLACE VIEW v_product_stats AS
SELECT COALESCE(product_code, 'UNKNOWN') AS product_code,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       COUNT(*) FILTER (WHERE success) AS success_count,
       MAX(occurred_at) AS last_used_at
FROM usage_events
GROUP BY COALESCE(product_code, 'UNKNOWN');

CREATE OR REPLACE VIEW v_region_stats AS
SELECT COALESCE(region_name, '미지정') AS region_name,
       COUNT(*) AS request_count,
       COUNT(DISTINCT user_id) AS unique_users,
       MAX(occurred_at) AS last_used_at
FROM usage_events
GROUP BY COALESCE(region_name, '미지정');
