"""Who an announcement is for, as IAM decides it. The platform's are everyone's who is signed
in. A workspace's are its people's: who may list its members, which every level does but
External viewer (a client's people on a portal, who see nothing else of the workspace: ADR
``20261217_external_viewer_level``). An organization's are for who may read it
(``GetOrganization``) and for the people of its workspaces: somebody invited to a workspace
alone holds nothing at the organization, and is listed among its people."""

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

# What tells a workspace's people from its External viewers.
PEOPLE = "ListWorkspaceMembers"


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
            return await AUTHZ.allowed_in_any(PEOPLE, user=user, workspaces=workspaces, id="-")
        return await AUTHZ.allowed(PEOPLE, user=user, workspace=place.id, id="-")

    async def organization_of(self, workspace_id: str) -> str | None:
        container = await AUTHZ.container_of(workspace_id)
        return org_of(container) if container is not None else None
