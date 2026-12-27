# Document Service - AGENTS.md

## Purpose

Portable mutable application state in namespace-bound collections. A document is
the unit of atomicity: no joins, foreign keys, interactive multi-document
transactions, raw SQL, projection, or analytical snapshots. `aggregate` answers counts,
newest dates and quantiles per group, not rows (ADR
`docs/adr/20261226_store_aggregation.md`). The one exception to a document's atomicity is
`put_batch`: a list of puts in one namespace applied together or not at all
(ADR `docs/adr/20261207_document_put_batch.md`). Dataset and key-value services retain
their existing responsibilities.

## Files

| File | Role |
|---|---|
| `DocumentPort.py` | `IDocumentAdapter`, value/spec/result types, validation, exceptions |
| `DocumentService.py` | Namespace-bound API and bulk/paging conveniences |
| `DocumentFactory.py` | SQLite and PostgreSQL composition helpers |
| `adapters/secondary/DocumentSecondaryAdapterSQLite.py` | SQLite connections and transactions |
| `adapters/secondary/DocumentSecondaryAdapterPostgreSQL.py` | psycopg connections, JSONB and boot provisioning |
| `adapters/secondary/document_sql.py` | Shared SQL compilation and storage operations |
| `adapters/secondary/document_codec.py` | Tagged values, shared sort kinds, and SQLite equality/accessor functions |
| `tests/document__secondary_adapter__generic_test.py` | Reusable adapter contract |
| `iam_catalog.py` | IAM action catalog and the built-in IdP namespace seal |
| `DocumentService_authorization_test.py` | Authorization contract; `api` and `engine` cannot read the IdP namespace |

## Port

`IDocumentAdapter` is a runtime-checkable protocol with `ensure_collection`,
`drop_collection`, `collections`, `namespaces`, `put`, `put_batch`, `get`, `delete`,
`find`, `count`, `aggregate`, and `close`. Every storage operation takes an explicit namespace; `namespaces()` lists
the namespaces holding at least one collection (sorted, platform administration);
`close` releases resources. Custom adapters without `namespaces` fail the boot check.
Every adapter must implement every
method. Domain exceptions are `CollectionNotFound`, `DocumentNotFound`,
`VersionConflict`, and `UniqueViolation`. Driver, locking, and pool failures
surface as `DocumentStorageError`, with the original exception as its cause. A
statement PostgreSQL cancels (`statement_timeout`) is a `DocumentTimeoutError`, a
`DocumentStorageError` and a `TimeoutError`: `DEADLINE_EXCEEDED` over NATS.
A failed write may have an unknown outcome; this exception does not authorize
automatic replay. A backend rejecting adapter-generated SQL as malformed
(syntax/undefined-object errors) instead surfaces as `DocumentAdapterError`:
unlike `DocumentStorageError` this is deterministic and indicates a code
defect, so it is not meant to be retried or caught for recovery. Invalid
values/declarations raise `ValueError`.

The runtime protocol check validates method presence, not signatures or semantic
conformance. Custom adapters must also pass static signature checks and the full
shared adapter contract. Boot does not issue probe writes to certify an adapter.

`CollectionSpec` declares optional typed fields and `unique_together`. Undeclared
fields remain storable and queryable. Declared fields can be absent/null; other
values must match their declared type (float fields also accept integers).
Adding or changing a field's declared type validates existing documents
against it; declaring only `indexed`/`unique` for an already-typed field
does not rescan. Type changes are rejected.
Declarations merge additively: omitting an existing field, index, or uniqueness
constraint does not remove it. Adding a violated unique constraint rolls back
and raises `UniqueViolation`. Index removal requires explicit maintenance.
Compound uniqueness declarations ignore field-order permutations, retaining the
first declared order so existing index names stay stable. An incompatible type
declaration fails with the collection and document ID, preserving the old catalog
and data. Migrate/backfill incompatible values before enabling the declaration;
boot deliberately fails rather than silently accepting an unenforced constraint.

