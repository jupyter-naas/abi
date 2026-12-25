# Coordination between API processes - AGENTS.md

## Purpose

The Nexus API may run as several processes (epic #1794). What one process holds in memory must either be shared
with the others or be safe to keep per process (`docs/adr/20261204_nexus_multi_process_state.md`, #1795). This
service is how they work together, behind three ports:

- **Broadcast** (`BroadcastPort`): a message every API process hears. `CacheInvalidation` (`INVALIDATION`) is built
  on it: a cache registers a channel and a drop (`INVALIDATION.on(channel, drop)`); a write drops the cache here and
  tells the others (`invalidate`, or `tell_others` after a local drop). Sends never block the caller and a lost
  message only leaves the cache's own TTL as the bound. The Socket.IO manager
  (`services/websocket/broadcast_manager.py`) uses the same broadcast, so a room spans every process.
- **Slots** (`SlotsPort`): bounded pools of leases (`acquire`, `renew`, `release`, `held`) that hold across processes
  (the folder archive slots, `files.archive.max_concurrent` / `max_per_user`). A lease lapses after its TTL unless
  renewed, so a dead process gives its slots back. A pool of one is a lock across processes: each workspace
  ontology's saves (`ontology.save/<sha256 of its IRI>`, `services/ontology/history.py`).
- **Job claims** (`JobClaimsPort`): a job one process runs for all, once per period (`claim(name, every_seconds)`).
  `leader.run_claimed` runs it once at start; `leader.periodically` once a period. Unreadable claims run the job
  anyway: the jobs given to it are idempotent.

`adapters/secondary/advisory_lock.held` (PostgreSQL session advisory locks) serialises work that must not run in two
processes at once but must run in each: the lifespan's boot section (`BOOT_LOCK`) and the identity graph rebuild
(`IDENTITY_GRAPH_LOCK`).

## Files

| File | Role |
|---|---|
| `port.py` | `BroadcastPort`, `SlotsPort` (`Lease`), `JobClaimsPort` |
| `invalidation.py` | `CacheInvalidation`: channels, origin, off-thread sends |
| `runtime.py` | `INVALIDATION`; the process's ports (local until `start_coordination`, the lifespan); `use_coordination` (tests) |
| `leader.py` | `run_claimed`, `periodically` |
| `adapters/secondary/local_broadcast.py` | One process: handlers called inline |
| `adapters/secondary/bus_broadcast.py` | The engine's bus (`services.bus`, core NATS), topic `nexus.coordination` |
| `adapters/secondary/memory_slots.py` | One process |
| `adapters/secondary/kv_slots.py` | The engine's key-value store (Redis in production): `set_if_not_exists` with a TTL, release by token |
| `adapters/secondary/memory_job_claims.py` | One process |
| `adapters/secondary/sql_job_claims.py` | Table `nexus_job_claims` (migration `0081`): compare-and-set on `last_run_at` |
| `adapters/secondary/advisory_lock.py` | `held(engine, key, what=)`; unguarded on SQLite or when the database cannot be reached |

## Channels in use

| Channel | Key | Who drops |
|---|---|---|
| `iam.workspaces` | workspace id, or none for all | `services/iam/authz.py` (containers and offers) |
| `iam.offers` | none | `services/iam/authz.py` |
| `iam.platform_offer` | none | `services/iam/platform_offer.py` |
| `iam.container_defaults` | container, or none | `services/iam/container_defaults.py` |
| `graph.generation` / `graph.scope` / `graph.wipe` | graph IRI / store namespace / none | `services/graph/service.py` |
| `ontology.caches` | `imports`, or none for all | `services/ontology/service.py` |

## Rules

- A new in-memory cache of something another process can change registers a channel here, or states in the ADR why
  it is safe per process. Keep the channel name next to the cache (`CHANNEL = ...`).
- A drop handler only drops: no I/O, no lock held long (it runs on the bus's thread).
- Every adapter implements all the port's methods; the contracts are tested on each (`slots_test.py`,
  `job_claims_test.py`, PostgreSQL with `NEXUS_TEST_POSTGRES_DSN`).
- Never start or stop the coordination outside the lifespan (`main.py`): tests use `use_coordination`.
- On NATS, only the API processes reach the coordination: a module with its default manifest gets no permission
  on `nexus.coordination.*` and the key-value service refuses it the slot keys (`nats_permissions_test.py`, #1843).
