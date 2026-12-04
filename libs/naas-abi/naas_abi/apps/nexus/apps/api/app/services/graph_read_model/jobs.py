"""The reconciliation as an Orchestrations job, and the read model's start.

``graph_read_model_rebuild`` is a job of the ``naas_abi`` module (``ABIModule``),
scheduled every ``REBUILD_EVERY`` and started by Platform Settings › Knowledge graph's
Rebuild (``{"full": true}`` counts every graph again). It catches what was written
outside Nexus: agents, imports, direct SPARQL. In NATS mode only, as every job; without
a jobs host, Rebuild runs the same rebuild in the API process.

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
REBUILD_EVERY = "30m"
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

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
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
    """At API startup: projections from worker threads run on this loop, and the read
    model is reconciled once in the background (what changed while the API was down;
    what is missing, in memory, is everything)."""
    global _startup_task
    service = get_graph_read_model()
    service.bind_loop(asyncio.get_running_loop())
    from naas_abi_core.engine.call_context import as_service_account

    with as_service_account("api"):
        _startup_task = asyncio.get_running_loop().create_task(_logged(service, False))


__all__ = [
    "JOBS_OWNER",
    "REBUILD_EVERY",
    "REBUILD_JOB",
    "REBUILD_TIMEOUT",
    "rebuild_inline",
    "report_json",
    "run_rebuild_job",
    "start_graph_read_model",
]
