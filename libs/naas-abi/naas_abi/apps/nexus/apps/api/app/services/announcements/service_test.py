"""Announcements on fakes: their dates, their order, what a person closed, who sees what."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.announcements.adapters.secondary.memory import (
    FixedAudience,
    InMemoryAnnouncementsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.port import (
    PLATFORM,
    Announcement,
    AnnouncementNotFound,
    Content,
    InvalidAnnouncement,
    Kind,
    Level,
    Phase,
    Place,
    State,
)
from naas_abi.apps.nexus.apps.api.app.services.announcements.service import (
    AnnouncementsService,
)

NOON = datetime(2026, 12, 28, 12)
HOUR = timedelta(hours=1)
ORG = Place(Level.ORGANIZATION, "org-1")
WS = Place(Level.WORKSPACE, "ws-1")
OTHER_ORG = Place(Level.ORGANIZATION, "org-2")
OTHER_WS = Place(Level.WORKSPACE, "ws-2")
# In the workspace and its organization; in the organization only; in neither.
ALICE, OLIVE, STRANGER = (SimpleNamespace(id=i) for i in ("alice", "olive", "stranger"))


class World:
    def __init__(self) -> None:
        self.now = NOON
        audience = FixedAudience(
            {ORG: {"alice", "olive"}, WS: {"alice"}}, {"ws-1": "org-1", "ws-2": "org-1"}
        )
        self.service = AnnouncementsService(
            InMemoryAnnouncementsStore(), audience, now=lambda: self.now
        )

    async def draft(self, title="Hello", place=PLATFORM, **content) -> Announcement:
        return await self.service.create(place, self.content(title, **content), by="root")

    async def live(self, title="Hello", place=PLATFORM, **content) -> Announcement:
        made = await self.draft(title, place, **content)
        return await self.service.publish(place, made.id)

    def content(self, title="Hello", kind=Kind.INFO, message="", starts_at=None, ends_at=None):
        return Content(kind, title, message, starts_at, ends_at or self.now + 24 * HOUR)

    async def titles(self, user=ALICE, **page) -> list[str]:
        return [a.content.title for a in await self.service.current(user, **page)]


@pytest.fixture
def world() -> World:
    return World()


# -- dates ---------------------------------------------------------------------


async def test_it_shows_from_its_start_to_its_end_with_no_action(world) -> None:
    found = await world.live(starts_at=NOON + HOUR, ends_at=NOON + 2 * HOUR)
    assert found.phase(world.now) is Phase.SCHEDULED
    assert await world.titles() == []
    world.now = NOON + HOUR
    assert await world.titles() == ["Hello"]
    world.now = NOON + 2 * HOUR
    assert await world.titles() == []
    listed = await world.service.list(PLATFORM)
    assert [a.phase(world.now) for a in listed] == [Phase.ENDED]


async def test_without_a_start_it_shows_once_published(world) -> None:
    made = await world.draft()
    assert await world.titles() == []
    await world.service.publish(PLATFORM, made.id)
    assert await world.titles() == ["Hello"]


async def test_it_ends_after_it_starts_and_is_not_published_once_its_end_is_past(world) -> None:
    with pytest.raises(InvalidAnnouncement):
        await world.draft(starts_at=NOON + HOUR, ends_at=NOON + HOUR)
    made = await world.draft(ends_at=NOON + HOUR)
    world.now = NOON + HOUR
    with pytest.raises(InvalidAnnouncement):
        await world.service.publish(PLATFORM, made.id)


@pytest.mark.parametrize(
    "content", [{"title": "  "}, {"title": "x" * 121}, {"message": "x" * 1001}]
)
async def test_words_that_are_missing_or_too_long_are_refused(world, content) -> None:
    with pytest.raises(InvalidAnnouncement):
        await world.draft(**content)


async def test_a_title_is_one_line(world) -> None:
    assert (await world.draft(" Two\nlines ")).content.title == "Two lines"


# -- order ---------------------------------------------------------------------


async def test_the_most_severe_comes_first_then_the_most_recent(world) -> None:
    for title, kind in (
        ("old info", Kind.INFO),
        ("critical", Kind.CRITICAL),
        ("old warning", Kind.WARNING),
        ("new info", Kind.INFO),
        ("new warning", Kind.WARNING),
    ):
        await world.live(title, kind=kind)
        world.now += timedelta(minutes=1)
    assert await world.titles() == [
        "critical",
        "new warning",
        "old warning",
        "new info",
        "old info",
    ]


async def test_the_widest_place_comes_first_within_a_type_only(world) -> None:
    for title, place, kind in (
        ("platform info", PLATFORM, Kind.INFO),
        ("old platform warning", PLATFORM, Kind.WARNING),
        ("new platform warning", PLATFORM, Kind.WARNING),
        ("organization warning", ORG, Kind.WARNING),
        ("workspace warning", WS, Kind.WARNING),
        ("workspace critical", WS, Kind.CRITICAL),
    ):
        await world.live(title, place, kind=kind)
        world.now += timedelta(minutes=1)
    assert await world.titles(workspace_id="ws-1") == [
        "workspace critical",
        "new platform warning",
        "old platform warning",
        "organization warning",
        "workspace warning",
        "platform info",
    ]


# -- who sees what -------------------------------------------------------------


async def test_each_level_reaches_its_own_people_on_its_own_pages(world) -> None:
    for place in (PLATFORM, ORG, WS, OTHER_ORG, OTHER_WS):
        await world.live(f"{place.level.value} {place.id}", place)
        world.now += timedelta(minutes=1)
    platform, org, ws = "platform None", "organization org-1", "workspace ws-1"
    assert await world.titles(ALICE) == [platform]
    assert await world.titles(ALICE, workspace_id="ws-1") == [platform, org, ws]
    assert await world.titles(ALICE, organization_id="org-1") == [platform, org]
    assert await world.titles(OLIVE, workspace_id="ws-1") == [platform, org]
    assert await world.titles(STRANGER, workspace_id="ws-1", organization_id="org-1") == [platform]
    assert await world.titles(ALICE, organization_id="org-2") == [platform]


async def test_an_announcement_is_managed_from_its_own_place_only(world) -> None:
    made = await world.draft(place=WS)
    for place in (PLATFORM, ORG, OTHER_WS):
        assert await world.service.list(place) == []
        for call in (world.service.publish, world.service.withdraw, world.service.delete):
            with pytest.raises(AnnouncementNotFound):
                await call(place, made.id)
        with pytest.raises(AnnouncementNotFound):
            await world.service.edit(place, made.id, world.content())


# -- closing -------------------------------------------------------------------


@pytest.mark.parametrize("kind", [Kind.INFO, Kind.WARNING])
async def test_closed_by_one_person_it_stays_for_the_others(world, kind) -> None:
    found = await world.live(kind=kind)
    await world.service.close(ALICE, found.id, found.revision)
    assert await world.titles(ALICE) == []
    assert await world.titles(OLIVE) == ["Hello"]


async def test_a_critical_one_cannot_be_closed(world) -> None:
    found = await world.live(kind=Kind.CRITICAL)
    with pytest.raises(InvalidAnnouncement):
        await world.service.close(ALICE, found.id, found.revision)
    assert await world.titles(ALICE) == ["Hello"]


async def test_one_that_becomes_critical_shows_again_to_who_closed_it(world) -> None:
    found = await world.live()
    await world.service.close(ALICE, found.id, found.revision)
    await world.service.edit(PLATFORM, found.id, world.content(kind=Kind.CRITICAL))
    assert await world.titles(ALICE) == ["Hello"]


async def test_new_words_show_again_and_new_dates_do_not(world) -> None:
    found = await world.live()
    await world.service.close(ALICE, found.id, found.revision)
    await world.service.edit(PLATFORM, found.id, world.content(ends_at=NOON + 48 * HOUR))
    assert await world.titles(ALICE) == []
    await world.service.edit(PLATFORM, found.id, world.content(message="More"))
    assert await world.titles(ALICE) == ["Hello"]


async def test_closing_what_was_on_screen_does_not_hide_an_edit_made_meanwhile(world) -> None:
    found = await world.live()
    await world.service.edit(PLATFORM, found.id, world.content("Changed"))
    await world.service.close(ALICE, found.id, found.revision)
    assert await world.titles(ALICE) == ["Changed"]
    # Nor does a revision that does not exist yet hide the next one.
    await world.service.close(ALICE, found.id, 99)
    await world.service.edit(PLATFORM, found.id, world.content("Changed again"))
    assert await world.titles(ALICE) == ["Changed again"]


async def test_only_who_sees_it_closes_it(world) -> None:
    found = await world.live(place=WS)
    with pytest.raises(AnnouncementNotFound):
        await world.service.close(STRANGER, found.id, found.revision)
    with pytest.raises(AnnouncementNotFound):
        await world.service.close(ALICE, (await world.draft()).id, 1)


# -- states --------------------------------------------------------------------


async def test_withdrawn_it_leaves_and_published_again_it_is_announced_anew(world) -> None:
    found = await world.live()
    await world.service.close(ALICE, found.id, found.revision)
    withdrawn = await world.service.withdraw(PLATFORM, found.id)
    assert withdrawn.phase(world.now) is Phase.WITHDRAWN
    assert await world.titles(OLIVE) == []
    await world.service.publish(PLATFORM, found.id)
    assert await world.titles(ALICE) == ["Hello"]


async def test_publishing_twice_changes_nothing(world) -> None:
    found = await world.live()
    world.now += HOUR
    assert await world.service.publish(PLATFORM, found.id) == found


async def test_only_a_draft_is_deleted_and_only_what_was_published_is_withdrawn(world) -> None:
    draft, found = await world.draft(), await world.live()
    with pytest.raises(InvalidAnnouncement):
        await world.service.withdraw(PLATFORM, draft.id)
    with pytest.raises(InvalidAnnouncement):
        await world.service.delete(PLATFORM, found.id)
    await world.service.delete(PLATFORM, draft.id)
    assert [a.state for a in await world.service.list(PLATFORM)] == [State.PUBLISHED]
