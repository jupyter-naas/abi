import sys
import time

_BOOT_T0 = time.monotonic()
print(
    f"[abi-boot] api module import started (pid={__import__('os').getpid()})",
    file=sys.stderr,
    flush=True,
)

import asyncio
import html
import inspect
import os
import subprocess
from collections.abc import Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from importlib.resources import files
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, params, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

# Authentication
from fastapi.security import HTTPBearer
from fastapi.staticfiles import StaticFiles

print(
    f"[abi-boot] heavy imports starting (+{time.monotonic() - _BOOT_T0:.2f}s)",
    file=sys.stderr,
    flush=True,
)
from naas_abi_core import logger

print(
    f"[abi-boot] naas_abi_core imported (+{time.monotonic() - _BOOT_T0:.2f}s)",
    file=sys.stderr,
    flush=True,
)

# Docs
from naas_abi_core.apps.api.openapi_doc import API_LANDING_DOCS_LINK, API_LANDING_HTML
from naas_abi_core.apps.api.readiness import Readiness
from naas_abi_core.apps.api.workers import worker_start_failed
from naas_abi_core.engine.api_workers import (
    ApiWorkersError,
    api_workers_of,
    check_api_workers,
    publish_api_workers,
)
from naas_abi_core.engine.Engine import Engine
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
    EngineConfiguration,
)
from naas_abi_core.engine.process_mode import (
    ProcessMode,
    apply_process_mode,
    process_mode_of,
)


def _load_api_runtime_configuration() -> tuple[ApiConfiguration, Any]:
    """The API's settings, and the engine's ``nats:`` block (None without NATS)."""
    try:
        configuration = EngineConfiguration.load_configuration()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            f"Failed to load API runtime configuration from engine configuration: {exc}"
        )
        return ApiConfiguration(), None
    return configuration.api, configuration.nats


class LazyEngine:
    def __init__(self):
        self._engine: Engine | None = None

    def get(self) -> Engine:
        if self._engine is None:
            runtime_engine = Engine()
            runtime_engine.load()
            self._engine = runtime_engine
        return self._engine

    def __getattr__(self, name: str):
        return getattr(self.get(), name)


engine = LazyEngine()
api_runtime_configuration, _nats_configuration = _load_api_runtime_configuration()
_nats_mode = _nats_configuration is not None


def _process_mode() -> ProcessMode:
    """``ABI_PROCESS_MODE``, else ``api.process_mode`` (#1796)."""
    return process_mode_of(api_runtime_configuration, os.environ)


async def _shutdown_engine() -> None:
    # Read the private attribute directly, not through LazyEngine.__getattr__'s
    # proxy -- going through the proxy would lazily construct and load a whole
    # new Engine() just to shut down something that, in the common case (app
    # never actually served a request needing it), was never loaded.
    runtime_engine = engine._engine
    if runtime_engine is None:
        return
    logger.debug("api: shutting down engine (NATS primary adapters, if any)")
    # Engine.shutdown() is synchronous (it bridges to async NATS calls via
    # nats_runtime.run_coro internally, same as every other engine-loading
    # entry point) -- run it off the event loop so a slow drain can't block
    # the rest of the shutdown sequence.
    await asyncio.to_thread(runtime_engine.shutdown)


def _abandon_engine() -> None:
    """Shut down and forget the engine of an app that failed to start.

    The engine loads first, so by then it may hold the ownership lease, serve
    the kernel subjects and host jobs. Without this, the dying process keeps
    them until it exits, and the next engine waits a whole lease period.
    """
    runtime_engine, engine._engine = engine._engine, None
    if runtime_engine is None:
        return
    try:
        runtime_engine.shutdown()
    except Exception as exc:  # noqa: BLE001 - the start failure is what to report
        logger.warning(
            f"api: shutting down the engine of a failed start failed: {exc!r}"
        )


