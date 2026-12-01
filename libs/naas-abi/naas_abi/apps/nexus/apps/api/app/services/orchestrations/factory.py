"""Wires the orchestrations service over the jobs admin and the workflows' run owners."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.orchestrations.service import (
    OrchestrationsService,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.factory import get_jobs_admin

_service: OrchestrationsService | None = None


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
