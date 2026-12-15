"""The prepared archives of this API process: built at start, stopped at shutdown.

``start_archive_jobs`` wires the service on Nexus's database (``SqlArchiveJobStore``)
and the engine's object storage (``ObjectStorageArchiveExports``), with
``files.archive.background`` of the settings, and starts its worker
(``InProcessArchiveRunner``: the purge at once, then hourly, in the one API process
whose claim lands). The routes reach the
service through ``archive_jobs_service``; a test installs its own with
``use_archive_jobs``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.in_process_runner import (  # noqa: E501
    InProcessArchiveRunner,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.object_storage_exports import (  # noqa: E501
    ObjectStorageArchiveExports,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.sql import (
    SqlArchiveJobStore,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import ArchiveRunnerPort
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
    PreparedArchiveSettings,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveLimits
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.files_config import FilesArchiveBackgroundConfig
from naas_abi_core import logger
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

_SERVICE: ArchiveJobService | None = None
_RUNNER: ArchiveRunnerPort | None = None


def prepared_limits(config: FilesArchiveBackgroundConfig) -> ArchiveLimits:
    return ArchiveLimits(max_files=config.max_files, max_bytes=config.max_bytes, prepared=True)


def build_archive_jobs(
    storage: ObjectStorageService,
    engine: Callable[[], Any],
    config: FilesArchiveBackgroundConfig,
) -> tuple[ArchiveJobService, InProcessArchiveRunner]:
    service = ArchiveJobService(
        SqlArchiveJobStore(engine),
        ObjectStorageArchiveExports(storage),
        FilesService(storage=storage, archive_limits=prepared_limits(config)),
        PreparedArchiveSettings(
            max_per_user=config.max_per_user,
            retention=timedelta(hours=config.retention_hours),
        ),
    )
    from naas_abi.apps.nexus.apps.api.app.services.coordination import runtime as coordination

    runner = InProcessArchiveRunner(
        service, max_concurrent=config.max_concurrent, claims=coordination.job_claims()
    )
    return service, runner


async def start_archive_jobs() -> None:
    """Build the service on the engine's object storage and start its worker."""
    global _SERVICE, _RUNNER
    if _RUNNER is not None:
        return
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.core import database

    storage = ABIModule.get_instance().engine.services.object_storage
    service, runner = build_archive_jobs(
        storage, lambda: database.async_engine, nexus_config.settings.files.archive.background
    )
    await runner.start()
    _SERVICE, _RUNNER = service, runner
    logger.info("Prepared archives: worker started")


async def stop_archive_jobs() -> None:
    global _SERVICE, _RUNNER
    runner, _RUNNER, _SERVICE = _RUNNER, None, None
    if runner is not None:
        await runner.stop()


def archive_jobs_service() -> ArchiveJobService:
    """The service, for the routes: 503 when this process has none (no engine)."""
    if _SERVICE is None:
        raise HTTPException(status_code=503, detail="Prepared archives are not available")
    return _SERVICE


@contextmanager
def use_archive_jobs(service: ArchiveJobService | None) -> Iterator[None]:
    """Install ``service`` as this process's for a block (tests)."""
    global _SERVICE
    previous, _SERVICE = _SERVICE, service
    try:
        yield
    finally:
        _SERVICE = previous
