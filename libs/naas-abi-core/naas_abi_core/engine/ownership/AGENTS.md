# Engine ownership

## Purpose
In NATS mode, exactly one engine per NATS account serves the kernel services. It
holds a lease that it renews. A second engine fails at start, unless it belongs
to another deploy (`ABI_ROLLOUT_ID`): then it stands by and takes over when the
serving engine stops.

No NATS import outside `adapters/secondary/lease_jetstream.py` and
`ownership_factory.py`.

## Files
| File | Role |
|---|---|
| `ownership_ports.py` | `EngineLeasePort`, `Holder`, `LeaseRecord` (`sealed`), `UNKNOWN_HOLDER`, `LeaseConflict`, `LeaseTaken` |
| `ownership_service.py` | `EngineOwnership` (the state machine), `OwnershipTiming`, `Claim`, `OwnershipState`, errors |
| `ownership_factory.py` | `this_process()`, `create_engine_ownership()` over JetStream |
| `adapters/secondary/lease_jetstream.py` | `JetStreamLease`: key `owner` in KV bucket `ABI_ENGINE`, each value sealed |
| `adapters/secondary/lease_memory.py` | `InMemoryLease`: tests, one event loop; `forge()` writes a revision no engine wrote |
| `tests/lease__secondary_adapter__generic_test.py` | `GenericLeaseAdapterTest`, the adapter contract |

The engine side is `engine_loaders/EngineOwnershipLoader.py`. It runs the domain
on its own loop thread and NATS connection. `Engine.load` claims;
`Engine.shutdown` releases.

Around the lease, in the engine:
- **One instance id.** `Engine.instance_id` is generated once. The lease is held
  under it, and every session host the engine starts takes it as the owner in its
  subjects (`engine/nats_sessions.py`, `owned_by`): transfers, overflow replies,
  model streams.
- **Sessions outlive the release.** `Engine.shutdown` stops the jobs, releases,
  ends the shared (queue-grouped) subscriptions, then waits for each
  `SessionHost`'s sessions up to `nats.engine.drain_seconds` (60) before closing
  them. Fencing closes them at once.
- **Calls already received are answered.** Every kernel primary is a
  `ServicePrimary` (`engine/nats_sessions.py`): its one-shot calls are its
  sessions. Its micro service (`nats_tracing.TracedService`) ends the endpoints'
  subscriptions at the broker and answers what they received, instead of
  `nats.micro`'s `Service.stop`, which cancels them. Every shared subscription
  ends through `stop_delivery` before it drains: nats-py's `Subscription.drain`
  alone can drop a request routed between its PING and its UNSUB.
- **An `api` engine holds IAM, nothing else** (#1796). Role `api` (the HTTP API
  apart from the engine, `ABI_PROCESS_MODE=api`) is a client whose IAM and identity
  run in process on the store the serving engine shares, signing with the keys it
  published (`EngineServiceLoader.load_identity_services`,
  `build_clients(iam=, identity=)`). It never takes the lease, waits up to
  `serving_wait_seconds` for the serving engine and refuses without it or without
  its keys (`engine/serving_engine.py`). ADR `docs/adr/20261204_engine_process_apart.md`.
- **A client engine opens nothing.** With role `client` (or `auto` next to a
  serving engine) every service comes from
  `EngineNATSDependencies.build_clients`: NATS clients only, no owner, no
  subscription, no ontology loading. Only the model registry stays local, in
  memory.

