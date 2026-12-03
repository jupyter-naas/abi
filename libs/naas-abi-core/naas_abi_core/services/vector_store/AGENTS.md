# Vector Store Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/vector_store/`. Canonical reference for agents.

## Purpose

Vector database facade with pluggable backends. Provides collection management, bulk vector storage, configurable similarity search (cosine / euclidean / l2 / dot / l1), and metadata-filtered retrieval.

Emits `DocumentsAdded`, `DocumentsDeleted`, `DocumentUpdated`, `CollectionEnsured`, `CollectionDeleted`, `VectorStoreError`.

## Files

```
vector_store/
├── IVectorStorePort.py
├── VectorStoreService.py
├── VectorStoreFactory.py
├── iam_catalog.py                  # IAM action catalog
├── VectorStoreService_authorization_test.py  # authorization contract
├── adapters/
│   ├── QdrantAdapter.py
│   ├── QdrantInMemoryAdapter.py
│   └── SqliteVecAdapter.py
└── ontologies/
```

## Port (`IVectorStorePort.py`)

```python
class IVectorStorePort:
    def initialize() -> None
    def create_collection(collection_name, dimension, distance_metric="cosine",
                          embedding_model=None, **kwargs)
    def set_collection_embedding_model(collection_name, embedding_model)  # None clears
    def delete_collection(collection_name)
    def list_collections() -> List[str]
    def store_vectors(collection_name, documents: List[VectorDocument])
    def search(collection_name, query_vector, k=10, filter=None,
               include_vectors=False, include_metadata=True) -> List[SearchResult]
    def search_text(collection_name, query, fields=None, k=10, filter=None,
                    include_vectors=False) -> List[SearchResult]
    def supports_text_search() -> bool           # not abstract: False by default
    def get_vector(collection_name, vector_id, include_vector=True) -> VectorDocument | None
    def update_vector(collection_name, vector_id, vector=None, metadata=None)
    def delete_vectors(collection_name, vector_ids)
    def count_vectors(collection_name) -> int
    def list_vectors(collection_name, limit=100, cursor=None,
                     include_vectors=False) -> VectorPage
    def get_collection_info(collection_name) -> CollectionInfo
    def close()
```

## The collection's embedding model (#1768)

A collection has **one embedding model**, an attribute of the collection: the name of
the model its vectors come from (`docs/adr/20261203_vector_collection_model_in_core.md`).

* **The store never embeds.** No text in, no model call: it records the name and returns
  it. Writers and searchers read it and embed with it themselves (model registry). The
  store keeps checking vector dimensions, as before.
* `create_collection(..., embedding_model=None)` records it; `CollectionInfo.embedding_model`
  returns it, `None` when nothing is recorded.
* `set_collection_embedding_model(name, model | None)`: the model already recorded is a
  no-op; a first model on a collection that records none is written even when it holds
  vectors (it says what they already are); replacing or clearing a recorded one only
  while the collection holds no vector, else `EmbeddingModelLockedError` (re-embed into a
  new collection). Every
  adapter applies `must_write_embedding_model`; names go through `check_embedding_model`
  (`InvalidEmbeddingModelError`: non-empty, no surrounding spaces, at most 255 characters).
* Storage: Qdrant and QdrantInMemory in the collection's `metadata` (`embedding_model`
  key, `EMBEDDING_MODEL_KEY`; `update_collection` merges, other keys stay; cleared is
  `null`); SqliteVec in its own `collection_models` table; NATS in
  `CreateCollectionRequest.embedding_model`, `CollectionInfo.embedding_model` and the
  `set_collection_embedding_model` subject (see "NATS RPC adapters").
* Per-point `metadata.embedding_model` is provenance only, no longer required.

## Metadata: the one notion (#1749)

The data attached to a vector is its **metadata**, one dict: `VectorDocument.metadata`
and `SearchResult.metadata` (`None` on a hit searched without it). It is the term of
Pinecone, Chroma, LangChain, LlamaIndex and sqlite-vec; each adapter maps it to its
backend's own term (Qdrant: the point's payload, as it is). See
`docs/adr/20261203_vector_store_metadata.md`.

* **No nested payload.** Older code also carried a separate `payload` dict, which the
  Qdrant adapters stored under a `"payload"` key of the point and sqlite-vec in a
  `payload` column. Nothing writes it any more.
