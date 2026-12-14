-- Folder archives prepared in the background (#1786 S2,
-- docs/adr/20261204_prepared_folder_archives.md).
--
-- One row per archive a person asked for: a worker builds the zip into object storage
-- (storage_key, under naas_abi/.exports/<user_id>/), its progress is done_files and
-- done_bytes of file_count and total_bytes, and the person downloads it until
-- expires_at. status: pending, running, ready, failed, cancelled, expired. Datetimes are
-- naive UTC. Runs at every start: IF NOT EXISTS, on PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS file_archive_jobs (
    id VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(255) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id VARCHAR(255),
    scope VARCHAR(32) NOT NULL,
    path TEXT NOT NULL,
    filename VARCHAR(1024) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    file_count INTEGER NOT NULL DEFAULT 0,
    total_bytes BIGINT NOT NULL DEFAULT 0,
    done_files INTEGER NOT NULL DEFAULT 0,
    done_bytes BIGINT NOT NULL DEFAULT 0,
    archive_bytes BIGINT,
    error_code VARCHAR(64),
    storage_key TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMP,
    finished_at TIMESTAMP,
    expires_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_file_archive_jobs_user_status ON file_archive_jobs (user_id, status);
CREATE INDEX IF NOT EXISTS idx_file_archive_jobs_status_created ON file_archive_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS idx_file_archive_jobs_expires_at ON file_archive_jobs (expires_at);
