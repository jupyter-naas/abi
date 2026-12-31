# Runbook: the Nexus API on 1, 2 and 4 workers, under load

Issue #1797 (S3 of epic #1794). This runbook measures the 150-user read load of
`libs/naas-abi/naas_abi/apps/nexus/perf/nexus_perf.py` with the API at 1, 2 and 4 worker
processes, with the engine in its own process. The design and the reasons are in ADR
`docs/adr/20261205_api_workers.md`.

It applies to a Compose stack whose API is a single `abi` service running
`uv run --no-dev python -m naas_abi_core.apps.api.api` behind a reverse proxy (Caddy,
`reverse_proxy abi:9879`). The override keeps that service's name, port and command, so the
proxy does not change.

**A load test saturates the stack.** Run it on a stack set aside for the measurement, or when
nobody else uses it.

## 1. What changes

| | Before (one process) | After (this override) |
|---|---|---|
| Services | `abi`: the engine and the API | `engine`: the serving engine alone. `abi`: the API alone, N workers |
| Mode | `ABI_PROCESS_MODE` unset (`all`) | `engine` on `engine`; `api` on `abi` |
| Entry for the proxy | `abi:9879` | `abi:9879` (unchanged) |
| Health check | `GET /` | `GET /readyz` on both; `abi` starts once `engine` is healthy |
| Socket.IO | WebSocket, then polling | WebSocket only (no sticky sessions needed) |

Each worker of `abi` is an engine of role `api`: IAM and identity in process on the shared
PostgreSQL store, every other kernel service over NATS, no lease, no jobs, no platform
pipeline. Nexus's boot section runs under its advisory lock, so the workers start one after the
other.

## 2. Before you start

Check each item. The API refuses to start when one is missing, with a message that names it.

- **The configuration has the `nats:` block** (the engine's `nats_url`, `auth_callout`,
  `discovery`), and IAM's store is shared: `services.iam.store.adapter: postgres`.
- **`NEXUS_SECRETS_KEY` exists before the API starts.** The API in mode `api` reads it from the
  Nexus `secrets_encryption_key` (environment `SECRETS_ENCRYPTION_KEY`) or the secret store
  (`.env` with the dotenv adapter); it never makes one. The engine process stores one on a first
  start, before it reports ready. A stack that already ran has it. To check:

  ```bash
  grep -c '^NEXUS_SECRETS_KEY=' .env      # 1: present
  ```

- **Both services see the same files and secrets**: the project directory (`config.yaml`, `.env`,
  `.env.sidecar` with IAM's signing keys) and the same environment. The override's `engine`
  service extends `abi`, so it inherits the image, volumes, environment, networks and
  dependencies. If the stack gives `abi` an `env_file`, the engine gets it too.
- **The proxy passes the WebSocket upgrade.** Caddy does by default. An nginx in front needs
  `proxy_http_version 1.1`, `proxy_set_header Upgrade $http_upgrade` and
  `proxy_set_header Connection "upgrade"` on the API's location (see the Nexus
  `docs/DEPLOYMENT.md`). No sticky sessions are needed.
- **Docker Compose 2.24 or later** (the override uses `!reset`): `docker compose version`.
- **Every `up` of this runbook passes `--no-deps --pull never`.** Without them, Compose also
  recreates the dependencies of `engine` and `abi` (the database, NATS, the vector store, the
  cache...) as soon as a `pull_policy: always` finds a newer image for one of them. On a stack
  that serves anything else, that is an outage of the database.
- **`ABI_API_IMAGE` names the API's image**, which the `engine` service reuses (it would
  otherwise build a second image from the same Dockerfile):
  `export ABI_API_IMAGE=$(docker inspect -f '{{.Config.Image}}' <project>-abi-1)`.
- **PostgreSQL has room for the pools** (section 4): `docker compose exec postgres psql -U
  "$POSTGRES_USER" -Atc 'show max_connections'`.

## 3. Configuration keys

