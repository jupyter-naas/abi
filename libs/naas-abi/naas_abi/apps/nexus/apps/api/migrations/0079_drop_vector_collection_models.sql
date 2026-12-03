-- Migration: Drop Nexus's own setting of each vector collection's embedding model (#1771)
--
-- A collection's embedding model is an attribute of the collection, held by the core
-- vector store service (#1768, docs/adr/20261203_vector_collection_model_in_core.md):
-- Nexus reads it with the collection's info and sets it through the store. The table
-- 0078 created (#1748, never released) has no reader left; its migration is removed, and
-- this one drops the table where an earlier start created it. Runs at every start: once
-- the table is gone, IF EXISTS makes it a no-op, on PostgreSQL and on SQLite.
DROP TABLE IF EXISTS vector_collection_models;
