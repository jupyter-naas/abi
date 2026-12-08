"""The engine alone (``ABI_PROCESS_MODE=engine``, #1796).

It loads the serving engine: the kernel services on NATS, the auth callout and
the connection warden, discovery, the ownership lease, the module jobs and
schedules, the ontologies. Then each module does its once-per-deployment work
(``BaseModule.on_engine_process``: Nexus runs its platform pipeline). Its HTTP
port serves two endpoints and nothing else, no ``/agents``, no module API:

* ``GET /healthz``: the process is alive (200);
* ``GET /readyz``: 200 once the engine is loaded, its modules' work done, and it
  serves the kernel services; 503 while it loads, or while it stands by for a
  rollout (``nats.engine.rollout_id``) until it takes the lease.

Run with ``python -m naas_abi_core.apps.engine``, or with
``ABI_PROCESS_MODE=engine python -m naas_abi_core.apps.api.api``.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from naas_abi_core import logger


class EngineProcess:
    """One engine's life in the engine process: ``start``, ``ready``, ``stop``."""

    def __init__(self, engine_factory: Callable[[], Any]) -> None:
        self._factory = engine_factory
        self._engine: Any = None
        self._started = False
        self._lock = threading.Lock()

    def start(self) -> None:
        """Load the engine, then run each module's ``on_engine_process`` as the
        engine. A failure shuts the engine down (its lease, its subjects) and is
        raised: the process must not report ready with half its work done."""
        from naas_abi_core.engine.call_context import as_service_account

        engine = self._factory()
        self._engine = engine
        try:
            engine.load()
            with as_service_account("engine"):
                for module in list(engine.modules.values()):
                    work = getattr(module, "on_engine_process", None)
                    if callable(work):
                        work()
        except BaseException:
            try:
                engine.shutdown()
            except Exception as exc:  # noqa: BLE001 - the start failure is what to report
                logger.warning(f"engine: shutting down a failed start failed: {exc!r}")
            self._engine = None
            raise
        self._started = True
        logger.info("engine: loaded; this process serves no HTTP API")

    def status(self) -> str:
        """``loading``, ``standby`` (loaded, not serving yet) or ``ready``."""
        engine = self._engine
        if not self._started or engine is None:
            return "loading"
        return "ready" if getattr(engine, "serving", False) else "standby"

    def ready(self) -> bool:
        return self.status() == "ready"

    def stop(self) -> None:
        with self._lock:
            engine, self._engine = self._engine, None
            self._started = False
        if engine is not None:
            engine.shutdown()


def health_app(process: EngineProcess) -> FastAPI:
    """The engine process's HTTP app: ``/healthz`` and ``/readyz`` only. Its
    shutdown stops the engine."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await asyncio.to_thread(process.stop)

    app = FastAPI(
        title="ABI engine",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> JSONResponse:
        status = process.status()
        return JSONResponse(
            {"status": status, "mode": "engine"},
            status_code=200 if status == "ready" else 503,
        )

    return app


def engine_port(configured: int, environ: dict[str, str] | Any = os.environ) -> int:
    """``ABI_ENGINE_PORT``, else ``ABI_PORT``, else ``api.port``."""
    for name in ("ABI_ENGINE_PORT", "ABI_PORT"):
        value = str(environ.get(name, "")).strip()
        if value:
            return int(value)
    return configured


def main() -> None:
    """Load the serving engine and serve its health endpoints."""
    import uvicorn

    from naas_abi_core.engine.Engine import Engine
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        EngineConfiguration,
    )
    from naas_abi_core.engine.process_mode import (
        PROCESS_MODE_ENV,
        apply_process_mode,
    )

    configuration = EngineConfiguration.load_configuration()
    nats = configuration.nats
    # Modules read the mode (Nexus: whether its API runs here).
    os.environ[PROCESS_MODE_ENV] = "engine"
    apply_process_mode(
        "engine",
        nats_configured=nats is not None,
        environ=os.environ,
        configured_role=nats.engine.role if nats is not None else "serve",
    )
    # NATS gone for good stops this process, so its supervisor restarts it.
    from naas_abi_sdk.lifeline import exit_on_connection_loss

    exit_on_connection_loss()

    process = EngineProcess(Engine)
    process.start()
    api = configuration.api
    uvicorn.run(
        health_app(process),
        host=os.environ.get("ABI_HOST", api.host),  # nosec B104 - per configuration
        port=engine_port(api.port),
        log_level="info",
    )
