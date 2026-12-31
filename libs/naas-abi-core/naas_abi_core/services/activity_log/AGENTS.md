# Activity Log Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/activity_log/`. Canonical reference for agents.

## Purpose

Thin domain wrapper that records `ActivityEvent`s per actor and supports filtered replay. **Recording failures are swallowed and logged** — activity logging must never break the call site that produced the event.

## Files

```
activity_log/
├── ActivityLogFactory.py
├── ActivityLogPort.py             # IActivityLogAdapter, IActivityLogDomain, DTOs
├── ActivityLogService.py          # public service
├── iam_catalog.py                 # the activity_log:* actions
├── adapters/activity_log_stream_codec.py   # event <-> protobuf, stream frames
├── adapters/secondary/
│   ├── ActivityLogDocumentAdapter.py   # default: the engine's Document Service
│   ├── ActivityLogSqliteAdapter.py
│   └── ActivityLogSqliteCopy.py        # job: copy SQLite logs into documents
└── tests/
    ├── activity_log__secondary_adapter__generic_test.py   # generic contract tests
    └── activity_log_authorization_test.py                 # IAM: in process and over NATS
```

## Port (`ActivityLogPort.py`)

Paging: events read back carry `seq` (store-assigned, increasing per actor;
ignored on `record`). `ActivityLogQuery(newest_first=True, before_seq=...,
after_seq=...)` pages with it: the last `seq` of a page is the next cursor. The
Nexus System app (Data tab) browses actors and their events read-only this way.

```python
class IActivityLogAdapter:
    def record(event: ActivityEvent) -> None
    def record_many(events: list[ActivityEvent]) -> None   # a batch, in order
    def query(actor_id: str, query: ActivityLogQuery | None = None) -> list[ActivityEvent]
    def query_stream(actor_id, query=None)  # context manager -> Iterator[ActivityEvent]
    def query_across(query=None, actors=None)  # every actor, by time (default: actors read in turn)
    def aggregate(groupings, query=None, actors=None) -> Aggregation  # figures (default: query_across, folded)
    def list_actors() -> list[str]
    def shutdown() -> None

class IActivityLogDomain:    # same surface
    ...
```

## Service API (`ActivityLogService.py`)

```python
record(event)                            # swallows exceptions, logs warning
record_checked(event) -> bool            # the same, and whether it was written
record_many(events)                      # a batch, each event under its own actor
query(actor_id, query=None) -> list[ActivityEvent]
query_stream(actor_id, query=None)       # with ... as events: same filters, lazily
query_across(query=None, actors=None)    # with ... as events: every actor, by time
aggregate(groupings, query=None, actors=None)   # the figures of those events
list_actors() -> list[str]
shutdown()                               # close adapter resources
```

### Batches

