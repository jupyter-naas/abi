-- Activity analytics from the whole EventService log (#2136,
-- docs/adr/20261221_analytics_activity_projection.md).
--
-- One consumer reads every stored event type through the log's sequence, keeps the
-- records attributed to a person (event_log/normalize.py) and writes one row per
-- record (the feeds, kept 400 days) and a count per quarter hour (the KPIs and
-- calendars, kept), then moves its position (analytics_consumers) once they are
-- committed. Empty strings stand for "none" in key columns, as in the other
-- analytics tables.

CREATE TABLE IF NOT EXISTS analytics_activity_events (
    record_id VARCHAR(255) PRIMARY KEY,
    seq BIGINT NOT NULL DEFAULT 0,
    timestamp TIMESTAMP NOT NULL,
    event_type VARCHAR(255) NOT NULL,
    kind VARCHAR(128) NOT NULL DEFAULT '',
    category VARCHAR(16) NOT NULL,
    outcome VARCHAR(16) NOT NULL,
    user_id VARCHAR NOT NULL,
    workspace_id VARCHAR NOT NULL DEFAULT '',
    organization_id VARCHAR NOT NULL DEFAULT '',
    page_path VARCHAR(512) NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_user_ts ON analytics_activity_events (user_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_ws_ts ON analytics_activity_events (workspace_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_org_ts ON analytics_activity_events (organization_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_ts ON analytics_activity_events (timestamp);

CREATE TABLE IF NOT EXISTS analytics_activity_quarters (
    bucket TIMESTAMP NOT NULL,
    user_id VARCHAR NOT NULL,
    workspace_id VARCHAR NOT NULL DEFAULT '',
    organization_id VARCHAR NOT NULL DEFAULT '',
    event_type VARCHAR(255) NOT NULL,
    kind VARCHAR(128) NOT NULL DEFAULT '',
    category VARCHAR(16) NOT NULL,
    outcome VARCHAR(16) NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, user_id, workspace_id, organization_id, event_type, kind, outcome)
);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_q_user ON analytics_activity_quarters (user_id, bucket);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_q_ws ON analytics_activity_quarters (workspace_id, bucket);
CREATE INDEX IF NOT EXISTS idx_analytics_activity_q_org ON analytics_activity_quarters (organization_id, bucket);

CREATE TABLE IF NOT EXISTS analytics_consumers (
    consumer_id VARCHAR(128) PRIMARY KEY,
    last_seq BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMP NOT NULL
);
