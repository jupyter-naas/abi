# The embedding model of a vector collection

- **Status:** Accepted
- **Date:** 2026-12-02
- **Relates to:** `20261202_vector_collections_in_workspaces.md`. Epic #1720, S4 #1748.

## Context

Cosine similarity only compares vectors of the same model: two models of the same dimension still write
different spaces. A text query must therefore be embedded with the model the collection's vectors come from.

The vector store records no model. S1 (#1721) read it from the collection's first vector
(`metadata.embedding_model` and `embedding_dimension`), which only a conversation's file index writes. A
collection written by anything else (a pipeline that indexes people's CVs, one point per person, for instance)
could not be searched by text, nor filtered or grouped by model, and the page could not say which model its
vectors come from.

Users also look for exact words (a name, a skill) that a semantic search ranks poorly.

## Decision

1. **A setting per collection, in Nexus.** Table `vector_collection_models` (migration 0078): `collection`
   (the platform-wide name, primary key), `embedding_model` (a model registry id), `dimension`, `updated_by`,
   `updated_at`. Hexagonal: `CollectionModelStorePort` (`services/vectors/collection_models.py`), a SQL and an
   in-memory adapter that one contract suite tests, chosen by `collection_models_factory.py`. The routes call
   `VectorsService` only.
2. **Resolution order.** The setting, else the first vector's `metadata.embedding_model`, else none. The API
   says which (`model_source: setting | vectors | none`) on the list and on a collection. Without a model the
   collection is searched by vector or by id only.
3. **Who sets it.** An owner or admin of the workspace the collection is placed in (`PUT
   /api/vectors/{collection}/model`, action `SetVectorCollectionModel`, `admin` on `vector_collection_write`,
   and the collection must be placed in that workspace), or the platform admin (`PUT
   /api/vectors/admin/collections/{collection}/model`). A model whose dimension is not the collection's is
   refused (409); a model the registry gives no dimension takes the collection's. A new collection may name
   its model: it takes the model's dimension and records the setting. Dropping a collection forgets it.
4. **The models offered** are the model registry's embedding models (`/api/vectors/registry/embedding-models`,
   `/api/vectors/admin/embedding-models`): id, name, provider, dimension (null when unknown), the default one
   first. No Nexus endpoint listed them with their dimension to a workspace before.
5. **Keyword search is a port method.** `IVectorStorePort.search_text(collection, query, fields, k, filter)`:
   every word of the query in one of the text fields (`text` by default; a bare name is looked up in the
   metadata, then in the payload), narrowed by exact filters, unranked. Qdrant uses `MatchText` and makes a
   full-text payload index (word tokenizer, lowercase) on first use; the in-memory Qdrant and sqlite-vec scan
   the collection. Over NATS, keyword search runs on the engine's store (subjects `search_text`, checked as
   `Search`, and `supports_text_search`, which the engine answers from its own adapter); a store that cannot
   answers `UNIMPLEMENTED`, which the client raises as `NotImplementedError`. `supports_text_search()` lets
   the API (`keyword_search`) and the UI hide the mode.
6. **Semantic search** embeds the query with the resolved model, searches with the collection's distance, and
   keeps the hits at or above an optional minimum score.
   The query is embedded as its model expects a query (`services/vectors/query_instructions.py`): a
   Qwen3-Embedding model (by name, whatever the provider prefix) takes
   `Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:<text>`; other
   models take the text as it is. Only the query changes, never the stored vectors. One generic task serves
   every collection. Measured on two collections of people (names; one point per professional experience),
   with `qwen3-embedding-0.6b`: name lookups unchanged (the expected person first, misspellings included);
   finding an experience from one of its sentences, MRR 0.53 → 0.62; topic queries, the expected person from
   absent or 40th to 2nd, a French query included over English text. Scores come out about 0.05–0.1 lower, so a
   minimum score tuned without the instruction cuts more.
7. **Vocabulary: "metadata".** A point's key/values are its *metadata*, the industry's and LangChain's word.
   The port stays neutral, and the Qdrant adapter maps metadata to Qdrant's payload. Keyword fields and filters
   name metadata keys. The Nexus API keeps S1's `metadata` and `payload` fields; the UI says "Metadata" only and
   merges a legacy nested `payload` (the core's separate field) into the metadata it shows, the metadata's own
   keys winning a clash. Platform Settings adds "Qdrant: payload" next to the label when the configured vector
   store is Qdrant. A follow-up (S5) drops the nested `payload` from the core and from the Nexus API: done in
   #1749 (`20261203_vector_store_metadata.md`), the API sends `metadata` only and the UI no longer merges.

## Consequences

- Any collection can be searched by meaning once someone sets its model; the list, the filters and the sidebar
  group collections by model.
- The setting is Nexus's: an engine reading the vector store directly does not see it. It is not checked
  against the vectors themselves: a wrong model gives poor results, not an error (only the dimension is
  checked).
- A first keyword search on a remote Qdrant collection writes a payload index on each searched key (`text`
  and `payload.text` by default). It is idempotent and cheap, but it changes the collection's schema.
- Keyword search exists over NATS where the engine's store has it. An engine older than the `search_text`
  and `supports_text_search` subjects serves neither: the client asks `supports_text_search` once, without
  waiting out a handover, and takes "no responders" (or a timeout) as False, so Nexus hides Keyword; a
  `search_text` that finds no engine raises `NotImplementedError`.
- A model that expects a query prefix and is not in `QUERY_TEMPLATES` searches as a document would, with
  poorer results; adding it is one line. A per-collection task is left for when one collection needs it.
- Re-embedding a collection with another model, and hybrid ranking, stay out of scope.
