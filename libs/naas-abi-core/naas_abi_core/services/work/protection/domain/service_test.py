import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.protection.adapters.secondary.in_memory_landing_branches import (
    InMemoryLandingBranches,
)
from naas_abi_core.services.work.protection.domain.models import (
    BranchNotThere,
    LandingBranch,
    LandingBranchChanged,
    ProjectProtection,
    ProtectionFailed,
)
from naas_abi_core.services.work.protection.domain.service import (
    CHECK_EVERY,
    MISSED,
    NOT_THERE,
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
        self.gone: set[str] = set()  # branches the repository does not have

    async def default_branch(self, repository: str) -> str:
        if self.refusal is not None:
            raise self.refusal
        return self.default

    async def protect(self, repository: str, branch: str) -> None:
        self.asked.append((repository, branch))
        if branch in self.gone:
            raise BranchNotThere(f"Branch {branch} is not in {repository}")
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

    async def problems(self) -> dict[int, str]:
        states = await self.branches.states()
        return {project: s.problem for project, s in states.items() if s.problem}

    async def protected(self) -> set[int]:
        states = await self.branches.states()
        return {project for project, s in states.items() if s.protected}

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
    assert await world.problems() == {}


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


async def test_the_branch_a_task_was_built_on_stays_protected_when_the_default_changes(
    world,
):
    world.places.named = {1: ("acme/web", None)}
    world.branches.projects_changed()
    await world.branches.settled()
    world.places.chosen = {1: ["main"]}  # a build recorded it
    world.branches.lands_on(1, "main")
    await world.branches.settled()

    world.forge.default = "trunk"
    world.now += CHECK_EVERY
    await world.branches.retry()

    assert set(world.forge.asked[-2:]) == {("acme/web", "main"), ("acme/web", "trunk")}
    assert {name for _, _, name in await world.names()} == {"main", "trunk"}
    assert await world.protected() == {1}


async def test_a_default_branch_that_a_task_names_too_gives_one_reason(world):
    world.places.named = {1: ("acme/web", None)}
    world.branches.projects_changed()
    await world.branches.settled()

    async def main(repository: str) -> str:
        return "main"

    world.forge.default_branch = main  # the forge says its name, and refuses the rest
    world.forge.refusal = ProtectionFailed("the plan has no protections.")
    world.now += CHECK_EVERY
    world.branches.lands_on(1, "main")
    await world.branches.settled()

    problem = (await world.problems())[1]
    assert problem.count("the plan has no protections.") == 1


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
    assert await world.problems() == {
        1: "main in acme/web is not protected on the forge, so a person who may write to the repository can push to "
        "it there: Upgrade to GitHub Pro."
    }

    world.forge.refusal = None
    assert await world.branches.retry() == 1
    assert await world.problems() == {}


async def test_a_project_is_protected_only_after_the_forge_took_it(world):
    """Before the first answer it is neither protected nor refused; the answers for an earlier repository, or for
    another branch, say nothing of the present one."""
    unknown = {1: ProjectProtection()}
    world.places.named = {1: ("acme/web", "main"), 2: (None, None)}
    assert await world.branches.states() == unknown
    await world.records.save(LandingBranch(1, "acme/web", "main", branch="main"))
    assert await world.branches.states() == unknown

    await world.branches.retry()
    assert await world.branches.states() == {1: ProjectProtection(protected=True)}

    world.places.named[1] = ("acme/web", None)
    assert await world.branches.states() == unknown
    world.places.named[1] = ("acme/api", "main")
    assert await world.branches.states() == unknown

    world.forge.refusal = ProtectionFailed("no")
    world.branches.projects_changed()
    await world.branches.settled()
    assert await world.protected() == set()
    assert set(await world.problems()) == {1}
    # The refusal of a repository the project no longer names is not the new one's.
    world.places.named[1] = ("acme/web", "main")
    assert await world.branches.states() == unknown


async def test_an_error_nobody_expected_is_said_and_its_words_are_not_shown(world):
    world.places.named = {1: ("acme/web", None)}
    world.forge.refusal = RuntimeError("internal: 10.0.0.1")
    world.branches.projects_changed()
    await world.branches.settled()
    problem = (await world.problems())[1]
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


async def one_sweep(world) -> None:
    world.now += timedelta(seconds=1)  # long before a check is due again
    world.branches.sweep()
    await world.branches.settled()


@pytest.mark.parametrize("broken", ["records.save", "records.all", "places.projects"])
@pytest.mark.parametrize("step", ["start", "projects_changed", "lands_on"])
async def test_a_step_the_store_failed_is_said_and_done_at_the_next_sweep(
    world, monkeypatch, broken, step
):
    world.places.named = {1: ("acme/web", "main"), 2: (None, None), 3: ("acme/a", "x")}
    world.places.chosen = {1: ["release"]}
    place, name = broken.split(".")
    if (broken, step) == ("records.all", "lands_on"):
        name = "of_project"  # what this step reads

    async def away(*_):
        raise OSError("the document service is away")

    with monkeypatch.context() as patched:
        patched.setattr(getattr(world, place), name, away)
        if step == "lands_on":
            world.branches.lands_on(1, "release")
        else:
            getattr(world.branches, step)()
        await world.branches.settled()
    assert world.forge.asked == []

    said = await world.problems()
    assert said[1] == MISSED.format(repository="acme/web")
    # A step of one project says nothing of the others; one with no repository lands nowhere.
    assert set(said) == ({1} if step == "lands_on" else {1, 3})

    await one_sweep(world)
    asked = [("acme/a", "x"), ("acme/web", "main"), ("acme/web", "release")]
    assert sorted(world.forge.asked) == asked
    assert await world.problems() == {}
    await one_sweep(world)
    assert len(world.forge.asked) == 3  # nothing left to do


async def test_a_sweep_that_fails_too_is_tried_again(world, monkeypatch):
    world.places.named = {1: ("acme/web", "main")}

    async def away(*_):
        raise OSError("the document service is away")

    with monkeypatch.context() as patched:
        patched.setattr(world.records, "save", away)
        world.branches.projects_changed()
        await world.branches.settled()
        await one_sweep(world)
    assert 1 in await world.problems()
    await one_sweep(world)
    assert world.forge.asked == [("acme/web", "main")]
    assert await world.problems() == {}


async def test_an_answer_of_the_forge_that_is_not_stored_is_asked_again(
    world, monkeypatch
):
    world.places.named = {1: ("acme/web", "main"), 2: ("acme/api", "main")}
    save = world.records.save

    async def lost(record):
        if record.project_id == 1 and record.checked_at is not None:
            raise OSError("the document service is away")
        return await save(record)

    with monkeypatch.context() as patched:
        patched.setattr(world.records, "save", lost)
        world.branches.projects_changed()
        await world.branches.settled()
    assert len(world.forge.asked) == 2  # the other project has its protection
    assert set(await world.problems()) == {1}
    await one_sweep(world)
    assert world.forge.asked[2:] == [("acme/web", "main")]
    assert await world.problems() == {}


@pytest.mark.parametrize("broken", ["records.save", "places.projects"])
async def test_what_a_start_missed_is_asked_again_though_it_was_checked_just_before(
    world, monkeypatch, broken
):
    """The forge lost the protection of a branch, and the start that would see it fails: no sweep forgets that."""
    world.places.named = {1: ("acme/web", "main"), 2: ("acme/api", "main")}
    world.branches.start()
    await world.branches.settled()
    world.now += timedelta(minutes=10)  # no check is due
    world.forge.refusal = ProtectionFailed("no")
    world.forge.asked.clear()
    place, name = broken.split(".")

    async def away(*_):
        raise OSError("the document service is away")

    with monkeypatch.context() as patched:
        patched.setattr(getattr(world, place), name, away)
        world.branches.start()
        await world.branches.settled()
        await one_sweep(world)
    if name == "save":
        assert set(await world.problems()) == {1, 2}
    await one_sweep(world)
    said = await world.problems()
    assert set(said) == {1, 2}
    assert said[1].startswith("main in acme/web is not protected on the forge")
    assert MISSED.format(repository="acme/web") not in said[1]

    world.forge.refusal = None
    await one_sweep(world)
    assert await world.problems() == {}
    world.forge.asked.clear()
    await one_sweep(world)
    assert world.forge.asked == []


async def test_a_sweep_asks_again_only_for_the_project_a_step_failed_for(
    world, monkeypatch
):
    world.places.named = {1: ("acme/web", "main"), 2: ("acme/api", "main")}
    world.branches.start()
    await world.branches.settled()
    world.forge.asked.clear()
    save, told = world.records.save, []

    async def changed(record):
        if record.project_id == 1 and not told:
            told.append(record)
            raise LandingBranchChanged
        return await save(record)

    monkeypatch.setattr(world.records, "save", changed)
    world.branches.lands_on(1, "release")
    await world.branches.settled()
    assert set(await world.problems()) == {1}
    world.places.chosen = {1: ["release"]}
    await one_sweep(world)
    assert world.forge.asked == [("acme/web", "main"), ("acme/web", "release")]
    assert await world.problems() == {}


async def test_a_branch_that_is_not_there_yet_says_so_and_is_protected_when_it_comes(
    world,
):
    world.places.named = {1: ("acme/web", "release/2")}
    world.forge.refusal = BranchNotThere("Branch release/2 is not in acme/web")
    world.branches.projects_changed()
    await world.branches.settled()
    assert await world.problems() == {
        1: NOT_THERE.format(branch="release/2", repository="acme/web")
    }
    # A write there through the platform needs the right to merge from now on.
    assert await world.names() == [(1, "acme/web", "release/2")]

    world.forge.refusal = None
    await one_sweep(world)
    assert await world.problems() == {}


async def built_on_master(world, default: str | None = None) -> None:
    """Project 1 lands on `master`, where an open task was built; then the forge renames it to `main`."""
    world.places.named = {1: ("acme/web", default)}
    world.forge.default = "master"
    world.branches.projects_changed()
    world.places.chosen = {1: ["master"]}
    world.branches.lands_on(1, "master")
    await world.branches.settled()
    assert await world.protected() == {1}
    world.forge.default, world.forge.gone = "main", {"master"}


async def test_a_renamed_branch_that_no_open_task_names_loses_its_record(world):
    await built_on_master(world)
    world.places.chosen = {}  # the task landed
    world.now += CHECK_EVERY
    await one_sweep(world)
    await one_sweep(world)

    assert await world.names() == [(1, "acme/web", "main")]
    assert (await world.problems(), await world.protected()) == ({}, {1})


async def test_a_renamed_branch_keeps_its_record_while_an_open_task_names_it(world):
    await built_on_master(world)
    world.now += CHECK_EVERY
    await one_sweep(world)

    gone = NOT_THERE.format(branch="master", repository="acme/web")
    assert await world.problems() == {1: gone}
    assert {name for _, _, name in await world.names()} == {"main", "master"}

    world.places.chosen = {}  # the task is archived: the next sweep lets the branch go
    await one_sweep(world)
    assert await world.names() == [(1, "acme/web", "main")]
    assert (await world.problems(), await world.protected()) == ({}, {1})


async def test_a_branch_that_is_gone_keeps_its_record_while_its_project_names_it(world):
    await built_on_master(world, default="master")
    world.places.chosen = {}
    world.now += CHECK_EVERY
    await one_sweep(world)

    gone = NOT_THERE.format(branch="master", repository="acme/web")
    assert await world.problems() == {1: gone}


async def test_a_branch_that_is_there_keeps_its_record_when_nothing_names_it(world):
    await built_on_master(world)
    world.forge.gone = (
        set()
    )  # another branch is the default one now, and `master` stays
    world.places.chosen = {}
    world.now += CHECK_EVERY
    await one_sweep(world)

    assert {name for _, _, name in await world.names()} == {"main", "master"}
    assert await world.protected() == {1}


async def test_a_branch_that_is_gone_keeps_its_record_when_the_tasks_can_t_be_read(
    world, monkeypatch
):
    await built_on_master(world)
    world.places.chosen = {}
    read = world.places.chosen_branches
    world.now += CHECK_EVERY
    await one_sweep(world)  # the full read; then the store fails
    await world.records.save(LandingBranch(1, "acme/web", "master", "master"))

    async def fails():
        raise ConnectionError("no store")

    monkeypatch.setattr(world.places, "chosen_branches", fails)
    await one_sweep(world)
    assert {name for _, _, name in await world.names()} == {"main", "master"}
    assert set(await world.problems()) == {1}

    monkeypatch.setattr(world.places, "chosen_branches", read)
    await one_sweep(world)
    assert await world.names() == [(1, "acme/web", "main")]
    assert await world.problems() == {}


async def test_a_project_that_gets_its_repository_after_a_task_chose_a_branch(world):
    world.places.named = {1: (None, None)}
    world.places.chosen = {1: ["release"]}
    world.branches.lands_on(1, "release")
    await world.branches.settled()
    assert world.forge.asked == []

    world.places.named = {1: ("acme/web", "main")}
    world.branches.projects_changed()
    await world.branches.settled()
    assert world.forge.asked == [("acme/web", "main"), ("acme/web", "release")]


async def test_a_project_that_changes_its_repository_keeps_the_branches_chosen(world):
    world.places.named = {1: ("acme/web", "main")}
    world.places.chosen = {1: ["release"]}
    world.branches.projects_changed()
    await world.branches.settled()

    world.places.named = {1: ("acme/api", "main")}
    world.branches.projects_changed()
    await world.branches.settled()
    assert world.forge.asked[2:] == [("acme/api", "main"), ("acme/api", "release")]
    assert await world.names() == [(1, "acme/api", "main"), (1, "acme/api", "release")]


async def test_a_sweep_finds_a_branch_nobody_told_of(world):
    world.places.named = {1: ("acme/web", "main")}
    world.branches.start()
    await world.branches.settled()
    world.places.chosen = {1: ["release"]}
    await one_sweep(world)
    assert len(world.forge.asked) == 1
    world.now += CHECK_EVERY
    await one_sweep(world)
    assert ("acme/web", "release") in world.forge.asked