async def _run_handlers(handlers: list) -> None:
    for handler in list(handlers):
        result = handler()
        if inspect.isawaitable(result):
            await result


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Modules attach start and stop hooks to this app's router
    # (``app.router.on_startup`` / ``app.router.on_shutdown``) -- Nexus does, to
    # run its migrations and seeds (see
    # naas_abi/apps/nexus/apps/api/app/main.py::_register_startup_handlers).
    # Passing ``lifespan=`` to FastAPI replaces its default lifespan, which is
    # the ONLY thing that would otherwise run those hooks (and it does so
    # silently: no warning is raised for hooks added after construction). So
    # run them explicitly here, and tear the engine down last: it is the
    # dependency the modules' shutdown hooks may still need.
    try:
        await _run_handlers(app.router.on_startup)
    except BaseException as exc:
        await asyncio.to_thread(_abandon_engine)
        if not isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
            # One worker of several: stop them all rather than be restarted
            # into the same failure (``workers.py``).
            worker_start_failed(f"start-up failed: {exc!r}")
        raise
    app.state.started = True
    try:
        yield
    finally:
        app.state.started = False
        try:
            await _run_handlers(app.router.on_shutdown)
        finally:
            await _shutdown_engine()


# Init API
TITLE = api_runtime_configuration.title
DESCRIPTION = api_runtime_configuration.description
# /openapi.json, /docs and /redoc are mounted below, according to
# api_docs_enabled.
app = FastAPI(
    title=TITLE,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=_lifespan,
)


def resolve_branding_asset(configured: str) -> tuple[str, str | None]:
    """Turn a configured logo/favicon value into a browser-loadable URL.

    Returns ``(url, local_file)``:

    - ``http(s)://…`` is used as is; ``local_file`` is ``None``.
    - A path to an existing file is served from ``/branding/<basename>``;
      ``local_file`` is its absolute path.
    - Anything else falls back to the bundled asset with the same basename
      under ``/static/``; ``local_file`` is ``None``.
    """
    if configured.startswith(("http://", "https://")):
        return configured, None
    name = os.path.basename(configured)
    if os.path.isfile(configured):
        return f"/branding/{name}", os.path.abspath(configured)
    return f"/static/{name}", None


logo_url, _logo_file = resolve_branding_asset(api_runtime_configuration.logo_path)
favicon_url, _favicon_file = resolve_branding_asset(
    api_runtime_configuration.favicon_path
)
_branding_files: dict[str, str] = {
    os.path.basename(path): path for path in (_logo_file, _favicon_file) if path
}

# Allow callers (e.g. `abi dev`) to inject additional origins at runtime so
# the config file does not need to know about dynamically-allocated dev ports.
# We mutate the shared Pydantic object — not just a local copy — so downstream
# consumers (Nexus CORSMiddleware, Socket.IO) which read
# `app.state.abi_cors_origins = engine.api_configuration.cors_origins`
# see the same expanded list.
_extra_origins_env = os.environ.get("ABI_CORS_EXTRA_ORIGINS", "")
for _extra in (o.strip() for o in _extra_origins_env.split(",")):
    if _extra and _extra not in api_runtime_configuration.cors_origins:
        api_runtime_configuration.cors_origins.append(_extra)


def is_production(environment: str | None) -> bool:
    """``ENVIRONMENT=production``: the deploy templates' word for a deployed
    stack (Nexus reads the same variable). ``ENV`` only picks the config file
    (``local`` in the `abi deploy local` stack), so it cannot say this."""
    return (environment or "").strip().lower() == "production"


def trusted_cors_origins(origins: list[str], environment: str | None) -> list[str]:
    """The origins credentialed CORS answers. In production, ``https://`` ones
    only: script injected into a plain-HTTP page of an allowed origin would
    read the API's answers as the user."""
    if not is_production(environment):
        return list(origins)
    kept = [origin for origin in origins if origin.lower().startswith("https://")]
    dropped = [origin for origin in origins if origin not in kept]
    if dropped:
        logger.warning(
            f"CORS: ENVIRONMENT=production trusts https origins only; ignoring {dropped}"
        )
    return kept


