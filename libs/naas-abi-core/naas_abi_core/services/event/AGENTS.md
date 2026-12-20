# Event Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/event/`. Canonical reference for agents. Also see `README.md` for tutorials.

## Purpose

Durable, typed event log with live pub/sub fanout. Two independent paths:

- **Log** — every published event is persisted append-only (replayable forever).
- **Bus** — same event broadcast on the bus for live subscribers.

Subscribers do **not** automatically replay history; for catch-up use `query` / `query_for_consumer`.

## Files

```
event/
├── EventPort.py            # IEventAdapter, IEventService, StoredEvent, exceptions
├── EventService.py         # main service
├── iam_catalog.py          # the event:* actions and resource types
├── EventFactory.py         # EventSQLite_find_storage
├── EventCodec.py           # to_event_dict / serialize / from_event_dict / deserialize
├── EventFilter.py          # build_where (SQL pushdown) + matches (in-memory eval)
├── benchmark.py + BENCHMARK.md
├── README.md               # user guide (publishing, subscribing, filter DSL)
├── adapters/event_stream_codec.py   # StoredEvent <-> protobuf, stream frames
├── adapters/secondary/
│   ├── EventSQLiteAdapter.py
│   ├── EventPostgreSQLAdapter.py    # shared by every engine
│   └── EventPostgreSQLArchive.py    # hourly job: events older than 7 days -> Dataset Service
├── tests/event__secondary_adapter__generic_test.py   # contracts: every adapter, every store
├── tests/event_authorization_test.py   # IAM: in process and over NATS
└── ontologies/
    ├── modules/EventOntology.{ttl,py}    # RDFEntity, Process, LogProcess (canonical bases)
    └── classes/                          # auto-generated event classes
```

## Port (`EventPort.py`)

### `IEventAdapter` (secondary)

```python
append(event_id, event_type, timestamp, payload: bytes) -> StoredEvent
query(event_type, since_seq, until_seq,
      since_timestamp, until_timestamp,
      json_filter, limit, newest_first, search) -> list[StoredEvent]
query_stream(...same arguments...)   # context manager -> Iterator[StoredEvent]
max_seq(event_type=None) -> int
get_cursor(consumer_id, event_type) -> int
set_cursor(consumer_id, event_type, last_seq) -> None
query_for_consumer(consumer_id, event_type, limit) -> list[StoredEvent]   # atomic cursor advance
list_event_types() -> list[EventTypeSummary]   # type IRI, count, last_seq, last_timestamp
```

## Service API (`EventService.py`)

```python
publish(event) -> StoredEvent
# event must be an instance of a LogProcess subclass; otherwise InvalidEventError.

query(event_class=None, since_seq=None, until_seq=None,
      since_timestamp=None, until_timestamp=None,
      filter=None, limit=None) -> list[Any]

query_stream(event_class=None, ...same as query...)   # with ... as events
query_stored_stream(event_type=None, ...same as query_stored...)
# Read as the caller iterates; events appended after the block opened are
# not included. Over NATS, one transfer stream instead of paged RPCs.

iter_query(event_class, since_seq=None, since_timestamp=None,
           until_timestamp=None, filter=None, limit=None,
           batch_size=500) -> Iterator[Any]
# Snapshot semantics: max seq captured at first call — no leak-in of later appends.

query_for_consumer(consumer_id, event_class, limit=None) -> list[Any]
iter_query_for_consumer(consumer_id, event_class, limit=None, batch_size=500) -> Iterator[Any]
# Atomically advance the consumer cursor per batch.
seek_consumer_to_end(consumer_id, event_class) -> dict  # jump cursor to max seq

subscribe(event_class, callback, filter=None) -> Thread
# Live-only fanout. Each subscriber is independent. Filter evaluated in-memory.

# Raw access by type IRI (admin views, tools without the event classes):
event_types() -> list[EventTypeSummary]
query_stored(event_type=None, since_seq=None, until_seq=None, limit=None,
             newest_first=False, search=None, *, since_timestamp=None,
             until_timestamp=None, filter=None) -> list[StoredEvent]
get_stored(seq) -> StoredEvent          # EventNotFoundError if absent

# Stored-level operations a remote EventService asks of this log (the NATS
# endpoints). None broadcasts: the remote publisher already did.
append_stored(event_id, event_type, timestamp, payload) -> StoredEvent
max_seq(event_type=None) -> int
get_cursor(consumer_id, event_type) -> int
set_cursor(consumer_id, event_type, last_seq) -> None
query_stored_for_consumer(consumer_id, event_type, limit=None, filter=None)
```

