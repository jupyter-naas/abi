# Nexus API state across processes: shared, broadcast, leader-only or per-process

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** epic #1794 (the Nexus API beyond one process), S1 #1795. S2 #1796 (the engine
  in its own process) and S3 #1797 (several API workers) build on it. Context: #1789 (profile),
  ADRs `20261204_prepared_folder_archives`, `20261204_iam_batch_reads`.

## Context

The Nexus API runs as one Python process that also hosts the ABI engine. #1789 measured it
at about 15 rps under a 150-user load, with one process using 1.3–1.7 cores while 20+ are
free. S3 will serve it with N worker processes and S2 will move the engine out. Before that,
every piece of state the API process keeps in memory must either be shared across processes
or be safe per process, with the reason written down.

The inventory below was read from the code at `65afc1aed` (the API under
`libs/naas-abi/naas_abi/apps/nexus/apps/api/app`, its lifespan in `main.py`, and the core
services it runs in process). Paths in the table are relative to that `app/` directory unless
they start with `libs/`. It found 61 items:

| Treatment | Items |
|---|---:|
| Already shared or coordinated (DB, engine cache, NATS notice, advisory lock, claim row, unique constraint) | 11 |
| Broadcast (new: cache invalidation, and Socket.IO fan-out) | 9 |
| Shared limit (new) | 1 |
| Leader-only (new: claim row, advisory lock or the boot lock) | 12 |
| Per-process OK (reason given) | 22 |
| Left to S2/S3 (they need the process layout or a product decision) | 6 |

## Decision

### 1. One coordination domain, three ports

`services/coordination/` holds what several API processes need to behave as one. Each port
has a process-local adapter, used when nothing shared is configured (one process, tests,
SQLite), and a shared one:

| Port | What for | Shared adapter | Process-local adapter |
|---|---|---|---|
| `BroadcastPort` | Fan a small message out to every process | The engine's bus (`BusService` pub/sub: core NATS on a NATS engine) | `LocalBroadcast` |
| `SlotsPort` | A limit held across processes (leases with a TTL) | The engine's key-value service (`KeyValueService`, Redis in production): `set_if_not_exists` with a TTL, released by compare-and-delete | `MemorySlots` |
| `JobClaimsPort` | Run a periodic or one-time job in one process | `nexus_job_claims` in Nexus's database (migration 0081): insert-or-compare-and-set on `last_run_at`, the pattern of `analytics_jobs` | `MemoryJobClaims` |

`coordination/runtime.py` holds this process's instances. Until `start_coordination()` runs in
the lifespan they are the process-local ones, so a test or a script that never starts the
lifespan keeps working.

### 2. Broadcast invalidation for the caches that must stay coherent

`CacheInvalidation` (on `BroadcastPort`) names channels. A cache registers a handler per
channel. `invalidate(channel, key)` runs this process's handlers at once and publishes the
message; every other process runs its handlers when it hears it. A process ignores its own
messages (an origin id per process). Publishing never blocks the caller: it is handed to one
background thread. A failed publish is logged, never raised.

The channels, all cleared where the single process cleared them before:

| Channel | Clears | Its fallback bound when a message is lost |
|---|---|---|
| `iam.workspaces` (a workspace id, or none for all) | `AUTHZ` workspace containers (and, for all, the offers) | 30 s (`_CONTAINER_CACHE_SECONDS`) |
| `iam.offers` | `AUTHZ` offers | 30 s (`_OFFER_CACHE_SECONDS`) |
| `iam.platform_offer` | `platform_offer` | 10 s (`TTL_SECONDS`) |
| `iam.container_defaults` (a container, or none) | `CONTAINER_DEFAULTS`: a container's record and those below it (dropped there), its grouped flag, its miss (made there) | the grouped flag: none, until the next start (it flips once, at the access move); a miss: 60 s (`MISS_SECONDS`) |
| `graph.generation` / `graph.scope` / `graph.wipe` | the generations that key the graph's derived caches; the graph catalog read (#1849) | the derived caches' TTL (1 day); the catalog: 30 s (`CATALOG_TTL_SECONDS`) |
| `ontology.caches` (`imports`, or none for all) | the remote ontology reader, and the ontology import caches (or every in-memory ontology cache) | the reader's TTL; the others none: until the next refresh |

