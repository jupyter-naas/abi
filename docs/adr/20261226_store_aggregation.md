# Figures computed in the store (`aggregate`)

- **Status:** Accepted
- **Date:** 2026-12-26
- **Revised:** 2026-12-27 (#2325, #2326): the SQL stores group the rows themselves (point 2), and
  an `in` names more values (point 6).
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
2. **The SQL stores group, and one Python fold is the reference** (`fold` in
   `naas_abi_core/utils/aggregation.py`). One statement reads the fields the figures need, gives
   them SQL types, then groups them for each grouping; only the groups leave the database.
   - SQLite and PostgreSQL differ on booleans, numbers and dates, so the statement spells out what
     a group shares: 1 and 1.0 are one number, `true` is not it, and what is not a scalar is null.
     A contract test compares both stores to `fold` over every kind of value.
   - Quantiles are `percentile_disc` on PostgreSQL. SQLite returns the group's numbers and Python
     ranks them: ranking them in a window was slower.
   - A store without its own `aggregate` (the per-actor SQLite log) gets one from the activity log
     port, which folds `query_across`.
   - The first version folded every row in Python in the process that holds the store. Folds in one
     process wait for each other: four summaries at once took about 8 s each on PostgreSQL.
3. **On SQLite, a range of dates is read without calling Python per row.** The field's sort index
   has a collation written in Python, and each call waits for the interpreter: next to one busy
   thread, a read of 1 s took over a minute. The equality index the field already has orders dates
   the same way and holds plain text, so the query names it (`INDEXED BY`). No index is added.
4. **On the wire,** `abi.svc.document.v1.aggregate` and `abi.svc.activity_log.v1.aggregate`, with the
   messages of `common/v1/aggregation.proto`. The change is additive.
5. **Authorization is that of reading.** `document` checks `Find` on the collection;
   `activity_log` checks `QueryStream` on each actor, and leaves the others out of every figure.
6. **In `aggregate`, an `in` names up to 10,000 values** (`MAX_AGGREGATE_IN_VALUES`), 500 elsewhere. A
   caller refused some of a larger install's actors is read with one filter. Summing lots of 500
   actors would not do: quantiles do not merge, and a `limit` takes the first records of all lots.
   Both stores test an `in` as one list. An `or` per value took 8 s for 500 actors on PostgreSQL.

## Consequences

- A summary of 100,000 requests takes 1.2 to 1.8 s in the store, on SQLite and on PostgreSQL. Four at
  once take 1.5 to 2.3 s each on PostgreSQL (5.7 to 7.7 s when Python folded the rows) and 2.5 to
  3.0 s on SQLite (5.0 to 5.7 s), with the same figures. Alone, SQLite was a little faster with
  the fold (1.0 s).
- For 600 named actors out of 700: 1.0 to 1.1 s on PostgreSQL (6 to 7 s when the events were read)
  and 0.8 to 1.1 s on SQLite (4.3 to 4.6 s).
- **Custom document adapters** must implement `aggregate`: the runtime protocol check at boot refuses
  one without it. Custom activity log adapters inherit the default.
- **Upgrade order:** the engine must know `aggregate` before a Nexus API that calls it. Until then the
  summary answers 503; the list of requests is not affected.
- The figures still cost a read of the frame: they are not kept. A log several times larger can pass
  the deadline again. The page then says so and offers a shorter frame.
- More than 10,000 named actors do not fit one filter: their events are read and folded in the
  activity log.
- Lists (`find`) still read the sort index, with its Python collation. Moving them to the equality
  index would change the paging of every collection, and is left for a change of its own.
- Not chosen: counters updated at each write (a migration, and a second truth to keep right), and a
  longer deadline (the same work, waited for longer).
