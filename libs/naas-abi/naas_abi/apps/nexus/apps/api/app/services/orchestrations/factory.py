"""Wires the orchestrations service over the jobs admin and the workflows' run owners."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.orchestrations.service import (
    OrchestrationsService,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.factory import (
    build_jobs_admin,
    get_jobs_admin,
)

_service: OrchestrationsService | None = None


def build_orchestrations_service(
    audit_engine: Callable[[], Any], sessions: Callable[[], Any]
) -> OrchestrationsService:
    """A service on database handles of the caller's own: an agent tool runs on its own
    event loop, where the API's pool (``get_orchestrations_service``) may not be used.
    ``audit_engine`` gives the engine the jobs admin audits on, ``sessions`` the sessions
    the run owners are read and recorded in."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.services.workflows.adapters.secondary.sql import (
        SqlRunOwners,
    )

    return OrchestrationsService(
        build_jobs_admin(ABIModule.get_instance().engine, audit_engine), SqlRunOwners(sessions)
    )


def get_orchestrations_service() -> Any:
    """FastAPI dependency: one per API process, built on first use."""
    global _service
    if _service is None:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.workflows.adapters.secondary.sql import (
            SqlRunOwners,
        )

        _service = OrchestrationsService(get_jobs_admin(), SqlRunOwners(AsyncSessionLocal))
    return _service
