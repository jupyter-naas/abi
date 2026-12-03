# A vector collection's embedding model is an attribute of the collection, in core

- **Status:** Accepted
- **Date:** 2026-12-03
- **Relates to:** supersedes the "the setting is Nexus's" part of `20261202_vector_collection_embedding_model.md`
  (decisions 1 to 3); `20261203_vector_store_metadata.md`. Epic #1768, S1 #1769.

## Context

Vectors of two embedding models are not comparable, even at the same dimension: a collection that mixes them
searches wrong without any error. Yet a collection's model had no single home. The core vector store
(`naas_abi_core/services/vector_store`) knew vectors and their metadata, not the model that made them; writers
recorded it on every point (`metadata.embedding_model`) by convention only. Nexus added its own setting per
collection (`vector_collection_models`) and a resolution order (the setting, else the first vector's metadata).
Another module reading the store saw neither, and nothing stopped a collection from mixing models.

## Decision

1. **One model per collection, held by the core.** `IVectorStorePort.create_collection(name, dimension,
   distance_metric, embedding_model=None)` records it; `CollectionInfo.embedding_model` returns it, `None` when
   nothing is recorded. `VectorStoreService.create_collection` and `ensure_collection` pass it through
   (`ensure_collection` records it only when it creates the collection: an existing one keeps its own).
2. **The vector store never embeds.** No text in, no model call, for writes or searches: it records the model's
   name and returns it. A writer or a searcher reads the collection's model and embeds with it (through the
   model registry). The store keeps checking a vector's dimension against the collection's, as before.
3. **Changing the model only on an empty collection.** `set_collection_embedding_model(name, model | None)`:
   the model already recorded is a no-op; another one (or `None`, or a first model on a collection recorded
   without one) is written only while the collection holds no vector, else `EmbeddingModelLockedError`. A
   filled collection is re-embedded into a new collection. Every adapter applies the one rule
   (`must_write_embedding_model`); a model name is `None` or a non-empty string without surrounding spaces, at
   most 255 characters (`InvalidEmbeddingModelError`).
4. **Storage per adapter.**
   - Qdrant (server) and QdrantInMemory (qdrant-client's local mode): the collection's `metadata`, key
     `embedding_model`, given on create and read in `config.metadata`; set with
     `update_collection(metadata=...)`, which merges, so the collection's other metadata keys stay. Clearing
     stores `null`, read as `None`. A collection created without a model is created without metadata, as
     before. Emptiness is an exact `count`.
   - SqliteVec: its own table, `collection_models(collection, embedding_model)`, beside `collections`, created
     by `initialize` in a store of any age (no row: `None`); the check and the write share one transaction.
     Dropping a collection drops its row.
   - NATS: `CreateCollectionRequest.embedding_model` and `CollectionInfo.embedding_model`, `optional string`
     (unset is `None`), and a `set_collection_embedding_model` subject
     (`SetCollectionEmbeddingModelRequest`, unset clears). A refusal travels as `EMBEDDING_MODEL_LOCKED` and
     is raised again as `EmbeddingModelLockedError` (SDK: `EmbeddingModelLocked`); an invalid name as
     `INVALID_ARGUMENT`.
5. **IAM.** Reading the model is part of `GetCollectionInfo`. Setting it is a collection update, with the
   rights of creating one: `CreateCollection` (`write`, on `collection/<name>`) travels on the new subject too
   (catalog v3, so an older engine's v2 does not replace it). No new action: a policy that lets someone create
   a collection lets them set its model, and nothing else does.
6. **Per-point `embedding_model` metadata is no longer required.** Existing points keep it as provenance; new
   writers may omit it. Existing collections are backfilled once from their first vector's
   `metadata.embedding_model` (S2, #1770); Nexus reads and sets the model through the core and drops its own
   setting (S3, #1771, below); writers record the model of the collections they create (S4, #1772).
7. **Nexus** (S3, #1771). `VectorsService` reads a collection's model from `get_collection_info`, passes the
   model of a new collection to `ensure_collection`, and sets or clears it with
   `set_collection_embedding_model`, as the caller (the kernel's IAM decides, beside Nexus's own
   `SetVectorCollectionModel` and placement checks, unchanged). `EmbeddingModelLockedError` is answered 409
   with the store's reason; the Info tab shows it, and on a collection holding vectors made with a recorded
   model it shows why the model cannot change instead of a picker. Nexus's `vector_collection_models` table,
   its store and the resolution order (`model_source`) are gone (migration 0079 drops the table). Semantic
   search still embeds the query in Nexus, with the collection's model and the query instruction the model
   registry declares (#1773): the store never embeds.

## Consequences

- Every module (Nexus, agents, pipelines, over NATS or in process) reads a collection's model from the same
  place, and a filled collection cannot change model, so it cannot mix two through this API. Writing vectors of
  another model at the right dimension still goes unnoticed: the store never sees the model of a vector.
- An engine older than the field and the subject ignores the model on create and sends none with the info: a
  newer client reads `None`, and `set_collection_embedding_model` finds nobody serving it and raises
  `NotImplementedError`.
- On Qdrant the emptiness check and the metadata write are two calls: a store racing with the change can still
  land vectors in between. Changing a model is rare and done on purpose, on an empty collection.
- A collection with vectors and no recorded model (created before this change) cannot be given one through
  `set_collection_embedding_model`: that is a change on a filled collection. The one-time backfill (S2) writes
  it below the rule.
- No audit event is emitted for a model change (the vector store's event ontology has none for it yet).