| Key | Where | Default | Meaning |
|---|---|---|---|
| `ABI_PROCESS_MODE` | environment (wins), `api.process_mode` | `all` | `engine` for the engine, `api` for the API apart |
| `ABI_API_WORKERS` | environment (wins), `api.workers` | `1` | Worker processes of the API. More than 1 needs `ABI_PROCESS_MODE=api`, and no auto-reload |
| `ABI_DB_MAX_CONNECTIONS` | environment | unset | The connections the pools may open in all. Above it, a warning at start |
| `DATABASE_POOL_SIZE` / `DATABASE_MAX_OVERFLOW` | environment or `.env` (Nexus) | 25 / 5 in one worker; 5 / 5 each with several | Nexus's pool, per worker. A value set explicitly is kept for every worker. When only `DATABASE_POOL_SIZE` is set, one worker has an overflow of 5 (it was 20): set `DATABASE_MAX_OVERFLOW` too if you need more. An empty value is refused: the override has them commented out |
| `ABI_IAM_POOL_SIZE` / `ABI_IAM_MAX_OVERFLOW` | environment (wins; empty is unset) | – | IAM's store pool in the process that reads them, explicit for every worker |
| `services.iam.store.pool_size` / `max_overflow` | `config.yaml` | 5 / 10 in one worker; 5 / 5 each with several | IAM's store pool, per process |
| `services.document.document_adapter.config.pool_max_size`, `services.event.event_adapter.config.pool_max_size` | `config.yaml` | 10 | The engine's document and event stores (engine process only) |

## 4. The pool math

Each SQLAlchemy pool opens at most `size + overflow` connections in each process that holds it.
A psycopg pool opens at most `pool_max_size`. In mode `api` with N workers:

| Pool | Processes | Per process, defaults (N = 1) | Per process, defaults (N > 1) |
|---|---|---:|---:|
| Nexus database | N workers | 25 + 5 | 5 + 5 |
| IAM store (API side) | N workers | 5 + 10 | 5 + 5 |
| IAM store (engine) | 1 engine | 5 + 10 | 5 + 10 |
| Document store, event store (when PostgreSQL) | 1 engine | 10 each | 10 each |

With the defaults, without the document and event stores:

| Layout | Nexus | IAM (API) | IAM (engine) | Total |
|---|---:|---:|---:|---:|
| One process (`all`) | 30 | 15 (shared) | – | 45 |
| `api`, 1 worker | 30 | 15 | 15 | 60 |
| `api`, 2 workers | 20 | 20 | 15 | 55 |
| `api`, 4 workers | 40 | 40 | 15 | 95 |

Add 10 for each store on PostgreSQL, and what other clients hold (the identity provider,
Dagster, `psql` sessions). PostgreSQL's default `max_connections` is 100, so **4 workers with
both stores on PostgreSQL (115) do not fit by default**. **Raise `max_connections`** (for
example `command: postgres -c max_connections=200` on the `postgres` service).

