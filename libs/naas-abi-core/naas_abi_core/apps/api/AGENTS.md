# ABI kernel API

> Scope: `libs/naas-abi-core/naas_abi_core/apps/api/`. Canonical reference for the FastAPI kernel.

## Purpose

The kernel HTTP app. Every loaded **Expose** process that actually registers routes becomes an endpoint. Agents already were. Workflows, pipelines, and module tools now follow the same rule.

Empty stubs do not appear in OpenAPI. A LangChain-only `BaseTool` stays agent-internal.

## Files

| File | Role |
|---|---|
| `api.py` | FastAPI app, auth, `_load_runtime_routes` |
| `abi_api_key_auth.py` | Bearer / query-token check |
| `readiness.py` | `/readyz`: start-up done; in `api` mode, the serving engine answers |
| `workers.py` | Several uvicorn workers: the worker factory's import string, and a worker that cannot start stopping them all |
| `../engine/engine_process.py` | The engine alone (`python -m naas_abi_core.apps.engine`): health endpoints only |
| `openapi_doc.py` | Landing HTML and tag copy |
| `../utils/process_api.py` | Instantiate processes; mount `as_api` or a default `run()` POST |

## What `_load_runtime_routes` mounts

1. **Agents** (`/agents`): `agent.New()` then `agent.as_api(agents_router)`. Unchanged.
2. **Workflows** (`/workflows`): every `module.workflows` instance through `mount_module_processes`.
3. **Pipelines** (`/pipelines`): same for `module.pipelines`.
4. **Tools** (`/tools`): only items on `module.tools` that implement `as_api`. No invented `POST /tools/{name}` for LangChain tools.

`/workflows`, `/pipelines`, and `/tools` routers are included only when they have routes, so OpenAPI does not advertise dead tags.

5. **Module routes**: each module's `api(app)` hook, through `module_routes.mount_module_apis`. Every route and mount a module adds there answers only a request with a credential the engine accepts (`ABI_API_KEY`, or one a registered validator vouches for: the `/app-html/` check), else 401. A module opts out explicitly (`BaseModule`): `api_checks_its_callers = True` when every route it mounts checks its caller itself (`naas_abi`, which mounts the Nexus API), or `unguarded_api_paths` for public files (logos, portraits) and routers with their own caller check (People, Personnel Cockpit). The guard finds the route a request reaches as the router does (same routes, same order, same scope; never the URL rebuilt from `Host`), and runs innermost, inside CORS. `/app-html/` keeps its own middleware.

Discovery happens in `BaseModule.on_load` (class walk). Instantiation happens in `on_initialized` (services are up). See [module/AGENTS.md](../../module/AGENTS.md).

## Process modes and health (#1796)

`ABI_PROCESS_MODE` (else `api.process_mode`): `all` (default, the engine and this API in one
process), `engine` (the serving engine alone: `python -m naas_abi_core.apps.engine`, or this module
with the mode set; it builds no API app) or `api` (this API on an engine of role `api`: every kernel
service over NATS, IAM and identity in process on the shared store; no lease, jobs or platform
pipeline). `get_app()` checks the mode before the engine loads (`apply_process_mode`): the split modes
need `nats:`. In every mode the app serves `GET /healthz` (alive) and `GET /readyz` (200 once the
start-up hooks ran; in `api` mode only while the serving engine answers its JWKS on NATS, checked at
most every 5 s). Modules do their once-per-deployment work in `BaseModule.on_engine_process()`, called
in the engine process only. Decision, requirements and a Compose example: ADR
`docs/adr/20261204_engine_process_apart.md`.

## Several workers (#1797)

`ABI_API_WORKERS` (else `api.workers`, default 1) is the number of uvicorn workers. More than 1
needs `ABI_PROCESS_MODE=api` and no auto-reload; otherwise `api()` refuses to start and says why
(`engine/api_workers.py`). With N > 1, the parent process loads no engine: it writes the count to
`ABI_API_WORKERS` and runs uvicorn with `workers=N` and the factory `get_worker_app`. Each worker
(a spawned interpreter) builds its own app, so each loads an engine of role `api` and runs the
modules' start-up, once. A worker exits when NATS is gone for good and uvicorn replaces it. A
worker that cannot start records why (`ABI_API_START_FAILURE_FILE`) and stops the supervisor, so
the API exits 1 with the reason instead of restarting workers into the same error. After the app
is built, each process logs the PostgreSQL connections the deployment can open
(`engine/pool_budget.py`, plus each module's `database_pools(workers)`) and warns above
`ABI_DB_MAX_CONNECTIONS`. ADR `docs/adr/20261205_api_workers.md`; Compose override and load
runbook in `docs/perf/`.

## Default `run()` POST

If `as_api` adds no routes, the kernel registers `POST /{class_slug}` only when:

- the class overrides `run` (not `Workflow.run` / `Pipeline.run`)
- the first parameter is a Pydantic model

`rdflib.Graph` results are returned as `{"format": "turtle", "data": "..."}`.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/utils/process_api_test.py -v
uv run pytest libs/naas-abi-core/naas_abi_core/module/ModuleComponentLoader_test.py -v
uv run pytest libs/naas-abi-core/naas_abi_core/apps/api/api_test.py -v
uv run pytest libs/naas-abi-core/naas_abi_core/apps/api/api_docs_test.py -v
uv run pytest libs/naas-abi-core/naas_abi_core/apps/api/api_process_mode_test.py libs/naas-abi-core/naas_abi_core/apps/api/readiness_test.py libs/naas-abi-core/naas_abi_core/apps/engine -v
```

`apps/engine/two_process_integration_test.py` starts the engine and the API in `api` mode as two
processes on a real broker (needs `nats-server`), then the API with two workers, and a 2-worker API
with no engine that must stop instead of restarting its workers. `api_serve_workers_test.py` and
`workers_test.py` cover the worker count, the refusals and the stop-all path without a broker.

`process_api_test.py` uses fixture workflows, pipelines, and tools. It does not invent customer agents.

`api_test.py` boots the real engine. It needs a working local config. If ABI services are missing, report that rather than weakening the test.

## API reference pages

`/openapi.json`, `/docs` and `/redoc` are public only when `api_docs_enabled` is true: `api.docs_enabled` when the config sets it, otherwise on for local development (`ENV` unset, `local` or `dev`) and off for any other `ENV`. When they are off, `/docs` and `/redoc` are not mounted and `/openapi.json` asks for the API key.

## Local curl

After `abi dev up` (API port from `abi dev ports`):

```bash
# Auth: there is no token endpoint. Send the configured ABI_API_KEY as
# `Authorization: Bearer <key>` (or `?token=<key>`), as in the examples below.

# OpenAPI: agent paths stay; process paths appear only when live
curl -s "http://127.0.0.1:<api-port>/openapi.json" | python -c \
  "import json,sys; p=json.load(sys.stdin)['paths'];
print('\n'.join(sorted(k for k in p if k.startswith(('/agents','/workflows','/pipelines','/tools')))))"

# Example default run() (only if that class is loaded and constructible)
curl -s -X POST "http://127.0.0.1:<api-port>/workflows/<slug>" \
  -H "Authorization: Bearer ${ABI_API_KEY:-abi}" \
  -H "Content-Type: application/json" \
  -d '{}'
```

Issue: [jupyter-naas/abi#1202](https://github.com/jupyter-naas/abi/issues/1202). Related: #1195 (CLI / Nexus list), #1011 (engine catalog).