* **Old points read back whole.** Every adapter returns the root keys with the legacy
  nested payload's keys merged in, the root keys winning a clash, and no `"payload"` key
  (`metadata_from_stored`, `merge_legacy_payload`). Filters and keyword search find a
  legacy key too (`field_paths`: `key`, then `payload.key` on Qdrant; `COALESCE` over the
  column on sqlite-vec). Updating a legacy point's metadata wins over its nested payload
  (sqlite-vec replaces the metadata whole, the column included). A metadata key named
  `payload` holding a dict is read back flattened: don't use that key.
* **Deprecated, still accepted:** `VectorDocument(payload=...)`, `SearchResult(payload=...)`,
  `add_documents(payloads=...)`, `update_document(payload=...)` and
  `update_vector(payload=...)` on the service, and the SDK's `add_documents(payloads=...)`
  / `update_document(payload=...)`. Each emits a `DeprecationWarning` and merges the dict
  into the metadata (metadata keys win). They will be removed. The repository's own code
  never passes one: `no_payload_callers_test.py` finds a call statically.
* **Over NATS** the protobuf messages keep their `payload` field for older peers
  (`DEPRECATED_FIELDS` in `naas_abi_proto/vector_store/values.py`): never written, and
  read merged into the metadata by the core codec (`pb_to_document`, `pb_to_metadata`)
  and the SDK codec. The SDK DTOs have no `payload`.

`search_text` is keyword search: the documents whose text `fields`
(`DEFAULT_TEXT_FIELDS`, `("text",)`) hold every word of `query`, case ignored,
narrowed by exact `filter` values, at most `k`, unranked (score 1.0). A field is a
metadata key, a legacy nested payload's included (`field_paths`); a list value matches
by any of its strings. Qdrant uses `MatchText`
and makes a full-text payload index (word tokenizer, lowercase) on each key the
first time it is searched; QdrantInMemory and SqliteVec scan (`scan_text`); over NATS
it runs on the engine's store (see "NATS RPC adapters"). The service checks it as
`Search`.

`list_vectors` pages through every document (metadata, vectors only
on request) in a stable, adapter-defined order: SqliteVec by id, Qdrant by point
id (scroll). `VectorPage.next_cursor` is opaque; pass it back as `cursor` to
start the next page (`None`: last page). `CollectionInfo` gives `dimension` and
`distance_metric` (`None` when the backend cannot say, e.g. Qdrant named
vectors), `size` (point count) and `embedding_model` (`None` when nothing is
recorded).

## Service API (`VectorStoreService.py`)

```python
initialize()                                           # lazy adapter init

ensure_collection(collection_name, dimension,
                  distance_metric="cosine",
                  recreate=False, embedding_model=None,
                  **kwargs)                            # create or skip if exists;
                                                       # the model only on creation
create_collection(collection_name, dimension,
                  distance_metric="cosine", embedding_model=None)
set_collection_embedding_model(collection_name,
                               embedding_model)        # a first one any time; a
                                                       # change: empty only

add_documents(collection_name, ids, vectors,
              metadata=None)                           # payloads=: deprecated

search_similar(collection_name, query_vector, k=10,
               filter=None, score_threshold=None,
               include_vectors=False, include_metadata=True) -> List[SearchResult]
search_text(collection_name, query, fields=None, k=10,
            filter=None, include_vectors=False) -> List[SearchResult]
supports_text_search() -> bool

get_document(collection_name, document_id, include_vector=True)
update_document(collection_name, document_id,
                vector=None, metadata=None)            # payload=: deprecated
delete_documents(collection_name, document_ids)

get_collection_size(collection_name) -> int
list_collections() -> List[str]
list_documents(collection_name, *, limit=100, cursor=None,
               include_vectors=False) -> VectorPage   # 1 <= limit <= 10_000
get_collection_info(collection_name) -> CollectionInfo
delete_collection(collection_name)

close()
```

Distance metrics supported: `cosine`, `euclidean`, `l2`, `dot`, `l1`.

## Available Adapters (`adapters/`)

| Adapter | Backend / Notes |
|---|---|
| `QdrantAdapter` | Qdrant remote server (`host`, `port`, `api_key`, `https`, `timeout`) |
| `QdrantInMemoryAdapter` | Qdrant embedded (memory or filesystem-backed) |
| `SqliteVecAdapter` | SQLite + `sqlite-vec` extension (concurrent-safe dev runtime) |

## Factory (`VectorStoreFactory.py`)

```python
VectorStoreFactory.create_adapter() -> IVectorStorePort   # env-driven (VECTOR_STORE_ADAPTER)
VectorStoreFactory.get_service() -> VectorStoreService    # singleton
VectorStoreFactory.reset()                                # clear singleton
```

## Collection names