Values are strings, signed 64-bit integers, finite floats, booleans, null, aware
datetimes, bytes, lists, and string-keyed dictionaries, recursively. Naive dates,
Decimal, non-finite floats, NUL in strings/keys, and invalid UTF-8 are rejected.
Use bytes for arbitrary binary content. Datetimes normalize to UTC with
microsecond precision. Datetimes/bytes use tagged JSON; user keys beginning with
`$` are escaped so user dictionaries cannot collide with internal tags.
Object key order is unspecified (including nested dictionaries). Encode ordered
entries as lists when order matters. Numbers compare by their JSON decimal value, not the exact binary expansion of a
Python float: `1.0000000000000001e18` equals integer `1000000000000000100`,
not `1000000000000000128`. This applies recursively to equality and uniqueness,
and to ranges and pagination. Integral floats may normalize to integers within
signed 64 bits; reads normalize values where binary-to-integer conversion would
otherwise change the decimal value. Expanded JSONB
numbers outside that range are restored to floats so reads remain valid portable
values and cursor paging can continue. Dates and bytes retain their types.

## Service API

Modules declare `DocumentService` in `ModuleDependencies.services`. The engine
loads its configured adapter before module initialization, so connection and
provisioning failures stop loading. `self._engine.services.document` binds the
module's complete dotted name as its namespace. Callers never pass a namespace
on CRUD/query operations. This is module isolation by API convention, not a
security sandbox against hostile Python code with process access. Only the
engine root created through `_for_engine` may bind namespaces; returned handles
reject `_for_namespace` rebinding and retain the root's service wiring.
The engine root only binds namespaces and cannot perform storage operations.

Platform administration (the Nexus System app) uses the engine root directly:
`services.document_admin` on the unlocked engine proxy (the platform module only;
in process a module has no identity of its own, so any other proxy raises
`PermissionError`) returns it, with `namespaces()` and the public
`for_namespace(ns)`. IAM still authorizes every call for its caller (see
Authorization). `_for_namespace` remains as an alias. Bound
views raise `PermissionError` for both.
Each module proxy retains its scoped handle, checking access on every retrieval
and replacing the handle if the engine installs a different root service.

```python
from naas_abi_core.module.Module import ModuleDependencies
from naas_abi_core.services.document.DocumentPort import CollectionSpec, FieldSpec
from naas_abi_core.services.document.DocumentService import DocumentService

# On the module class:
dependencies = ModuleDependencies(modules=[], services=[DocumentService])

# During on_initialized(), at the module's composition root:
documents = self._engine.services.document
documents.ensure_collection(
    CollectionSpec(
        name="run_requests",
        fields=(FieldSpec(name="requested_at", type="datetime", indexed=True),),
    )
)
# Inject documents into a secondary adapter implementing the module's own port.
# Module domain code must not import DocumentService.
```

- `put(collection, id, data, if_version=None)` replaces the complete document.
  None is unconditional upsert; 0 is create-only; positive values require the
  current version. New documents start at version 1. Updates increment it and
  preserve `created_at`. Versions reset after deleting and recreating an ID;
  avoid reusing IDs when stale references may still exist.
- `put_batch(writes)` applies a list of `DocumentWrite(collection, id, data,
  if_version=None)` in one transaction, in order: each write is a `put` with the
  same `if_version` rules, a later write sees the earlier ones, and the first
  that fails (`VersionConflict`, `UniqueViolation`, a value or declaration
  refused, a missing collection) rolls them all back and is raised. It returns
  each write's new version, in order. At most `MAX_BATCH_WRITES` (1,000) writes,
  across the namespace's collections; an empty batch writes nothing. SQL
  adapters write a run of create-only writes to one collection as one
  multi-row `INSERT`, and PostgreSQL pipelines the batch's statements: one
  round trip, not one per write. It is not a general transaction: nothing is
  read inside it, so a caller that needs the current state reads it first and
  guards the writes with `if_version`.
- `get` raises `DocumentNotFound`. `exists` catches only that exception.
- `delete` is idempotent without a version. With a version, absence or a mismatch
  raises `VersionConflict`, including `if_version=0`. Zero's create-only meaning
  applies to `put`; `delete` requires an actual matching document version.
