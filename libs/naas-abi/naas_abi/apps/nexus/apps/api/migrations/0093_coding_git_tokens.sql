-- The git tokens that Nexus gave out, by the name that revokes each one; never a token.
-- The engine revokes every token of its own that nothing uses: a token here is in use while
-- its coding environment exists (`environment_id`), or until `expires_at` for one that a
-- person took for their own computer.
--
-- Datetimes are naive UTC. Runs at every start: IF NOT EXISTS, on PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS coding_git_tokens (
    name VARCHAR(255) PRIMARY KEY,
    user_id VARCHAR(255) NOT NULL,
    environment_id VARCHAR(255),
    created_at TIMESTAMP NOT NULL,
    expires_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_coding_git_tokens_environment ON coding_git_tokens (environment_id);
