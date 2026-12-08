-- Jobs one API process runs for all of them (#1795,
-- docs/adr/20261204_nexus_multi_process_state.md).
--
-- One row per job (the prepared archives' purge, the drives' backfill at start, the
-- rate limiter's cleanup...): the process whose compare-and-set on last_run_at lands
-- runs it for the period; holder says which (host:pid). Datetimes are naive UTC.
-- Runs at every start: IF NOT EXISTS, on PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS nexus_job_claims (
    name VARCHAR(255) PRIMARY KEY,
    last_run_at TIMESTAMP NOT NULL,
    holder VARCHAR(255)
);