- `find`, `find_one`, `count`, and `iterate` support AND-combined top-level
  predicates. Field names are literal keys; dots do not select nested paths.
  Filter iterables are materialized before validation or I/O and retained across
  iteration pages, so generators cannot become empty filters after validation.
- `eq` is exact structural equality, including array order and all object keys;
  booleans differ from numbers, while numeric 1 equals 1.0. `eq None` matches
  explicit null only. `exists` distinguishes missing from present (including
  null). `ne` and `nin` exclude missing fields. `in`/`nin` take lists.
- `contains` is exact array-element membership, including objects/arrays as
  elements. It does not do string substring or partial-object matching.
- Ranges compare non-null scalars of the same kind. Sorting is ascending by
  default ID, or by `(field, asc|desc)` with ID as a tie-breaker in the same
  direction. Scalar ordering is null/missing, boolean, number, string, datetime,
  bytes. Numbers sort numerically, dates by UTC instant, and bytes by byte value.
  Strings/IDs use binary collation. Arrays then objects follow scalars; containers
  of the same kind tie by ID. No recursive container ordering is promised.
- Cursors include the last sort values and ID, survive deletion of the anchor,
  and are bound to the namespace, collection, filter, and ordering. Reordering
  AND predicates does not invalidate a cursor. Cursors are
  opaque continuation tokens, not encrypted credentials. An inserted document
  before the cursor does not shift the next page. Paging is not a snapshot;
  changing sort values during iteration can repeat or omit documents.