## Decisions
**Only an engine's write counts (#918).**
*Decision.* A module can make JetStream write a revision of the lease's key (a pub ack or an empty
acknowledgement aimed at `$KV.ABI_ENGINE.owner`: modules share the engine's NATS account). Each
value an engine writes carries a seal (`engine/nats_seal.py`, keyed by the `engine` login's
password); a revision without a valid one is unsealed (`LeaseRecord.sealed` false, `UNKNOWN_HOLDER`)
and counts as no write at all: it proves no engine alive (the silence goes on, and a dead holder is
taken over after one lease period all the same), takes the lease from nobody (a serving engine
writes over it at its next renewal and keeps serving), and is freed by a release. Writes over such
revisions retry `FORGED_RETRIES` times; a renewal that kept losing to them is no renewal (it may
fence), never a loss.
A holder as the release before seals wrote it (every `Holder` field and nothing else, no `seal`)
is an engine's write too: during a rolling upgrade the old engine still serves, so a new one stands
by or fails behind it as before. What a module aims at the key never has that shape (a pub ack is
`{"stream", "seq"}`, an acknowledgement is empty, and a fetched message is stored under its own
subject).
*Consequences.* A module can no longer make the serving engine step down (it SIGTERMed itself on
`on_lost`) nor keep a new engine from starting. A sustained flood of pub acks can still make every
renewal lose and the engine fence until it ends (`services/iam/AGENTS.md`, "Known limits"). A lease
sealed under another `engine` password is unsealed: taken over after one lease period.

**One serving engine per NATS account, handed over by lease.**
*Decision.* Kernel subjects carry no project, so two engines on one account would split requests between two copies of
each service (diverging in-process state, file locks on embedded stores) even with different configs. Exactly one engine
serves, proven by the lease; the engine claims before it opens any backend, so a refused engine has no side effects.
Roles (`nats.engine.role` or `ABI_ENGINE_ROLE`, which wins): `serve` (default) takes the lease and hosts the jobs; `client`
never takes it and is NATS clients only (scripts, notebooks next to the serving engine); `auto` serves when nobody does and
is a client otherwise, never standing by (CLI commands such as `abi chat` use it). `api` is a client that keeps IAM and identity in process on the shared store: the HTTP API apart from the engine. A held lease with no rollout id or the
holder's: watch the key for one `lease_seconds`, fail if the holder renews (the error names its host, pid, version, rollout and
start time), take over if not (a crash restart works after at most one lease period). A different rollout id
(`ABI_ROLLOUT_ID`): stand by, load services and modules so the process reports ready, serve once the lease is taken, stop the
process after `standby_timeout_seconds` so a deploy that never stops the old engine is visible.
*Consequences.* Handover has no downtime: the old engine stops its jobs, releases, ends its shared subscriptions, answers the
calls it has received and keeps its sessions until `drain_seconds`; the standby subscribes while it drains, so both serve for a
moment (an overlap, not a gap), which shared backends make safe. A deploy refuses to start when a service it owns keeps its data
on this host (`require_shared_backends`). Clocks are never compared across hosts. Kernel services are single-serving: a second
engine, Dagster next to the API, or a stray `Engine().load()` fails instead of silently splitting traffic.

## Port
`EngineLeasePort` holds one record, written only by compare-and-swap. Revisions
are positive and only move forward; an absent record has revision 0. Every record
an adapter writes is sealed; a revision written by anyone else reads as unsealed
(`LeaseRecord.sealed` false, holder `UNKNOWN_HOLDER`), and the next write at its
revision replaces it.

- `read() -> LeaseRecord | None`
- `create(holder) -> revision`: raises `LeaseTaken` when held.
- `update(holder, revision) -> revision`: always moves the revision forward.
  Raises `LeaseConflict` at another revision or when absent.
- `delete(revision)`: raises `LeaseConflict` at another revision.
- `wait_for_change(revision, timeout) -> LeaseRecord | None`: returns as soon as
  the lease is no longer at `revision`, or the current record after `timeout`.

## Service API
`EngineOwnership(lease, me, OwnershipTiming(lease_seconds, standby_timeout_seconds))`