`record_many(events)` stores a batch in order: each actor's events get
increasing `seq` in the batch's order, as if recorded one by one. An event the
store refuses keeps no other out (the adapter raises the first error once the
others are stored); the service, like `record`, never raises. Over NATS it is
one request (`record_many`, a `RecordManyRequest`). The document adapter
stores the batch in one `put_batch` of the Document Service (#1847): one call
(one NATS request from an engine whose Document Service is remote) and one
transaction, which creates each actor's events at its next seqs, then moves
each actor document's `newest_seq` once by compare-and-set; a batch past
1,000 writes or about 1 MiB of events is cut into several, one after the
other. The SQLite adapter writes each actor's events in one transaction.

Nexus records its `http.request` events this way: its middleware queues each
event in the process (`ActivityLogBatcher`, bounded, the oldest dropped and
counted when full) and a flusher thread sends batches as `api` (at most 200
events, else every 2 s), so no request waits for the log.

### Streamed queries

`query_stream(actor_id, query)` reads what `query` returns, as the caller
iterates, inside the `with`. The
snapshot is pinned when the block opens (bounded below the actor's newest
`seq`), so events recorded while it is read are not included and the stream
always ends. The port's default (`paged_events`) reads `STREAM_PAGE` (500)
events at a time by keyset on `seq` (`after_seq`, or `before_seq` for
`newest_first`), honouring `limit`, and holds no lock between pages, so
`record` is never blocked by a reader. Over NATS the primary hosts `transfer/v1`
sessions on `abi.svc.activity_log.v1.transfer` (operation `query`, metadata a
`QueryRequest`, frames `ActivityEvents` batches of about 256 KiB built in
`adapters/activity_log_stream_codec.py`); the core client and the SDK facade
pin the snapshot before opening and have no unary fallback.

### Across actors

`query_across(query, actors)` reads the events of every actor (or of `actors`)
in one stream ordered by `timestamp`, then actor, then `seq` (newest first with
`newest_first`), inside the `with`; `limit` bounds the whole stream. It pages by
time (`since` / `until`): `before_seq` and `after_seq`, one actor's cursor, are
refused. The port's default reads each actor's `query_stream` in turn, one
open at a time (a remote store bounds the transfer sessions a caller holds:
a quarter of a host's), then orders them by time, taking an actor's `seq`
order to follow its timestamps; it holds the `limit` newest (or oldest) events,
or every match without a `limit`. The document adapter reads one
query of the `events` collection ordered by its `timestamp` index, a page at a
time: a frame is a range of that index, not a read of each actor's log, and
the order is the events' time even where an actor's `seq` is not (a slow
request is recorded after quicker ones that arrived later). Nexus's list of
requests is read this way (#1916): 100,000 events of a day are 100 pages of
some 50 ms each on SQLite (#2312). Wired with IAM, the stream keeps the
actors the caller may `QueryStream` and leaves the others out.

Over NATS, `query_across` is ONE transfer session (operation `query_across`,
metadata a `QueryAcross`: the filter, and the actors when `some_actors` is
set): the engine runs its service's `query_across`, so the store's own read and
the IAM filter happen there, and streams the same `ActivityEvents` frames. The
client pins `until` to now when the query leaves it open. A list of actors too
long for a transfer's metadata (16 KiB) is not sent: the engine reads every
actor the caller may read and the client keeps the ones named.

### Figures

`aggregate(groupings, query, actors)` answers counts, newest dates and quantiles
(`naas_abi_core/utils/aggregation.py`) of the events `query_across` would stream,
with the same filters and the same actors left out. A path starts with a field of
`ActivityEvent` (`("attributes", "status_code")`): the service still knows no event
type. The document adapter asks the Document Service's `aggregate`, so no event
leaves the store (up to 10,000 named actors; past that, and in the port's default,
`query_across` is folded). Over NATS it is one
request (`AggregateRequest`). Nexus's Requests page sums its frames this way
(#2312, ADR `docs/adr/20261226_store_aggregation.md`).

## Authorization

`ActivityLogService` checks every operation with IAM when it is wired with it
(an owner); a facade over NATS is not, and the owner it calls checks, as the
request's verified caller (the guard is described in
[`services/iam/AGENTS.md`](../iam/AGENTS.md), "Enforcing in a domain service").
An actor's log is the personal resource `actor/<principal id>` (opaque id,
platform-level, owner = the id): a role reaches it only through its owner, as
`actor/${principal.id}`. The other resource is the singleton `service/-`.
Levels: `ListActors` list; `Query`, `QueryStream` read; `Record` write;
`Shutdown` admin. Subjects are the operations under `abi.svc.activity_log.v1.`.

| Operation | Action | Resource |
|---|---|---|
| `record` | `activity_log:Record` | `actor/<the call's actor>` |
| `record_many` | `activity_log:Record` | `actor/<each event's actor_id>`, once per actor |
| `query` | `activity_log:Query` | `actor/<actor_id>` |
| `query_stream` | `activity_log:QueryStream` | `actor/<actor_id>` |
| `query_across`, `aggregate` | `activity_log:QueryStream` | each actor read (the others left out) |
| `list_actors` | `activity_log:ListActors` | each actor listed |
| `shutdown` | `activity_log:Shutdown` | `service/-` |

- **For `record`, the actor is the call's**, never the event's `actor_id`: the
  call's user, else the calling service account's name (`call_actor()`). The
  recorded event's `actor_id` is overwritten with it. An anonymous call records
  nothing.
- **What a first-party account does for a person is recorded by its own right**
  (`api` or `engine` with `on_behalf_of`), in the person's log, as a
  `record_many` of one event: the call's scope and the person's rights do not
  decide it. So the log also says what a key with a narrow scope did (an
  agent's session key: each move of its task), and what happened to a person
  who left, is suspended or is deleted, whose own actor is not found to them.
  Tests:
  `ActivityLogService_for_a_person_test.py`.
- **What a person's coordinator, thread or Master does** is in the person's log
  too: its account acts for them, and its managed policy holds `Record` on that
  one log (`iam/agent_accounts.py`, `PersonLog`).
- **For `record_many`, each event keeps its `actor_id`**, and the caller needs
  `Record` on each actor the batch names (checked once per actor per batch). A
  user (or `api` acting for one) holds it only on their own actor through
  `builtin.self`; the first-party accounts (`api`, `engine`) hold
  `activity_log:*`. The events of a refused actor are dropped, the others kept;
  an anonymous call records nothing.
- `record` and `record_many` never raise: a denied or anonymous record is
  logged and dropped.
- Every user reads and records their own log through `builtin.self`.
- A caller who cannot see an actor gets `ResourceNotFoundError` (`NOT_FOUND`);
  one who can see it but not perform the action gets `PermissionDeniedError`
  (`PERMISSION_DENIED`).
- Over NATS, a streamed query first pins its snapshot with `query`, so it also
  needs `Query`.
- Nexus records one `http.request` per request. Its actor is read from the
  request's context when the event is queued (`api` on behalf of the signed-in
  user), so it is the user's id; the batch is then recorded as `api`
  (`record_many`). A request with no signed-in user is recorded as `api`, with
  `anonymous: true`. Logs written earlier name actors `user:<id>` and
  `anonymous`. The actor is the IAM principal id, the `actor_id` of the
  `LogProcess` events the request causes (the mapping of the other forms is in
  `services/event/AGENTS.md`, "Actor and trace").
- Its correlation key is its trace (#1864): the attributes `trace_id` (and
  `span_id`, the server span's), the `trace_id` of its spans and of the events
  it causes (`engine/correlation.py`). The client's `x-request-id` stays the
  event's `correlation_id`. Rows recorded before have no `trace_id`.

## Available Adapters

| Adapter | Backend / Notes |
|---|---|
| `ActivityLogDocumentAdapter` (`adapter: document`, the default) | The engine's Document Service, namespace `naas_abi_core.services.activity_log`. Collections `events` (id `<actor_id>#<seq, 20 digits>`) and `actors`. Shared by every engine when the Document Service is on PostgreSQL. |
| `ActivityLogSqliteAdapter` (`adapter: sqlite`) | One SQLite DB file **per actor**, WAL mode, per-actor locking, LRU connection cache |

`ActivityLogDocumentAdapter` gets the Document Service through
`ActivityLogService.set_services` (`wire_services`), as cache tiers do. In NATS
mode that is the NATS facade. Each actor's `seq` is the next number after its
newest event, written create-only. A batch is one `put_batch` transaction:
its events, then each actor document by compare-and-set, all stored or none.
On a conflict (another engine wrote first) nothing is stored: the adapter
reads the batch's actors again by key and retries, so two engines recording
for one actor lose nothing and reuse no seq. Before each retry it waits a
random time that doubles at each conflict (2 ms, at most 100 ms): the writer
that won writes again at once, and without the pause the one that lost can
lose all `MAX_ATTEMPTS` (20) tries. The module docstring of
`ActivityLogDocumentAdapter.py` has the rules.

## Copying the SQLite logs into documents

`ActivityLogDocumentAdapter.job_owners(services)` offers `activity_log_migrate`
(owner `naas_abi_core.activity_log`, `ActivityLogSqliteCopy.py`). The engine
hosts it in NATS mode, and a super admin runs it from the System app's Jobs
tab (Run now only).

- Payload: `{"data_dir": "storage/activity_log", "apply": false}`. The default
  is a dry run reporting, per actor, the events present in documents and the
  events missing. `data_dir` is relative to the engine's working directory and
  must resolve inside its `storage` directory (symlinks included).
- Events are recorded through `record` in SQLite order: new per-actor `seq`,
  after events recorded since the switch.
- Idempotent. A mark per (source directory, actor) in `sqlite_copies` keeps
  the last SQLite row handled; it is saved after each batch and after each
  refused event. Events written after the last mark are matched by content
  (type, timestamp, correlation id, attributes, counting identical events), so
  nothing is copied twice.
- Events whose values the Document Service refuses (checked with
  `validate_data` before `record`: non-finite numbers, integers above 64 bits,
  NUL characters) are skipped and listed in the result, by a dry run too. Any
  other error stops the run; running it again resumes.

## Factory (`ActivityLogFactory.py`)

```python
ActivityLogFactory.ActivityLogServiceSqlite(
    data_dir: str,
    synchronous: str = "NORMAL",
    journal_mode: str = "WAL",
    max_open_connections: int = 200,
    busy_timeout_ms: int = 5000,
) -> ActivityLogService
```

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/ActivityLogPort_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/ActivityLogService_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/adapters/secondary/ActivityLogSqliteAdapter_test.py
# On SQLite documents, and on PostgreSQL documents with DOCUMENT_TEST_POSTGRES_DSN set:
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/adapters/secondary/ActivityLogDocumentAdapter_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/adapters/secondary/ActivityLogSqliteCopy_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/tests/activity_log__secondary_adapter__generic_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/activity_log/tests/activity_log_authorization_test.py --import-mode=importlib
```

## Adding a new adapter

1. Implement `IActivityLogAdapter` in `adapters/secondary/<Name>Adapter.py`,
   `record_many` included (or raise `NotImplementedError` if the backend cannot
   store a batch).
2. The service keeps `record` and `record_many` **fail-open**: what an adapter
   raises is logged, never raised to the caller.
3. Run the generic contract tests against it (`tests/activity_log__secondary_adapter__generic_test.py`).
4. Add a `ActivityLogFactory.<Name>(...)` builder if there's a sensible default config.

## NATS RPC adapters

`adapters/primary/activity_log__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/ActivityLogSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/activity_log/v1/`.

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
instead of becoming an empty success; `DEADLINE_EXCEEDED` raises `TimeoutError`. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
