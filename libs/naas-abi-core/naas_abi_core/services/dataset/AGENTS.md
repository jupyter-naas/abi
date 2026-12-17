# Dataset Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/dataset/`. Canonical reference for agents.

## Purpose

Named, partitioned tables that modules **create, write, and query with SQL**. Identity and links stay in the triple store; volume (commits, emails, events) lives here.

The graph can catalog a dataset (`dcat:Dataset`). This service stores the table in DuckLake, with one coherent catalog snapshot shared by every dataset.

## Files

```
dataset/
├── DatasetPort.py                 # IDatasetPort, DatasetSpec, exceptions
├── DatasetValues.py               # the values a row holds, for every adapter
├── DatasetService.py              # public service
├── DatasetFactory.py
├── iam_catalog.py                 # IAM action catalog
├── sql_references.py              # the datasets a SQL query reads
├── DatasetService_authorization_test.py  # authorization contract
├── DatasetService_test.py
├── adapters/secondary/
│   ├── DatasetSecondaryAdapterDuckLake.py
│   └── DatasetSecondaryAdapterDuckLake_test.py
├── tests/dataset__secondary_adapter__generic_test.py
└── AGENTS.md
```

## Row values (`DatasetValues.py`)

Rows hold the same values on every adapter, in-process or over NATS: JSON
values (`None`, `bool`, exact `int`, finite `float`, `str`, `dict`/`list`).
A backend value with no JSON form takes a portable one: dates, timestamps and
times their ISO-8601 string, `Decimal` a float, bytes base64, NaN and
infinities `None`, anything else its string form. Writes accept the same
values plus `date`/`datetime` objects; NaN and infinities raise
`DatasetSchemaError`. Timestamps are stored in UTC: a value with an offset
(`datetime` or ISO-8601 string, `Z` included) is converted, a naive one is
taken as UTC (`DatasetValues.timestamp_value`); DuckDB alone would drop the
offset (12:30+02:00 stored as 12:30). A backend adapter maps its values with
`DatasetValues.row_value`; the generic contract tests hold every adapter to
these rules, so a new backend that passes them needs no wire change.

## Port (`DatasetPort.py`)

```python
class IDatasetPort:
    def create(spec: DatasetSpec) -> DatasetInfo
    def describe(name, *, namespace="default") -> DatasetInfo
    def list(*, namespace=None) -> list[DatasetInfo]
    def write(name, rows, *, namespace="default", mode="append"|"replace"|"upsert", snapshot_id=None) -> DatasetInfo
    def query(sql, *, namespace="default", snapshot_id=None, timeout_seconds=None) -> QueryResult
    def query_stream(sql, *, namespace="default", snapshot_id=None) -> ContextManager[RowStream]
    def compact(name, *, namespace="default", timeout_seconds=None) -> QueryResult
    def flush(name, *, namespace="default", timeout_seconds=None) -> QueryResult
    def inlined_row_count(name, *, namespace="default") -> int
    def list_snapshots() -> list[DatasetSnapshotInfo]
    def namespace_version(namespace) -> int | None
    def history(name, *, namespace="default") -> list[DatasetSnapshotInfo]
    def stats(*, namespace=None) -> list[DatasetStats]  # name, namespace, updated_at, size_bytes
    def drop(name, *, namespace="default") -> None
```

`timeout_seconds` is how long the caller waits when the adapter calls another
process (the NATS client); DuckLake runs to completion and ignores it. `None`
keeps the adapter's default. `DatasetService` passes it on only when given, so
an adapter written before the keyword keeps working for other calls.

`history` lists the snapshots that created the table or changed its rows or schema,
oldest first (each a `snapshot_id` for `query`); `stats` gives every dataset's last
change (`updated_at`, None once that snapshot expired) and `size_bytes`, in one call
for a listing. DuckLake reads `ducklake_snapshot_changes` (as `namespace_version`)
plus the table's `begin_snapshot`, and leaves out file maintenance
(`MAINTENANCE_CHANGES`: flush, rewrite, merge), so compaction does not make a table
look fresh. `size_bytes` sums the live data files and the live delete files on live
data files: rows inlined in the catalog are in no file and not counted (a small table
can be 0 bytes until flushed), nor are files kept for time travel. ADR
`docs/adr/20261201_dataset_table_history_and_size.md`.

