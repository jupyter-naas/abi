-- The version history of a workspace's ontologies (#2200, docs/adr/20261223_ontology_versions.md).
--
-- `ontology_histories`: one per ontology made or imported in a workspace, by its IRI
-- (`iri_key`: the IRI's sha256, one live history per IRI). Deleting the ontology retires
-- its history (`deleted_at`), kept 30 days and then purged. A new ontology at the same IRI
-- starts a history of its own.
-- `ontology_versions`: each saved change, numbered from 1 within its history, never
-- changed afterwards (a restore is a new version). A version holds the triples it removed
-- and added, gzip N-Triples, or at a checkpoint the whole content after it (`added`).
--
-- Datetimes are naive UTC. Runs at every start: IF NOT EXISTS, on PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS ontology_histories (
    id VARCHAR(36) PRIMARY KEY,
    ontology_iri TEXT NOT NULL,
    iri_key VARCHAR(64) NOT NULL,
    workspace_id VARCHAR(255) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deleted_at TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ontology_histories_live ON ontology_histories (iri_key) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ontology_histories_deleted ON ontology_histories (deleted_at);

CREATE TABLE IF NOT EXISTS ontology_versions (
    id VARCHAR(36) PRIMARY KEY,
    history_id VARCHAR(36) NOT NULL REFERENCES ontology_histories(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    author_id VARCHAR(255),
    created_at TIMESTAMP NOT NULL,
    action VARCHAR(32) NOT NULL,
    subject TEXT,
    subject_label VARCHAR(500) NOT NULL DEFAULT '',
    restored_from INTEGER,
    triples INTEGER NOT NULL,
    removed_count INTEGER NOT NULL DEFAULT 0,
    added_count INTEGER NOT NULL DEFAULT 0,
    checkpoint BOOLEAN NOT NULL DEFAULT FALSE,
    removed BYTEA,
    added BYTEA,
    CONSTRAINT uq_ontology_versions_number UNIQUE (history_id, number)
);
