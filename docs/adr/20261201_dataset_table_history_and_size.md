# Dataset port: a table's history, and its freshness and size in one listing call

- **Status:** Accepted
- **Date:** 2026-12-01

## Context

The Nexus Datasets epic (#1684, sub-issue #1687) shows how fresh each table is and how
much storage it takes: an "Updated" date and a stale badge on each table card, a Volume
KPI summed over the tables the filters keep, and a History tab on the table page that
opens the data as it was at one snapshot (time travel, `query(snapshot_id=...)`).

The dataset port (`IDatasetPort`) could not answer any of it:

- `list_snapshots()` lists the snapshots of the whole catalog. A write to any table
  makes a new one, so it doesn't say which of them changed a given table.
- `namespace_version(namespace)` gives the last snapshot that changed a namespace, not
  a table, and no time.
- Nothing gave a size. `inlined_row_count` counts rows waiting in the catalog, which
  is a pressure signal, not storage.

DuckLake records all of it in its metadata catalog: `ducklake_snapshot_changes`
(`changes_made`, a list of `kind:<object>` per snapshot, already read by
`namespace_version`), `ducklake_table.begin_snapshot`, and the live
`ducklake_data_file` / `ducklake_delete_file` rows (`end_snapshot IS NULL`) with their
`file_size_bytes`.

The listing page (`GET /api/datasets/`) shows every table at once. A per-table call
for each figure would mean two calls per table, and each call is a NATS round trip
when the API reaches datasets through the engine.

## Decision

1. **Two port methods.** Both are abstract. Every adapter implements them or raises
   `NotImplementedError`.
   - `history(name, *, namespace="default") -> list[DatasetSnapshotInfo]`: the
     snapshots that created the table or changed its rows or schema, oldest first.
     Each one is a `snapshot_id` that `query` can time travel to. `DatasetNotFoundError`
     when the table doesn't exist.
   - `stats(*, namespace=None) -> list[DatasetStats]`, with
     `DatasetStats(name, namespace, updated_at: datetime | None, size_bytes: int)`:
     for every dataset (or one namespace's), the time of its last change and its size.
     This is one call for a whole listing. The table page gets its own figures from
     `stats(namespace=ns)`.

   We considered a per-table `size(name, *, namespace)`, the shape the issue suggested
   first, and did not keep it. The listing would still need N `size` calls plus N
   `history` calls for `updated_at`. With `stats`, it makes one call, which is a single
   metadata query on DuckLake. The port keeps two methods, not three.

2. **What counts as a change.** A change is a snapshot whose `changes_made` names the
   table's id with a kind that changes rows or schema, plus the table's
   `begin_snapshot`. (DuckLake names a created table by its quoted name, not its id, so
   `begin_snapshot` covers creation.) Maintenance that only rewrites files is left out:
   `inline_flush`, `rewrite_delete`, `merge_adjacent` and `compacted_table`
   (`MAINTENANCE_CHANGES` in the adapter). Otherwise the daily compaction job would make
   every table look fresh, and the stale rule (last change older than 2× the job's
   schedule interval) could never fire. The list names what to leave out, not what to
   keep, so a data-changing kind added by a later DuckLake version still counts.

   History belongs to the current table (`ducklake_table` with `end_snapshot IS NULL`).
   A table that is dropped and then created again under the same name starts a new
   history. Times come from `<catalog>.snapshots()`, as in `list_snapshots`, because
   `ducklake_snapshot.snapshot_time` is text on a SQLite catalog. An expired snapshot is
   not in that list: it leaves the history, and `updated_at` is `None` when the last
   change has expired.

3. **What size counts.** `size_bytes` is the sum of `file_size_bytes` of the table's
   live data files and the live delete files on them. That is the stored (compressed)
   size. A delete file counts only while its data file is live: when a replace ends a
   data file, DuckLake (with the pinned duckdb 1.5.5) leaves the delete file on it
   open. It leaves out:
   - **rows inlined in the catalog** (DuckLake data inlining, `data_inlining_row_limit`,
     1000 rows a write by default). They are in no file, so a small table can be
     0 bytes until it is flushed. The Volume KPI says so in a hint.
   - files kept only for time travel or waiting for cleanup.

4. **Authorization.** There are two new actions in the dataset IAM catalog:
   - `History` (read, on `dataset/<ns>/<name>`, subject `abi.svc.dataset.v1.history`),
     checked like `Describe`.
   - `Stats` (list, on each `dataset/<ns>/<name>`, subject `abi.svc.dataset.v1.stats`):
     the service keeps the stats of the datasets the caller may list, as `list` does,
     and never fails for that.

   Level-based policies grant them like the other read and list actions.

5. **Wire.** `HistoryRequest/Response` and `StatsRequest/Response` (plus `DatasetStats`
   and `DatasetStatsList`) are added to `naas_abi_proto/dataset/v1/dataset.proto`, with
   `oneof result` like every other dataset response. `StatsRequest.namespace` is
   `optional`, as in `ListRequest`. An unset `updated_at` means `None`. The NATS primary
   serves both, the core NATS client calls them, and the SDK client, catalog and
   service proxy are regenerated (`make generate` in `libs/naas-abi-proto`, then
   `tools/generate_services.py` in `libs/naas-abi-sdk`).

6. **Nexus.** `GET /api/datasets/` adds `updated_at` and `size_bytes` per table on a
   best-effort basis. If `stats` raises, including `NotImplementedError`, both are
   `null` and the list still answers. `GET /api/datasets/{namespace}/{name}/history`
   returns `{snapshots: [{snapshot_id, created_at}]}` with the same checks as describe.
   Preview and query already took `snapshot_id`.

## Consequences

- The listing costs one more call, whatever the number of tables. On DuckLake it is a
  scan of `ducklake_snapshot_changes`, which grows with the number of snapshots until
  they expire (`snapshot_retention_days`).
- `updated_at` is the last change to the data, not the last write attempt. A write that
  changed nothing (an empty append) makes no snapshot and doesn't count. Compaction
  doesn't count either.
- The volume understates tables whose rows are still inlined. It is a storage figure,
  not a row-size estimate.
- An adapter other than DuckLake must implement both methods or raise
  `NotImplementedError`. Nexus then shows "—".
- A peer running an older engine has no `history` or `stats` subject, so the call fails
  like any unknown subject. Nexus treats a failed `stats` as unknown values.
