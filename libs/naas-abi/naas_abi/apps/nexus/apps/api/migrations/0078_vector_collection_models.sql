-- The embedding model of each vector collection (#1748,
-- docs/adr/20261202_vector_collection_embedding_model.md).
--
-- The vector store records no model; Nexus does, so that a text query is embedded with
-- the collection's model and collections can be filtered and grouped by it. One row per
-- collection (a platform-wide name), set by an owner or admin of the workspace the
-- collection is placed in, or by the platform admin. ``dimension`` is the model's.
CREATE TABLE IF NOT EXISTS vector_collection_models (
    collection VARCHAR(255) PRIMARY KEY,
    embedding_model VARCHAR(255) NOT NULL,
    dimension INTEGER,
    updated_by VARCHAR(255),
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
