# The engine in its own process, the HTTP API apart

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** epic #1794 (the Nexus API beyond one process), S2 #1796. Builds on S1 #1795
  (ADR `20261204_nexus_multi_process_state`); S3 #1797 (several API workers) builds on it. Context:
  #1789 (profile), engine ownership (`libs/naas-abi-core/naas_abi_core/engine/ownership/AGENTS.md`).

## Context

One process, `python -m naas_abi_core.apps.api.api`, loads the engine and serves the HTTP API. The
engine part is the lease that makes it the one serving engine, the kernel services on NATS, the auth
callout and the connection warden, discovery, the module jobs and schedules, the ontologies and the
platform pipeline. The API part is the agents' and modules' routes, with Nexus mounted by the
`naas_abi` module. S3 runs the API as N workers. Each worker that builds the app today would also
claim the lease (a second serving engine fails to start) and run the pipeline.

The map of that start (36 steps: 10 engine, 11 API, 14 both, one split) and of the calls from Nexus
into the engine is on #1796. In NATS mode, Nexus already reaches every kernel service through the
NATS facades the engine hands its modules (`EngineNATSDependencies.build`), with two exceptions: IAM
and identity, which are the owners in process. Several things only the owner offers are also used:
the engine signs `api`'s tokens in process (`Engine.service_credentials("api")`).

IAM's NATS client (`IAMSecondaryAdapterNATSClient`) exists, but Nexus cannot run on it:

- It lacks 16 members Nexus calls:
  - 8 port methods that raise `NotImplementedError` on the client: `authorization_revision`,
    `link_user`, `view_as_verdict`, `set_self_grants`, `set_platform_grants`,
    `retire(d)_policies`, `legacy_scope_sets`, `drop_legacy_scope_sets`;
  - and `resolve_user`, `list_containers`, `list_catalogs`, `catalogs`, `user_name`,
    `move_policies`, `rewrite_names` (which takes a callback) and the store's batch reads.
