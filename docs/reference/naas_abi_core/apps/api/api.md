# `naas_abi_core.apps.api.api`

## What it is
- FastAPI application entrypoint for the Naas ABI Core API.
- Lazily loads the runtime `Engine`, then dynamically mounts:
  - agent APIs under `/agents`
  - workflow/pipeline/tool process APIs when present
  - module-defined routes and module public assets
- Serves a simple HTML landing page, and the OpenAPI schema with custom Swagger/ReDoc pages when `api.docs_enabled` allows them (unset: local development only, i.e. `ENV` unset, `local` or `dev`, and `ENVIRONMENT` not `production`). Otherwise `/openapi.json` answers API key holders only, and there are no Swagger/ReDoc pages.
- Enforces an API key (`ABI_API_KEY`) via bearer auth, from the `Authorization: Bearer <token>` header only. A `?token=` query parameter is refused.

## Public API

### Application objects
- `app: fastapi.FastAPI`
  - Base FastAPI instance (`docs_url=None`, `redoc_url=None`, `openapi_url=None`); `mount_api_docs` adds the docs routes when they are enabled.

- `get_app() -> fastapi.FastAPI`
  - Refuses to start (`WeakAbiApiKeyError`) when `ABI_API_KEY` is a placeholder, shorter than 32 characters or retired.
  - Loads runtime routes once (engine/module/agent mounting) and returns the configured `app`.

- `get_served_app()`
  - `get_app()` behind `proxy_headers.ProxyHeadersMiddleware`: what `api()` serves.
  - In case of startup failure, attempts to shut down and forget the engine.

### Server runner
- `api() -> None`
  - Runs Uvicorn using runtime configuration.
  - Reload mode only with `api.reload: true` or `ABI_API_RELOAD=true`, which `abi dev up` sets (off by default; uses factory string target `naas_abi_core.apps.api.api:get_served_app`, watches `src/`, logs a warning at startup). In NATS mode without reload, the process exits when NATS is gone for good (`naas_abi_sdk.lifeline`), so its supervisor restarts it.
  - Uvicorn's log level is `api.log_level`, `info` when unset; neither reload nor `LOG_LEVEL` changes it.

### Auth / security
- `class HeaderBearer(HTTPBearer)` (former name `QueryOrHeaderBearer`)
  - Security scheme extracting a bearer token from the `Authorization` header only.

- `oauth2_scheme`
  - Alias to `api_key_scheme` kept for backward compatibility with modules importing `oauth2_scheme`.

- `is_token_valid(token: str = Depends(api_key_scheme))`
  - Dependency that validates the provided token via `naas_abi_core.apps.api.abi_api_key_auth.is_abi_api_token_valid`.
  - Raises `401` if invalid.

### Routers (mounted dynamically)
- `agents_router: APIRouter` (prefix `/agents`, protected)
- `pipelines_router: APIRouter` (prefix `/pipelines`, protected; included only if it has routes)
- `workflows_router: APIRouter` (prefix `/workflows`, protected; included only if it has routes)
- `tools_router: APIRouter` (prefix `/tools`, protected; included only if it has routes)

### Endpoints defined in this module
- `GET /branding/{name}` (no schema)
  - Serves configured logo/favicon files when they are local files.
- `GET /openapi.json`, `GET /docs`, `GET /redoc` (no schema)
  - OpenAPI schema, Swagger UI and ReDoc using configured favicon. Mounted only when `api_docs_enabled(...)` is true; otherwise only `/openapi.json`, behind the API key.
- `GET /` (no schema)
  - HTML landing page rendered from `API_LANDING_HTML`.

### Utilities
- `api_docs_enabled(configuration: ApiConfiguration, env: str | None) -> bool`
  - `api.docs_enabled` when set; otherwise true only for `ENV` unset, `local` or `dev`.
- `mount_openapi_schema(target: FastAPI, *, dependencies=None) -> None`
  - Registers `/openapi.json` on `target`, with optional route dependencies.
- `mount_api_docs(target: FastAPI, *, title: str, favicon_url: str) -> None`
  - Registers `/openapi.json`, `/docs` and `/redoc` on `target`.
