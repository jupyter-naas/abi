# Figures computed in the store (`aggregate`)

- **Status:** Accepted
- **Date:** 2026-12-26
- **Relates to:** #2312. Follows [20261207_activity_log_batches.md](20261207_activity_log_batches.md)
  and [20261207_document_put_batch.md](20261207_document_put_batch.md).

## Context

Settings > Activity > Requests shows a frame's requests, error rate, p95, timeline and actors. The
Nexus API summed them itself: it streamed every request of the frame out of the activity log. Each
event crossed NATS twice (document service to activity log, activity log to API) as a full
document, to have four of its fields read. On a log of 100,000 requests in 24 hours the page
answered 503, `DEADLINE_EXCEEDED`.

Reading pages from the index fixed the slowest part (a page sorted the whole collection), but the
summary still took 29 s for 24 hours on a development stack, with a 10 s deadline per call. Two
reads at once took longer.

## Decision

1. **The document port gets `aggregate(namespace, collection, where, groupings, order_by, limit)`,**
   and the activity log port `aggregate(groupings, query, actors)`, over what `query_across` would
   stream.
   - A `Grouping` is generic: the fields the records share (`by`), counted, with optionally the
     newest date of a field and a nearest-rank quantile of another. A date can be grouped by steps.
     A path reaches inside objects (`("attributes", "status_code")`).
   - Neither service learns what a request is. Status classes, error rates and the ranking of actors
     stay in Nexus.
   - With `limit`, the first records in order are summed, and `truncated` says there were more.
2. **One fold, in Python, for every store** (`naas_abi_core/utils/aggregation.py`). The SQL stores
   read only the fields the figures need, and fold them in the process that holds the store. SQL
   quantiles, booleans and dates differ between SQLite and PostgreSQL; one fold gives the same
   figures everywhere. A store without its own `aggregate` (the per-actor SQLite log) gets one from
   the activity log port, which folds `query_across`.
3. **On SQLite, a range of dates is read without calling Python per row.** The field's sort index
   has a collation written in Python, and each call waits for the interpreter: next to one busy
   thread, a read of 1 s took over a minute. The equality index the field already has orders dates
   the same way and holds plain text, so the query names it (`INDEXED BY`). No index is added.
4. **On the wire,** `abi.svc.document.v1.aggregate` and `abi.svc.activity_log.v1.aggregate`, with the
   messages of `common/v1/aggregation.proto`. The change is additive.
5. **Authorization is that of reading.** `document` checks `Find` on the collection;
   `activity_log` checks `QueryStream` on each actor, and leaves the others out of every figure.

## Consequences

- A summary of 100,000 requests: 1.0 s in the store (5.6 s when the events are read), 1.1 to 1.4 s through the API on a
  development stack (29 s before), with the same figures.
- **Custom document adapters** must implement `aggregate`: the runtime protocol check at boot refuses
  one without it. Custom activity log adapters inherit the default.
- **Upgrade order:** the engine must know `aggregate` before a Nexus API that calls it. Until then the
  summary answers 503; the list of requests is not affected.
- Folds in one process wait for each other. Alone, a summary of 100,000 requests takes 2.1 to 2.3 s on
  PostgreSQL; four at once take about 8 s each, for a 10 s deadline.
- The figures still cost a read of the frame: they are not kept. A log several times larger can pass
  the deadline again. The page then says so and offers a shorter frame.
- More than 500 named actors (a caller refused some of a larger install's) do not fit one filter:
  their events are read and folded in the activity log, as slowly as before.
- Lists (`find`) still read the sort index, with its Python collation. Moving them to the equality
  index would change the paging of every collection, and is left for a change of its own.
- Not chosen: counters updated at each write (a migration, and a second truth to keep right), and a
  longer deadline (the same work, waited for longer).
