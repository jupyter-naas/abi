# The HTTP activity log, recorded in batches by the API's service account

- **Status:** Accepted
- **Date:** 2026-12-07
- **Relates to:** epic #1794 (the Nexus API beyond one process), S4 #1817 (PR #1823). The load
  that measured it: #1797. Siblings: #1818 (agents list), #1819 (IAM caches).

## Context

The 150-user load with the engine apart (#1797) is capped by the engine, not the API. About 41 %
of the engine's profile is the activity log:
- **On the API side:** each HTTP request held a thread for a NATS round trip to `record`.
- **On the engine side:** each request cost one authorization, one event document and one move of
  the actor's `newest_seq`, which is a hot row.

## Decision

1. **The middleware queues and a flusher sends.**
   - `HttpActivityLogMiddleware` works out each request's event and actor in the request's context,
     as before, then queues the event in a per-process `ActivityLogBatcher`.
   - A daemon thread sends the queue through `record_many`, as the `api` service account. It sends
     at 200 events, else every 2 s.
   - The queue holds at most 10 000 events. Past that, the oldest is dropped and counted, with a
     warning at most once a minute.
   - The queue is flushed at shutdown for up to 10 s.
2. **`record_many(events)` is a new call of the activity log.** It goes through the port, the
   service, every adapter, and the `record_many` subject over NATS.
   - Each event is stored under its own `actor_id`.
   - The caller needs `activity_log:Record` on `actor/<id>`, checked once per distinct actor in a
     batch.
   - A refused actor's events are dropped, the others kept.
   - `record` is unchanged: its actor is the call's.
3. **The document store keeps its guarantees.**
   - Each actor's events are stored create-only, one after the other.
   - `newest_seq` moves once per actor per batch.
   - Readers paging by `seq` still never miss an event.
4. **Every request is logged, whatever the caller's key.**
   - Before, a request made with a key whose scope excluded `activity_log:Record` left no event,
     because the event was recorded with the caller's own token.
   - Now `api` records it under the user. A restricted key cannot keep its requests out of the
     audit trail.
   - Accepted on 2026-12-07.

## Consequences

- **Faster requests:** a request no longer waits for the log, and no request thread is held by it.
  The engine gets one NATS round trip per batch. Authorizations and `newest_seq` moves shrink
  where a user's requests land in the same batch.
- **Delay:** a user sees their own requests in the log up to about 2 s later.
- **Possible losses:**
  - a crash loses what is still queued;
  - a failed batch is logged and dropped, not retried;
  - an overflow drops the oldest events and counts them.
- **Upgrade order:** the API and the engine must run the same version. An engine without
  `record_many` fails every batch, and there is no fallback to `record`, which would name the
  wrong actor.
- **Measurement:** the engine's share of the activity log has to be measured again at 150 users
  (#1797).
- **Storage in one transaction (#1847):**
  - Measured in #1797: the engine still stored a batch one event at a time, with one
    `DocumentService.put` per event over NATS and one transaction each. That was the engine's
    largest cost.
  - A batch is now one `put_batch` of the Document Service: one call and one transaction, with
    the events first, then each actor's `newest_seq`, or nothing on a conflict. See
    [20261207_document_put_batch.md](20261207_document_put_batch.md).
  - Point 3 above still holds, with one change: the actor document no longer lags behind a batch.
- **Shutdown bound:**
  - A graceful stop of an API process flushes its queue for up to 10 s, after uvicorn has
    finished its requests.
  - What is still queued after that, or after a batch fails while closing, is dropped. It is
    counted and logged as one warning ("N activity log events dropped").
  - A process killed before then (SIGKILL, a container stop grace period shorter than the
    requests plus 10 s) loses its queue without a log. That is at most 10,000 events per process,
    usually under 2 s of requests.
  - With one transaction per batch, a full queue (50 batches) takes the engine a few seconds, so
    it fits within the 10 s.
