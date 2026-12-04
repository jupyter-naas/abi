-- The graph read model (#1737, docs/adr/20261202_graph_read_model.md).
--
-- The triple store is the only source of truth for graphs and ontologies. These four
-- tables are derived from it: what the Knowledge graph and Ontology pages list, sort,
-- count and search. Never written by hand: a write to the store projects its rows, the
-- reconciliation job (Orchestrations, "Rebuild" in Platform Settings) rebuilds them.
-- Dropping them loses nothing.
--
-- The legacy `ontologies` table (a JSON `schema` per workspace, read by nothing) goes:
-- 0001 no longer creates it, this drops it where it was made. The catalog of
-- ontologies is `ontology_catalog`, so a rerun never drops the read model.
DROP INDEX IF EXISTS idx_ontologies_workspace;
DROP TABLE IF EXISTS ontologies;

-- One row per KnowledgeGraph record of the `nexus` graph.
CREATE TABLE IF NOT EXISTS knowledge_graphs (
    iri VARCHAR(2048) PRIMARY KEY,
    label VARCHAR(1024) NOT NULL,
    description TEXT,
    role VARCHAR(255) NOT NULL DEFAULT 'unknown',
    owner_workspace_id VARCHAR(255),
    creator VARCHAR(255),
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    projected_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_knowledge_graphs_label ON knowledge_graphs (label);

-- One row per ontology of the listing: a module's file, a remote module's, one created
-- in a workspace (`source`). `path` is what the pages name it by.
CREATE TABLE IF NOT EXISTS ontology_catalog (
    path VARCHAR(2048) PRIMARY KEY,
    iri VARCHAR(2048),
    name VARCHAR(1024) NOT NULL,
    label VARCHAR(1024),
    description TEXT,
    source VARCHAR(16) NOT NULL DEFAULT 'module',
    module_name VARCHAR(255) NOT NULL DEFAULT '',
    module_key VARCHAR(255) NOT NULL DEFAULT '',
    file_path VARCHAR(2048),
    workspace_id VARCHAR(255),
    creator VARCHAR(255),
    license VARCHAR(1024),
    contributors TEXT NOT NULL DEFAULT '[]',
    imports TEXT NOT NULL DEFAULT '[]',
    date VARCHAR(64),
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    projected_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- The counts of one graph (`kind` graph) or one ontology (`kind` ontology). `data`
-- holds the whole snapshot as JSON (counts by class, what could not be read).
CREATE TABLE IF NOT EXISTS graph_stats (
    subject VARCHAR(2048) PRIMARY KEY,
    kind VARCHAR(16) NOT NULL,
    triples BIGINT,
    instances BIGINT,
    classes BIGINT,
    predicates BIGINT,
    labeled BIGINT,
    data TEXT NOT NULL DEFAULT '{}',
    computed_at TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_graph_stats_kind ON graph_stats (kind);

-- The classes and individuals of each graph: search and autocompletion. `search` is
-- the lower-cased label and IRI.
CREATE TABLE IF NOT EXISTS graph_terms (
    graph VARCHAR(2048) NOT NULL,
    iri VARCHAR(2048) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    label VARCHAR(1024) NOT NULL,
    type VARCHAR(2048) NOT NULL DEFAULT '',
    type_label VARCHAR(1024) NOT NULL DEFAULT '',
    instances BIGINT NOT NULL DEFAULT 0,
    search TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (graph, iri, kind)
);
CREATE INDEX IF NOT EXISTS idx_graph_terms_graph_kind ON graph_terms (graph, kind);
CREATE INDEX IF NOT EXISTS idx_graph_terms_type ON graph_terms (type);
