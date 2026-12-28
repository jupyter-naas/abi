"""Who an announcement is for, as IAM decides it: the platform's are everyone's who is signed
in, an organization's its people's (``GetOrganization``), a workspace's its people's
(``GetWorkspace``)."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    AudiencePort,
    Level,
    Place,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of


class IamAudience(AudiencePort):
    async def sees(self, user: Any, place: Place) -> bool:
        if place.level is Level.PLATFORM:
            return True
        if place.level is Level.ORGANIZATION:
            return await AUTHZ.allowed("GetOrganization", user=user, org=place.id)
        return await AUTHZ.allowed("GetWorkspace", user=user, workspace=place.id)

    async def organization_of(self, workspace_id: str) -> str | None:
        container = await AUTHZ.container_of(workspace_id)
        return org_of(container) if container is not None else None
