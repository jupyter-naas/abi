# A vector collection's embedding model is an attribute of the collection, in core

- **Status:** Accepted
- **Date:** 2026-12-03
- **Relates to:** supersedes the "the setting is Nexus's" part of `20261202_vector_collection_embedding_model.md`
  (decisions 1 to 3); `20261203_vector_store_metadata.md`. Epic #1768, S1 #1769, S2 #1770 (decision 3
  relaxed, decision 8).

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
3. **A first model at any time; changing it only on an empty collection.**
   `set_collection_embedding_model(name, model | None)`:
   - the model already recorded is a no-op;
   - a first model on a collection that records none is written, even when the collection holds vectors;
   - replacing a recorded model with another one, or clearing it (`None`), is written only while the
     collection holds no vector, else `EmbeddingModelLockedError`. A filled collection is re-embedded into a
     new collection.

   Declaring a first model is not a change: it says what the vectors already are, and nothing about them
   moves. Refusing it (as S1 first did) left every collection made before this ADR without a model for good,
   or needed a write below the rule to backfill them. A wrong declaration is the declarer's mistake, as is
   writing vectors of another model; once declared, the model is locked like any other. Every adapter applies
   the one rule (`must_write_embedding_model`); a model name is `None` or a non-empty string without
   surrounding spaces, at most 255 characters (`InvalidEmbeddingModelError`).
4. **Storage per adapter.**
   - Qdrant (server) and QdrantInMemory (qdrant-client's local mode): the collection's `metadata`, key
     `embedding_model`, given on create and read in `config.metadata`; set with
     `update_collection(metadata=...)`, which merges, so the collection's other metadata keys stay. Clearing
     stores `null`, read as `None`. A collection created without a model is created without metadata, as
     before. Emptiness is an exact `count`, and so is `count_vectors` (it returned `indexed_vectors_count`,
     0 for a collection below Qdrant's indexing threshold).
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
   writers may omit it. Existing collections are backfilled from their vectors' `metadata.embedding_model`
   (S2, #1770, decision 8); Nexus reads and sets the model through the core and drops its own setting (S3,
   #1771, decision 7); writers record the model of the collections they create (S4, #1772).
7. **Nexus** (S3, #1771). `VectorsService` reads a collection's model from `get_collection_info`, passes the
   model of a new collection to `ensure_collection`, and sets or clears it with
   `set_collection_embedding_model`, as the caller (the kernel's IAM decides, beside Nexus's own
   `SetVectorCollectionModel` and placement checks, unchanged). `EmbeddingModelLockedError` is answered 409
   with the store's reason; the Info tab shows it, and on a collection holding vectors made with a recorded
   model it shows why the model cannot change instead of a picker. Nexus's `vector_collection_models` table,
   its store and the resolution order (`model_source`) are gone (migration 0079 drops the table). Semantic
   search still embeds the query in Nexus, with the collection's model and the query instruction the model
   registry declares (#1773): the store never embeds.
8. **Backfill of existing collections, at the boot of the engine that owns the store** (S2, #1770;
   `services/vector_store/CollectionModelBackfill.py`).
   - **What.** For each collection that records no model, it reads the first page of vectors (100) and
     records the first one's `metadata.embedding_model` through `set_collection_embedding_model` (decision
     3). It records nothing, and logs why, when the collection holds no vector, the first vector records no
     model, the sampled vectors do not all record the same one (a collection written in turns by two
     models), or a recorded `metadata.embedding_dimension` differs from the collection's dimension. A
     collection that fails is logged and the others go on. A collection that already records a model is not
     read. So it is idempotent: run again, it records nothing new and only reads the collections it skipped.
     One page is a sample, not a proof: a collection mixing models beyond its first page is not detected.
   - **Who.** The engine's service account (`as_service_account("engine")`), whoever calls it, through
     `VectorStoreService` (the engine's policy holds `vector_store:*`), never a user's identity.
   - **Where and when.** `Engine.load` starts it in a daemon thread on the engine that owns the store: one
     without NATS, or the serving engine (also after a standby takes over). A client or standby engine does
     not: its store is the serving engine's, which backfills it. Nor does an engine whose vector store is
     itself a NATS client. Boot does not wait on it and cannot fail with it.
   - **Why at boot, not a CLI command or a job.** Small in-place upgrades of a store's own data run where
     the data is owned, as the service comes up (the SqliteVec `collection_models` table, the IAM store's
     schema); the agent memory copy is a job and an `abi` command because it moves a large history between
     stores, with a dry run first. This backfill is small, in place and needs no review: an `abi` command
     would open the backend from the operator's host (the store's hostnames are the stack's, and a
     NATS-client config would run it as the operator, not the engine), and a kernel job exists in NATS mode
     only. At boot it runs once per deploy on every install, needs no operator step, and costs one
     `get_collection_info` per collection plus one page per collection still without a model. To run it
     again, restart the engine.

## Consequences

- Every module (Nexus, agents, pipelines, over NATS or in process) reads a collection's model from the same
  place, and a filled collection cannot change model, so it cannot mix two through this API. Writing vectors of
  another model at the right dimension still goes unnoticed: the store never sees the model of a vector.
- An engine older than the field and the subject ignores the model on create and sends none with the info: a
  newer client reads `None`, and `set_collection_embedding_model` finds nobody serving it and raises
  `NotImplementedError`.
- On Qdrant the emptiness check and the metadata write are two calls: a store racing with the change can still
  land vectors in between. Changing a model is rare and done on purpose, on an empty collection.
- A collection with vectors and no recorded model (created before this change) is given one through
  `set_collection_embedding_model`, by the backfill or by anyone with `CreateCollection` on it. Once given, it
  is locked. The setter cannot tell whether the declared model is the vectors' own: the backfill trusts what
  the vectors record, a person what they know.
- Collections the backfill skips stay without a model and are logged at every boot (one line each) until
  someone declares theirs.
- No audit event is emitted for a model change (the vector store's event ontology has none for it yet).

## Amendment (2026-12-07): correcting a wrong record

A first model declared on a filled collection was locked as soon as it was written. A wrong declaration
therefore could not be undone, short of re-embedding into a new collection, even though the store never embeds
and the vectors themselves were fine. `set_collection_embedding_model` now takes `correct` (default `False`).

With `correct`, the store replaces or clears a recorded model even while the collection holds vectors. The
vectors are left as they are, and the record is rewritten:
- `must_write_embedding_model` skips the lock;
- every adapter (Qdrant, Qdrant in memory, sqlite-vec) passes it through;
- the NATS contract carries it as `SetCollectionEmbeddingModelRequest.correct`. An engine older than the field
  ignores it and refuses with `EMBEDDING_MODEL_LOCKED`, as before: a safe failure.

In Nexus, only Platform Settings offers it: `PUT /api/vectors/admin/collections/{name}/model` with
`correct: true`, for the platform admin, behind a warning in the Info tab. A workspace's route has no
correction, and its lock message points to a platform admin. The registry's dimension check still applies.

The lock itself is unchanged. Without `correct`, a recorded model of a filled collection still does not change.