`publish` stamps `actor_user_id`, `actor_container` and `triggered_via` from
the call's `CallContext` (`engine/call_context.py`): the call's user, the
container the call is made in (its name, `CallContext.container`) and how it
started, unless the event sets its own. Events recorded before container paths
keep their `actor_workspace_id`: the field stays on `LogProcess` so they still
read, and nothing writes it. `context.py`'s `event_actor_user_id`,
`event_actor_container` and `event_triggered_via` (and
`agent_user_id`/`agent_container`, the same objects) are views of that
context with a ContextVar-like `get`/`set`/`reset`; setting the user sets
`on_behalf_of`. The one exception is `event_author_id`, a plain ContextVar the
terminal sets (`bind_local_identity`, from the git author): it labels the events
of a call that acts for no user and is never part of `CallContext`.

Decision: attribution never bounds authorization. A terminal runs as `engine`
for nobody; had the git author been set as `on_behalf_of`, IAM would bound the
engine by that user, who holds nothing, and refuse every enforced read.

Consequences:

- `agent_user_id` is the same object as `event_actor_user_id`, so in `abi chat`
  and `abi run script` it is `None` with a git email, as it already was without
  one. Tools that guard on it (`slides_tools`, `documents_tools`,
  `sheets_tools`, `sheets_workbook_storage`, `nexus_admin_tools`) take their
  no-user path (an error, or no memo key) from the terminal.
- Readers of the actor outside `EventService` that want the terminal author
  read `event_actor_user_id.get() or event_author_id.get()` (Nexus identity
  events do).
- `event_author_id` is not in `CallContext`, so it does not travel over NATS:
  events published by remote modules or bus handlers on behalf of a terminal
  call do not name the git author.

### Actor and trace (#1864)

`publish` also stamps, unless the event sets its own:

- `actor_id` (`abi:actorId`): the call's IAM principal id, `call_subject()`:
  its user, else the service account that made the call (`api`, `engine`, a
  module); unset for an anonymous call. It is the activity log's `actor_id`,
  same name and same value, so an event and a request join on their actor.
  `actor_user_id` stays: the user, or the terminal's author label.
- `trace_id` (`abi:traceId`) and `span_id` (`abi:spanId`): the call's W3C trace
  (`engine/correlation.py`, `current_trace`): `CallContext.trace_id` when it
  is a trace id (Nexus sets it per HTTP request; a NATS request carries it in
  its `context` envelope), else the current OpenTelemetry span's (over NATS it
  continues the caller's `traceparent`). The span id only when the span is in
  that trace. A request's spans, its events and its activity-log row (its
  `trace_id` attribute) share the trace id.

Stamping happens where `publish` runs: in the caller's process for a remote
`EventService` (the payload travels stamped). Events appended by other means
(`append_stored`, the SDK) are not stamped. Events recorded before carry none of
the three fields and read as before (`None`).

The one actor form across the stores is the IAM principal id:

