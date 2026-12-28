# Triple Store Snapshot Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/triple_store_snapshot/`. Decision: `docs/adr/20261202_triple_store_snapshots.md`.

## Purpose

This service snapshots every named graph of the triple store (system graphs included; not the graphs about one person, `graph/platform/user/<id>`, which that person alone may read and Nexus writes again) to object storage. It lists snapshots, restores one graph or all of them, and applies retention. It is a domain over ports only, so it works unchanged over every triple store adapter that keeps named graphs and over every object storage adapter.

## Files

| File | Role |
|---|---|
| `TripleStoreSnapshotPorts.py` | `ISnapshotCodec` port, `SnapshotManifest` / `SnapshotGraph` / `SnapshotSummary` / `RestoreResult`, statuses, `Exceptions` |
| `TripleStoreSnapshotService.py` | The domain: `take_snapshot`, `list_snapshots`, `get_manifest`, `plan_restore`, `restore`, `apply_retention`, `delete_snapshot` |
| `TripleStoreSnapshotJobs.py` | Primary adapter: kernel Orchestrations jobs `triple_store_snapshot` (scheduled) and `triple_store_restore` |
| `adapters/secondary/SnapshotCodecNQuadsGzip.py` | The codec: one gzip N-Quads file per graph, streamed both ways |

## Port and dependencies

- `ITripleStoreService`: the service calls `list_graphs`, `export`, `insert`, `clear_graph` and `create_graph`. It also reads `supports_graph_management` (`False` on the filesystem and object storage adapters).
- `IObjectStorageDomain`: the service calls `put_object(_stream)`, `get_object(_stream)`, `list_objects(_recursive)` and `delete_object`.
- `ISnapshotCodec`: `name`, `extension`, `write(graph, triples, sink) -> count`, `read(source) -> Iterator[Triple]`. Blank nodes keep their identity within one file.

## Layout and statuses

`<prefix>/<id>/` (`prefix` defaults to `triple_store/snapshots`; `id` is `YYYYMMDDTHHMMSSZ`, with a `-N` suffix on a clash) holds one `<slug>-<hash>.nq.gz` per graph and `manifest.json`. The manifest goes through these statuses:

- `running`, when it is first written;
- `complete` or `failed`, when it is written last;
- a folder without a manifest is listed as `incomplete`.

Only a `complete` snapshot restores.

## Rules

- **Streaming.** No graph is ever held whole. Export goes into a spooled temporary file, then `put_object_stream`. A restore reads with `get_object_stream` and inserts in batches of `batch_size`. Triples with blank nodes are grouped by the blank nodes they share, and each group is inserted whole in one batch, because a store gives fresh blank nodes to each insert.
- **Restore.** Every file is checked against its checksum first (`ChecksumMismatch`, nothing changed). Then each graph is cleared (or created), reloaded, and its count checked (`SnapshotCorrupted`). Graphs not in the snapshot are left alone.
- **Unsupported stores.** `take_snapshot` and `plan_restore` raise `SnapshotsUnsupported` (a `NotImplementedError`) when the store cannot manage one named graph. Nexus maps it to 501.
- **One run at a time.** A process runs one snapshot or restore at a time (`SnapshotInProgress`). The jobs also run one at a time (`max_concurrency` 1).

## Factory and configuration

`services.triple_store.snapshots` (`TripleStoreSnapshotsConfiguration`) has these keys:

- `enabled`;
- `schedule` (6-field cron, `null` for manual only);
- `time_zone`;
- `retention`;
- `prefix`;
- `batch_size`.

`EngineServiceLoader` builds the service when the triple store and object storage are loaded, and exposes it as `IEngine.Services.triple_store_snapshot` (and `EngineProxy.services.triple_store_snapshot` for modules that declare both). `Engine.job_owners` hosts `TripleStoreSnapshotJobs` under `naas_abi_core.triple_store_snapshots` in NATS mode.

## Nexus

The routes are `/api/graph/admin/snapshots` (platform admins): `GET`, `POST`, and `POST /{id}/restore`, in `apps/nexus/apps/api/app/services/graph/adapters/primary/graph__primary_adapter__snapshots.py`. The web is `WEB/src/app/settings/system/data/services/knowledge-graph-snapshots.tsx`.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/triple_store_snapshot/
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/graph/graph_snapshots_test.py
```