origins = trusted_cors_origins(
    list(api_runtime_configuration.cors_origins), os.getenv("ENVIRONMENT")
)
logger.debug(f"CORS origins: {origins}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


static_dir = os.path.join(os.path.dirname(str(files("naas_abi_core"))), "assets")
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


_readiness: Readiness | None = None


def _readiness_probe() -> Any:
    """In ``api`` mode, how ``/readyz`` asks the serving engine whether it answers."""
    from naas_abi_core.engine.serving_engine import jwks_probe

    if _nats_configuration is None:
        return None
    return jwks_probe(_nats_configuration.nats_url)


def _current_readiness() -> Readiness:
    global _readiness
    mode = _process_mode()
    if _readiness is None or _readiness.mode != mode:
        _readiness = Readiness(mode, _readiness_probe() if mode == "api" else None)
    return _readiness


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    """The process is alive: whatever it is doing, it answers."""
    return {"status": "alive"}


@app.get("/readyz", include_in_schema=False)
def readyz() -> JSONResponse:
    """Ready to serve: start-up done, and in ``api`` mode the serving engine answers."""
    code, body = _current_readiness().check(
        started=bool(getattr(app.state, "started", False))
    )
    return JSONResponse(body, status_code=code)


@app.get("/branding/{name}", include_in_schema=False)
def branding_asset(name: str):
    """Serve the logo/favicon configured under ``api.logo_path`` / ``api.favicon_path``."""
    path = _branding_files.get(name)
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return FileResponse(path)


# Proxies whose X-Forwarded-For the API believes, when FORWARDED_ALLOW_IPS is
# unset (a bare run, `abi dev`): loopback plus private networks. A client
# reaching the API directly cannot pick the IP that rate limits and audit logs
# key on. The deploy templates set FORWARDED_ALLOW_IPS to their proxy by name
# (`caddy`, `dokploy-traefik`): other containers on a shared network are
# private addresses too (proxy_headers.py).
_DEFAULT_TRUSTED_PROXIES = (
    "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"
)


def trusted_proxy_ips() -> str:
    return os.environ.get("FORWARDED_ALLOW_IPS") or _DEFAULT_TRUSTED_PROXIES


# The deployment's key, from the Authorization header only: a ``?token=`` URL
# ends in access logs, browser history and Referer headers. The key is
# configured out of band (``ABI_API_KEY``); no route ever issues it.
class HeaderBearer(HTTPBearer):
    async def __call__(self, request: Request) -> str | None:  # type: ignore[override]
        from naas_abi_core.apps.api.abi_api_key_auth import extract_bearer_token

        token = extract_bearer_token(request)
        if token:
            return token
        if self.auto_error:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return None


# Former name, kept so modules that import it keep loading. It reads the
# header only now.
QueryOrHeaderBearer = HeaderBearer

api_key_scheme = HeaderBearer(scheme_name="ABI API key")

# Former name, kept so modules that import ``oauth2_scheme`` keep loading.
oauth2_scheme = api_key_scheme


# Update the token validation dependency
async def is_token_valid(token: str = Depends(api_key_scheme)):
    """The credential of a request to the engine's own API (``/agents``,
    ``/pipelines``, ``/workflows`` and ``/tools``): the deployment's key
    (``ABI_API_KEY``) and nothing else.

    Keys of IAM (a person's ``abi_pk_``, a service account's ``abi_sk_``) are
    refused here on purpose. These routes run an agent, a pipeline, a workflow
    or a tool and decide nothing themselves: only the core-service calls made
    further down are checked by IAM, so a key's limit and its owner's policies
    would not bound what the invocation does, nor what it does with the
    deployment's own credentials. The deployment key is the one credential
    here."""
    from naas_abi_core.apps.api.abi_api_key_auth import is_abi_api_token_valid

    if not is_abi_api_token_valid(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _call_as_api_key_holder()
    return True


def _call_as_api_key_holder() -> None:
    """The rest of this request runs as ``api``: the deployment's key holder.

    The deployment's one shared key is the credential of these routes, and it
    calls as ``api``, which holds the enumerated ``builtin.api`` policy. A request
    already acting for a signed-in user keeps its context. Set in the request's
    own task, so the endpoint (and a sync endpoint's worker thread, which
    copies the context) sees it, and no other request does.
    """
    from naas_abi_core.engine.call_context import (
        current_call_context,
        service_account,
        set_call_context,
    )

    context = current_call_context()
    if context.principal.kind == "anonymous":
        set_call_context(replace(context, principal=service_account("api")))


# Create Agents API Router
agents_router = APIRouter(
    prefix="/agents",
    tags=["Agents"],
    responses={401: {"description": "Unauthorized"}},
    dependencies=[Depends(is_token_valid)],  # Apply token verification
)

# Create Pipelines API Router
pipelines_router = APIRouter(
    prefix="/pipelines",
    tags=["Pipelines"],
    responses={401: {"description": "Unauthorized"}},
    dependencies=[Depends(is_token_valid)],  # Apply token verification
)

# Create Workflows API Router
workflows_router = APIRouter(
    prefix="/workflows",
    tags=["Workflows"],
    responses={401: {"description": "Unauthorized"}},
    dependencies=[Depends(is_token_valid)],  # Apply token verification
)

# Create Tools API Router. Only Expose tools that register routes are mounted.
# LangChain BaseTool instances stay agent-internal.
tools_router = APIRouter(
    prefix="/tools",
    tags=["Tools"],
    responses={401: {"description": "Unauthorized"}},
    dependencies=[Depends(is_token_valid)],
)


def get_git_tag():
    try:
        tag = subprocess.check_output(["git", "describe", "--tags"]).strip().decode()
    except Exception as _:  # noqa: BLE001
        # if file VERSION exists, use it
        if os.path.exists("VERSION"):
            with open("VERSION", "r") as f:
                tag = f.read().strip()
        else:
            tag = "v0.0.1"
    return tag


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    openapi_schema = get_openapi(
        title=TITLE,
        description=DESCRIPTION,
        version=get_git_tag(),
        routes=app.routes,
        # tags=TAGS_METADATA,
    )
    openapi_schema["info"]["x-logo"] = {
        "url": logo_url,
        "altText": "Logo",
    }
    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi  # type: ignore[method-assign]


# ENV values of local development: the compose templates set ``local``, the
# local image ``dev``, and a bare ``uv run`` or the test suite sets none.
_LOCAL_DEVELOPMENT_ENVS = frozenset({"", "local", "dev"})


def api_docs_enabled(
    configuration: ApiConfiguration, env: str | None, environment: str | None = None
) -> bool:
    """Whether the API serves ``/openapi.json``, ``/docs`` and ``/redoc``.

    ``api.docs_enabled`` decides when it is set. Unset, the pages are served
    for local development only: ENV unset, ``local`` or ``dev``, and
    ENVIRONMENT not ``production`` (the deploy templates set it; their ENV
    still picks the config file, ``local`` included).
    """
    if configuration.docs_enabled is not None:
        return configuration.docs_enabled
    if is_production(environment):
        return False
    return (env or "").strip().lower() in _LOCAL_DEVELOPMENT_ENVS


def mount_openapi_schema(
    target: FastAPI, *, dependencies: Sequence[params.Depends] | None = None
) -> None:
    """Serve ``target``'s OpenAPI schema at ``/openapi.json``."""

    @target.get("/openapi.json", include_in_schema=False, dependencies=dependencies)
    def openapi_schema():
        return JSONResponse(target.openapi())


def mount_api_docs(target: FastAPI, *, title: str, favicon_url: str) -> None:
    """Serve the OpenAPI schema and its Swagger UI and ReDoc pages on ``target``."""
    mount_openapi_schema(target)

    @target.get("/docs", include_in_schema=False)
    def overridden_swagger():
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title=title,
            swagger_favicon_url=favicon_url,
        )

    @target.get("/redoc", include_in_schema=False)
    def overridden_redoc():
        return get_redoc_html(
            openapi_url="/openapi.json",
            title=title,
            redoc_favicon_url=favicon_url,
        )


DOCS_ENABLED = api_docs_enabled(
    api_runtime_configuration, os.getenv("ENV"), os.getenv("ENVIRONMENT")
)
if DOCS_ENABLED:
    mount_api_docs(app, title=TITLE, favicon_url=favicon_url)
else:
    # No pages, but callers holding the API key still read the schema.
    mount_openapi_schema(app, dependencies=[Depends(is_token_valid)])


def render_landing_html(
    title: str, description: str, logo: str, favicon: str, *, docs: bool = True
) -> str:
    """Fill the landing template. Config values are escaped; URLs are attribute-escaped.

    ``docs``: whether the API serves ``/redoc``; without it the page links no documentation.
    """
    return (
        API_LANDING_HTML.replace("[DOCS_LINK]", API_LANDING_DOCS_LINK if docs else "")
        .replace("[TITLE]", html.escape(title))
        .replace("[DESCRIPTION]", html.escape(description))
        .replace("[LOGO_URL]", html.escape(logo, quote=True))
        .replace("[FAVICON_URL]", html.escape(favicon, quote=True))
    )


def landing_policy(page: str = API_LANDING_HTML) -> str:
    """The landing page's own Content-Security-Policy: its one inline style by
    hash, its logo and favicon, no script. A deployed stack's strict default
    policy (no inline style) would leave the page unstyled."""
    import base64
    import hashlib
    import re

    styles = re.findall(r"<style>(.*?)</style>", page, re.DOTALL)
    hashes = " ".join(
        "'sha256-"
        + base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
        + "'"
        for style in styles
    )
    style_src = hashes or "'none'"
    return (
        "default-src 'none'; "
        f"style-src {style_src}; "
        "img-src 'self' data: https:; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    )


_LANDING_POLICY = landing_policy()


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def root():
    return HTMLResponse(
        render_landing_html(
            TITLE, DESCRIPTION, logo_url, favicon_url, docs=DOCS_ENABLED
        ),
        headers={"Content-Security-Policy": _LANDING_POLICY},
    )


def _load_runtime_routes():
    if getattr(app.state, "runtime_routes_loaded", False):
        return

    runtime_engine = engine.get()

    # Add agents to the API
    all_agents: list = []
    for module in runtime_engine.modules.values():
        for agent in module.agents:
            if agent is not None:
                all_agents.append(agent.New())
            else:
                logger.warning("Skipping agent (missing API key)")

    # Sort agents by name and add to router
    for runtime_agent in sorted(all_agents, key=lambda item: item.name):
        logger.debug(f"Adding agent to API: {runtime_agent.name}")
        runtime_agent.as_api(agents_router)

    from naas_abi_core.utils.process_api import mount_module_processes

    mount_module_processes(
        runtime_engine.modules.values(),
        workflows_router=workflows_router,
        pipelines_router=pipelines_router,
        tools_router=tools_router,
    )

    # Include routers only once. Process routers stay out of OpenAPI when
    # empty so Workflows / Pipelines / Tools tags are not advertised as live.
    app.include_router(agents_router)
    if pipelines_router.routes:
        app.include_router(pipelines_router)
    if workflows_router.routes:
        app.include_router(workflows_router)
    if tools_router.routes:
        app.include_router(tools_router)

    for module in runtime_engine.modules.values():
        public_dir = os.path.join(module.module_root_path, "assets", "public")
        if os.path.isdir(public_dir):
            module_url_path = module.__class__.__module__.replace(".", "/")
            mount_path = f"/modules/{module_url_path}/assets/public"
            logger.debug(f"Mounting module public assets: {mount_path} -> {public_dir}")
            app.mount(
                mount_path,
                StaticFiles(directory=public_dir),
                name=f"module-{module_url_path.replace('/', '-')}-public",
            )

    # What each module mounts answers only a request with a credential the
    # engine accepts, unless the module lists the path in unguarded_api_paths.
    from naas_abi_core.apps.api.module_routes import mount_module_apis

    mount_module_apis(app, runtime_engine.modules.values())

    # Protect /app-html/ with ABI_API_KEY (same channels as /agents). Added last
    # so it runs outermost — before per-app object-storage middlewares.
    from naas_abi_core.apps.api.abi_api_key_auth import AppHtmlAbiKeyMiddleware

    app.add_middleware(AppHtmlAbiKeyMiddleware)

    # Kick off background warmup of every IntentMapper's vector index. We
    # deferred this work out of agent __init__ to keep boot fast; doing it
    # now in the background means the index is normally ready before the
    # first chat request arrives. If a request does race it, the request's
    # `_ensure_index` call will block briefly on the same lock and reuse
    # whatever the warmup has already built.
    try:
        from naas_abi_core.services.agent.beta.IntentMapper import IntentMapper

        IntentMapper.warm_all_in_background()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Could not start intent-index warmup thread: {exc}")

    app.state.runtime_routes_loaded = True


def get_app() -> FastAPI:
    from naas_abi_core.apps.api.abi_api_key_auth import refuse_weak_abi_api_key
    from naas_abi_core.engine.call_context import as_service_account

    # Before the engine loads: the API apart from the engine (``api``) loads an
    # engine of role api, and a mode that cannot run stops the start.
    apply_process_mode(
        _process_mode(),
        nats_configured=_nats_mode,
        environ=os.environ,
        configured_role=_nats_configuration.engine.role
        if _nats_configuration is not None
        else "serve",
    )
    # Before the engine loads: a weak or retired key stops the start, it is
    # not served.
    refuse_weak_abi_api_key()
    try:
        # Still boot: agents resolve their models, modules seed data, and the
        # warmup thread starts here. The engine's own work, for no caller.
        with as_service_account("engine"):
            _load_runtime_routes()
    except BaseException:
        _abandon_engine()
        raise
    _report_database_pools()
    return app


def get_served_app():
    """``get_app()`` behind the forwarded-headers middleware, outermost: every
    middleware and route sees the client the trusted proxy names."""
    from naas_abi_core.apps.api.proxy_headers import ProxyHeadersMiddleware

    return ProxyHeadersMiddleware(get_app(), trusted_proxy_ips())


def _report_database_pools() -> None:
    """Log the PostgreSQL connections the deployment can open: the kernel
    services' pools and each module's (``database_pools``), per process, for
    this API's worker count; warn above ``ABI_DB_MAX_CONNECTIONS`` (#1797)."""
    from naas_abi_core.engine.api_workers import current_api_workers
    from naas_abi_core.engine.pool_budget import (
        kernel_pool_shares,
        max_connections_budget,
        report_pool_budget,
    )

    try:
        runtime_engine = engine.get()
        workers = current_api_workers(os.environ)
        shares = kernel_pool_shares(
            runtime_engine.configuration.services,
            mode=_process_mode(),
            workers=workers,
            environ=os.environ,
        )
        for module in runtime_engine.modules.values():
            shares.extend(module.database_pools(workers))
        report_pool_budget(shares, max_connections_budget(os.environ, logger), logger)
    except Exception as exc:  # noqa: BLE001 - a log line never stops the start
        logger.warning(f"api: the PostgreSQL pools could not be counted: {exc!r}")


def get_worker_app():
    """The app of one worker of several (``ABI_API_WORKERS`` > 1, #1797).

    Each worker is its own process: it stops when NATS is gone for good (its
    supervisor, uvicorn, starts another), and a worker that cannot start stops
    every worker (``workers.worker_start_failed``) instead of being restarted
    into the same error.
    """
    if _nats_mode:
        from naas_abi_sdk.lifeline import exit_on_connection_loss

        exit_on_connection_loss()
    try:
        # Behind the forwarded-headers middleware, as one process is: a worker
        # sees the client the trusted proxy names, not the proxy (#904).
        return get_served_app()
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        worker_start_failed(f"{type(exc).__name__}: {exc}")
        raise


# Uvicorn's levels (uvicorn.config.LOG_LEVELS), and loguru's names for them.
_UVICORN_LOG_LEVELS = ("critical", "error", "warning", "info", "debug", "trace")
_LOG_LEVEL_ALIASES = {"warn": "warning", "success": "info", "fatal": "critical"}


def _uvicorn_log_level(configured: str | None) -> str:
    """Uvicorn's log level: ``api.log_level``, else info.

    Neither tied to reload nor to LOG_LEVEL (DEBUG in the local stacks): at
    debug, uvicorn logs the WebSocket handshake's request headers, session
    cookies included. Only an explicit ``api.log_level: debug`` does that.
    """
    if not configured or not configured.strip():
        return "info"
    level = configured.strip().lower()
    level = _LOG_LEVEL_ALIASES.get(level, level)
    if level in _UVICORN_LOG_LEVELS:
        return level
    logger.warning(
        f"api: api.log_level={configured!r} is not a uvicorn log level "
        f"({', '.join(_UVICORN_LOG_LEVELS)}); using info"
    )
    return "info"


def _reload_enabled(configured: bool) -> bool:
    """``ABI_API_RELOAD`` when set (``abi dev up`` sets it), else ``api.reload``."""
    value = os.environ.get("ABI_API_RELOAD", "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    if value:
        logger.warning(
            f"api: ABI_API_RELOAD={value!r} is neither true nor false; "
            f"using api.reload ({configured})"
        )
    return configured


def _api_workers(reload_enabled: bool) -> int:
    """The worker count (``ABI_API_WORKERS``, else ``api.workers``), checked
    against the mode: several workers need ``ABI_PROCESS_MODE=api``."""
    try:
        workers = api_workers_of(api_runtime_configuration, os.environ)
        check_api_workers(workers, mode=_process_mode(), reload=reload_enabled)
    except ApiWorkersError as exc:
        logger.error(f"api: {exc}")
        raise SystemExit(f"api: {exc}") from None
    return workers


def _accepts(uvicorn: Any, option: str) -> bool:
    """Whether this uvicorn's ``Config`` takes ``option`` (older ones lack some)."""
    config = getattr(uvicorn, "Config", None)
    if config is None:
        return True
    try:
        return option in inspect.signature(config).parameters
    except (TypeError, ValueError):
        return False


def _serve_workers(uvicorn: Any, run_kwargs: dict, workers: int) -> None:
    """Serve with ``workers`` uvicorn workers, each loading its own app.

    This process loads no engine: it checks the mode, hands the count to the
    workers (``ABI_API_WORKERS``, which sizes their pools) and supervises them.
    A worker that cannot start stops them all; this process then exits 1 with
    the worker's reason.
    """
    from naas_abi_core.apps.api.workers import (
        WORKER_APP,
        WORKER_HEALTHCHECK_SECONDS,
        WorkerStartFailed,
        start_failure,
        start_failure_record,
    )

    # The checks each worker repeats, once here before any of them starts.
    apply_process_mode(
        _process_mode(),
        nats_configured=_nats_mode,
        environ=os.environ,
        configured_role=_nats_configuration.engine.role
        if _nats_configuration is not None
        else "serve",
    )
    publish_api_workers(workers, os.environ)
    logger.info(
        f"api: {workers} workers on {run_kwargs['host']}:{run_kwargs['port']}, "
        "each with its own engine of role api"
    )
    worker_kwargs: dict = {"app": WORKER_APP, "factory": True, "workers": workers}
    if _accepts(uvicorn, "timeout_worker_healthcheck"):
        # Uvicorn 0.30 and later: it pings and replaces its workers.
        worker_kwargs["timeout_worker_healthcheck"] = WORKER_HEALTHCHECK_SECONDS
    with start_failure_record() as record:
        uvicorn.run(**run_kwargs, **worker_kwargs)
        failure = start_failure(record)
    if failure:
        logger.error(f"api: a worker could not start, the API stops:\n{failure}")
        raise WorkerStartFailed(f"api: a worker could not start: {failure}")


def api():
    if _process_mode() == "engine":
        # The engine alone: no API app, only its health endpoints.
        from naas_abi_core.apps.engine import engine_process

        engine_process.main()
        return
    print(
        f"[abi-boot] api() entered, starting uvicorn (+{time.monotonic() - _BOOT_T0:.2f}s)",
        file=sys.stderr,
        flush=True,
    )
    import uvicorn

    reload_enabled = _reload_enabled(api_runtime_configuration.reload)
    workers = _api_workers(reload_enabled)
    if _nats_mode and not reload_enabled and workers == 1:
        # NATS gone for good stops this process, so its supervisor restarts it,
        # instead of an engine that serves nothing (naas_abi_sdk.lifeline). Not
        # with reload: the reloader would not restart a worker that exits.
        from naas_abi_sdk.lifeline import exit_on_connection_loss

        exit_on_connection_loss()
    host = os.environ.get("ABI_HOST", api_runtime_configuration.host)
    port = int(os.environ.get("ABI_PORT", api_runtime_configuration.port))

    run_kwargs: dict = {
        "host": host,  # nosec B104 - default binds all interfaces per configuration
        "port": port,
        "reload": reload_enabled,
        # The app reads the forwarded headers itself (get_served_app): it
        # also trusts a proxy by its name.
        "proxy_headers": False,
        "log_level": _uvicorn_log_level(api_runtime_configuration.log_level),
    }

    if workers > 1:
        _serve_workers(uvicorn, run_kwargs, workers)
        return
    if reload_enabled:
        logger.warning(
            "api: auto-reload is on (api.reload or ABI_API_RELOAD): uvicorn watches "
            "src/ and restarts the engine on every change. For local development only."
        )
        run_kwargs["app"] = "naas_abi_core.apps.api.api:get_served_app"
        run_kwargs["factory"] = True
        # Watch application Python under src only. `libs/naas-abi` is a symlink
        # into the Nexus tree (tsx, .next-dev). kg.py and TTL are data, not
        # API code: saving them used to stack WatchFiles reloads during Engine.load.
        run_kwargs["reload_dirs"] = ["src"]
        run_kwargs["reload_excludes"] = [
            "*_test.py",
            "kg.py",
            "**/kg.py",
            "*.ttl",
            "**/*.ttl",
            "*.tsx",
            "*.ts",
            "*.css",
            "*.json",
            ".next",
            ".next-dev",
            "node_modules",
        ]
    else:
        run_kwargs["app"] = get_served_app()

    uvicorn.run(**run_kwargs)


def test_init():
    logger.info("✅ API initialization completed successfully")
    print("API_INIT_TEST_PASSED")


if __name__ == "__main__":
    import sys

    if "--test-init" in sys.argv or os.environ.get("TEST_INIT") == "true":
        test_init()
    else:
        api()