`DatasetSpec` carries `name`, `namespace`, columns (`string|integer|bigint|double|boolean|date|timestamp|json`), partitions (`column` + `identity|year|month|day`), and `primary_key`. Primary-key columns must exist. DuckLake does not enforce uniqueness; the key only defines `MERGE INTO` matching for upsert, and ordinary appends can create duplicate keys.

The optional write `snapshot_id` is a catalog-wide compare-and-swap token, not a per-dataset version. A write to any dataset advances it and can cause `DatasetSnapshotConflictError`. Successful mutating writes return the exact snapshot committed by that connection; a no-op returns the current observed snapshot.

Partition transforms are physical layout metadata and do not add query columns; use SQL functions such as `month(author_date)` when filtering. Reserved identifiers (`end`, `start`) are valid schema names but must be quoted in caller SQL (`SELECT "end" FROM time_entries`).

JSON values are parsed and deterministically serialized before DuckDB binds them to native `JSON` columns. Invalid values fail with `DatasetSchemaError`. Upserts reject null primary-key values and duplicate keys within one incoming batch.

## Adapter

| Adapter | Notes |
|---|---|
| `ducklake` | DuckLake catalog backed by SQLite or PostgreSQL, with Parquet/inlined data under `data_path`, on a local path or S3-compatible object storage. Supports catalog snapshots, time travel, JSON, and upsert. |

## Engine config

```yaml
services:
  dataset:
    dataset_adapter:
      adapter: "ducklake"
      config:
        catalog: "sqlite:storage/datasets.sqlite"
        data_path: "storage/datasets/"
        data_inlining_row_limit: 1000
        max_retries: 10
        retry_base_delay_seconds: 0.05
        retry_max_delay_seconds: 1.0
        list_cache_seconds: 1.0
```

Default is that block.

The adapter passes `DATA_INLINING_ROW_LIMIT` on every connection, including fresh
connections used by retries. It is a per-insert row limit, not an accumulated
catalog limit. Set it to 0 to disable inlining. Persisted DuckLake table, schema,
or catalog overrides take precedence; this default does not rewrite those options
or change connections opened outside the service. Larger inserts still use Parquet.

`data_path` may instead use an `s3://` or `s3a://` URI, which keeps table data
wherever the deployment persists datasets rather than on a container disk. Other
schemes are rejected until the adapter can configure their native DuckDB secret
types. DuckDB cannot guess a custom endpoint or its credentials, so an S3-compatible
store such as MinIO needs them here:

```yaml
        data_path: "s3://abi/abi/datasets/"
        s3_endpoint: "http://minio:9000"
        s3_access_key_id: "{{ secret.MINIO_ROOT_USER }}"
        s3_secret_access_key: "{{ secret.MINIO_ROOT_PASSWORD }}"
```

The scheme on `s3_endpoint` sets the SSL default and an endpoint implies path-style
URLs; `s3_use_ssl`, `s3_url_style` and `s3_region` override both. A scheme-less
endpoint such as `minio:9000` must set `s3_use_ssl` explicitly so transport security
is never guessed. Omit all of them for AWS with ambient credentials. Setting them
alongside a local `data_path` raises, because that pairing can only mean a store was
intended and would not be used.

A remote `data_path` does not make a SQLite catalog shared. A single-process runtime
may deliberately pair the two, but every replica in a scaled deployment must use the
same durable catalog; use PostgreSQL rather than an ephemeral per-container SQLite
file or the replicas will silently diverge.

Without them, a write to an object store fails with HTTP 403 — or, for a batch small
enough for DuckLake to inline in the catalog, appears to succeed while never reaching
the store. Modules that use the service declare `DatasetService` in `ModuleDependencies.services`.