- `resolve_branding_asset(configured: str) -> tuple[str, str | None]`
  - Resolves configured branding paths/URLs into a browser URL and optional local file path.
- `trusted_proxy_ips() -> str`
  - Returns `FORWARDED_ALLOW_IPS` or the default allowlist (loopback + private networks).
- `trusted_cors_origins(origins, environment) -> list[str]`
  - The CORS origins; `https://` ones only when `ENVIRONMENT=production`.
- `get_git_tag() -> str`
  - Determines OpenAPI version from `git describe --tags`, else `VERSION`, else `v0.0.1`.
- `custom_openapi()`
  - Generates OpenAPI schema and injects `info.x-logo`.

### Initialization test
- `test_init() -> None`
  - Logs and prints `API_INIT_TEST_PASSED`.

## Configuration/Dependencies

### Runtime configuration
Loaded via `EngineConfiguration.load_configuration()`:
- `api_runtime_configuration.title`, `description`
- `api_runtime_configuration.logo_path`, `favicon_path`
- `api_runtime_configuration.cors_origins` (mutated to include `ABI_CORS_EXTRA_ORIGINS`)
- `api_runtime_configuration.host`, `port`
- `api_runtime_configuration.reload` (default `false`; local development only)
- `api_runtime_configuration.log_level` (uvicorn's; default `info`)

### Environment variables
- `ABI_HOST`, `ABI_PORT`: override configured host/port.
- `ABI_API_RELOAD`: overrides `api.reload` (`true`/`false`, also `1`/`0`, `yes`/`no`, `on`/`off`); `abi dev up` sets it to `true` unless it is already exported.
- `ABI_CORS_EXTRA_ORIGINS`: comma-separated extra CORS origins appended at runtime.
- `FORWARDED_ALLOW_IPS`: the proxies whose forwarded headers count: addresses, networks, `*` or host names (resolved every 30 s); defaults to loopback + private networks. The deploy templates name their proxy (`caddy`, `dokploy-traefik`).
- `ENVIRONMENT=production`: docs off unless `api.docs_enabled`, `https://` CORS origins only.
- `TEST_INIT=true` or `--test-init`: run `test_init()` instead of starting the server.

### Static assets
- Mounts `naas_abi_core/assets` at `/static`.
- If `logo_path`/`favicon_path` are local files, they are served via `/branding/<basename>`.

### Engine / module integration
Runtime route loading:
- Instantiates and loads `Engine()` on first use.
- For each module:
  - Instantiates agents (`agent.New()`) and mounts agent APIs via `runtime_agent.as_api(agents_router)`.
  - Mounts module process APIs via `naas_abi_core.utils.process_api.mount_module_processes(...)`.
  - Optionally mounts module public assets from `<module_root>/assets/public` under:
    - `/modules/<module.__class__.__module__.replace('.', '/')>/assets/public`
  - Calls `module.api(app)` to add module routes.
- Adds `AppHtmlAbiKeyMiddleware` (from `naas_abi_core.apps.api.abi_api_key_auth`) after routes are loaded.
- Attempts background warmup via `IntentMapper.warm_all_in_background()` (best-effort).

## Usage

### Run the API server (in-process)
```python
from naas_abi_core.apps.api.api import api

api()
```

### Run with Uvicorn (recommended for reload)
```bash
uvicorn naas_abi_core.apps.api.api:get_served_app --factory
```

### Call a protected endpoint (header token)
```python
import requests

base = "http://localhost:9879"
token = "your-api-key"

# Header token
requests.get(f"{base}/agents", headers={"Authorization": f"Bearer {token}"}).raise_for_status()
```

## Caveats
- Runtime routes are loaded lazily; importing `app` directly does not load engine/module routes until `get_app()` is called.
- `/pipelines`, `/workflows`, and `/tools` routers are only included if routes were registered (they may not appear at all).
- Engine shutdown is handled in the FastAPI lifespan; if startup fails after engine load, the code attempts to shut the engine down early to release resources.