**Staleness bound.** With the bus up, another process drops its entry when it hears the
message: the latency of one core NATS publish (milliseconds). When a message is lost (the
broker restarting), each cache keeps the TTL it already had, which is the bound a change
made outside Nexus already had. IAM's own caches in the engine are already coherent: every
process hears `abi.iam.v1.changed` and re-reads the store revision at most every 2 s
(`REVISION_CHECK_SECONDS`), so a decision IAM makes is never staler than 2 s.

### 3. Shared limits

`ArchiveSlots` (the folder zips streamed while the client waits, #1786 S1) take their slots
from `SlotsPort`: `max_concurrent` is a cap for the deployment, and `max_per_user` for a
person across processes. A slot is a key with a TTL lease (`LEASE_SECONDS`, 300 s, renewed at most
every minute while the stream is read), so a process that dies frees its slots when the lease lapses. On the
process-local adapter the behaviour is the one before.

The rate limiter already counts in `rate_limit_events` (shared). Its cleanup was never
scheduled; it now runs daily, once across processes (a claim).

### 4. Leader-only work

- **The boot section** (migrations, the secrets move, IAM's preparation, the offer moves, the
  configuration seeds, the placements, the container defaults) runs under one PostgreSQL
  advisory lock (`BOOT_LOCK`), waited for: processes starting together run it one after the
  other, and each finds the work of the one before recorded. SQLite runs one process, as
  before.
- **Periodic and one-shot jobs** ask `JobClaimsPort` first: the prepared archives' purge
  (hourly) and stale-job recovery (every minute), the identity graph's sync at start, the
  drives' backfill at start, the model catalog's sync at start, the rate limiter's cleanup
  (daily). The process whose claim lands runs it; the others skip that period. Claims are
  rows of `nexus_job_claims` (migration `0081`), taken by compare-and-set on `last_run_at`;
  a job given a claim is idempotent, so when the claims cannot be read it runs anyway. A job
  asked for at start is claimed for 60 s: processes starting within a minute of each other
  run it once.
- **The identity graph's rebuilds** after identity events run under an advisory lock
  (`IDENTITY_GRAPH_LOCK`), waited for, so two processes never rewrite the graph at once.

### 5. Socket.IO across processes

`sio` gets a client manager on `BroadcastPort` (`BroadcastSocketIOManager`, a python-socketio
`AsyncPubSubManager`): an emit to a room in one process reaches the sockets of that room in
every process. With it, the chat ingestion status, typing, messages and the admin event
stream reach every client whatever process holds its socket. It is installed only when the
broadcast reaches other processes (a bus); alone, `sio` keeps the default manager.

### 6. Left per process, and why

Each item marked per-process OK in the appendix gives its reason: one of
- it is derived from code or configuration that does not change while the process runs (an
  agent class registry, the marketplace catalog, the settings);
- it memoizes an idempotent ensure (a placement placed, a repository ensured);
- it is a single-flight guard whose cross-process race is already harmless (a unique
  constraint, identical results written to a shared cache);
- it is a TTL cache whose bound is the same for a change made in another process as for one
  made outside Nexus today (analytics memberships 60 s, members 15 s, a principal's
  suspension 5 s, remote agents 30 s);
- it is a stateless service wrapper or a registry filled at import or at start.

## Consequences

- With N processes, a write made in one invalidates the caches of every other within one
  NATS publish; the TTLs remain the fallback bound, so a lost message never leaves a cache
  staler than it could be before.
- The deployment's limits are the configured ones whatever N is: `max_concurrent` streamed
  archives in total, `max_per_user` per person.
- Starting N processes together serializes their boot section: the first serves while the
  others wait their turn (seconds each once nothing is left to move).
- Jobs that must run once run once per period; a process that dies mid-job leaves its claim
  to lapse, as the analytics jobs already do.
- Without a bus (no NATS) or without a shared KV, the process-local adapters keep the single
  process's behaviour. Several processes on such a configuration are not supported; S3
  refuses `workers > 1` there.
- New in-memory state in the API must say which of the four treatments it takes, in its
  docstring and in this table.

### Left to S2 and S3

- **The secrets key at a first start** (`libs/naas-abi/naas_abi/__init__.py:925`): when
  `NEXUS_SECRETS_KEY` is not configured, each process generates one and writes it to the
  secret store; two workers starting together can write different keys, and the secrets the
  loser encrypts become unreadable. S3 must resolve it once before forking, or require it
  configured when `workers > 1` (`abi dev up` and `abi stack start` already generate it).
- **The platform pipeline at app build** (`libs/naas-abi/naas_abi/__init__.py:892`) and the
  engine itself (NATS-hosted services, the warden) start in every process that builds the
  app. S2 moves them to the engine process.
- **Presence** (`services/websocket/runtime.py:38`, `:41`): the users present in a workspace are
  those connected to this process. With the manager, joins and leaves reach every client,
  but the list a join returns is this process's. Moving it to the KV (a key per user and
  workspace, with a TTL) is a follow-up of S3.
