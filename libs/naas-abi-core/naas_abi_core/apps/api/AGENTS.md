# ABI kernel API

> Scope: `libs/naas-abi-core/naas_abi_core/apps/api/`. Canonical reference for the FastAPI kernel.

## Purpose

The kernel HTTP app: health and readiness probes, the landing page, module public assets, the routes each module mounts (`api(app)`), and module apps under `/app-html/`. It serves no invocation routes: no `/agents`, `/pipelines`, `/workflows` or `/tools`. Agents, workflows and pipelines are called through Nexus, where IAM decides each call (see "Decision: the engine HTTP API has no shared key").

## Files

| File | Role |
|---|---|
| `api.py` | FastAPI app, `_load_runtime_routes`, the start-up warning about the retired shared key (see the Decision below) |
| `app_html_auth.py` | Credential check of `/app-html/` and of the guarded module routes: registered validators only (`AppHtmlAuthMiddleware`, `require_app_html_token`, `check_app_html_request`) |
| `module_routes.py` | `mount_module_apis`: each module's `api(app)`, behind `ModuleRouteGuardMiddleware` |
| `proxy_headers.py` | `X-Forwarded-For` / `X-Forwarded-Proto` from the proxies `FORWARDED_ALLOW_IPS` names (addresses, networks or host names) |
| `readiness.py` | `/readyz`: start-up done; in `api` mode, the serving engine answers |
| `workers.py` | Several uvicorn workers: the worker factory's import string, and a worker that cannot start stopping them all |
| `../engine/engine_process.py` | The engine alone (`python -m naas_abi_core.apps.engine`): health endpoints only |
| `openapi_doc.py` | Landing HTML and tag copy |
| `../utils/process_api.py` | Instantiate processes; slugs and the live `run()` predicate of the workflow bridge; `as_api` or a default `run()` POST on a router the caller gives (the kernel does not call it) |

## What `_load_runtime_routes` mounts

0. **Boot agents, no route**: `build_boot_agents` builds each module's agents once (`agent.New()`) and keeps them on `app.state.boot_agents`. An agent that cannot be built stops the start (the engine shuts down), and the intent-index warmup finds their mappers alive.
1. **Module public assets**: `assets/public` of each module, under `/modules/<module path>/assets/public`.
2. **Module routes**: each module's `api(app)` hook, through `module_routes.mount_module_apis`. Every route and mount a module adds there answers only a request with a credential a registered validator vouches for (the `/app-html/` check), else 401. With no validator registered, nothing passes. Nexus's validator vouches for a link only on the `/app-html/` path the link opens, so with Nexus a guarded module route takes no credential: a module that serves callers checks them itself. A module opts out explicitly (`BaseModule`): `api_checks_its_callers = True` when every route it mounts checks its caller itself (`naas_abi`, which mounts the Nexus API), or `unguarded_api_paths` for public files (logos, portraits) and routers with their own caller check (People, Personnel Cockpit). The guard finds the route a request reaches as the router does (same routes, same order, same scope; never the URL rebuilt from `Host`), and runs innermost, inside CORS. `/app-html/` keeps its own middleware.
3. **`/app-html/`**: `AppHtmlAuthMiddleware`, added last so it runs outermost, over HTTP and WebSocket scopes. Links (`abi_gk_`) only, as a bearer or `?token=`; no cookie.

No agent, workflow, pipeline or tool is mounted: the kernel does not call `as_api`.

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

The kernel does not mount it. `process_api.mount_expose_process` (for an app that mounts a process on a router of its own) calls `as_api`; if that adds no routes, it registers `POST /{class_slug}` only when:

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

`api_test.py` imports the real app (it needs a working local config; if ABI services are missing, report that rather than weakening the test). It builds `_load_runtime_routes` on a fresh app for a fixture module, and checks that `/agents`, `/pipelines`, `/workflows` and `/tools` answer 404 and that the old key gets 401 on a module route and on `/app-html/` while a link passes. `app_html_auth_test.py` and `module_routes_test.py` check the same with no engine.

## API reference pages

`/openapi.json`, `/docs` and `/redoc` are public only when `api_docs_enabled` is true: `api.docs_enabled` when the config sets it, otherwise on for local development (`ENV` unset, `local` or `dev`, and `ENVIRONMENT` not `production`) and off for any other `ENV`. When they are off, none of the three is mounted (404, `mount_api_docs_if_enabled`).

## Local curl

After `abi dev up` (API port from `abi dev ports`):

```bash
# Probes
curl -s "http://127.0.0.1:<api-port>/healthz"
curl -s "http://127.0.0.1:<api-port>/readyz"

# OpenAPI (local development): no /agents, /workflows, /pipelines or /tools paths
curl -s "http://127.0.0.1:<api-port>/openapi.json" | python -c \
  "import json,sys; print('\n'.join(sorted(json.load(sys.stdin)['paths'])))"

# Run an agent: through Nexus, with a personal key (Nexus, Account, API keys)
curl -s -X POST "http://127.0.0.1:<nexus-api-port>/api/v1/chat/completions" \
  -H "Authorization: Bearer $NEXUS_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model": "<agent>", "messages": [{"role": "user", "content": "Hello"}]}'
```