- `aggregate(collection, groupings, where=(), order_by=None, limit=None)` answers
  figures computed in the store (`naas_abi_core/utils/aggregation.py`): each
  `Grouping` counts the matching documents that share its `by` keys (a field, a
  path inside objects, or a date's step), with the newest date and the
  nearest-rank quantile of a field when asked. A list, an object, bytes and an
  absent field group as None; booleans are not numbers. With `limit`, the first
  documents in `order_by` are summed and `truncated` says there were more. An `in`
  or `nin` names up to 10,000 values here (`MAX_AGGREGATE_IN_VALUES`), 500 elsewhere; SQLite
  binds 32,766 values in one query, all its filters together.
  Both SQL backends group the rows in one statement (`DocumentSQL.aggregate`); the
  contract tests hold their figures to those of the Python `fold`.
- `put_many` and `delete_many` commit per document and stop on an error, leaving
  an already committed prefix (`put_batch` is the atomic one). `delete_many` checks each observed version so it
  cannot silently delete a concurrently changed document. `iterate(batch=500)`
  pages internally; `find(limit=100)` returns `Page(items, cursor)`.
  `limit` and `batch` must be between 1 and 1,000. Use `iterate` for larger result
  sets. The database fetches at most one extra row to detect a continuation.

Unique constraints are sparse: missing or null fields do not conflict. For a
compound constraint, any missing/null component exempts that document. Constraints
are scoped to a collection and namespace and enforced by database indexes.

## Adapters

SQLite requires >= 3.38 with JSON functions. A file uses WAL, a 5-second busy
timeout, and an independent connection per transaction, so readers do not block
each other or writers; writes use `BEGIN IMMEDIATE`. Independent adapters/processes
can share the file. `:memory:` retains one serialized connection for tests.
Literal field lookup uses a deterministic function, avoiding version-dependent
JSON-path escaping. `indexed=True` creates typed range/sort and exact equality
expression indexes. Equality and `in` can use the equality index; SQLite chooses
plans using its statistics. A range of strings, datetimes or bytes on the ordered
field reads its index in order, each page from its cursor (#2312): the range fixes
the rank and the numeric part, which the `ORDER BY` then leaves out (SQLite would
sort the whole range otherwise), and the cursor's bound on the text replaces the
range's own on that side (`resumed` in `DocumentSQL.predicates`). `aggregate` reads a
range of dates from the field's equality index instead (`native_predicates`): it
holds plain text in the dates' order, where the sort index calls a Python
collation at each row, which waits for the interpreter whenever another thread
runs. Numeric range/sort keys retain JSON decimal text and
use a Decimal-based SQLite collation, avoiding lossy REAL conversion near large
integers. Versioned equality functions force existing indexes to rebuild on
`ensure_collection`; the legacy function remains available until that migration
succeeds. Exclusions and array `contains` can still scan.
`ensure_collection` transactionally repairs outdated expression indexes even if
the declaration is unchanged; conflicting data raises `UniqueViolation` and
rolls back the repair. Both adapters expose `close()` and reject subsequent use.
An in-flight SQLite file transaction releases its own connection when it ends.
Use the service adapter when
writing the file because expression indexes use its registered SQLite functions.

PostgreSQL uses the existing psycopg pool dependency, leasing a connection and
transaction per operation, and one documents table plus a collection catalog in the configured
schema. A namespace column scopes all statements and partial indexes. A GIN index
accelerates containment candidates; exact equality still checks full values.
`indexed=True` indexes type rank, numeric value, and a bounded 256-character
prefix of the text/bytes sort key. `unique=True` instead indexes a fixed-width
hash of the value, sparse via the same NULLIF exemption. Both keep optional
and unique B-tree entries below PostgreSQL's size limit even for long
incompressible values. Queries and cursors compare full values, and repeat
the prefix (`DocumentSQL.index_text`) so the index serves strings, datetimes
and bytes too (#1916): a range adds its bound on the prefix (implied, since a
prefix is monotonic), a sort orders by the prefix then the full text (the same
order, read from the index), and a page's cursor bounds the index columns, so
each page starts its index scan where the last one stopped. Equality candidates, including `in`,
continue to use the GIN index; `ne`/`nin` cannot, since containment only
narrows a positive match. An `in` is one array, which PostgreSQL hashes. `aggregate`
leaves the GIN candidates out of an `in` of more than 500 values, or 100 next to an
indexed range (`HINTED_VALUES`): they would test each row against each value (#2326).
Collection locks coordinate writes with declaration changes and teardown; CAS
updates/deletes check the version in the modifying statement. Boot DDL is
serialized across processes and runs on every adapter initialization.
PostgreSQL expression indexes carry an adapter-owned comment containing the
defining SQL's fingerprint. `ensure_collection` replaces an index transactionally
when that fingerprint changes or is absent, so compiler upgrades cannot silently
retain old expressions. Uniqueness failures roll back the replacement.

Catalog existence checks and PostgreSQL row locks remain per operation to
coordinate with other processes changing declarations or dropping collections.
Parsed immutable specs are cached per adapter in a bounded 128-entry cache keyed
by the exact catalog JSON; a changed declaration selects a new cache entry.

The PostgreSQL database must already exist; reuse the deployment database.
Credentials need permission to create/use the configured schema, tables, and
indexes. No new database, ORM, authentication scheme, or additional dependency
is introduced. The pool starts with one connection and grows to at most ten;
startup and acquisition time out after 5 seconds. Defaults: 5-second connection
timeout and 30-second statement timeout (milliseconds in config). PostgreSQL
reads also lock catalog rows; the shared `write` flag only selects SQLite's
locking mode, not PostgreSQL read-only transactions. Failures are surfaced without automatic
replay, including ambiguous commit failures. No retry/circuit-breaker policy or
additional telemetry is introduced.
The statement timeout also bounds waiting for the boot DDL advisory lock. A
timeout fails initialization as `DocumentStorageError`; deployment orchestration
can retry boot after the other initializer finishes. No unbounded lock wait is used.

## Factory and configuration

`DocumentFactory.DocumentServiceSQLite(path, namespace)` and
`DocumentFactory.DocumentServicePostgreSQL(dsn, namespace)` construct standalone
services and require an explicit namespace. Engine configuration defaults to SQLite:

```yaml
services:
  document:
    document_adapter:
      adapter: sqlite
      config:
        path: storage/documents.sqlite
        timeout: 5.0
```

```yaml
services:
  document:
    document_adapter:
      adapter: postgresql
      config:
        dsn: "postgresql://user:password@postgres:5432/abi"
        schema: abi_document
        connect_timeout: 5
        statement_timeout: 30000
        pool_max_size: 10
        pool_timeout: 5.0
```

Render credentials through the deployment's secret service; do not log DSNs.
The standard `custom` adapter loader is also supported.
Root and scaffold `config.remote.yaml` select PostgreSQL through the deployment's
existing `POSTGRES_*` secrets, as does the Docker configuration. They reuse the
configured database; it must exist before boot.

## Migrations and operations

Adding document data fields requires no table migration. Renames and semantic
changes still need data migrations. Keep an application `_schema: int` in the
document, distinct from `Document.version` (the CAS counter), and centralize
upcasting at the module's secondary adapter boundary. Use idempotent resumable
backfills with version checks when retiring old shapes. Index changes remain
migrations; adding uniqueness scans/validates existing state and can lock writers.

Back up the documents table and collection catalog together. For SQLite, use a
SQLite-aware backup or stop writers and capture the file with its WAL; copying
only an active main file can lose committed writes. PostgreSQL uses ordinary
database backup/restore. Switching adapter configuration does not migrate data.

## Authorization

Every operation is checked in the domain service against IAM
(`ResourceGuard`, see "Enforcing in a data service" in
[`../iam/AGENTS.md`](../iam/AGENTS.md)),
for the caller of the current `CallContext`, so in process and over NATS answer
the same. The catalog is `iam_catalog.py`, registered by the serving engine at
boot. A caller who cannot see a resource gets `CollectionNotFound` / `DocumentNotFound`; one who can see it but not
act gets `PermissionDeniedError` (`PERMISSION_DENIED`). A service not wired into
an engine with IAM (a library use, a NATS facade whose server checks) does not
check. The contract test is `DocumentService_authorization_test.py`: no policy, granted and denied
principals, in process and over NATS.

Resource types (`path`): `namespace/<ns>` and `collection/<ns>/<c>` (placed
containers) and `document/<ns>/<c>/<id>`.

| Action | Level | Resource | Subject (`abi.svc.document.v1.`) |
|---|---|---|---|
| `Namespaces` | list | each `namespace/<ns>` | `namespaces` |
| `Collections` | list | each `collection/<ns>/<c>` | `collections` |
| `CollectionSpec` | read | `collection/<ns>/<c>` | `collection_spec` |
| `EnsureCollection` | admin | `collection/<ns>/<c>` (creates) | `ensure_collection` |
| `DropCollection` | admin | `collection/<ns>/<c>` | `drop_collection` |
| `Get` | read | `document/<ns>/<c>/<id>` | `get` |
| `Find` | read | `collection/<ns>/<c>`, checked once | `find`, `aggregate` |
| `Count` | read | `collection/<ns>/<c>` | `count` |
| `Put` | write | `document/<ns>/<c>/<id>`; for a batch, each write's | `put`, `put_batch` |
| `Delete` | write | `document/<ns>/<c>/<id>` | `delete` |

* The namespace a view is bound to (`for_namespace`, the SDK's module binding)
  or a NATS request names is authorized like any other name; the request's
  namespace is never trusted. A remote module reaches its own namespace, its
  `module_id`, and no other module's, through its approved manifest, which
  names each type so a policy on `collection/<module_id>/*` cannot match
  another namespace's collection of the same name:

  ```yaml
  resources:
    - "abi:document:namespace/<module_id>"
    - "abi:document:collection/<module_id>/*"
    - "abi:document:document/<module_id>/*"
  ```
* Namespace administration is `Namespaces`, `EnsureCollection` and
  `DropCollection`, granted by policy. No identity holds it by name (there is no
  `api`/`engine` admin identity, and the unlocked proxy's `document_admin`
  only hands out the root: IAM authorizes each call for its caller).
* `ensure_collection` is a create (the create rule of "Enforcing in a data
  service" in [`../iam/AGENTS.md`](../iam/AGENTS.md)): the first collection of a new
  namespace places the namespace (exact and `<ns>/*`) in the call's target
  workspace, or on the platform; an existing namespace nothing placed is the
  platform's.
* `namespaces()` and `collections()` list only what the caller may list;
  `collections()` of a namespace it cannot see is empty. `find`, `iterate`,
  `aggregate` and `count` are checked once, on the collection (`Find`, `Count`); results
  are not filtered per item. A Deny on `document/ns/c/secret-*` still
  lets a query return those documents while `get` refuses them: Deny the
  collection to hide it from queries.
* `put_batch` is authorized as that many `put`: `Put` on each document, in
  one IAM filter (`require_all`); the first document refused fails the batch
  with its outcome before anything is written.
* Seals (`SEALS`): the built-in IdP's namespace `idp` is its own, wherever a
  placement puts it; `api` and `engine` cannot read it either.
* The activity log and the engine's agent memory use their own namespaces as
  the engine (`own_storage`).

## Tests

From the repository root:

```bash
make test-document-core
uv run pytest libs/naas-abi-core/naas_abi_core/services/document libs/naas-abi-core/naas_abi_core/engine/engine_configuration/EngineConfiguration_DocumentService_test.py -q
DOCUMENT_TEST_POSTGRES_DSN='postgresql://localhost/test' uv run pytest libs/naas-abi-core/naas_abi_core/services/document -q
```

The PostgreSQL fixture creates a random test schema and removes it afterward. It
requires an existing test database and schema-creation permission; without the
environment variable its integration tests explicitly skip. A configured but
unreachable database fails tests rather than skipping. Standard `make deps`,
`make check-core`, and `make test` remain the development entry points.
PR CI runs `make test-document-core` on Python 3.11/3.12 with a PostgreSQL 17 service,
covering both backends, direct port/codec/compiler tests, and engine configuration.

## Adding a new adapter

Implement every protocol method, including transactional CAS and sparse
uniqueness. Subclass `DocumentSecondaryAdapterContract` and provide its `adapter`
fixture. Run the full contract against a real backend. Add factory/configuration
wiring, adapter-specific lifecycle tests, and update this guide. Do not introduce
backend-specific methods into the module-facing port.

## NATS transport

`adapters/primary/document__primary_adapter__NATS.py` wraps the owning service;
`adapters/secondary/DocumentSecondaryAdapterNATSClient.py` implements the complete
storage port, with close disposing only its own transport. Top-level NATS wiring
injects a remote root into engine module proxies. `adapter: nats_rpc` also accepts
nats_url, service_key (a key of the owning engine's IAM) and timeout_seconds (default 10), preserving
an explicit upstream route without re-exposing it.

The canonical contract is `naas-abi-proto/naas_abi_proto/document/v1/document.proto`.
The primary builds each call's `CallContext` with `engine/nats_identity.py` and
runs the domain call under it (`engine/call_context.py`).
Namespaces are explicit on the wire and convention-bound in module proxies; the
domain service authorizes the caller on the namespace a request names, like any
other name (see Authorization). `namespaces` lists what the caller's policies
cover; no identity is an administrator by name. Outcomes travel as
`PERMISSION_DENIED` (`PermissionDeniedError` on the client) or the service's own
`COLLECTION_NOT_FOUND`/`DOCUMENT_NOT_FOUND`. Server domain validation is
authoritative. Never silently replay storage failures. Engine-owned backend
resources must not be closed by a remote client. A `put_batch` is one request
(`PutBatchRequest`, writes as `BatchWrite`, replies the versions only); past the
broker limit it overflows like any RPC, so a caller writing large batches cuts
them to fit (the activity log keeps each under about 1 MiB of JSON).

The adapter's tests reuse the full portable contract through a native nats-server.
`examples/standalone_module/checkpoint_integration_test.py` verifies the optional
SDK LangGraph saver can resume in another interpreter through these endpoints.

Engine agent memory also lives here: `Engine.load()` binds the agent service's
`DocumentCheckpointSaver` to namespace `naas_abi_core.services.agent` on the
engine's own root (see `services/agent/AGENTS.md`). Its documents are identical
to the SDK saver's: `langgraph_checkpoints_v2`, `langgraph_writes_v2` and the
values in `langgraph_blobs_v2` / `langgraph_items_v2` / `langgraph_parts_v2`
(schema 2, increments, no value above 256 KiB per document). Schema 1
collections (`*_v1`) are still read. LangGraph's PostgreSQL tables are only
read, by `abi agent migrate-memory`.
