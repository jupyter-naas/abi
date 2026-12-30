import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.protection.adapters.secondary.in_memory_landing_branches import (
    InMemoryLandingBranches,
)
from naas_abi_core.services.work.protection.domain.models import ProtectionFailed
from naas_abi_core.services.work.protection.domain.service import (
    CHECK_EVERY,
    UNKNOWN,
    LandingBranches,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class Forge:
    def __init__(self) -> None:
        self.default = "main"
        self.refusal: Exception | None = None
        self.asked: list[tuple[str, str]] = []

    async def default_branch(self, repository: str) -> str:
        if self.refusal is not None:
            raise self.refusal
        return self.default

    async def protect(self, repository: str, branch: str) -> None:
        self.asked.append((repository, branch))
        if self.refusal is not None:
            raise self.refusal


class Places:
    def __init__(self) -> None:
        self.named: dict[int, tuple[str | None, str | None]] = {}
        self.chosen: dict[int, list[str]] = {}

    async def projects(self):
        return dict(self.named)

    async def chosen_branches(self):
        return dict(self.chosen)


class World:
    def __init__(self) -> None:
        self.now = T0
        self.records = InMemoryLandingBranches()
        self.forge = Forge()
        self.places = Places()
        self.branches = LandingBranches(
            self.records, self.forge, self.places, lambda: self.now
        )

    async def names(self) -> list[tuple[int, str, str | None]]:
        return [
            (r.project_id, r.repository, r.branch) for r in await self.records.all()
        ]


@pytest.fixture
def world():
    return World()


async def test_a_project_that_gets_a_repository_gets_its_branch_protected(world):
    world.places.named = {1: ("acme/web", "trunk"), 2: (None, None)}
    world.branches.projects_changed()
    await world.branches.settled()

    assert world.forge.asked == [("acme/web", "trunk")]
    [record] = await world.records.all()
    assert (record.branch, record.protected_at, record.error) == ("trunk", T0, "")
    assert await world.branches.problems() == {}


async def test_a_project_with_no_branch_named_lands_on_the_forge_s_default_one(world):
    world.places.named = {1: ("acme/web", None)}
    world.branches.projects_changed()
    await world.branches.settled()
    assert world.forge.asked == [("acme/web", "main")]

    # The default branch changes on the forge: the next check follows it.
    world.forge.default = "trunk"
    world.now += CHECK_EVERY
    assert await world.branches.retry() == 1
    assert world.forge.asked[-1] == ("acme/web", "trunk")
    assert await world.names() == [(1, "acme/web", "trunk")]


async def test_a_change_of_a_project_asks_only_for_what_is_new(world):
    world.places.named = {1: ("acme/web", "main")}
    world.branches.projects_changed()
    await world.branches.settled()
    world.branches.projects_changed()
    await world.branches.settled()
    assert world.forge.asked == [("acme/web", "main")]

    # Tasks landed on `main` before: it stays protected beside the new branch.
    world.places.named = {1: ("acme/web", "release")}
    world.branches.projects_changed()
    await world.branches.settled()
    assert world.forge.asked[1:] == [("acme/web", "release")]
    assert await world.names() == [(1, "acme/web", "main"), (1, "acme/web", "release")]


async def test_a_project_that_leaves_its_repository_lands_there_no_more(world):
    world.places.named = {1: ("acme/web", "main"), 2: ("acme/web", "main")}
    world.branches.projects_changed()
    await world.branches.settled()

    world.places.named = {1: ("acme/api", "main")}  # and project 2 is deleted
    world.branches.projects_changed()
    await world.branches.settled()
    assert await world.names() == [(1, "acme/api", "main")]


async def test_a_task_s_own_branch_is_protected_when_it_is_chosen(world):
    world.places.named = {1: ("acme/web", "main"), 2: (None, None)}
    world.branches.lands_on(1, "release")
    world.branches.lands_on(1, "release")
    world.branches.lands_on(2, "release")
    await world.branches.settled()
    assert world.forge.asked == [("acme/web", "release")]


async def test_the_start_protects_the_projects_that_exist_and_each_branch_chosen(world):
    world.places.named = {1: ("acme/web", "main"), 2: ("acme/api", None)}
    world.places.chosen = {1: ["release"]}
    world.branches.start()
    await world.branches.settled()
    asked = [("acme/web", "main"), ("acme/web", "release"), ("acme/api", "main")]
    assert sorted(world.forge.asked) == sorted(asked)

    # Each start checks each of them again.
    world.branches.start()
    await world.branches.settled()
    assert sorted(world.forge.asked) == sorted(asked * 2)


async def test_a_refusal_is_said_on_the_project_and_tried_again(world):
    world.places.named = {1: ("acme/web", "main")}
    world.forge.refusal = ProtectionFailed("Upgrade to GitHub Pro.")
    world.branches.projects_changed()
    await world.branches.settled()
    assert await world.branches.problems() == {
        1: "main in acme/web is not protected on the forge, so a person who may write to the repository can push to "
        "it there: Upgrade to GitHub Pro."
    }

    world.forge.refusal = None
    assert await world.branches.retry() == 1
    assert await world.branches.problems() == {}


async def test_an_error_nobody_expected_is_said_and_its_words_are_not_shown(world):
    world.places.named = {1: ("acme/web", None)}
    world.forge.refusal = RuntimeError("internal: 10.0.0.1")
    world.branches.projects_changed()
    await world.branches.settled()
    problem = (await world.branches.problems())[1]
    assert problem.startswith("the default branch in acme/web is not protected")
    assert problem.endswith(UNKNOWN)
    # Which branch it is is not known: `source_control` takes each one as the one.
    assert await world.names() == [(1, "acme/web", None)]


async def test_a_refusal_after_a_success_keeps_when_it_was_protected(world):
    world.places.named = {1: ("acme/web", "main")}
    world.branches.projects_changed()
    await world.branches.settled()
    world.forge.refusal = ProtectionFailed("down")
    world.now += CHECK_EVERY
    await world.branches.retry()
    [record] = await world.records.all()
    assert (record.protected_at, record.checked_at) == (T0, T0 + CHECK_EVERY)
    assert record.error


async def test_a_sweep_leaves_what_was_checked_lately(world):
    world.places.named = {1: ("acme/web", "main")}
    world.branches.projects_changed()
    await world.branches.settled()
    world.now += CHECK_EVERY - timedelta(seconds=1)
    world.branches.sweep()
    await world.branches.settled()
    assert len(world.forge.asked) == 1
    world.now += timedelta(seconds=1)
    world.branches.sweep()
    await world.branches.settled()
    assert len(world.forge.asked) == 2


async def test_a_record_another_writer_changed_does_not_stop_the_others(world):
    world.places.named = {1: ("acme/web", "main"), 2: ("acme/api", "main")}
    protect = world.forge.protect

    async def raced(repository: str, branch: str) -> None:
        if repository == "acme/web":
            [record] = await world.records.of_project(1)
            await world.records.save(dataclasses.replace(record, error="other"))
        await protect(repository, branch)

    world.forge.protect = raced
    world.branches.projects_changed()
    await world.branches.settled()
    assert [bool(r.protected_at) for r in await world.records.all()] == [False, True]


async def test_the_caller_does_not_wait_for_the_forge(world):
    world.places.named = {1: ("acme/web", "main")}
    answered = asyncio.Event()
    protect = world.forge.protect

    async def slow(repository: str, branch: str) -> None:
        await answered.wait()
        await protect(repository, branch)

    world.forge.protect = slow
    world.branches.projects_changed()
    for _ in range(20):
        await asyncio.sleep(0)
    # The branch is known before the forge answers, so a write there is checked.
    assert await world.names() == [(1, "acme/web", "main")]
    world.branches.sweep()  # one works already: no second one waits
    answered.set()
    await world.branches.settled()
    assert world.forge.asked == [("acme/web", "main")]
