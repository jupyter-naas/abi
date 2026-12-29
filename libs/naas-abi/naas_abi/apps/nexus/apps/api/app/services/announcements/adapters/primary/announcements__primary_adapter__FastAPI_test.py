"""The announcements' routes on a real IAM (``knowledge_team``: ``ws-1`` and ``ws-2`` of
``org-1``, a user of each role, ``root`` the platform admin, ``stranger`` in neither; here
also ``orgadmin``, who administers the organization, ``guest``, invited to ``ws-1`` alone, and
``outsider``, who works in ``org-2``)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.announcements import handlers
from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.primary import (
    announcements__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.iam_audience import (
    IamAudience,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.memory import (
    InMemoryAnnouncementsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.service import (
    AnnouncementsService,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    acting_as_header,
    client,
    knowledge_team,
)
from naas_abi.apps.nexus.apps.api.app.services.settings.ontologies.modules.SettingsEventOntology import (  # noqa: E501
    ConfigurationChange,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (
    change_event,
)

PLATFORM = "/api/platform/announcements"
ORG = "/api/organizations/org-1/announcements"
WS = "/api/workspaces/ws-1/announcements"
CURRENT = "/api/announcements/current"
ADMINS = {
    PLATFORM: {"root"},
    ORG: {"root", "orgadmin"},
    WS: {"root", "orgadmin", "owner", "admin"},
}
EVERYONE = {
    "root",
    "orgadmin",
    "owner",
    "admin",
    "member",
    "viewer",
    "owner2",
    "outsider",
    "stranger",
    "guest",
}


async def workspaces_of(organization_id: str) -> list[str]:
    return {"org-1": ["ws-1", "ws-2"], "org-2": ["ws-3"]}.get(organization_id, [])


@pytest.fixture
def service() -> Iterator[AnnouncementsService]:
    with knowledge_team() as nexus:
        nexus.grant("orgadmin", "admin", nexus.org("org-1"))
        nexus.grant("outsider", "member", nexus.org("org-2"))
        nexus.grant("outsider", "member", nexus.workspace("org-2", "ws-3"))
        # Invited to a workspace alone: no role at its organization.
        nexus.grant("guest", "member", nexus.workspace("org-1", "ws-1"))
        yield AnnouncementsService(InMemoryAnnouncementsStore(), IamAudience(workspaces_of))


async def call(service, user: str, method: str, path: str, **kw):
    app = FastAPI()
    app.include_router(handlers.router, prefix="/api/announcements")
    app.include_router(handlers.platform_router, prefix="/api/platform")
    app.include_router(handlers.organization_router, prefix="/api/organizations")
    app.include_router(handlers.workspace_router, prefix="/api/workspaces")
    app.dependency_overrides[routes.get_announcements_service] = lambda: service
    async with client(acting_as_header(app), user) as http:
        return await http.request(method, path, **kw)


def body(title: str = "Maintenance", **over) -> dict:
    ends_at = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    return {"type": "info", "title": title, "message": "", "ends_at": ends_at, **over}


async def announce(service, base: str, user: str = "root", **over) -> dict:
    made = await call(service, user, "POST", base, json=body(**over))
    assert made.status_code == 201, made.text
    assert made.json()["state"] == "draft"
    published = await call(service, user, "POST", f"{base}/{made.json()['id']}/publish")
    assert published.status_code == 200, published.text
    return published.json()


async def titles(service, user: str, **params) -> list[str]:
    read = await call(service, user, "GET", CURRENT, params=params)
    assert read.status_code == 200, read.text
    return [a["title"] for a in read.json()["announcements"]]


@pytest.mark.parametrize("base", [PLATFORM, ORG, WS])
async def test_the_administrators_of_a_level_write_there_and_nobody_else(service, base) -> None:
    for user in sorted(ADMINS[base]):
        found = await announce(service, base, user, title=user)
        path = f"{base}/{found['id']}"
        edited = await call(service, user, "PUT", path, json=body(title="Edited"))
        assert (edited.status_code, edited.json()["title"]) == (200, "Edited")
        withdrawn = await call(service, user, "POST", f"{path}/withdraw")
        assert withdrawn.json()["state"] == "withdrawn"
        draft = (await call(service, user, "POST", base, json=body())).json()
        assert (await call(service, user, "DELETE", f"{base}/{draft['id']}")).status_code == 204
    found = await announce(service, base)
    path = f"{base}/{found['id']}"
    for user in sorted(EVERYONE - ADMINS[base]):
        for method, where, kw in (
            ("GET", base, {}),
            ("POST", base, {"json": body()}),
            ("PUT", path, {"json": body()}),
            ("POST", f"{path}/publish", {}),
            ("POST", f"{path}/withdraw", {}),
            ("DELETE", path, {}),
        ):
            answer = await call(service, user, method, where, **kw)
            assert answer.status_code == 403, (user, method, where)


async def test_each_level_reaches_its_own_people_and_nobody_else(service) -> None:
    for base, title in ((PLATFORM, "platform"), (ORG, "org"), (WS, "ws")):
        await announce(service, base, title=title)
    here = {"workspace_id": "ws-1", "organization_id": "org-1"}
    assert set(await titles(service, "viewer", **here)) == {"platform", "org", "ws"}
    assert set(await titles(service, "guest", **here)) == {"platform", "org", "ws"}
    # In the organization, in another of its workspaces.
    assert set(await titles(service, "viewer2", **here)) == {"platform", "org"}
    for user in ("outsider", "stranger"):
        assert await titles(service, user, **here) == ["platform"]
    assert await titles(service, "viewer") == ["platform"]
    assert await titles(service, "viewer", workspace_id="unknown") == ["platform"]


@pytest.mark.parametrize("kind", ["info", "warning", "critical"])
async def test_every_role_of_a_place_reads_what_an_administrator_published(service, kind) -> None:
    for base, title in ((PLATFORM, "platform"), (ORG, "org"), (WS, "ws")):
        await announce(service, base, title=title, type=kind)
    here = {"workspace_id": "ws-1"}
    for user in ("root", "orgadmin", "owner", "admin", "member", "viewer", "guest"):
        assert set(await titles(service, user, **here)) == {"platform", "org", "ws"}, user


async def test_announcements_add_up_with_no_limit(service) -> None:
    for number in range(30):
        await announce(service, PLATFORM, title=f"Announcement {number}")
    assert len(await titles(service, "viewer")) == 30


async def test_closed_it_stays_closed_until_it_reads_differently(service) -> None:
    found = await announce(service, WS)
    [shown] = (
        await call(service, "member", "GET", CURRENT, params={"workspace_id": "ws-1"})
    ).json()["announcements"]
    close = f"/api/announcements/{found['id']}/close"
    closing = {"json": {"revision": shown["revision"]}}
    assert (await call(service, "stranger", "POST", close, **closing)).status_code == 404
    assert (await call(service, "member", "POST", close, **closing)).status_code == 204
    assert await titles(service, "member", workspace_id="ws-1") == []
    assert await titles(service, "viewer", workspace_id="ws-1") == ["Maintenance"]
    await call(service, "admin", "PUT", f"{WS}/{found['id']}", json=body(title="Moved"))
    assert await titles(service, "member", workspace_id="ws-1") == ["Moved"]


async def test_a_critical_one_is_not_closed(service) -> None:
    found = await announce(service, PLATFORM, type="critical")
    close = f"/api/announcements/{found['id']}/close"
    refused = await call(service, "member", "POST", close, json={"revision": 1})
    assert refused.status_code == 422
    assert await titles(service, "member") == ["Maintenance"]


async def test_dates_travel_with_their_zone(service) -> None:
    naive = body(ends_at="2030-01-01T10:00:00")
    assert (await call(service, "root", "POST", PLATFORM, json=naive)).status_code == 422
    paris = body(ends_at="2030-01-01T10:00:00+01:00")
    made = await call(service, "root", "POST", PLATFORM, json=paris)
    assert made.json()["ends_at"] == "2030-01-01T09:00:00+00:00"


async def test_a_refusal_says_why(service) -> None:
    past = body(ends_at="2020-01-01T10:00:00Z")
    made = (await call(service, "root", "POST", PLATFORM, json=past)).json()
    refused = await call(service, "root", "POST", f"{PLATFORM}/{made['id']}/publish")
    assert refused.status_code == 422
    assert "end is past" in refused.json()["detail"]


async def test_each_change_is_one_the_event_log_can_record(service, admin_changes) -> None:
    """A change the log has no type for is refused (503): every operation has one."""
    made = await announce(service, ORG, "orgadmin")
    one = f"{ORG}/{made['id']}"
    await call(service, "orgadmin", "PUT", one, json=body(title="Moved"))
    await call(service, "orgadmin", "POST", f"{one}/withdraw")
    draft = (await call(service, "orgadmin", "POST", ORG, json=body())).json()
    await call(service, "orgadmin", "DELETE", f"{ORG}/{draft['id']}")
    done = [r for r in admin_changes.records if r.phase == "succeeded"]
    assert [r.action.operation for r in done] == [
        "create_announcement",
        "publish_announcement",
        "edit_announcement",
        "withdraw_announcement",
        "create_announcement",
        "delete_announcement",
    ]
    for record in done:
        assert isinstance(change_event(record, routes.AUDIT_PREFIX), ConfigurationChange)
    assert done[0].action.detail == "organization org-1: Maintenance"
    # On the announcement, so its history is read back; a new one has no id yet.
    ids = [r.action.resource_id for r in done]
    assert ids == ["org-1", *[made["id"]] * 3, "org-1", draft["id"]]


async def test_who_works_in_one_workspace_closes_the_organizations(service) -> None:
    found = await announce(service, ORG)
    close, closing = f"/api/announcements/{found['id']}/close", {"json": {"revision": 1}}
    assert (await call(service, "outsider", "POST", close, **closing)).status_code == 404
    assert (await call(service, "guest", "POST", close, **closing)).status_code == 204
    assert await titles(service, "guest", workspace_id="ws-1") == []