- **Socket.IO's polling transport** needs sticky sessions: the web client tries the
  WebSocket first, but its fallback to polling sends each poll to any worker. S3 chooses:
  WebSocket only, or a sticky proxy.
- **NATS subjects for S2**: the broadcast and the bus publish as the engine's NATS user
  today; an API process that logs in as a module needs `nexus.coordination.>` in its
  manifest.
- **Prepared archive builds** stay per process (`max_concurrent` builds each, own thread
  pool), as their ADR says; S2's engine-side runner claims from the same table.

## Appendix: inventory

Treatments: **shared** (already, or new), **broadcast**, **leader** (leader-only), **per-process**,
**S2/S3** (left to them). "New" marks what this change does.

### Caches and invalidation

| # | Where | Holds | Writers → readers | With N processes | Treatment |
|---|---|---|---|---|---|
| 1 | `services/iam/authz.py:139` (`Authz._containers`, `AUTHZ` at `:611`) | workspace → IAM container, 30 s | `container_of`; dropped by `forget_workspace(s)` (`memberships.py:2340`, `:2366`, `:2371`) → every authorization of a workspace | A workspace moved or deleted in one process is still mapped in others up to 30 s | **broadcast** (new, `iam.workspaces`) |
| 2 | `services/iam/authz.py:140` (`Authz._offers`) | container → its offer (allow-list), 30 s | `offer_of`; dropped by `forget_offers` (IAM admin, feature access, the offer moves, `container_defaults.py:396`) → `filter_scopes`, feature lists | An offer change in one process is seen in others after up to 30 s: permissions stale both ways | **broadcast** (new, `iam.offers`) |
| 3 | `services/iam/platform_offer.py:41` | the platform offer (policy id, features), 10 s | `platform_features`; `forget` (`feature_access/service.py:1028`, `feature_introductions.py:106`) → feature decisions | Up to 10 s stale in other processes | **broadcast** (new, `iam.platform_offer`) |
| 4 | `services/iam/container_defaults.py:863`–`866` (`CONTAINER_DEFAULTS._known`, `_missing`, `_grouped`) | each container's access policy and default groups; a miss for 60 s; whether its people are in groups | `remember`, `record_of`, `is_grouped`; `forget_grouped` (`access_model.py:2095`), `forget_made` → offers, memberships | A container made elsewhere is missed for up to 60 s (documented); the grouped flag flipped by the access move in one process stays old in others until restart | **broadcast** (new, `iam.container_defaults`) for the grouped flag; `_known`/`_missing` **per-process** (records are immutable once made; misses bounded 60 s) |
| 5 | `services/iam/levels.py:484` (`LEVELS`) | the level groups' and policies' ids | `ensure_levels` at start (`bootstrap.py:146`) → memberships, offers | Ids are found by name, stable once made; two first starts at once could make a group twice | **per-process** (memo of stable ids); the first making is in the boot lock (**leader**, new) |
| 6 | `services/iam/model_sets.py:127` (`_ENSURED`) | the model-set policy ids | `ensure_configured` at start → levels | As #5 | **per-process** (memo of stable ids) |
| 7 | `services/iam/access_levels.py:181` (`_GROUPS`) | the level groups of the catalogs | first call → IAM admin | Derived from code | **per-process** |
| 8 | `services/oidc/adapters/secondary/engine.py:142` (`EngineIAMPrincipals._active`) | principal → active, 5 s | `is_active` on each request; `forget` on link → session checks | A suspension is seen within 5 s in each process, as a suspension made at the IdP is today | **per-process** (TTL 5 s, the documented bound) |
| 9 | `services/analytics/adapters/primary/analytics__primary_adapter__FastAPI.py:95` (`_memberships`) | (user, workspace) → member, 60 s | tracker events → whether an event counts | Same bound as for a change made outside the process | **per-process** (TTL 60 s; counting only) |
| 10 | `services/analytics/adapters/primary/analytics__primary_adapter__scoped.py:144`–`145` | scope → members, 15 s; single-flight futures | analytics pages | As #9 | **per-process** (TTL 15 s) |
| 11 | `libs/naas-abi-core/naas_abi_core/services/iam/IAMService.py:389`–`397` | IAM subjects, policies, placements, floors | the engine's IAM in each process | Every process hears `abi.iam.v1.changed` (`iam__primary_adapter__NATS.py:84`) and re-reads the store revision every 2 s | **shared** (already: NATS notice + revision, bound 2 s) |
| 12 | `libs/naas-abi-core/naas_abi_core/services/iam/evaluator.py:333`, `:377`; `grants.py:237`…`:1229`; `names.py:194`, `:219`, `:443` (`lru_cache`) | pure functions of names and patterns | IAM | Pure | **per-process** |
| 13 | `services/settings_cache/middleware.py` (generation tokens, answers; `_FALLBACK_CACHE` at `:122`) | settings answers, 24 h, keyed by global, family and user tokens | settings routes | Tokens and answers live in the engine cache or `storage/cache/nexus/settings-api`, shared by processes on one host; each read is bracketed by IAM's revision | **shared** (already). Processes on separate hosts need the engine's cache configured |
| 14 | `services/graph/service.py:131`–`136` (`_GRAPH_CACHE_GENERATION`, `_GRAPH_SCOPE_GENERATIONS`, `_GRAPH_GENERATIONS`) | generations that key the graph's derived caches (KPIs, schema, buckets) in `storage/cache/nexus/graph` | bumped by writes (`_invalidate_graph_cache` `:647`), `clear_cache` (`:2207`), `clear_graph_service_caches` (`:723`) → every derived read | The cache files are shared, the generations are not: other processes serve stale KPIs for up to the TTL (1 day) after a write | **broadcast** (new, `graph.*`) |
| 14a | `services/graph/service.py` (`_CATALOG`, #1849) | Nexus's graph catalog (the `KnowledgeGraph` rows of `graph/nexus`), per catalog store, 30 s; single-flight reads | dropped by every generation change (#14: writes, workspace refresh, wipe) → `list_graphs` and every Graph route built on it, each caller's view applied per call | A write in one process leaves the others' rows until they hear `graph.*`, or 30 s if the message is lost | **broadcast** (new, `graph.*`) |
| 15 | `services/ontology/service.py:90`, `:185`–`198`; `ontology_imports.py:41`–`51`; `ontology_source.py:210` | ontology graphs with imports, IRI → path maps, import caches, the remote reader | refresh (`clear_cache` `:872`, `refresh_bfo_bucket` `:1019`) → ontology pages | A refresh in one process leaves others' caches as they were | **broadcast** (new, `ontology.caches`) |
| 16 | `services/search/topics/adapters/primary/topics__primary_adapter__FastAPI.py:124` | search topic answers, 1 day, with a generation in the cache | search | Generation and answers live in the engine cache / FS cache | **shared** (already) |
| 17 | `services/datasets/row_counts.py:55` | row counts per namespace, keyed by the dataset's version | datasets page | The version is read from the dataset service each time | **per-process** (versioned) |
| 18 | `services/agents/adapters/primary/agents__primary_adapter__FastAPI.py:68`–`72`, `:711` | the agent class registry; remote agents' presentation, 30 s | agents listing | Registry derived from code; remote list TTL 30 s | **per-process** |
| 19 | `services/modules/service.py:149`; `services/providers/model_catalog.py:401`, `:438`; `services/apps/adapters/primary/apps__primary_adapter__FastAPI.py:247`, `:281`, `:303`; `services/platform/adapters/primary/platform__primary_adapter__FastAPI.py:221`; `services/maps/permissions/factory.py:18`; `services/files/drives/utils/staff_folders.py:32`; `services/graph/adapters/secondary/scoped_store.py:77`; `core/config.py:753` (`lru_cache`) | catalogs read from disk, settings, factories | first call | Derived from code or configuration fixed for the process's life | **per-process** |
| 20 | `services/files/placement.py:46`, `:48`; `services/search/topics/placement.py:26`; `services/apps/projects/factory.py:41` | workspaces whose drive/cache was placed, repos ensured | first use → placement/ensure skipped | Each process ensures once; the ensures are idempotent | **per-process** |

### Limiters, semaphores and locks

| # | Where | Holds | Writers → readers | With N processes | Treatment |
|---|---|---|---|---|---|
| 21 | `services/files/adapters/primary/files__primary_adapter__archive.py:81` (`ArchiveSlots`) | streamed zips in flight, per process and per user | folder download routes | `max_concurrent` and `max_per_user` multiplied by N | **shared** (new, `SlotsPort` on the KV, leases with a TTL) |
| 22 | `services/rate_limit.py` | attempts in `rate_limit_events` | invitations, API key exchange | Already counted in the database. Count-then-insert is not atomic: a burst across processes can pass by its concurrency (as threads could) | **shared** (already) |
| 23 | `services/rate_limit.py:104` (`cleanup_old_rate_limit_events`) | — | never scheduled: the table grows | — | **leader** (new, daily claim) |
| 24 | `services/files/archive_jobs/service.py:214` (prepared archives' `max_per_user`) | jobs in flight per person, counted in `file_archive_jobs` | create | Shared count | **shared** (already) |
| 25 | `services/files/archive_jobs/adapters/secondary/in_process_runner.py` (`max_concurrent` builds, own pool) | builds of this process | the runner | Up to N × `max_concurrent` builds (the S2 ADR's consequence) | **S2/S3** (per process until the engine-side runner) |
| 26 | `services/graph/service.py:367`–`368`, `:436` (rebuilds in flight, the explorer snapshot lane) | single-flight of derived-cache rebuilds | graph reads | Up to N rebuilds of one key at once; the results are identical | **per-process** (bounded duplicate work) |
| 27 | `services/documents/adapters/primary/documents__primary_adapter__FastAPI.py:127` (`_runtime_ensure_locks`) | one provisioning of a document's runtime at a time | create + `/runtime` | Two processes could ensure the same runtime at once; the ensure is find-or-create at the coding environment | **per-process** (the ensure is idempotent; a KV lock is the follow-up if a duplicate is ever seen). *Removed with the runtime (#2351)* |
| 28 | `services/agents/adapters/primary/agents__primary_adapter__FastAPI.py:76` (`_workspace_sync_locks`) | one sync per workspace | `POST /agents/sync` | Cross-process races stopped by `uq_agent_configs_workspace_class_name` (migration 0041) | **shared** (already, unique constraint) |
| 29 | `libs/naas-abi-idp` (sign-in codes, their throttle) | — | the IdP module | Runs in its own process with its own store, not in the API | **per-process** (not the API's) |

### Runners, schedulers and fan-out

| # | Where | Holds | Writers → readers | With N processes | Treatment |
|---|---|---|---|---|---|
| 30 | `services/files/archive_jobs/runtime.py:40`–`41` (the claim of a job) | the runner of this process | conditional update `pending → running` | Two processes never build one job | **shared** (already) |
| 31 | `in_process_runner.py` `_dispatch` (purge hourly, recover every minute) | — | every process | The purge and the recovery run in every process (idempotent, duplicated storage deletes) | **leader** (new, claims `files.archive.purge`, `files.archive.recover`) |
| 32 | `services/analytics/jobs.py:604` | consumer, heal, backfill, purge | every process | Claims in `analytics_jobs` and one consumer cursor | **shared** (already) |
| 33 | `services/chat/chat_ingestion_worker.py:261` (consumer) | a durable work queue consumer | the bus | Competing consumers on a JetStream queue: each job once | **shared** (already) |
| 34 | `services/chat/chat_ingestion_worker.py:63` (status emit) | — | the consumer → the uploader's workspace room | The status reaches only sockets on the process that ran the job | **broadcast** (new, Socket.IO manager) |
| 35 | `services/websocket/runtime.py:28` (`sio`, its rooms) | sockets and rooms | joins → emits (typing, messages, presence events) | Emits reach only this process's sockets | **broadcast** (new, `BroadcastSocketIOManager`) |
| 36 | `services/websocket/admin_events.py:25`–`26` (the relay on `EventService.publish`) | — | events published in this process → `admin_events` room | An admin sees the events of the process holding their socket only | **broadcast** (new, through the manager: each event is published by one process and emitted to every process's room) |
| 37 | `services/websocket/runtime.py:38`, `:41` (presence) | workspace → users, user → workspaces | join/leave/disconnect | The list a join returns is this process's | **S2/S3** (KV follow-up) |
| 38 | Socket.IO polling transport | Engine.IO sessions | the web client (`websocket` then `polling`) | A poll on another worker does not know the session | **S2/S3** (WebSocket only or sticky) |
| 39 | `services/sysadmin/factory.py:62` (`TrafficHub`) | a NATS traffic tap while a viewer reads | the traffic stream | Each process taps NATS itself | **per-process** |
| 40 | `main.py:102`, `:181` (identity graph sync lock, debounce task) | one rebuild at a time, debounce | identity events → `graph/nexus-identity` | Two processes can rewrite the graph at once (CLEAR/DROP races in Fuseki) | **leader** (new, advisory lock, waited for) |
| 41 | `main.py:510` (upgrade watch) | — | this process's `authz.upgrading` flag | Each process must watch its own flag | **per-process** |
| 42 | `core/org_seed.py:806` (`_provisioning_tasks`) | provisioning of configured users at the IdP | the seeds | Idempotent find-or-provision | **per-process** |

### Started in the lifespan, assuming it runs once

| # | Where | With N processes | Treatment |
|---|---|---|---|
| 43 | `core/database.py:373` (`init_db`, every migration at every start) | Concurrent DDL from N processes (`IF NOT EXISTS` takes its lock before it checks) | **leader** (new, boot lock) |
| 44 | `main.py:324` (`_move_secrets_to_the_secrets_key`) | Idempotent re-encryption, run N times at once | **leader** (new, boot lock) |
| 45 | `main.py:366` (`_prepare_iam`: catalog, access settings, levels outside `moves_lock`) | The moves are under `moves_lock`; `register_catalog`, the model sets and the levels are not | **shared** (moves, already) + **leader** (new, boot lock) |
| 46 | `main.py:646` (`_offer_moves`) | Each is recorded once done, but two first runs at once race | **leader** (new, boot lock) |
| 47 | `main.py:740` (`apply_configuration_seeds`) | Concurrent find-or-create of users, organizations, workspaces | **leader** (new, boot lock) |
| 48 | `main.py:747`, `:750` (placements, container defaults after seeds) | Placements idempotent; defaults under `moves_lock` | **leader** (new, boot lock; defaults already locked) |
| 49 | `main.py:782` (`_sync_identity_graph` at start) | N full rebuilds | **leader** (new, claim `identity_graph.start`) |
| 50 | `main.py:784` (`_backfill_drives`) | N concurrent backfills of every drive | **leader** (new, claim `drives.backfill`) |
| 51 | `main.py:786` (`_migrate_pending_invitations`) | Under `MIGRATION_LOCK` (`invites/runtime.py:177`) | **shared** (already) |
| 52 | `main.py:789` (`_complete_access_report`) | `lock_if_free(REPORT_LOCK)` | **shared** (already) |
| 53 | `main.py:841` (`_sync_model_catalog`) | N concurrent upserts of the catalog | **leader** (new, claim `model_catalog.sync`) |
| 54 | `main.py:834`, `:837` (prefetch the agent registry, the catalog) | Warms this process's caches | **per-process** |
| 55 | `main.py:777` (settings cache invalidated at start) | Each start bumps the shared global token: one worker's restart drops every worker's settings answers once | **per-process** (harmless: a re-read) |
| 56 | `main.py:730`, `:732`, `:720` (identity event capture, drive writers, workspace models) | Hooks on this process's commits and engine | **per-process** |
| 57 | `services/iam/placements.py:62`, `:65`; `memberships.py:2374` (`MEMBERSHIPS` listeners, audit sinks) | Registries filled at import or start | **per-process** |
| 58 | Service singletons: `feature_access/runtime.py:91`, `iam_admin/runtime.py:77`, `workflows/factory.py:10`, `orchestrations/factory.py:16`, `sysadmin/factory.py:58`–`63`, `workspace_activity/recorder.py:22`, `maps/feed_layers/dependencies.py:9`, `agents/remote/factory.py:22`, `apps/remote/factory.py:21`, `provider_runtime.py:141`–`145` | Stateless wrappers or code registries | **per-process** |
| 59 | `libs/naas-abi/naas_abi/__init__.py:925` (`resolve_secrets_key`) | Two first starts can generate and store different keys | **S2/S3** (resolve once before fork, or require it) |
| 60 | `libs/naas-abi/naas_abi/__init__.py:892` (`apply_nexus_platform_pipeline`) and the engine's own boot | Every process that builds the app runs them | **S2/S3** (the engine process) |
| 61 | NATS permissions of the broadcast subject | The API publishes as the engine's NATS user | **S2/S3** (a module's manifest) |
