"""The ``announcements`` and ``announcement_closings`` tables: written, changed, read back."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.sql import (
    SqlAnnouncementsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    PLATFORM,
    Announcement,
    Content,
    Kind,
    Level,
    Place,
    State,
)

NOW = datetime(2026, 12, 28, 12)
HOUR = timedelta(hours=1)
ORG = Place(Level.ORGANIZATION, "org-1")
WS = Place(Level.WORKSPACE, "ws-1")


def made(id: str, place: Place, state: State = State.PUBLISHED, ends_at=NOW + HOUR):
    return Announcement(
        id=id,
        place=place,
        content=Content(Kind.WARNING, f"Title {id}", "**Hi**", NOW, ends_at),
        state=state,
        revision=1,
        published_at=NOW,
        created_by="alice",
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.fixture
async def store(nexus_db) -> SqlAnnouncementsStore:
    async with nexus_db() as db:
        db.add(UserModel(id="alice", email="alice@example.com", name="Alice"))
        db.add(OrganizationModel(id="org-1", name="One", slug="one", owner_id="alice"))
        await db.flush()
        db.add(
            WorkspaceModel(
                id="ws-1", name="One", slug="one", owner_id="alice", organization_id="org-1"
            )
        )
        await db.commit()
    return SqlAnnouncementsStore(lambda: nexus_db.kw["bind"])


async def test_it_is_read_back_as_written_with_its_authors_name(store) -> None:
    for place in (PLATFORM, ORG, WS):
        written = made(place.level.value, place)
        await store.add(written)
        assert await store.get(written.id) == replace(written, author="Alice")
        assert [a.id for a in await store.of_place(place)] == [written.id]


async def test_the_published_ones_of_several_places_that_have_not_ended(store) -> None:
    await store.add(made("platform", PLATFORM))
    await store.add(made("org", ORG))
    await store.add(made("draft", WS, State.DRAFT))
    await store.add(made("ended", WS, ends_at=NOW))
    assert {a.id for a in await store.published([PLATFORM, WS], NOW)} == {"platform"}
    assert {a.id for a in await store.published([PLATFORM, ORG], NOW)} == {"platform", "org"}
    assert await store.published([], NOW) == []


async def test_a_change_replaces_it_and_a_delete_takes_its_closings(store) -> None:
    found = made("a", PLATFORM)
    await store.add(found)
    await store.save(replace(found, state=State.WITHDRAWN, revision=2))
    read = await store.get("a")
    assert (read.state, read.revision) == (State.WITHDRAWN, 2)
    await store.close("a", "alice", 2)
    await store.delete("a")
    assert await store.get("a") is None
    assert await store.closed_by("alice", ["a"]) == {}


async def test_the_last_revision_closed_is_kept(store) -> None:
    await store.add(made("a", PLATFORM))
    await store.close("a", "alice", 2)
    await store.close("a", "alice", 1)
    assert await store.closed_by("alice", ["a", "b"]) == {"a": 2}
    assert await store.closed_by("bob", ["a"]) == {}
    assert await store.closed_by("alice", []) == {}


async def test_an_organizations_workspaces(store) -> None:
    assert await store.workspaces_of("org-1") == ["ws-1"]
    assert await store.workspaces_of("org-2") == []
