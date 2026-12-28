"""Who an announcement is for, as IAM decides it: the platform's are everyone's who is signed
in, a workspace's its people's (``GetWorkspace``), an organization's its people's: who may
read it (``GetOrganization``) or works in one of its workspaces. Somebody invited to a
workspace alone holds nothing at the organization, and is listed among its people."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    AudiencePort,
    Level,
    Place,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of


class IamAudience(AudiencePort):
    def __init__(self, workspaces_of: Callable[[str], Awaitable[Sequence[str]]]) -> None:
        # The ids of an organization's workspaces.
        self._workspaces_of = workspaces_of

    async def sees(self, user: Any, place: Place) -> bool:
        if place.level is Level.PLATFORM:
            return True
        if place.level is Level.ORGANIZATION:
            if await AUTHZ.allowed("GetOrganization", user=user, org=place.id):
                return True
            workspaces = [(place.id, one) for one in await self._workspaces_of(place.id)]
            return await AUTHZ.allowed_in_any("GetWorkspace", user=user, workspaces=workspaces)
        return await AUTHZ.allowed("GetWorkspace", user=user, workspace=place.id)

    async def organization_of(self, workspace_id: str) -> str | None:
        container = await AUTHZ.container_of(workspace_id)
        return org_of(container) if container is not None else None
