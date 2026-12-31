"""The reconciliation as an Orchestrations job, and the read model's start.

``graph_read_model_rebuild`` is a job of the ``naas_abi`` module (``ABIModule``), on no
schedule: Platform Settings › Knowledge graph's Rebuild starts it (``{"full": true}``
counts every graph again). A write through the triple store counts its graph itself
(``adapters/primary/triple_store_events.py``); a graph's page recounts it by hand. In
NATS mode only, as every job; without a jobs host, Rebuild runs the same rebuild in the
API process.

A job runs on its host's loop, which is not the API's: it reads and writes Nexus's
tables on an engine of its own (``NullPool``), disposed when it ends.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
    build_graph_read_model,
    configured_kind,
    get_graph_read_model,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import RebuildReport
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.service import (
    GraphReadModelService,
)

logger = logging.getLogger(__name__)

JOBS_OWNER = "naas_abi"
REBUILD_JOB = "graph_read_model_rebuild"
REBUILD_TIMEOUT = timedelta(hours=2)

_startup_task: asyncio.Task[Any] | None = None
_inline_task: asyncio.Task[Any] | None = None


def report_json(report: RebuildReport) -> dict[str, Any]:
    data = asdict(report)
    data["started_at"] = report.started_at.isoformat()
    data["finished_at"] = report.finished_at.isoformat()
    return data


async def run_rebuild_job(payload: dict[str, Any] | None) -> dict[str, Any]:
    """The job's handler: rebuild from the sources of this process's read model, on a
    database engine of this loop's own."""
    from naas_abi.apps.nexus.apps.api.app.services.registry_bootstrap import (
        initialize_nexus_service_registry,
    )
    from naas_abi_core.engine.call_context import as_service_account

    full = bool((payload or {}).get("full"))
    initialize_nexus_service_registry()  # binds the sources of the process's read model
    process = get_graph_read_model()
    if configured_kind() != "sql":
        # In memory: the process's own store is the only one there is.
        with as_service_account("api"):
            return report_json(await process.rebuild(full=full))
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(settings.database_url, poolclass=NullPool, hide_parameters=True)
    try:
        service = build_graph_read_model("sql", lambda: engine)
        service.bind_sources(process.graph_source, process.ontology_source)
        with as_service_account("api"):
            return report_json(await service.rebuild(full=full))
    finally:
        await engine.dispose()


def rebuild_inline(service: GraphReadModelService, full: bool) -> bool:
    """Rebuild in this process, in the background (no jobs host). False when one is
    already running here."""
    global _inline_task
    if service.rebuilding or (_inline_task is not None and not _inline_task.done()):
        return False
    from naas_abi_core.engine.call_context import as_service_account

    with as_service_account("api"):
        _inline_task = asyncio.get_running_loop().create_task(_logged(service, full))
    return True


async def _logged(service: GraphReadModelService, full: bool) -> None:
    try:
        report = await service.rebuild(full=full)
        logger.info(
            "Read model rebuilt: %d graphs, %d ontologies, %d counted, %d failed",
            report.graphs,
            report.ontologies,
            report.stats,
            len(report.failed),
        )
    except Exception:  # noqa: BLE001 - the next rebuild tries again
        logger.exception("Read model: rebuild failed")


def start_graph_read_model() -> None:
    """At API startup: projections from worker threads run on this loop, the triple
    store's writes count their graphs, and the read model is reconciled once in the
    background (graphs with no stats; in memory, that is every graph)."""
    global _startup_task
    service = get_graph_read_model()
    service.bind_loop(asyncio.get_running_loop())
    from naas_abi_core.engine.call_context import as_service_account

    with as_service_account("api"):
        _listen_to_triple_store(service)
        _startup_task = asyncio.get_running_loop().create_task(_logged(service, False))


def _listen_to_triple_store(service: GraphReadModelService) -> None:
    """The engine's events, when it has them: without, only Nexus's own writes and the
    hand-made recounts count a graph again."""
    from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.primary.triple_store_events import (  # noqa: E501
        listen_to_triple_store,
    )

    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if not services.events_available():
            logger.info("Read model: no event service; the store's writes are not heard")
            return
        listen_to_triple_store(services.events, service)
    except Exception:  # noqa: BLE001 - the API starts all the same
        logger.exception("Read model: listening to the triple store's writes failed")


__all__ = [
    "JOBS_OWNER",
    "REBUILD_JOB",
    "REBUILD_TIMEOUT",
    "rebuild_inline",
    "report_json",
    "run_rebuild_job",
    "start_graph_read_model",
]
