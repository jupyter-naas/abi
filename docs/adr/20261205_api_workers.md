# The Nexus API on several workers, with its pools sized per process

- **Status:** Accepted
- **Date:** 2026-12-05
- **Relates to:** epic #1794 (the Nexus API beyond one process), S3 #1797. Builds on S1 #1795
  (ADR `20261204_nexus_multi_process_state`) and S2 #1796 (ADR `20261204_engine_process_apart`).
  Pools: #1785 (ADR `20261204_nexus_request_sessions_release_reads`). Follow-up: #1798 (presence).

## Context

After S1 and S2, the API can run apart from the engine (`ABI_PROCESS_MODE=api`): it takes no
lease, runs no jobs and no platform pipeline, and its state is shared, broadcast, leader-only or
per process with a reason. It still runs as one Python process, which tops out near one core
(#1789: 14.9 rps at 150 users, p95 at the 30 s timeout, 20+ cores free).

Four things were left to S3 by the earlier ADRs and the decisions on #1797:

1. a first start's `NEXUS_SECRETS_KEY`: two workers starting together could each store a
   different key;
2. Socket.IO's polling transport, which needs sticky sessions with several processes;
3. presence, per process (left per process, #1798);
4. the connection pools: every API-side pool is multiplied by the number of workers.

## Decision

### 1. Workers: `ABI_API_WORKERS`, else `api.workers`, 1 by default

- The count is read in `naas_abi_core/engine/api_workers.py`. The environment wins over the
  configuration. The default stays 1, the single process of before.
- More than 1 worker needs `ABI_PROCESS_MODE=api`. In `all`, every worker would load the serving
  engine; the API refuses to start and names the `engine` + `api` split. Auto-reload with several
  workers is refused too (the reloader runs one process).
- With N > 1, `api()` loads no engine. It checks the mode, writes the count to `ABI_API_WORKERS`
  for its workers, and runs uvicorn with `workers=N` and the factory
  `naas_abi_core.apps.api.api:get_worker_app`. Uvicorn spawns each worker as a fresh interpreter,
  so each one builds its own app: its engine of role `api` (with the bounded wait for the serving
  engine, `nats.engine.serving_wait_seconds`), the modules, Nexus's lifespan. Each does this once.
- Each worker exits when NATS is gone for good (`naas_abi_sdk.lifeline`), and uvicorn starts a new
  one. A worker that cannot start would otherwise be restarted into the same error for ever. So
  it writes its reason to a file named in its environment (`ABI_API_START_FAILURE_FILE`) and sends
  SIGTERM to its supervisor. The supervisor stops every worker, and `api()` exits 1 with the
  reason, as one process would. Docker or Kubernetes then decide what comes next
  (`apps/api/workers.py`).
- Uvicorn's worker liveness ping waits 30 s (5 s by default). A worker loading its engine can hold
  the interpreter for seconds.

### 2. `NEXUS_SECRETS_KEY`: the API apart only reads it

In mode `api`, with one worker or several, Nexus reads the key: the configured
`secrets_encryption_key`, else the one in the secret store. It never generates one
(`secret_key.read_secrets_key`). If neither exists, the start fails with `SecretsKeyMissing`,
naming the ways to set it. The engine process still makes and stores the key on a first start,
before it reports ready (S2's `on_engine_process`). Since the API waits for a healthy engine, a
fresh deployment needs nothing more. Only the one process of mode `all` may still generate the key.

### 3. Socket.IO on WebSocket only

The server offers `transports=['websocket']` (`services/websocket/runtime.py`), and the web client
asks for the same, with no polling fallback (`contexts/websocket-context.tsx`). A WebSocket is one
connection to one worker, so the proxy needs no sticky sessions. It needs only to pass the upgrade,
which Caddy does by default. S1's `BroadcastSocketIOManager` replaces the client manager, not the
Engine.IO server, so rooms reach every worker as before.

### 4. Pools sized per process, counted at start

- Nexus's SQLAlchemy pool and IAM's store pool open in every API worker. When a value is not set
  explicitly and N > 1, each worker takes `5 + 5` (`PER_WORKER_POOL_SIZE`,
  `PER_WORKER_MAX_OVERFLOW`), never more than the single-process default. That default stays
  `25 + 5` for Nexus (`10 + 20` until 2026-12-31: the same 30, most of them kept open) and
  `5 + 10` for IAM. A value set explicitly (`DATABASE_POOL_SIZE`,
  `DATABASE_MAX_OVERFLOW`, `services.iam.store.pool_size`, the new
  `services.iam.store.max_overflow`) is kept as set, per worker.
- The document and event stores (psycopg pools, `pool_max_size`) open only in the engine process
  in mode `api`: the API reaches them over NATS. The engine process counts as one process
  whatever `ABI_API_WORKERS` says, so a shared `.env` does not shrink its pools.
- Each API process logs the connections the deployment can open: the kernel pools
  (`engine/pool_budget.kernel_pool_shares`) plus each module's (`BaseModule.database_pools(workers)`,
  which Nexus implements). Above `ABI_DB_MAX_CONNECTIONS`, an optional budget, it warns and names
  the settings to lower. The total is a ceiling: the pools open lazily.

| Layout (defaults) | Nexus | IAM (API) | IAM (engine) | Total |
|---|---:|---:|---:|---:|
| one process (`all`) | 30 | 15 | – | 45 |
| `api`, 1 worker | 30 | 15 | 15 | 60 |
| `api`, 2 workers | 20 | 20 | 15 | 55 |
| `api`, 4 workers | 40 | 40 | 15 | 95 |

Add `pool_max_size` (10) for each of the document and event stores on PostgreSQL.

## Consequences

- One process (`all`, 1 worker) is unchanged: no new key is required, and the pools keep their
  sizes.
- A deployment opts in with two services from one image: the engine, and the API with
  `ABI_PROCESS_MODE=api` and `ABI_API_WORKERS`. A Compose override that keeps the API's service
  name and port, so the proxy does not change, and a runbook for the load at 1, 2 and 4 workers are
  in `docs/perf/` (`compose.api-workers.yml`, `multi-worker-load.md`).
- Four workers with both stores on PostgreSQL need more than PostgreSQL's default 100 connections.
  Raise `max_connections` or lower the overflow. The start warns when `ABI_DB_MAX_CONNECTIONS` is
  set.
- A client or proxy that cannot open a WebSocket loses real-time updates. Nothing else in the app
  depends on the socket.
- One worker that fails to start stops the API. A worker lost later (NATS gone) is replaced alone.
- Presence stays per worker until #1798.
- The default stays 1 worker, not the epic's `min(4, cores)`. Several workers need the engine
  apart, which a deployment chooses explicitly.
