-- What each counted event spends (services/usage_limits.py): 1 for a request, its
-- size for a budget (characters sent to a model, audio bytes). Existing rows are
-- requests: 1.
ALTER TABLE rate_limit_events ADD COLUMN IF NOT EXISTS units BIGINT NOT NULL DEFAULT 1;
