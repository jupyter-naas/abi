# A batch of document writes in one transaction (`put_batch`)

- **Status:** Accepted
- **Date:** 2026-12-07
- **Relates to:** epic #1794 (the Nexus API beyond one process), #1847. Follows
  [20261207_activity_log_batches.md](20261207_activity_log_batches.md) (#1817).

## Context

Since #1817 the API sends the HTTP activity log to the engine in batches of up to 200 events
(`record_many`). The engine still stored them one event at a time:
- each event was a `DocumentService.put`: one NATS request from the engine to its own document
  primary, and one PostgreSQL transaction;
- each actor document's `newest_seq` then moved once per actor and batch.

In the 150-user load of #1797, `DocumentService.put` became the engine's largest cost (23 % of
py-spy samples, psycopg 31 %). After a load, the backlog drained for minutes.

The Document Service made one document the unit of atomicity, with no multi-document
transactions. A batch of events plus its actor documents cannot be stored atomically with `put`
alone.

## Decision

1. **The document port gets `put_batch(namespace, writes)`.**
   - `writes` is a list of `DocumentWrite(collection, id, data, if_version)`, each a `put` with
     the same `if_version` rules, across the namespace's collections.
   - They are applied in order, in one transaction. The first write that fails rolls them all
     back and is raised: `VersionConflict`, `UniqueViolation`, a refused value, a missing
     collection.
   - It returns each write's new version. At most 1,000 writes.
   - It is not an interactive transaction: nothing is read inside it. A caller reads first and
     guards its writes with `if_version`.
2. **Every adapter implements it.**
   - SQLite and PostgreSQL share it (`document_sql.py`). A run of create-only writes to one
     collection is one multi-row `INSERT ... ON CONFLICT DO NOTHING`. PostgreSQL pipelines the
     batch's statements: one round trip to the server.
   - Over NATS it is one request, `abi.svc.document.v1.put_batch` (`PutBatchRequest`), whose
     reply holds only the versions. Past the broker limit it overflows like any RPC.
3. **It is authorized as that many `put`.** `Put` is checked on each document, in one IAM filter.
   The first document refused fails the batch with its outcome, before anything is written. The
   `Put` action covers the new subject.
4. **The activity log stores a batch in one `put_batch`.**
   - The events come first, each actor's at its next seqs (actors in sorted order). Then each
     actor document is moved by compare-and-set (create-only for a new actor).
   - On a conflict nothing is stored. The adapter reads the batch's actors again by key and
     retries.
   - A batch past 1,000 writes or about 1 MiB of events is cut into several `put_batch`, one
     after the other.

## Consequences

- **Cost:** a batch costs O(1) round trips and transactions, not O(N).
  - The local benchmark: 1,000 HTTP events, 20 actors, batches of 200, PostgreSQL 17.
  - Before, one put per event: about 100 events/s in process, 70/s over NATS.
  - After: about 7,700 events/s in process, about 2,000/s over NATS.
  - A batch of 200 over 150 actors takes about 45 ms at the store, flat from 50k to 300k events
    in the table.
- **The activity log keeps its semantics.** Each actor's events are numbered 1..n without gaps,
  in the batch's order, and create-only. Readers paging by `seq` miss nothing, since a batch
  becomes visible at once. The actor document no longer lags behind a batch (it still can behind
  an engine of an earlier version).
- **A failed batch stores nothing.** Before, it could store a prefix. The activity log still
  drops an event the store would refuse and keeps the others: it checks values first, as the
  store does.
- **Custom adapters:** a custom document adapter must implement `put_batch`. The runtime
  protocol check at boot refuses one without it.
- **Upgrade order:** the engine serving documents must know `put_batch` before an engine or SDK
  client calls it. Every Document Service caller of the activity log runs in the serving engine,
  so one engine release carries both.
- **Not addressed:**
  - Every update in `abi_documents` is a non-HOT update. Expression indexes and the GIN index
    read `data`.
  - The activity log's query has no `(actor_id, seq)` index. It reads the `seq` index and
    filters by actor, which is slow for an actor with few events in a large table.
  - See #1847's PR for the measurements.