| Store | Field | Holds |
|---|---|---|
| `LogProcess` | `actor_id` | the principal id (#1864 on) |
| `LogProcess` | `actor_user_id` | the user's principal id; a terminal's author label (`email-sha256:…`) when there is no user |
| some event types | `user_id` | whom the event is about, read as the actor only on events with neither field above |
| activity log | `actor_id` | the principal id; logs written before IAM: `user:<id>` (the user `<id>`) and `anonymous` (now `api` with `anonymous: true`) |
| Nexus Access audit | `actor_id` of its `abi:AdminChange` events (#1866) | the administrator's id as a session names it (its principal id); rows copied from `audit_logs` without a user have an empty one |
| Live traffic | `caller` | the `sub` of the NATS token: the user of a delegation, else the calling account (`call_subject` of the served call) |

Readers take the first present of `actor_id`, `actor_user_id`, `user_id`
(Nexus `event_log.summary.ACTOR_KEYS`, the web's `eventActor`).

The Nexus System app (Data tab) browses the log read-only through these: event
types as folders, events newest first. The log is append-only by design.

## Authorization

`EventService` checks every operation with IAM when it is wired with it (an
owner); a facade over NATS is not, and the owner it calls checks, as the
request's verified caller. The catalog is `iam_catalog.py`, registered at boot;
the cross-cutting guard is described in
[`services/iam/AGENTS.md`](../iam/AGENTS.md) ("Enforcing in a domain service").

Resource types: `event_type/<class IRI>` (opaque id, placed by prefix) and
`cursor/<consumer>/<event type>` (path id, placed). Levels: `ListEventTypes`
list; `Query`, `QueryStream`, `MaxSeq`, `QueryForConsumer`, `GetCursor` read;
`Append`, `SetCursor` write. The NATS subject of an action is the operation
under `abi.svc.event.v1.` (`query`, `max_seq`, `append`, ...); a streamed read
uses the `transfer.*` subjects.

| Operation | Action | Resource |
|---|---|---|
| `publish`, `append_stored` | `event:Append` | `event_type/<class IRI>` |
| `query`, `query_stored`, `iter_query`, `get_stored`, `subscribe` | `event:Query` | the type; with no type, only the types the caller may Query |
| `query_stream`, `query_stored_stream` | `event:QueryStream` | as `Query` |
| `max_seq(type)` | `event:MaxSeq` | the type |
| `max_seq()` | `event:MaxSeq` | the newest seq of the types the caller may ask, 0 for none |
| `event_types()` | `event:ListEventTypes` | each type listed |
| `get_cursor`, `set_cursor` | `event:GetCursor`, `event:SetCursor` | `cursor/<consumer>/<type>` |
| `query_for_consumer`, `query_stored_for_consumer`, `iter_query_for_consumer` | `event:QueryForConsumer` | the type and the cursor |
| `seek_consumer_to_end` | `GetCursor`, `SetCursor`, `MaxSeq` | the cursor, the type |

- A type is placed by prefix (`iam:PutPlacement`); unplaced, it is platform-level.
- A caller who cannot see a type gets `EventNotFoundError` (`EVENT_NOT_FOUND`),
  as if it held no events; one who can see it but not perform the action gets
  `PermissionDeniedError` (`PERMISSION_DENIED`). `get_stored` of an invisible
  type's row and of a missing seq fail the same way.
- A read with no type filters per type (an "all" call is filtered per item). `limit` applies after
  filtering; a type first appended after the types were listed is left out.
- `subscribe` is checked once, when subscribing; live events are not checked one
  by one, but an event whose `_class_uri` is not the subscribed type is dropped.
- Live events (`evt.<type hash>`) are published by the engine only: `publish` and
  `append_stored` (a module's append over NATS) broadcast after the append. A
  module's connection subscribes to the live subject of a type only when its
  policy reads that type in every container (`broker.live_event_types`): a live
  subject carries every container's events of its type.
- Over NATS, a streamed read first pins its snapshot with `max_seq`, so it also
  needs `MaxSeq` (every role grants both).
- `emit(event)` is how a kernel service records its own audit event: stamped
  with the call's user, appended as the engine (the caller was authorized for
  the operation, not for the log), never raising. Kernel services emit through
  it, never through `publish`.

## Filter DSL

EventBridge-style: `eq`, `prefix`, `suffix`, `contains`, `in`, `gt`, `gte`, `lt`, `lte`. Supports JSON-path keys. See `EventFilter.py`. The SQLite adapter pushes filters down via `build_where`; the rest is evaluated in-process via `matches`.

## Event Ontology

- Generated by `onto2py` from `ontologies/modules/EventOntology.ttl`.
- Base hierarchy: `RDFEntity` → `Process` → `LogProcess` (canonical event base).
- Every publishable event must inherit `LogProcess` (via `owl:imports`).
- Event metadata carried at publish time:
  - `_class_uri` — IRI used as routing key + `event_type`.
  - `_property_uris` — field-name → predicate-IRI snapshot (frozen at publish).

## Available Adapters

| Adapter | Backend / Notes |
|---|---|
| `EventSQLiteAdapter` (`adapter: sqlite`, the default) | SQLite (WAL). Tables: `events(seq, id, event_type, timestamp, payload)`, `consumer_cursors(consumer_id, event_type, last_seq, updated_at)`. Writes (appends, cursors, `query_for_consumer`) go through one connection, one at a time; reads (`query`, `max_seq`, `list_event_types`, `get_cursor`) run on read-only connections of their own (at most 4), so a slow read never holds an append back. A read gives up after `read_timeout_seconds` (10 by default, `null`: never) with `EventQueryTimeoutError`. A `since_timestamp` also bounds `seq` (the window's first event, found on the timestamp index), so a read by `seq` stops at the window's start. An in-memory log reads through its one connection. |
| `EventPostgreSQLAdapter` (`adapter: postgresql`) | PostgreSQL, one schema (default `abi_event`). The same two tables, a `JSONB` copy of JSON payloads for `json_filter`, and a one-row `event_sequence` counter: appends are gapless, visible in `seq` order across engines, and numbers are never reused. Shared by every engine, so deploys can hand over without downtime. Keeps 7 days (`archive_after_days`); its `event_archive` job moves older events to the dataset `events_archive`. |

`EventPostgreSQLAdapter` filter semantics follow SQLite's, with two deliberate
differences: numeric ranges ignore values that are not numbers, and LIKE
wildcards in prefix, suffix and contains match literally.

### Archive (`EventPostgreSQLArchive.py`)

`EventArchiveJobs` runs hourly on the serving engine, in NATS mode. The adapter
offers it through `job_owners(services)`, which `Engine.job_owners()` collects
from service adapters. Each run:

1. deletes what an interrupted run archived but did not delete, using the
   archive's highest `seq`;
2. finds how far it may go: before the first event newer than the window, and
   below the cursor of every consumer that read within it;
3. moves batches into the dataset `events_archive` (namespace = the event
   schema, partitioned by month), each written as one snapshot before its rows
   are deleted.

Idle consumers are logged and left behind. Archived events are read with SQL on
the dataset.

## Factory (`EventFactory.py`)

```python
EventFactory.EventSQLite_find_storage(
    bus: BusService | None,
    subpath: str = "events.sqlite",
    needle: str = "storage",
) -> EventService

EventFactory.EventServicePostgreSQL(dsn, schema="abi_event", bus=None) -> EventService
```

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/event/EventService_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/event/tests/event_authorization_test.py --import-mode=importlib
uv run pytest libs/naas-abi-core/naas_abi_core/services/event/adapters/secondary/EventSQLiteAdapter_test.py
# PostgreSQL (EVENT_TEST_POSTGRES_DSN), with the activity log on PostgreSQL documents:
EVENT_TEST_POSTGRES_DSN=... DOCUMENT_TEST_POSTGRES_DSN=... make test-event-core
```

`tests/event__secondary_adapter__generic_test.py` holds two contracts.
`EventSecondaryAdapterContract` is what every adapter must pass (streamed
queries, filter errors); the NATS client runs it, so its run covers the transfer
path. `EventStorageContract` adds what every store must do: sequencing, filters,
search, cursors and type summaries. The SQLite and PostgreSQL adapters run it.

## Adding a new adapter

1. Implement `IEventAdapter` in `adapters/secondary/<Name>Adapter.py`. All five methods.
2. The payload is opaque bytes — preserve it exactly. JSON metadata (`_uri`, `_class_uri`, `_property_uris`) is handled by `EventCodec`.
3. Support the EventBridge-style filter DSL — at minimum via in-memory `matches`; pushdown to the backend if it has a query language.
4. `query_for_consumer` **must** advance the cursor atomically with the read.

## Adding a new event type

1. Define the class in the appropriate `ontologies/classes/.../<EventName>.py` module, inheriting from the canonical `LogProcess` (transitively).
2. Set `_class_uri` and `_property_uris` on the class.
3. Publish via `event_service.publish(<EventInstance>())`. **Do not** invent ad-hoc event types — they will be rejected with `InvalidEventError`.

## NATS RPC adapters

`adapters/primary/event__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/EventSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/event/v1/`.

The wire contract is the durable-log port's (`IEventAdapter`): a remote
`EventService` serializes, stamps and broadcasts its events on its side and
only stores them here. The primary still wraps the engine's `EventService` and
calls its stored-level operations, so every remote call reaches the domain
service; none of them broadcasts, so each event goes out once. Given a bare
`IEventAdapter` (tests), it serves it through an `EventService` of its own.

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container. The domain service then authorizes the call (see "Authorization").

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB; above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

A malformed filter raises `FilterError` (a `ValueError`) on every adapter: the
primary answers non-retryable `INVALID_FILTER`, and the client raises
`FilterError` again. A read that gave up (`EventQueryTimeoutError`) is
non-retryable `QUERY_TIMEOUT`, raised again as `EventQueryTimeoutError`, on a
unary query as on a stream: read again with narrower bounds.

### Streamed queries

`IEventAdapter.query_stream(...)` reads what `query` returns, as the caller
iterates, inside the `with`. The
highest `seq` (of `event_type` when given) is pinned when the block opens:
events appended while it is read are not included, so the stream always ends.
The port's default reads `STREAM_PAGE` (500) events at a time by keyset on
`seq` (`since_seq`, or `until_seq` for `newest_first`), honouring `limit`; the
SQLite adapter reads each page on a read connection, under its deadline. Over NATS the primary hosts
`transfer/v1` sessions on `abi.svc.event.v1.transfer` (operation `query`,
metadata a `QueryRequest`, frames `StoredEvents` batches of about 256 KiB built
in `adapters/event_stream_codec.py`); the core client pins `max_seq` before
opening and has no unary fallback. `query_for_consumer` is not streamed: its
cursor advances with the read, so a stream would commit before delivery;
`iter_query_for_consumer` keeps its batched calls.

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
