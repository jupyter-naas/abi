# ABI kernel API

> Scope: `libs/naas-abi-core/naas_abi_core/apps/api/`. Canonical reference for the FastAPI kernel.

## Purpose

The kernel HTTP app. Every loaded **Expose** process that actually registers routes becomes an endpoint. Agents already were. Workflows, pipelines, and module tools now follow the same rule.

Empty stubs do not appear in OpenAPI. A LangChain-only `BaseTool` stays agent-internal.

## Files

| File | Role |
|---|---|
| `api.py` | FastAPI app, auth, `_load_runtime_routes` |
| `abi_api_key_auth.py` | The deployment key (`ABI_API_KEY`): its strength, the bearer check, the `/app-html/` check |
| `proxy_headers.py` | `X-Forwarded-For` / `X-Forwarded-Proto` from the proxies `FORWARDED_ALLOW_IPS` names (addresses, networks or host names) |
| `openapi_doc.py` | Landing HTML and tag copy |
| `../utils/process_api.py` | Instantiate processes; mount `as_api` or a default `run()` POST |

## What `_load_runtime_routes` mounts

1. **Agents** (`/agents`): `agent.New()` then `agent.as_api(agents_router)`. Unchanged.
2. **Workflows** (`/workflows`): every `module.workflows` instance through `mount_module_processes`.
3. **Pipelines** (`/pipelines`): same for `module.pipelines`.
4. **Tools** (`/tools`): only items on `module.tools` that implement `as_api`. No invented `POST /tools/{name}` for LangChain tools.

`/workflows`, `/pipelines`, and `/tools` routers are included only when they have routes, so OpenAPI does not advertise dead tags.

5. **Module routes**: each module's `api(app)` hook, through `module_routes.mount_module_apis`. Every route and mount a module adds there answers only a request with a credential the engine accepts (`ABI_API_KEY`, or one a registered validator vouches for: the `/app-html/` check), else 401. A module opts out explicitly (`BaseModule`): `api_checks_its_callers = True` when every route it mounts checks its caller itself (`naas_abi`, which mounts the Nexus API), or `unguarded_api_paths` for public files (logos, portraits) and routers with their own caller check (People, Personnel Cockpit). The guard finds the route a request reaches as the router does (same routes, same order, same scope; never the URL rebuilt from `Host`), and runs innermost, inside CORS. `/app-html/` keeps its own middleware (`AppHtmlAbiKeyMiddleware`): an ASGI middleware over HTTP and WebSocket scopes alike, which takes `ABI_API_KEY` as a bearer only, a validator's grant as a bearer or a `?token=`, and never a cookie (the `abi_app_html_token` cookie it once stamped from a `?token=` let a crafted link plant someone else's grant).

Discovery happens in `BaseModule.on_load` (class walk). Instantiation happens in `on_initialized` (services are up). See [module/AGENTS.md](../../module/AGENTS.md).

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
```

`process_api_test.py` uses fixture workflows, pipelines, and tools. It does not invent customer agents.

`api_test.py` boots the real engine. It needs a working local config. If ABI services are missing, report that rather than weakening the test.

## API reference pages

`/openapi.json`, `/docs` and `/redoc` are public only when `api_docs_enabled` is true: `api.docs_enabled` when the config sets it, otherwise on for local development (`ENV` unset, `local` or `dev`, and `ENVIRONMENT` not `production`) and off for any other `ENV`. When they are off, `/docs` and `/redoc` are not mounted and `/openapi.json` asks for the API key.

## Local curl

After `abi dev up` (API port from `abi dev ports`):

```bash
# Auth: there is no token endpoint. Send the configured ABI_API_KEY as
# `Authorization: Bearer <key>`, as in the examples below (`abi dev up`
# generates it into .env). A `?token=<key>` is refused.

# OpenAPI: agent paths stay; process paths appear only when live
curl -s "http://127.0.0.1:<api-port>/openapi.json" | python -c \
  "import json,sys; p=json.load(sys.stdin)['paths'];
print('\n'.join(sorted(k for k in p if k.startswith(('/agents','/workflows','/pipelines','/tools')))))"

# Example default run() (only if that class is loaded and constructible)
curl -s -X POST "http://127.0.0.1:<api-port>/workflows/<slug>" \
  -H "Authorization: Bearer ${ABI_API_KEY:?set it from .env}" \
  -H "Content-Type: application/json" \
  -d '{}'
```

## Decision: the deployment key, production and forwarded addresses (#914)

Decision:

- `ABI_API_KEY` is strong or the API does not start: `get_app()` raises
  `WeakAbiApiKeyError` (`RetiredAbiApiKeyError` for a published value) for a known
  placeholder (`placeholder`, `changeme`, ...), fewer than 32 characters, or fewer
  than 8 distinct characters; `is_abi_api_token_valid` never accepts such a value.
  Unset stays allowed: every key route then refuses. The CLI generates the key
  (`ensure_api_key`: `abi dev up`, `abi stack start`) and replaces a weak one.
- The key is read from `Authorization: Bearer` only (`extract_bearer_token`). A
  `?token=` stays a channel for the grants a registered validator checks (an
  `/app-html/` link opens from a URL), never for the key. A bearer equal to a
  `?token=` of the same request is a query credential: the web host's `/app-html/`
  proxy copies the query token into the header. `HeaderBearer` is the
  scheme of `/agents`, `/workflows`, `/pipelines` and `/tools`; `QueryOrHeaderBearer`
  is its former name.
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
  trusts nobody. The landing page `/` sends its own CSP (its inline style by
  hash, no script), which the Nexus default policy leaves in place. Unset, it is loopback plus the private networks. The
  templates name their proxy only: `caddy`, `dokploy-traefik`.

Consequences:

- A project whose `.env` holds a hand-written short key stops at start with a
  message: `abi stack start` / `abi dev up` replace it, or set one of 32+ random
  characters.
- A script that passed the key in the URL gets 401: send the header.
- Behind another proxy (a CDN, a load balancer), set `FORWARDED_ALLOW_IPS` to it.
  A container that joins a network of the API under the alias `caddy` or
  `dokploy-traefik` makes the name answer twice: the proxy is then trusted no more
  (a warning in the log), and every client shares its address until the alias is
  gone. It is fail-closed: no container can name the client. The coding stack's
  Docker guard reserves these names for workspaces.
- Tests: `abi_api_key_auth_test.py`, `api_docs_test.py`, `api_cors_test.py`,
  `proxy_headers_test.py`, `api_run_test.py`.

Issue: [jupyter-naas/abi#1202](https://github.com/jupyter-naas/abi/issues/1202). Related: #1195 (CLI / Nexus list), #1011 (engine catalog).