- `claim() -> Claim`: `SERVING`, `STANDBY` (only for a rollout id other than the
  holder's), or raises `EngineAlreadyServing`. A holder that stays silent for a
  full lease period is taken over.
- `wait_for_lease()`: from standby, serve once the holder releases or dies. Raises
  `StandbyTimedOut`, or `EngineAlreadyServing` if the lease goes to an engine of
  its own rollout.
- `keep(on_fenced=, on_restored=, on_lost=)`: renews every quarter period, with
  each call bounded. After half a period without a renewal it calls `on_fenced`
  (stop serving). A later successful renewal calls `on_restored`. When another
  engine holds the lease it calls `on_lost` and returns.
- `release()`: stops renewing and deletes the lease if it is still its own.
- `require_shared_backends(me, local_backends)`: a deploy (`me.rollout_id`)
  refuses to start when a service it owns keeps its data on this host. It raises
  `LocalBackendsCannotHandOver`, naming each service and where its data is. The
  engine gets `local_backends` from `EngineServiceLoader.local_backends()`, which
  asks each owned service's adapter configuration for its `local_storage()`.

Expiry is observed (a revision that does not move), never computed from
timestamps, so hosts' clocks are never compared.

## Adapters
- `JetStreamLease.open(nc, bucket="ABI_ENGINE", seal_key=...)` creates the bucket
  (history 1) on first use. A value is the holder's fields (readable by earlier
  releases) and `seal`, an HMAC over them, the bucket and the key
  (`nats_seal.seal_text`); the engine keys it with `nats_seal.engine_seal_key(nats.nats_url)`,
  the configured login (`create_engine_ownership(..., seal_key=)`; without one, the login `nc`
  was configured with, `engine_seal_key_of`, never the server it happens to be on). A holder
  with no `seal` and every field (the release before seals) reads as sealed. JetStream's "wrong last sequence" maps to `LeaseConflict`, whether
  nats-py raises `KeyWrongLastSequenceError` or `BadRequestError` 10071 (delete).
  `wait_for_change` uses a KV watch. A value it cannot parse, or whose seal does not
  verify, reads as unsealed.
- `InMemoryLease`: an `asyncio.Condition` bound to the loop that first uses it.

## Factory
- `this_process(rollout_id, instance_id=None)` describes this process as a
  `Holder`: the engine's instance id (a new one without), host, pid,
  `naas-abi-core` version and UTC start time.
- `create_engine_ownership(nc, me, timing, bucket=)` builds `EngineOwnership`
  over `JetStreamLease`.

## Tests
```bash
cd libs/naas-abi-core
uv run pytest --import-mode=importlib naas_abi_core/engine/ownership \
  naas_abi_core/engine/engine_loaders/EngineOwnershipLoader_test.py \
  naas_abi_core/engine/engine_loaders/EngineOwnershipLoader_integration_test.py \
  naas_abi_core/engine/Engine_ownership_test.py \
  naas_abi_core/engine/nats_sessions_test.py \
  naas_abi_core/engine/Engine_handover_integration_test.py
```
The JetStream and integration tests need `nats-server` on `PATH` (with JetStream)
and skip without it. CI runs them in `.github/workflows/standalone_sdk.yml`.
`Engine_handover_integration_test.py` loads real engines: one instance id across
the lease and every session, a transfer completing during shutdown, a stuck one
closed at the drain deadline, a one-shot call in flight at shutdown answered, and
a client engine that creates no file. `nats_sessions_test.py` covers one-shot
calls at the handover over a real broker, and the deploy test in
`EngineOwnershipLoader_integration_test.py` runs key-value calls through the real
primary across the handover.

## Adding a new adapter
1. Implement every method of `EngineLeasePort` in
   `adapters/secondary/lease_<name>.py`. Writes must be atomic compare-and-swap,
   an update must move the revision forward even for the same holder, and a
   record the adapter did not write must read as unsealed.
2. Add `lease_<name>_test.py` beside it, subclassing `GenericLeaseAdapterTest`
   with an `open_lease()` async context manager that yields a lease on an empty
   store, and `forge(lease)`, which writes a revision the adapter did not.
3. Build it from `ownership_factory.py`.
