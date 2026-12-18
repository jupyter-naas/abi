# One `metadata` for the data attached to a vector

- **Status:** Accepted
- **Date:** 2026-12-03
- **Relates to:** `20261202_vector_collection_embedding_model.md` (S4, which showed the two as one in the UI).
  Epic #1720, S5 #1749.

## Context

`naas_abi_core`'s vector store had two notions for the data attached to a vector:

- `VectorDocument.metadata` / `SearchResult.metadata`, which the Qdrant adapters stored at the root of the
  point's payload;
- `VectorDocument.payload` / `SearchResult.payload`, a free dict that the Qdrant adapters nested under a
  `"payload"` key of the point (sqlite-vec: a `payload` column).

Callers split their data between them without a rule: a conversation's file index put the chunk's text in the
payload and the rest in the metadata, a pipeline that indexes people put everything in the metadata. A reader
had to look in both, filters and keyword search had to look up `key` then `payload.key`, and the Nexus page had
to merge them for display.

The data attached to a vector has one name across providers and frameworks:

| Term | Used by |
|---|---|
| payload | Qdrant |
| metadata | Pinecone, Chroma, LangChain, LlamaIndex, sqlite-vec |
| properties | Weaviate |
| fields / columns | Milvus, pgvector, Elastic, LanceDB |

Qdrant alone says "payload", and it means the whole JSON object of a point, not a part of it. ABI has several
adapters behind one port (Qdrant, Qdrant in memory, sqlite-vec, the NATS client), so the port should use the
neutral term.

## Decision

1. **The rule: the port says "metadata", and each adapter maps it to its provider's term.** `VectorDocument` and
   `SearchResult` keep `metadata` only. The Qdrant adapters write it as the point's payload, as it is; sqlite-vec
   in its `metadata` column. No adapter writes a nested `payload` any more.
2. **Points written before still read back whole.** Every adapter returns one `metadata` dict: the root keys,
   with the content of a legacy nested `payload` merged in, without that key; the root keys win a clash
   (`metadata_from_stored`, `merge_legacy_payload` in `IVectorStorePort.py`). Exact filters and keyword search
   find a legacy key too (Qdrant: `key`, then `payload.key`; sqlite-vec: `COALESCE` over the two columns). No
   data is migrated: a store keeps its points as they are.
3. **A deprecation period, then removal.** `VectorDocument(payload=...)`, `SearchResult(payload=...)`,
   `add_documents(payloads=...)`, and `payload=` on `update_document` / `update_vector` (service) and on the
   SDK's `add_documents` / `update_document` are still accepted: each emits a `DeprecationWarning` and merges the
   dict into the metadata, metadata keys winning. They will be removed in a later release. The repository's own
   code passes none: `no_payload_callers_test.py` finds such a call statically, run or not.
4. **The wire keeps its field for older peers.** The protobuf messages (`VectorDocument`, `SearchResult`,
   `UpdateVectorRequest`) keep `payload`, marked deprecated in the `.proto` comments and listed in
   `DEPRECATED_FIELDS` (`naas_abi_proto/vector_store/values.py`). It is never written, and every reader (the core
   NATS codec, the SDK codec) merges one an older peer sends into the metadata. The SDK DTOs drop the field (the
   generator skips deprecated fields). No protobuf is regenerated.
5. **Callers write metadata.** A conversation's file index writes the chunk's text as `metadata["text"]`, the
   document pipelines as `metadata["content"]`; the chat search and the document agent read them there, which
   also finds the text of points written before (decision 2). Nexus `/vectors` and the System app send
   `metadata` only; the web types have no `payload`. The System app still accepts a `"payload"` object in a
   written document, which an older download carries, and merges it into the metadata.

## Consequences

- One place to read: a hit's data is `hit.metadata`, whatever wrote it and whatever the backend.
- A metadata key named `payload` holding a dict is read back flattened, as a legacy nested payload would be.
  Don't use that key.
- Updating a legacy point: Qdrant's `set_payload` sets the given keys, so they win over the nested payload's,
  which stays readable; sqlite-vec replaces the metadata whole and clears the legacy column with it.
- Code outside the repository that reads `.payload` on a document or a hit now gets the class default `None`
  (the init argument is an `InitVar`, not a field); its data is in `.metadata`. Code that passes `payload=` keeps
  working, with a warning, until the removal.
- A first keyword search on a remote Qdrant collection still indexes `payload.text` beside `text`, for the
  legacy points it may hold.