A collection name is one identifier, never a path: `COLLECTION_NAME` in
`IVectorStorePort.py` (letters, digits, `_`, `.`, `-`, `~`, starting with a letter,
digit or `_`, at most 255 characters). `VectorStoreService` checks it
(`check_collection_name`, `InvalidCollectionNameError`, `INVALID_ARGUMENT` over NATS)
before IAM and before any adapter, and the Qdrant adapters check it again, since
qdrant-client formats the name into URL paths unencoded. A module's default grant
names its own collections `<module id>~<name>`: `~` is the separator no module id holds.

## Authorization

Every operation is checked in the domain service against IAM
(`ResourceGuard`, see "Enforcing in a data service" in
[`../iam/AGENTS.md`](../iam/AGENTS.md)),
for the caller of the current `CallContext`, so in process and over NATS answer
the same. The catalog is `iam_catalog.py`, registered by the serving engine at
boot. A caller who cannot see a resource gets `CollectionNotFoundError` (`COLLECTION_NOT_FOUND`; `get_document` returns None); one who can see it but not
act gets `PermissionDeniedError` (`PERMISSION_DENIED`). A service not wired into
an engine with IAM (a library use, a NATS facade whose server checks) does not
check. The contract test is `VectorStoreService_authorization_test.py`: no policy, granted and denied
principals, in process and over NATS.

Resource types: `collection/<name>` (`path`, placed container),
`vector/<collection>/<id>` (`path`) and `service/-` (singleton, platform).

| Action | Level | Resource | Subject (`abi.svc.vector_store.v1.`) |
|---|---|---|---|
| `ListCollections` | list | each `collection/<name>` | `list_collections` |
| `GetCollectionInfo` | read | `collection/<name>` (its embedding model included) | `get_collection_info` |
| `CreateCollection` | write | `collection/<name>` (creates; setting its embedding model is an update with the same rights) | `create_collection`, `set_collection_embedding_model` |
| `DeleteCollection` | admin | `collection/<name>` | `delete_collection` |
| `ListVectors` | list | each `vector/<c>/<id>`; the collection is checked first | `list_vectors` |
| `ListVectorsStream` | list | as `ListVectors` | transfer subjects, operation `list_vectors` |
| `Search` | read | `collection/<name>` (hits are not item-filtered) | `search`, `search_text`, `supports_text_search` (no resource checked) |
| `CountVectors` | read | `collection/<name>` | `count_vectors` |
| `GetVector` | read | `vector/<c>/<id>` | `get_vector` |
| `StoreVectors` | write | `vector/<c>/<id>` for each document | `store_vectors` |
| `UpdateVector` | write | `vector/<c>/<id>` | `update_vector` |
| `DeleteVectors` | write | `vector/<c>/<id>` for each id | `delete_vectors` |
| `Initialize` | admin | `service/-` | `initialize` |
| `Close` | admin | `service/-` | `close` |

* A new collection is placed in the container of the call, or on the
  platform (the create rule of "Enforcing in a data service" in
  [`../iam/AGENTS.md`](../iam/AGENTS.md)); the placement is dropped with the
  collection. A call naming several vectors (`StoreVectors`, `DeleteVectors`)
  needs the action on each, checked with one filter; one denial fails the whole
  call.
* `list_vectors` and the stream first need the collection to be visible, then
  keep the vectors the caller may list: a page can be shorter than `limit`
  while `next_cursor` continues.
* `search` and `count` are checked once, on the collection: hits are not
  filtered per item. A Deny on one vector id still lets a search return it
  while `get_vector` refuses it: Deny the collection to hide it.
* `initialize` of a store not yet initialized and `close` are administration
  of `service/-`.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/vector_store/VectorStoreService_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/vector_store/VectorStoreService_events_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/vector_store/IVectorStorePort_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/vector_store/adapters/QdrantAdapter_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/vector_store/adapters/QdrantInMemoryAdapter_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/vector_store/adapters/SqliteVecAdapter_test.py