## Decision: the engine HTTP API has no shared key

The engine API served `/agents`, `/pipelines`, `/workflows` and `/tools`, whose only credential was
the shared deployment key `ABI_API_KEY`: one key for every caller of a deployment, which ran as the
service account `api`. The module route guard, `/app-html/` and `/openapi.json` (docs off) also
accepted it. Nothing used the invocation routes (#1354, owner decisions Q42, Q43, Q45).

Decision:

- The engine serves no invocation routes: `/agents`, `/pipelines`, `/workflows` and `/tools` answer
  404. Agents, workflows and pipelines are called through Nexus, where IAM decides each call:
  - agents: Nexus `/api/v1/chat/completions` with a personal key `abi_pk_` (`module:UseAgent` in a
    workspace). Engine agents and agents published by remote modules alike: a remote agent is named
    by its key `<module>/<agent>`, or by its bare name when no other agent has it, and runs in the
    workspace the call is decided in (`?workspace_id=`, else one of the caller's own);
  - workflows and pipelines: Nexus `/api/workflows` (platform admins) or
    `/api/workspaces/{id}/workflows` (`module:RunWorkflow`, `module:RunPipeline`), through the
    `workflow.<slug>` / `pipeline.<slug>` bridge (NATS mode only);
  - tools: no replacement until the rework of the routes (follow-up proposal 259).
- The guard (`ModuleRouteGuardMiddleware`) and `/app-html/` accept only what a registered validator
  accepts. Nexus registers one for `abi_gk_` links, which opens only the `/app-html/` path of the
  link. Modules with their own checks keep `api_checks_its_callers` / `unguarded_api_paths`.
- `/openapi.json` is not mounted when the docs are off.
- `as_api` stays on agents, workflows and pipelines; the kernel does not mount it.
- If `ABI_API_KEY` is set, the API logs one warning (the variable name, never its value) and starts.
  It reads nothing else of it: the CLI keeps an existing `.env` line, and Dokploy loads `.env` into
  the engine, so the variable can still arrive.

Consequences:

- No credential is shared by all callers of a deployment. A script that used the key must move to a
  personal key through Nexus, or an `abi_gk_` link (`POST /api/apps/access-token`) for an app.
- The boot still builds every agent once (`build_boot_agents`, kept on `app.state.boot_agents`),
  with no route: a broken agent stops the start as before, and the intent-index warmup has the
  boot agents' mappers to warm. Nexus builds and caches its own instances for chat.
- A module route that a script called with the key now answers 401: the module must check its
  callers itself (`api_checks_its_callers`, `unguarded_api_paths`), as People and Personnel
  Cockpit do.
- Tests: `api_test.py`, `api_docs_test.py`, `app_html_auth_test.py`, `module_routes_test.py`, Nexus
  `main_public_routes_test.py`.

## Decision: production and forwarded addresses (#914)

Decision:

- `ENVIRONMENT=production` (set by the `abi deploy local` and `abi deploy dokploy`
  templates; Nexus reads the same variable) turns the docs off and keeps only the
  `https://` CORS origins (`trusted_cors_origins`). `ENV` keeps choosing the config
  file only (`local` in the deploy-local stack).
- The app reads the forwarded headers itself (`get_served_app`, uvicorn's
  `proxy_headers` off). `FORWARDED_ALLOW_IPS` takes addresses, networks, `*` and host
  names: a name is resolved off the event loop, again every 30 s. A name is one
  proxy: more than one address of a family (another container under the same
  alias) trusts none. A lookup that fails keeps the last good addresses for 60 s
  from when they were confirmed and retries after 5 s; a name never resolved
  trusts nobody. Unset, it is loopback plus the private networks. The
  templates name their proxy only: `caddy`, `dokploy-traefik`.
- The landing page `/` sends its own CSP (its inline style by hash, no script),
  which the Nexus default policy leaves in place.
- `/app-html/` (`AppHtmlAuthMiddleware`) is an ASGI middleware over HTTP and
  WebSocket scopes alike. It takes a validator's link as a bearer or a `?token=`,
  and never a cookie: the `abi_app_html_token` cookie it once stamped from a
  `?token=` let a crafted link plant someone else's grant (#904, Gn4, Fn2).

Consequences:

- Behind another proxy (a CDN, a load balancer), set `FORWARDED_ALLOW_IPS` to it.
  A container that joins a network of the API under the alias `caddy` or
  `dokploy-traefik` makes the name answer twice: the proxy is then trusted no more
  (a warning in the log), and every client shares its address until the alias is
  gone. It is fail-closed: no container can name the client. The coding stack's
  Docker guard reserves these names for workspaces.
- An app's page carries its link on each request it makes (a bearer or
  `?token=`): no cookie does it for the page.
- Tests: `app_html_auth_test.py`, `api_docs_test.py`, `api_cors_test.py`,
  `proxy_headers_test.py`, `api_run_test.py`.

Issue: [jupyter-naas/abi#1202](https://github.com/jupyter-naas/abi/issues/1202). Related: #1195 (CLI / Nexus list), #1011 (engine catalog).