- A client engine cannot sign for `api`.
- IAM is the per-request hot path (#1789). Over NATS, every check of every worker would land in the
  one engine process, the bottleneck S3 is meant to remove.

## Decision

### 1. Three process modes, one key

`ABI_PROCESS_MODE` (environment) wins over `api.process_mode` (configuration). The modes are in
`naas_abi_core/engine/process_mode.py`:

| Mode | Command | What runs | HTTP |
|---|---|---|---|
| `all` (default) | `python -m naas_abi_core.apps.api.api` | the engine and the API, as before | every route, plus `/healthz`, `/readyz` |
| `engine` | `python -m naas_abi_core.apps.engine` (or `ABI_PROCESS_MODE=engine` on the command above) | the serving engine, then each module's `on_engine_process()` | `/healthz`, `/readyz` only |
| `api` | `ABI_PROCESS_MODE=api python -m naas_abi_core.apps.api.api` | the API, on an engine of role `api` | every route, plus `/healthz`, `/readyz` |

Both split modes need the `nats:` block, and refuse to start without it. `engine` refuses a role
other than `serve`. `api` sets `ABI_ENGINE_ROLE=api` and refuses another explicit role. A split mode
is written to `ABI_PROCESS_MODE` for the modules to read (`current_process_mode`).

### 2. The engine process

The engine process loads the serving engine as before: lease, kernel services, callout, warden,
discovery, jobs, ontologies, collection backfill. Then, as the engine, it calls each module's new
`BaseModule.on_engine_process()` hook, which does nothing by default. Nexus's implementation runs its
platform pipeline and resolves the secrets key, so a first start stores it before an API process reads
it. A failure there shuts the engine down and stops the process. It mounts no `/agents`, no module API
and no Nexus.

### 3. The API process: an engine of role `api`

`nats.engine.role: api` (or `ABI_ENGINE_ROLE=api`) is a client engine in every way but one:

- It takes no lease, serves nothing on NATS and hosts no jobs. It loads no ontologies, provisions no
  IdP and keeps no engine key.
- Every kernel service is the existing NATS client (`EngineNATSDependencies.build_clients`), as for
  a client engine: object storage, triple store, vector store, dataset, document, KV, cache, secret,
  email, events, activity log, coding environment, source control, the model registry and the bus.
  These are the same facade types Nexus has today.
- **IAM and identity are in process, on the store the serving engine shares**
  (`EngineServiceLoader.load_identity_services`, handed to `build_clients(iam=, identity=)`), as the
  serving engine's modules have them today. It signs its own tokens with IAM's keys
  (`issuer_source`), so `service_credentials("api")` and the delegations work unchanged. Like the
  serving engine, it attaches the built-in IdP and IAM's remote listers.
- At start it waits up to `nats.engine.serving_wait_seconds` (120 by default) for the serving
  engine's IAM to answer at `abi.iam.v1.jwks`. Then it refuses (`ServingEngineUnreachable`), naming
  what to start.
- It refuses to start (`SigningKeysNotShared`) unless it can read the private half of a live signing
  key the engine published. A process that could not would publish keys of its own and retire the
  engine's (`services/iam/tokens.py`).
- It warns when IAM's store is local to the host (SQLite): only a filesystem both processes share
  makes that work.

Nothing else changes in the API process. Nexus's lifespan runs there as before: the boot section
under the advisory lock, the after-boot work under the claims of #1795. Only Nexus's `api(app)` skips
the platform pipeline when the mode is `api`.

### 4. Health and readiness

| Endpoint | Engine process | API process |
|---|---|---|
| `GET /healthz` | 200 `{"status": "alive"}` | 200 `{"status": "alive"}` |
| `GET /readyz` | 200 once loaded, its modules' work done and serving; 503 `loading`, or `standby` (a rollout standby until it takes the lease) | 200 once the start-up hooks ran; in `api` mode only while the serving engine answers (checked at most every 5 s); 503 `starting` or `engine unreachable` |

## Consequences

- One process (`all`) is unchanged: no new key is required and the existing suites pass. Local
  development, `abi dev`, `abi stack` and current deployments do not change unless they opt in.
- The API workers of S3 run in `api` mode. They claim no lease and run no pipeline or jobs, and IAM's
  work is shared among them. The kernel services are served once, by the engine process.
- **What `api` mode requires:** the engine process up first, on the same NATS account; IAM's store
  shared (PostgreSQL; `services.iam.store`); and the same secret adapters as the engine (the same
  `.env` and `.env.sidecar`, which hold IAM's signing keys, or the same environment).
- **IAM coherence across processes** is the one the S1 ADR already counts on (item 11): every
  process follows the store's revision at most every 2 s and hears `abi.iam.v1.changed`. Several
  `IAMService` instances on one store already happened: a standby engine loads one next to the
  serving engine. Key rotation is decided from the store (`tokens.py`), whichever process signs
  first. With shared secrets every process can sign with the new key.
- **Calls from Nexus with no remote path, and what was chosen:** IAM (16 members) and `api`'s token
  signing stay in process on the shared store, as above. `engine.modules`, `engine.configuration`,
  `engine.job_owners()` and the model registry's in-memory side are local by nature: every process
  that loads the modules has them. Nothing else in Nexus calls the engine in process.
- `nexus.coordination.*` (the S1 broadcast): the API process connects as the broker's `engine` user
  (`nats.nats_url`), as the single process did, so its subjects need nothing new. An API process
  that logs in as a module instead would need them in its manifest. That is not this layout.
- Pools: each API process opens IAM's pool (`services.iam.store.pool_size`) and Nexus's own. The
  engine process opens the kernel services'. S3 sizes them per process within `max_connections`.

### Left to S3

- N workers per API container, `min(4, cores)` by default.
- `NEXUS_SECRETS_KEY` required when the API runs more than one worker. The engine process makes the
  key on a first start, but an API worker that starts before it has stored the key would still make
  its own.
- Socket.IO on WebSocket only.
- Pool sizing per process, and the 150-user load at 1, 2 and 4 workers.

## Deployment: a Compose example

Two services from one image and one configuration. They share the project directory (the
configuration, `.env` and `.env.sidecar`), Postgres for IAM's store, and the broker. Only the API is
published (behind Caddy or Traefik). The engine's health port stays on the internal network.

```yaml
x-abi: &abi
  image: ghcr.io/example/abi:latest      # the project's image
  working_dir: /app
  volumes:
    - .:/app                             # config.yaml, .env, .env.sidecar (IAM's signing keys)
  networks: [abi-network]
  depends_on:
    postgres: {condition: service_healthy}
    nats: {condition: service_healthy}

services:
  engine:
    <<: *abi
    command: ["uv", "run", "--no-dev", "python", "-m", "naas_abi_core.apps.engine"]
    environment:
      ENV: prod
      ABI_ENGINE_PORT: "9880"            # /healthz and /readyz only
    networks: [abi-network, nats-monitor]
    healthcheck:
      test: ["CMD-SHELL", "curl -fsS http://localhost:9880/readyz >/dev/null"]
      interval: 10s
      timeout: 5s
      start_period: 3m
      retries: 6
    stop_grace_period: 90s               # above nats.engine.drain_seconds

  api:
    <<: *abi
    command: ["uv", "run", "--no-dev", "python", "-m", "naas_abi_core.apps.api.api"]
    environment:
      ENV: prod
      ABI_PROCESS_MODE: api              # an engine of role api: IAM in process, the rest over NATS
      ABI_PORT: "9879"
    depends_on:
      engine: {condition: service_healthy}
    healthcheck:
      test: ["CMD-SHELL", "curl -fsS http://localhost:9879/readyz >/dev/null"]
      interval: 10s
      timeout: 5s
      start_period: 3m
      retries: 6
```

The configuration needs `nats:` (the engine's `nats_url`, `auth_callout`, `discovery`) and
`services.iam.store.adapter: postgres`. `nats.engine.serving_wait_seconds` bounds how long an API
container waits for the engine when both start together.
