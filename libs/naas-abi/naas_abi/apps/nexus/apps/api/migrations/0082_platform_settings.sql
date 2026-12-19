-- The platform's own settings a platform admin changes (#1972): one JSON document per key.
--
-- `colors` holds Platform Settings › General's primary and accent colors,
-- {"primary_color": "#rrggbb" | null, "accent_color": "#rrggbb" | null}, which take over
-- the configuration's tenant.primary_color / tenant.accent_color; no row is the
-- configuration's. Datetimes are naive UTC. Runs at every start: IF NOT EXISTS, on
-- PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS platform_settings (
    key VARCHAR(64) PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by VARCHAR(255) REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
