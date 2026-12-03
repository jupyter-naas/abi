# The embedding model of a vector collection

- **Status:** Accepted
- **Date:** 2026-12-02
- **Relates to:** `20261202_vector_collections_in_workspaces.md`. Epic #1720, S4 #1748.
- **Superseded in part by:** `20261203_vector_collection_model_in_core.md` (epic #1768): the collection's model
  is an attribute of the collection held by the core vector store, not a Nexus setting. Decisions 1 and 2 (the
  Nexus table, the resolution order) are superseded, and decision 3 (who sets it) now goes through the core
  (#1771); each says how below.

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

1. ~~**A setting per collection, in Nexus.**~~ *Superseded (#1771).* Nexus kept the model in a table of its
   own, `vector_collection_models` (migration 0078, behind `CollectionModelStorePort`). The model is now the
   collection's, in the core vector store (`CollectionInfo.embedding_model`): the store, its port, factory and
   wiring are removed, migration 0078 (never released) is removed, and migration 0079 drops the table where an
   earlier start created it (`DROP TABLE IF EXISTS`, a no-op at every start after).
2. ~~**Resolution order.**~~ *Superseded (#1771).* Nexus resolved the model in order (its setting, else the
   first vector's `metadata.embedding_model`, else none) and said which (`model_source`). The model is now the
   collection's, as the store records it, or none: no fallback to the vectors' metadata, and no
   `model_source` in the API, the web types or the UI. Without a model the collection is searched by vector or
   by id only.
3. **Who sets it.** An owner or admin of the workspace the collection is placed in (`PUT
   /api/vectors/{collection}/model`, action `SetVectorCollectionModel`, `admin` on `vector_collection_write`,
   and the collection must be placed in that workspace), or the platform admin (`PUT
   /api/vectors/admin/collections/{collection}/model`). A model whose dimension is not the collection's is
   refused (409); a model the registry gives no dimension takes the collection's. Since #1771 Nexus sets it
   through the core (`VectorStoreService.set_collection_embedding_model`, as the caller, so the kernel's IAM
   checks it too) and the store's rule applies: a collection without a model takes a first one; a recorded
   model changes or clears only while the collection holds no vector, else the store raises
   `EmbeddingModelLockedError`, which the API answers 409 with the store's reason. The Info tab sets a first
   model, changes or clears an empty collection's, and on a collection holding vectors made with a recorded
   model shows no picker but why it cannot change (re-embed into a new collection). A new collection may name
   its model: it takes the model's dimension and the store records the model with it (`ensure_collection(...,
   embedding_model=)`). Dropping a collection drops its model with it.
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
6. **Semantic search** embeds the query in Nexus with the collection's model (as the store records it; the
   store never embeds), searches with the collection's distance, and keeps the hits at or above an optional
   minimum score.
   The query is embedded as its model expects a query (`services/vectors/query_instructions.py`): a
   Qwen3-Embedding model (by name, whatever the provider prefix) takes
   `Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:<text>`; other
   models take the text as it is. Only the query changes, never the stored vectors. One generic task serves
   every collection. Measured on two collections of people (names; one point per professional experience),
   with `qwen3-embedding-0.6b`: name lookups unchanged (the expected person first, misspellings included);
   finding an experience from one of its sentences, MRR 0.53 → 0.62; topic queries, the expected person from
   absent or 40th to 2nd, a French query included over English text. Scores come out about 0.05–0.1 lower, so a
   minimum score tuned without the instruction cuts more.

   **The model declares it** (#1773, epic #1768). The model registry's `EmbeddingModel` takes an optional
   `query_template` (it names `{text}` and may name `{task}`; anything else is refused when the model is built)
   and `query_task` (None: `DEFAULT_QUERY_TASK`, the generic retrieval task above); `EmbeddingModel.query_text()`
   formats a query with them, for any caller. Both cross NATS in the model descriptor's metadata, so a remote
   registry's models keep them; an older engine sends neither, and the model declares nothing. A module
   declares its model's template where it registers it, in the model's definition.
   Nexus reads it through a port injected next to the `Embedder`, `QueryInstructionLookup` (a model's registry
   id → `QueryInstruction(template, task)` or None). Its adapter (`model_registry_catalog.
   query_instruction_from_registry`) lists the registry's models as the engine and takes the first variant of
   that canonical id that declares a template; it answers None when none does or the registry cannot be read.
   `VectorsService` never imports the registry. The registry's template wins; the rule by name
   (`QUERY_TEMPLATES`) stays only as the fallback for a model the registry declares no template for, whether
   unregistered or registered without one, so a Qwen3-Embedding model registered before its module declares
   its template keeps its instruction. A registered model that wants its queries as they are while its name
   matches the rule declares `query_template="{text}"`. Embedding stays with the caller (epic #1768): the
   template only says how the model wants its queries.
7. **Vocabulary: "metadata".** A point's key/values are its *metadata*, the industry's and LangChain's word.
   The port stays neutral, and the Qdrant adapter maps metadata to Qdrant's payload. Keyword fields and filters
   name metadata keys. The Nexus API keeps S1's `metadata` and `payload` fields; the UI says "Metadata" only and
   merges a legacy nested `payload` (the core's separate field) into the metadata it shows, the metadata's own
   keys winning a clash. Platform Settings adds "Qdrant: payload" next to the label when the configured vector
   store is Qdrant. A follow-up (S5) drops the nested `payload` from the core and from the Nexus API: done in
   #1749 (`20261203_vector_store_metadata.md`), the API sends `metadata` only and the UI no longer merges.

## Consequences

- Any collection can be searched by meaning once it has a model; the list, the filters and the sidebar group
  collections by model.
- ~~The setting is Nexus's: an engine reading the vector store directly does not see it.~~ Since #1771 the
  model is the store's, read by every module from the same place. It is still not checked against the vectors
  themselves: a wrong model gives poor results, not an error (only the dimension is checked).
- A collection whose model was only on its vectors' metadata (written before #1768) shows no model, and is not
  searched by meaning, until the one-time backfill (#1770) records it or someone sets a first model on it.
- A first keyword search on a remote Qdrant collection writes a payload index on each searched key (`text`
  and `payload.text` by default). It is idempotent and cheap, but it changes the collection's schema.
- Keyword search exists over NATS where the engine's store has it. An engine older than the `search_text`
  and `supports_text_search` subjects serves neither: the client asks `supports_text_search` once, without
  waiting out a handover, and takes "no responders" (or a timeout) as False, so Nexus hides Keyword; a
  `search_text` that finds no engine raises `NotImplementedError`.
- A model that expects a query prefix and declares no `query_template` in the registry, nor matches
  `QUERY_TEMPLATES`, searches as a document would, with poorer results; declaring it is one line in the module
  that registers the model. A per-collection task is left for when one collection needs it.
- Each semantic search reads the registry's model list once more (one NATS call when the registry is remote),
  beside the embedding call itself.
- Re-embedding a collection with another model, and hybrid ranking, stay out of scope.
