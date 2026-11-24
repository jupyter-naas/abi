"""The organization a workspace belongs to, read from the Nexus database."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, WorkspaceModel
from sqlalchemy import select


async def workspace_organization(workspace_id: str) -> tuple[str, str] | None:
    """``(organization id, slug)`` of the workspace; None for a workspace in no
    organization, or none at all."""
    async with AsyncSessionLocal() as db:
        found = await db.execute(
            select(OrganizationModel.id, OrganizationModel.slug)
            .join(WorkspaceModel, WorkspaceModel.organization_id == OrganizationModel.id)
            .where(WorkspaceModel.id == workspace_id)
        )
        row = found.first()
    return (str(row[0]), str(row[1])) if row is not None else None