Lowering the overflow instead (`DATABASE_MAX_OVERFLOW=0`: 4 workers then hold 20 for Nexus)
fits the budget but starves the workers under load: measured at 150 users (#1797), each worker
waited on its 5 connections (`QueuePool limit of size 5 overflow 0 reached, connection timed
out`) and errors rose from 1.3 % (2 workers, default pools) to 11.7 %.

These are ceilings: the pools open lazily and reach them only under a burst. Each API worker
logs the total at start:

```text
PostgreSQL pools: at most 95 connections in all (IAM store (API workers) (5+5) x 4 = 40; IAM store (engine) (5+10) x 1 = 15; Nexus database (5+5) x 4 = 40)
```

Set `ABI_DB_MAX_CONNECTIONS` to `max_connections` less what the other clients need, and the start
warns when the total is above it.

## 5. Start the split layout

From the stack's directory (where its `docker-compose.yml` and `.env` are). Copy the override
from this repository, `docs/perf/compose.api-workers.yml`, next to it. If the stack's compose file
has another name, change `extends.file` in the override.

```bash
cp <abi checkout>/docs/perf/compose.api-workers.yml .
# List every compose file the stack starts with (an auto-loaded docker-compose.override.yml
# included), then this override last.
alias dc='docker compose -f docker-compose.yml -f compose.api-workers.yml'
export ABI_API_IMAGE=$(docker inspect -f '{{.Config.Image}}' <project>-abi-1)
dc config --quiet && echo "override OK"
dc up -d --dry-run --no-deps --pull never engine abi   # must touch engine and abi only

# 1 worker first. Stop the single process before the engine starts: two serving engines
# would wait on the same lease.
docker compose stop abi
ABI_API_WORKERS=1 dc up -d --wait --no-deps --pull never engine abi
dc ps engine abi                       # both "healthy" after a minute or two
dc logs abi | grep -E 'workers on|PostgreSQL pools|Engine role is api'
curl -fsS https://<api host>/readyz    # {"status":"ready","mode":"api"} through the proxy
# A proxy with an active health check (Caddy's health_uri) reports the API down until its
# next passes: about 30 s after each recreation with 2 passes every 15 s.
```

With 1 worker the API serves as before, on the engine apart. With 2 or more, the logs show
`api: N workers on 0.0.0.0:9879, each with its own engine of role api`, then one
`Application startup complete.` per worker.

If a worker cannot start (no `NEXUS_SECRETS_KEY`, the engine unreachable after
`nats.engine.serving_wait_seconds`, a failed migration), the API stops every worker and exits 1
with the reason (`api: a worker could not start: ...`). Compose's restart policy then restarts the
container. Read `dc logs abi` for the reason.

To change the number of workers:

```bash
ABI_API_WORKERS=2 dc up -d --wait --no-deps --pull never abi   # the API only; the engine stays
ABI_API_WORKERS=4 dc up -d --wait --no-deps --pull never abi
```

## 6. Measure at 1, 2 and 4 workers

The perf tool runs from a machine that reaches the API through the proxy. Its setup (users,
sign-in, code source) is in `libs/naas-abi/naas_abi/apps/nexus/perf/README.md`. Sign the users in
once; later runs reuse the sessions.

```bash
cd <abi checkout>/libs/naas-abi/naas_abi/apps/nexus/perf
export NEXUS_API_URL=https://<api host>
export NEXUS_PERF_USERS=@$HOME/perf-users.txt
export NEXUS_PERF_CODE_SOURCE=<mailpit:... | dir:... | cmd:...>
# The containers to sample, with the engine's own row (replace <project>):
export NEXUS_PERF_CONTAINERS=api=<project>-abi-1,engine=<project>-engine-1,postgres=<project>-postgres-1,nats=<project>-nats-1,qdrant=<project>-qdrant-1,triplestore=<project>-fuseki-1,web=<project>-nexus-web-1
export NEXUS_PERF_ALLOW_LOAD=1

uv run nexus_perf.py signin            # once

for n in 1 2 4; do
  (cd <stack dir> && ABI_API_WORKERS=$n docker compose -f docker-compose.yml -f compose.api-workers.yml up -d --wait --no-deps --pull never abi)
  sleep 60                             # caches warm, the boot section done in every worker
  NEXUS_PERF_OUT=results/workers-$n uv run nexus_perf.py load --users 150 --duration 300 --ramp-up 60
done

# Before / after, two at a time (the JSON files the runs wrote)
uv run nexus_perf.py compare results/workers-1/load-*.json results/workers-2/load-*.json
uv run nexus_perf.py compare results/workers-1/load-*.json results/workers-4/load-*.json
```

`--wait` returns once `abi` is healthy (`/readyz`). To find where each layout saturates, run the
staged ramp instead of the fixed load:

```bash
NEXUS_PERF_OUT=results/workers-$n uv run nexus_perf.py load --ramp 25,50,100,150,200 --stage-seconds 90
```

The one-process baseline of #1789 (14.9 rps, 10.55 % errors, p95 at the 30 s timeout) was measured
in mode `all`. To measure it again on the same stack, roll back (section 8) and run the same load.

### What to read in the reports

- **Results by stage**: RPS, p50/p95/p99, errors. The epic's target at 150 users is a p95 of the
  list calls under 1 s and errors under 1 %, with throughput growing with the workers.
- **Server load**: the `api` container's CPU (100 % is one core: one worker tops out near 100 %,
  N workers near N × 100 %), the `engine` container's CPU (the kernel services everyone calls over
  NATS: if it saturates, it is the next ceiling), Postgres connections against `max_connections`.
- **Errors**: a 500 with `too many clients` means the pools exceed `max_connections` (section 4);
  timeouts with a busy `engine` mean the kernel services are now the bottleneck.

## 7. Known limits

- **Presence is per worker** (#1798): the users a join returns are those connected to the same
  worker. Joins and leaves still reach every client through the broadcast.
- **WebSocket only**: a client or proxy that cannot open a WebSocket gets no real-time updates
  (chat ingestion status, typing, admin events); the rest of the app works.
- **Auto-reload and several workers do not go together**: the API refuses both at once.

## 8. Roll back to one process

Stop the engine first: the single process takes the lease the engine held.

```bash
dc stop abi engine
dc rm -f engine
docker compose up -d --wait --no-deps --pull never abi   # the stack's own files: one process, mode all
```

## 9. Measured (2026-12-07)

The 150-user load of section 6 on a single node (#1797): one process 14.9 rps and 10.55 %
errors; engine apart with 1 worker 23.0 rps and 2.22 %; 2 workers 23.3 rps and 1.26 %; 4 workers
with `DATABASE_MAX_OVERFLOW=0` 16.9 rps and 11.7 %. The API stayed under one core: the engine is
the ceiling (the activity log of every request, the agents list's discovery reads, IAM store
reads), followed up in #1817, #1818 and #1819. Details: the #1797 comments.