On a SQLite catalog, reads and writes take turns (`_CatalogLock`, reads overlap, a write runs alone): a read overlapping a write could leave DuckDB holding a lock for good, failing every later read in the process. Every catalog access holds it, including connections opened for one call (`inlined_row_count`, which the hourly catalog monitor runs, once missed it). PostgreSQL catalogs stay fully concurrent. Each write uses a fresh connection and retries the complete transaction up to 10 times for catalog locks/transaction conflicts. Backoff starts at 50 ms, doubles to a 1-second cap, and has +/-25% jitter. SQLite writers sharing one adapter are serialized before the cross-process retry boundary; PostgreSQL writers remain concurrent. PostgreSQL deployment credentials are rendered from the secret service; do not log the catalog DSN.

Reads (`describe`, `list`, `list_snapshots`, and `query` without a pinned
`snapshot_id`) do not pay that fresh-connection cost: they share one
lazily-created, kept-open connection for the adapter's lifetime, each call
using its own cursor off it. LOAD-ing the `ducklake`/`httpfs` extensions and
ATTACH-ing the catalog dominates a single call's latency, and a long-held
ATTACH observes commits made through other connections without
re-attaching — so this is a pure latency win with no read-staleness
trade-off. One caveat: because the connection is kept open for the process's
lifetime, it does not re-run `_configure_object_store`'s `CREATE OR REPLACE
SECRET`, so a deployment that rotates S3/MinIO credentials at runtime needs
the process restarted (or the adapter recreated) to pick up new ones — a
fresh-per-call connection previously did this implicitly. Pinned
`query(snapshot_id=...)` calls reuse up to four snapshot-specific connections,
with a 60-second lifetime checked on cache access. `SNAPSHOT_VERSION` is fixed
at ATTACH time, so these remain separate from the latest-snapshot connection.
Every query still validates snapshot existence through the DuckLake metadata
`ducklake_snapshot` primary key rather than listing the entire snapshot history,
and uses an independent cursor.
Eviction drops cache ownership without closing active readers' connections.
Flush clears the snapshot cache; a failed pinned query retires its connection
without replaying SQL. These are bounded process-local connection defaults,
not a result cache or a change to snapshot retention.

`list` is the one read cached by result (#1832): the Datasets page and the
search list continuously, and the list only changes when the lake's snapshot
moves. Per process, the adapter keeps:

- the current snapshot id, read again at most every `list_cache_seconds`
  (default 1 s; 0 reads it on every call), and at once after any write
  through this adapter: `create`, `write`, `write_stream`, `drop`, `flush`,
  `compact`, `clean_up` (all in `_write_transaction`), and a `query` or
  `query_stream` whose SQL is not only `SELECT`/`EXPLAIN` statements (DDL
  such as `ALTER TABLE ... RENAME`, `COMMENT ON`, DML, `CALL`);
- the list per `(namespace or all, snapshot_id)`, at most
  `LIST_CACHE_ENTRIES` (256), all of the newest snapshot listed: a new
  snapshot retires the older lists. The catalog query bounds every row by
  the snapshot (`begin_snapshot <= id < end_snapshot`), so a list is exactly
  that snapshot's even when a commit lands during the read;
- each spec parsed once per distinct comment text, at most
  `SPEC_CACHE_ENTRIES` (4096): an unchanged dataset in a new snapshot keeps
  its parsed spec (`describe` uses it too).

Staleness bound: a list shows every commit made through this adapter before
the call, and a commit by another writer (another process or adapter, or a
DuckLake maintenance function called inside a `SELECT`) at most
`list_cache_seconds` plus one snapshot read after it. Concurrent callers of
one key share one read (single flight); the cache lock is never held during
a catalog read, and a snapshot read that a write overlapped is not kept.
Each call returns a new list of frozen `DatasetInfo`, so a caller cannot
change what the next one gets. The IAM filter stays in `DatasetService.list`
(`ResourceGuard.filter`), on every call: only the store read is cached.

Ambiguous object-store transport failures are not replayed automatically: a timeout
may arrive after metadata committed, and replaying an append could duplicate rows.
Such failures surface to the caller until the port has an idempotency or commit-status
reconciliation contract.

Every connection attaches with `AUTOMATIC_MIGRATION`, so the adapter initializes a new DuckLake metadata schema or upgrades an older compatible schema. The PostgreSQL database and grants must already exist; those require server-level provisioning outside the catalog connection.

## Operations

- Treat the catalog and `data_path` as one stateful unit, including when `data_path` is a bucket: a catalog restored to a different point than the store references Parquet files that are not there. The SQLite catalog can contain inlined rows, so copying only Parquet files is not a backup.
- `abi stack snapshot create` stops the stack, then captures `postgres_data` and `storage/`; this produces a coherent local-deployment backup for both PostgreSQL and SQLite catalogs.
- Flush inlined rows before storage-only maintenance with `CALL ducklake_flush_inlined_data('abi_datasets')`.
- Compact a table with `service.compact(name, namespace="default")`: it rewrites
  the files holding deleted rows (`ducklake_rewrite_data_files`, every file with
  deletes unless `compaction_delete_threshold` is set), then merges small files
  (`ducklake_merge_adjacent_files`). Every replace or upsert leaves a data file
  and a delete file, and merging alone skips files with deletes, so without the
  rewrite a table read opens one more pair per write. It returns one row per
  step (`step`) and uses the adapter's write conflict retries. It preserves
  partitions and snapshots (they read the same rows) and does not flush inlined
  data or delete old files: the files it replaces are scheduled for deletion.
  Missing datasets raise `DatasetNotFoundError`.
- `DatasetSecondaryAdapterDuckLake.clean_up(dry_run=False)` expires the snapshots
  older than `snapshot_retention_days` when it is set (time travel ends there;
  unset, snapshots never expire), then deletes the files no snapshot uses that
  were scheduled at least `CLEANUP_GRACE` (1 h) ago, so a read still on a just
  expired snapshot can finish. A dry run's file count excludes what its expiry
  would schedule. On a SQLite catalog DuckLake compares the schedule time as
  text and may not honour the grace (local catalogs only).
- Dagster registers `dataset_compaction_job` when the service is enabled. Launch it
  manually or use `dataset_compaction_daily` (02:00 UTC, running by default).
  The job calls `flush` before `compact` for each dataset, even for small totals.
  Flushing and compaction are separate transactions, both with adapter retries.
  A failed flush prevents compaction of that dataset. A failed compaction leaves
  successfully flushed data intact for the next run.
  Flush retires this adapter's cached read connection because DuckLake can drop
  old inline tables. If another process flushes, an affected cached reader can
  report a stale inline-table error once; the adapter retires that connection so
  the next call reattaches. Arbitrary `query()` SQL is not replayed automatically
  because it can contain writes or multiple statements.
  Optional op config selects `namespace` and `name`; otherwise it processes all
  service datasets. See `../../apps/dagster/AGENTS.md` for run config and semantics.
- In NATS mode the engine hosts the same maintenance as kernel jobs
  (`DatasetMaintenanceJobs`, owner `naas_abi_core.dataset`: `dataset_compaction`
  daily at 02:00 UTC, `dataset_cleanup` daily at 03:00 UTC, payload `dry_run`,
  `dataset_catalog_monitor` hourly), and Dagster skips its
  app. The jobs get the engine's own dataset service, so compaction makes no RPC
  hop. When the dataset is itself `nats_rpc` to another engine, `flush` and
  `compact` wait `MAINTENANCE_CALL_TIMEOUT` (6 h), not the client's default.
- `inlined_row_count` reads DuckLake's inline-table registry and counts insertion
  records across schema versions, including deleted/historical records still in
  the inline tables. It does not scan Parquet. It excludes separate inline delete
  markers and does not measure catalog bytes or total metadata/history overhead.
  The adapter owns access to these DuckLake 1.0 metadata tables.
- `service.check_catalog_pressure(name, namespace=..., threshold_records=100_000)`
  logs a warning and publishes `DatasetCatalogPressure` through the engine-wired
  event service on each check at or above the threshold. This follows the existing
  core service `ServiceBase` event wiring convention. Publication is fail-open;
  failures are logged. Without an event service, the warning is still logged.
  The event is defined under `ontologies/classes/ontology_naas_ai/abi/dataset/` and
  described by `ontologies/modules/DatasetEventOntology.ttl`; it inherits the
  canonical `LogProcess` contract. It signals accumulation, not data loss.
- `dataset_catalog_monitor_hourly` checks all datasets hourly without flushing.
  The daily maintenance job also checks before flushing. Both schedules default
  to running but require the Dagster daemon; persisted stopped overrides remain
  stopped. Checks are outside the write path and warnings repeat while over limit.
- Set a retention window with the adapter's `snapshot_retention_days`; `dataset_cleanup` (or `clean_up`) expires and deletes past it. Never expire snapshots still required by restore/audit policy.
- `commit_retries` (DuckLake's `ducklake_max_retry_count`, 10 by default) lets a commit that raced a commit to another table go through without replaying its transaction; with 0, any commit in the catalog during a long write failed it.
- Moving from a SQLite catalog to PostgreSQL is a metadata migration. A DSN change alone loses snapshot history and any inlined rows.

## Authorization

Every operation is checked in the domain service against IAM, for the caller of
the current `CallContext`, so in process and over NATS answer
the same. The catalog is `iam_catalog.py`, registered by the serving engine at
boot. A caller who cannot see a resource gets `DatasetNotFoundError` (`DATASET_NOT_FOUND`; `namespace_version` returns None); one who can see it but not
act gets `PermissionDeniedError` (`PERMISSION_DENIED`). A service not wired into
an engine with IAM (a library use, a NATS facade whose server checks) does not
check. The contract test is `DatasetService_authorization_test.py`: no policy, granted and denied
principals, in process and over NATS.

For a module's account (`module/<project>/<module_id>`), the namespace `default`
is the module's own, `modules.dataset_namespace(project, module_id)`
(`m_<id>_<digest>`), which its default manifest grants
(`${module.dataset_namespace}`): modules never share `default`, and a module
reaches the platform's `default` only by a manifest naming it. Other callers'
`default` is unchanged (`DatasetService_module_namespace_test.py`).

The cross-cutting pattern (`ResourceGuard`, errors, the create rule) is in
[services/iam/AGENTS.md](../iam/AGENTS.md), "Enforcing in a data service". The
engine-hosted facades reach datasets over NATS through an adapter that is itself
a client of this checked service, so the check lives in the domain service, not
in the adapter.

| Action | Level | Resource | Subject (under `abi.svc.dataset.v1.`) |
|---|---|---|---|
| `List` | list | each `dataset/<ns>/<name>` | `list` |
| `ListSnapshots` | list | `catalog/-` | `list_snapshots` |
| `Describe` | read | `dataset/<ns>/<name>` | `describe` |
| `History` | read | `dataset/<ns>/<name>` | `history` |
| `Stats` | list | each `dataset/<ns>/<name>` | `stats` |
| `NamespaceVersion` | read | `namespace/<ns>` | `namespace_version` |
| `Query` | read | every `dataset/<ns>/<name>` the SQL references | `query` |
| `QueryStream` | read | as `Query` | transfer, operation `query` |
| `QueryUnchecked` | admin | `catalog/-` | `query`, transfer |
| `Create` | write | `dataset/<ns>/<name>` (creates) | `create` |
| `Write` | write | `dataset/<ns>/<name>` | `write` |
| `WriteStream` | write | `dataset/<ns>/<name>` | transfer, operation `write` |
| `InlinedRowCount`, `Flush`, `Compact`, `Drop` | admin | `dataset/<ns>/<name>` | the same-named subject |

* `namespace/<ns>` is a placed container holding `dataset/<ns>/<name>`;
  `catalog/-` is the platform's snapshots (`list_snapshots` is empty without
  `ListSnapshots`).
* `create` is a create (§4.4): the first dataset of a new namespace places the
  namespace in the container of the call, or on the platform.
* `query` and `query_stream` need `Query` on every dataset the SQL reads
  (`sql_references.py`, DuckDB's parser), through joins, subqueries and CTEs;
  unqualified names are in the query's namespace. A CTE hides a dataset only in
  its own query and the queries nested in it (a recursive CTE's anchor does not
  see it), and may have any name. Every other name must be a dataset of the
  catalog, looked up by itself and matched without case as DuckDB resolves it:
  anything else (a DuckDB view such as `duckdb_tables`) is
  `DatasetNotFoundError`. Other statements, file-reading table functions, names
  that are not dataset identifiers (`IDENTIFIER_PATTERN`; `FROM '/path/x.csv'`
  scans the file), `SHOW`, system schemas and three-part names are refused with
  `DatasetRequestRefused` (a `ValueError`, `INVALID_ARGUMENT`), for every caller: one allowed every
  dataset skips only the per-dataset checks, as a file read reads no dataset.
* `QueryUnchecked` (admin, on `catalog/-`) skips the SQL check, for SQL the
  check cannot vouch for: catalog maintenance (`DESCRIBE`, `ALTER`,
  `CALL ducklake_*`, `duckdb_tables()`). The engine holds it through its grant;
  `builtin.api` denies it, and so does a remote module's default manifest. A
  policy allowing `dataset:*` on `*` allows it: only platform-level grants
  should say so. Even then, DuckDB reads no file outside `data_path` (below).
* Read connections are locked down (`_lock_down` in the DuckLake adapter, #921):
  once the catalog is attached and the extensions loaded, each read and
  snapshot connection sets `allowed_directories` to `data_path`,
  `enable_external_access = false` and `lock_configuration = true`. A file or
  URL outside `data_path` (`read_csv('/etc/...')`, `FROM '/path'`, `glob`,
  `ATTACH`, `COPY ... TO`), `INSTALL` / `LOAD` and changing a setting back fail
  with a DuckDB error, whatever SQL reached the connection: the SQL check above
  is the first barrier, DuckDB the second. DuckDB still spills to its temporary
  directory. Write connections run the adapter's own statements and stage rows
  in a temporary directory: they are not locked.
* A module that owns tables in the catalog (the X module's) runs its own
  maintenance through `catalog_maintenance(dataset)` (`CatalogMaintenance.py`,
  typed to a dataset): each call on the dataset it wraps runs as the engine, and
  nothing around it does. Wrap the dataset once and call it only with the
  module's own fixed statements: code that passes a caller's SQL to the wrapped
  dataset hands that caller the engine's access. Trust assumption: `internal_call`
  (clears the user's bounds, scope and audience; the principal becomes `engine`)
  and `own_storage` are core's; nothing outside `naas_abi_core` imports them, and
  `services/iam/enforcement_boundary_test.py` checks it.
* A remote module's account reaches the shared `default` namespace and the
  catalog's snapshots through its approved manifest, never unchecked SQL.
* Over NATS, only the service's own refusals (`DatasetRequestRefused`) and a
  spec's validation errors map to `INVALID_ARGUMENT`. Any other `ValueError`
  comes from a backend (DuckDB, pyarrow), may name paths or connection strings,
  and is an internal error: logged, never sent.
* `list` keeps the datasets the caller may list; `stats` the ones it may `Stats`.

## Decision: datasets are platform-level and shared across organizations

The dataset service is global: a namespace belongs to no workspace or
organization, and Nexus places `dataset/<namespace>/<name>` on the platform
(`abi:nexus:dataset/...`, `services/iam/catalog/datasets.py` in Nexus). Every
workspace viewer and member may ask for the platform's datasets
(`ListDatasets`, `GetDataset`, `PreviewDataset`, `QueryDataset`, through the
roles' platform companions); the kernel answers with the namespaces the
deployment shares (`shared_dataset_namespaces`) and no other.

Consequences:

- A dataset in a shared namespace is readable by the members of every
  organization of the deployment, by design: put only data meant for all of
  them there. Data of one organization belongs in a namespace the deployment
  does not share, or in a store scoped to the organization.
- A policy that denies `dataset/<namespace>` hides it from every workspace;
  nothing narrows a namespace to some organizations.
- Writes never come from Nexus users: modules and the engine write, each in the
  namespaces their grants name (a module's `default` is its own).

## Tests

```bash
uv run pytest naas_abi_core/services/dataset naas_abi_core/engine/engine_configuration/EngineConfiguration_DatasetService_test.py -q
```

## Streamed queries

`query_stream` yields a `RowStream` (`columns`, lazy `rows`) read once inside
the `with`. The port's default
reads `query`; DuckLake spools the result first (below); over NATS the
primary hosts `transfer/v1` sessions on `abi.svc.dataset.v1.transfer`
(operation `query`, frames in
`adapters/dataset_stream_codec.py`: a `QueryResult` with the columns, then
`QueryResult`s with rows only), each produced on its own thread, and the core
client and SDK facade fetch frames as they iterate (unary `query` against an
older engine). Frames carry JSON rows, like the unary reply (below).

DuckLake never holds the catalog while the caller reads. Under the SQLite
catalog's shared lock it runs the query, fetches `FETCH_ROWS` at a time and
writes each batch (the values `query` returns) as one JSON line to an anonymous
temporary file in the system temp directory. It then releases the cursor and
the lock and reads the file back lazily. Leaving the block, early or on an
error, closes and deletes the file. Holding the lock for the whole stream let
one slow or abandoned reader (an export whose browser went away, whose transfer
only idles out after 60 s) block every write, then every read queued behind
that writer. Memory holds one batch: 2M rows (about 420 MB) streamed with RSS
up 10 MiB, where `query` took 630 MiB. Disk holds the whole result, the lock is
held while it is written (as for `query`), and the first row arrives only once
the query has finished. PostgreSQL catalogs have no process lock and were not
blocked (writes, flush and compaction went through an open stream), but take
the same path, which also ends the stream's cursor and catalog transaction early.

## Streamed writes

`write_stream(name, rows, namespace, mode, snapshot_id)` takes an iterator of
rows, read once, and commits them in one snapshot: all or none. The port's
default collects them and calls `write`. DuckLake validates them `STAGE_ROWS`
(10,000) at a time (null upsert keys included) and writes them as JSON lines to
a temporary directory; DuckDB's JSON reader types them into a Parquet file
(duplicate upsert keys are found there in SQL, so no key set in memory), and
one transaction commits from that file; a retry replays the file, never the
iterator. Live, 300k rows over NATS: 4.1 s with flat client memory (inserting
row by row took 57 s). Over NATS the client uploads one JSON object per line
on `abi.svc.dataset.v1.transfer` operation `write` (metadata: a `WriteRequest`
without rows); the transfer host spools the upload to disk, the primary reads it
line by line into `write_stream`, and the one reply frame is the
`WriteResponse`, domain errors included. An error while the caller's iterator
is read discards the upload before anything is written. The SDK facade's
`write_stream` takes sync or async iterators.

## NATS RPC adapters

`adapters/primary/dataset__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/DatasetSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/dataset/v1/`.

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container; the domain service authorizes on that
context (Authorization above).

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. `query`, `flush` and `compact` pass a caller's
`timeout_seconds` to `_call` and to the request's `CallContext`; other calls
use the client's `timeout_seconds` (`nats.client_timeout_seconds` for the
engine's facades). Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB; above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

Each row crosses the wire as one UTF-8 JSON object (`QueryResult.rows`,
`WriteRequest.rows`), encoded by `naas_abi_proto/dataset/rows.py`, which the
core adapters (`adapters/dataset_row_codec.py`) and the SDK share. Integers
stay exact at any size and any language can read the rows. Do not move rows
back to `google.protobuf.Struct`: it makes every number a double (42 came back
as 42.0, integers above 2^53 rounded).

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
