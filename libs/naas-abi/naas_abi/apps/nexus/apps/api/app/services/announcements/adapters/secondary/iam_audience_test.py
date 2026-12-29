"""Who an announcement reaches, on the access model of the levels: a workspace's people, and
not the External viewers of its portals."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.iam_audience import (
    IamAudience,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.port import PLATFORM, Level, Place
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.portals_test import (  # noqa: F401
    _portal_with_client,
    world,
)

ORG = Place(Level.ORGANIZATION, "org-1")
WS = Place(Level.WORKSPACE, "ws-1")
OTHER_WS = Place(Level.WORKSPACE, "ws-2")


async def workspaces_of(organization_id: str) -> list[str]:
    return {"org-1": ["ws-1", "ws-2"]}.get(organization_id, [])


@pytest.mark.parametrize("level", ["viewer", "member"])
async def test_the_people_of_a_workspace_are_its_organizations_too(world, level) -> None:  # noqa: F811
    await MEMBERSHIPS.grant(level, level, world.W)
    audience, person = IamAudience(workspaces_of), SimpleNamespace(id=level)
    seen = [place for place in (PLATFORM, ORG, WS, OTHER_WS) if await audience.sees(person, place)]
    assert seen == [PLATFORM, ORG, WS]


async def test_a_client_on_a_portal_sees_the_platforms_only(world) -> None:  # noqa: F811
    await _portal_with_client(world)
    audience, client = IamAudience(workspaces_of), SimpleNamespace(id="client")
    seen = [place for place in (PLATFORM, ORG, WS, OTHER_WS) if await audience.sees(client, place)]
    assert seen == [PLATFORM]
