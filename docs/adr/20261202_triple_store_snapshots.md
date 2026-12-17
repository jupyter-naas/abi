# Triple store snapshots to object storage, and their restore

- **Status:** Accepted
- **Date:** 2026-12-02
- **Issue:** #1738 (epic #1714)

## Context

The triple store is the source of truth for every graph: the workspaces' graphs,
the ontologies, and the system graphs (`…/graph/schema`, `…/graph/nexus`).
Nothing in Nexus backed it up:

- a damaged named graph could not be restored;
- the store could not be rebuilt or moved to another adapter (Fuseki/TDB2 →
  Oxigraph, for example).

The port already streams one graph's triples (`export(graph_name)`). It writes
them back with `insert`, and clears one graph with `clear_graph`.

## Decision

1. **A domain service in core, over ports only.** `TripleStoreSnapshotService`
   (`naas_abi_core/services/triple_store_snapshot/`) depends on:
   - `ITripleStoreService`: `list_graphs`, `export`, `insert`, `clear_graph`,
     `create_graph`;
   - `IObjectStorageDomain`: the files and the manifest;
   - a small `ISnapshotCodec` port. N-Quads, gzip-compressed, is its one adapter
     today (`SnapshotCodecNQuadsGzip`).

   It never sees a triple store or object storage adapter, so it works unchanged
   over each of them. The engine builds it when it has loaded both services and
   `services.triple_store.snapshots.enabled` is on (`IEngine.Services.triple_store_snapshot`).
   Modules that declare both services reach it through `EngineProxy`.

2. **Layout.** A snapshot is `triple_store/snapshots/<UTC timestamp>/`:
   - one `<slug>-<sha256(IRI)[:16]>.nq.gz` per named graph, system graphs
     included;
   - a `manifest.json` that lists each graph's IRI, file, triple count, sha256
     and size, with the snapshot's timestamps, codec and version (`1`).

   The manifest is written first as `running`, then rewritten last as `complete`,
   or as `failed` with the error. A folder without one is `incomplete`. Only a
   `complete` snapshot is restored. The store's default (unnamed) graph is not
   included.

3. **Streaming.** No step holds a whole graph in memory:
   - **Snapshot:** a graph is encoded from `export` into a spooled temporary file
     (memory up to 8 MiB, disk beyond). It is hashed on the way and uploaded with
     `put_object_stream`.
   - **Restore:** the file is read with `get_object_stream`, parsed line by line,
     and inserted in batches (`batch_size`, 10,000 by default).

4. **Blank nodes.** A store gives fresh blank nodes to each insert. In SPARQL
   `INSERT DATA` and in a bulk load, a label is scoped to its request. So a restore
   keeps the triples that hold a blank node aside. It groups them by the blank
   nodes they share (union-find), and inserts each group whole in one batch, after
   the other triples. The cost is memory in proportion to a graph's triples that
   hold a blank node. Their identity is kept: OWL restrictions and RDF lists come
   back as they were.

5. **Restore = clear, then reload.** Before anything changes, every file to
   load is checked against its sha256 and size. Then, for each graph:
   1. it is cleared, or created when the store no longer has it;
   2. it is reloaded through `insert`;
   3. its count is checked against the manifest.

   A restore can target one graph, or every graph of the snapshot. Graphs that
   the snapshot does not hold are left as they are. A restore never drops a
   graph.

6. **What cannot be done is said up front.** `ITripleStorePort.supports_graph_management`
   (default `True`) is `False` on the filesystem and object storage adapters,
   which keep no graph names (their graph methods raise `NotImplementedError`).
   Taking a snapshot or planning a restore on such a store raises
   `SnapshotsUnsupported`, a `NotImplementedError`. The API answers it with 501
   before any job starts.

7. **Long runs are Orchestrations jobs.** A kernel job owner,
   `naas_abi_core.triple_store_snapshots`, hosts two jobs:
   - `triple_store_snapshot` runs on `schedule` (6-field cron, daily at 01:00
     UTC by default) or on demand. It then keeps the `retention` newest complete
     snapshots.
   - `triple_store_restore` has no trigger.

   Its schedule, retention, prefix and batch size are under
   `services.triple_store.snapshots`. They run as the engine, like the other
   kernel jobs. The job re-checks a restore's payload (`confirm` equal to the
   snapshot id, exactly one of `graph` and `all`), because Run now sends any
   payload.

8. **Retention.** Retention keeps the N newest complete snapshots. It deletes
   every older snapshot, failed and unfinished ones included. A newer unfinished
   snapshot is a run in progress, so retention leaves it alone. Each manifest is
   deleted last, so a half-deleted snapshot is never `complete`.

9. **Primary adapters.** The Nexus routes `/api/graph/admin/snapshots`
   (`require_superadmin`) list snapshots, take one now, and restore one. They
   check what can be checked before anything changes:
   - the snapshot exists (404);
   - it is complete (409);
   - it holds the graph (404);
   - `confirm` (400);
   - the store can clear one graph (501).

   Then they start the job through the jobs admin, which audits it, and answer
   202 with the run id. Without a snapshot service or a job host they answer 503.
   The web is Platform Settings › Knowledge graph › Snapshots. Restoring one
   graph asks for the snapshot id to be typed. Restoring everything asks twice:
   first what is replaced, then the snapshot id.

## Consequences

- Any store with named graphs can be snapshotted and restored. A snapshot taken
  on one adapter restores on another. The files are plain N-Quads that any RDF
  tool reads, so a snapshot can also be loaded by hand.
- The triple store stays the only source of truth. No triple table is added in
  Postgres (S6 adds a derived read model).
- IAM placements, shares and Nexus graph records are not triples, so they are
  not in a snapshot. A graph that was dropped comes back on the platform, and
  its placement and shares have to be given again.
- A restore goes through the store's `insert`, so its limits apply. The Oxigraph
  HTTP adapter skips triples with blank nodes on insert, and refuses more than
  100,000 triples into a named graph in one call. The default batch stays below
  that. Its blank-node handling is a follow-up of that adapter, not of
  snapshots.
- Restoring the schema or Nexus graph replaces it as a whole. A module that loads
  its ontology at start may need a restart to write its bookkeeping again.
- Snapshots need NATS jobs. Without NATS (`abi dev up --without-nats`), the routes
  answer 503. The service can still be called from Python.