uv run pytest --import-mode=importlib libs/naas-abi-core/naas_abi_core/services/vector_store/adapters/secondary
uv run pytest --import-mode=importlib libs/naas-abi-core/naas_abi_core/services/vector_store/no_payload_callers_test.py
```

`GenericVectorStoreAdapterTest` (`IVectorStorePort_test.py`) runs against every
adapter: QdrantInMemory, SqliteVec, the NATS client (through a real primary on
a local `nats-server`, else a Docker container) and remote Qdrant when
`QDRANT_HOST` is set. Each adapter's test gives a `legacy_store` fixture writing a
point as the code before #1749 did (a nested payload), for the metadata contract:
round trip, legacy read back as metadata, the deprecation path. SqliteVec reports the distance as `score` (lower is
closer), so its `test_search_vectors` is a strict xfail.

## Adding a new adapter

1. Implement every method of `IVectorStorePort` in `adapters/<Name>Adapter.py`.
2. Support all five distance metrics (or raise a clear error for unsupported ones).
3. Honour metadata filtering semantics — `filter` is a backend-agnostic dict of metadata keys; translate it. Store the metadata under the backend's own term and read back any legacy nested payload merged into it (`metadata_from_stored`).
4. Add an `<Name>Adapter_test.py`.
5. Register it under a recognisable name in `VectorStoreFactory.create_adapter()` so `VECTOR_STORE_ADAPTER` env can select it.

## NATS RPC adapters

`adapters/primary/vector_store__primary_adapter__NATS.py` exposes the service's
protobuf endpoints, one per port method (`list_vectors` and `get_collection_info`
included). `adapters/secondary/VectorStoreSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/vector_store/v1/`.

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container. The domain service authorizes the call on that context (see "Authorization").

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB (`naas_abi_core/engine/nats_rpc.py`); above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

Streamed listing: `list_vectors_stream(collection_name, include_vectors=False)`
on the port (service: `list_documents_stream`) yields every document lazily, in
`list_vectors` order, inside a `with` block. The port's default walks
`list_vectors` pages of `STREAM_PAGE` (500) documents, so every backend streams
in bounded memory without an override, and no adapter lock is held between
pages. Over NATS the primary hosts `transfer/v1` sessions on
`abi.svc.vector_store.v1.transfer` (operation `list_vectors`, metadata a
`ListVectorsRequest`); each frame is a `VectorPage` of documents only, closed at
about 256 KiB (`adapters/vector_store_stream_codec.py`), produced on one thread.
The core client and the SDK facade (`list_documents_stream`, async) read frames
as they iterate; without a streaming engine they raise `UNAVAILABLE` (no unary
fallback). `search` is not streamed: backends return the top `k` whole.

Keyword search over NATS: `search_text` (a `SearchTextRequest`, empty `fields`
for the port's None, the filter one JSON object) runs on the engine's store
through `VectorStoreService.search_text`; a store that cannot answers
`UNIMPLEMENTED`, raised as `NotImplementedError` by the client (the primary maps
any `NotImplementedError` so). `supports_text_search` is its own subject,
answered by the engine's adapter, so a remote Nexus shows Keyword only where it
runs. An engine older than these subjects has nobody serving them: the client
asks `supports_text_search` once with `retry_no_responders=False` (no wait for a
handover) and answers False on "no responders" or a timeout; a `search_text`
that finds nobody raises `NotImplementedError`.

The collection's embedding model over NATS: `CreateCollectionRequest.embedding_model`
and `CollectionInfo.embedding_model` are `optional string` (unset is `None`), and
`set_collection_embedding_model` (`SetCollectionEmbeddingModelRequest`, unset clears) is
checked as `CreateCollection`. A refused change answers `EMBEDDING_MODEL_LOCKED`, raised
again as `EmbeddingModelLockedError` by the client (SDK: `EmbeddingModelLocked`); an
invalid name `INVALID_ARGUMENT`. An engine older than these ignores the model on create
and sends none with the info (the client reads `None`), and serves no
`set_collection_embedding_model`: the client raises `NotImplementedError`.

Metadata and search filters cross the wire as one JSON object each
(UTF-8 bytes, `naas_abi_proto/vector_store/values.py`, which also lists the fields in
`JSON_OBJECT_FIELDS`), converted by `adapters/vector_store_nats_codec.py` on both sides and
by the SDK codec: integers stay exact (2^60+1 included) and nested values stay plain. Do not
move them back to `google.protobuf.Struct`, which made every number a double and nested
values Struct objects. NaN and infinities have no JSON form and are refused.

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.

The NATS primary wraps the engine's `VectorStoreService`, so every remote call
reaches the domain service through its port-shaped methods (`create_collection`,
`store_documents`, `search`, `update_vector`, `delete_vectors`, `list_vectors`,
...). They take the port's arguments as given, so the wire keeps the port's
contract; the convenience methods (`add_documents`, `search_similar`,
`update_document`, `delete_documents`, `list_documents`) validate and then call
them. The service initializes its adapter and emits the mutation audit events,
once. Remote VectorStoreService facades must remain unwired for events to avoid
duplicating them. Failures in audit publication do not fail persistence.
