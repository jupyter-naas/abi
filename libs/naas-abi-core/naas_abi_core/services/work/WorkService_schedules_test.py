"""The schedules' operations of the work service, with IAM: a Viewer lists and reads schedules, a Workspace Admin
creates, changes and deletes them. Each id is checked on the stored schedule's project; a move also on the target
project, a hand over on the new owner's work on the project. A schedule's owner who loses `work:CreateTask` there has
it paused at its next fire, and the reason goes once IAM gives the right back."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import (
    IAMHarness,
    statement,
)
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.host.schedules_tick_test import served
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.schedules.domain.schedules import OWNER_LOST
from naas_abi_core.services.work.tests.caps import cap_statements
from naas_abi_core.services.work.tests.landing_world import (
    FEATURES,
    uses_the_features,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewSchedule,
    ScheduleChanges,
    WorkBusy,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
T0 = datetime(2027, 3, 1, 8, 0, 30, tzinfo=UTC)
NINE = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def h() -> IAMHarness:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(FEATURES)
    iam._register_catalog(CATALOG)
    return IAMHarness(iam)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def work(h, work_store, object_storage, clock) -> Iterator[WorkService]:
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(
        work_store, object_storage, lease_seconds=10.0, clock=clock, tick_seconds=None
    )
    service = WorkService(host, InMemoryHistory())
    service.set_services(IEngine.Services(iam=h.iam))
    host.start()
    wait_for(lambda: served(host))
    try:
        yield service
    finally:
        host.stop()


@pytest.fixture
def people(h):
    workspace = h.register(WS)
    found = {"workspace": workspace}
    for role in ("viewer", "member", "admin"):
        found[role] = h.user(role)
        h.attach(f"builtin.{role}", found[role].id, workspace)
        uses_the_features(h, found[role].id, workspace)
    other = h.register("ws-2")
    found["stranger"] = h.user("stranger")
    h.attach("builtin.admin", found["stranger"].id, other)
    uses_the_features(h, found["stranger"].id, other)
    return found


class World:
    def __init__(self, h: IAMHarness, work: WorkService, people: dict[str, Any]):
        self.h, self.work, self.people = h, work, people
        with h.as_(people["admin"]):
            self.web = work.create_project(WS, NewProject("web"))
            self.api = work.create_project(WS, NewProject("api"))
            self.schedule = work.create_schedule(
                self.web.id, NewSchedule("Report", "0 * * * *", "UTC")
            )
            self.file = work.add_schedule_file(
                self.schedule.id, "brief.md", "text/markdown", b"# Brief"
            )
        with h.as_(people["stranger"]):
            self.elsewhere = work.create_project("ws-2", NewProject("theirs"))
            self.theirs = work.create_schedule(
                self.elsewhere.id, NewSchedule("Theirs", "@daily", "UTC")
            )
            self.their_file = work.add_schedule_file(
                self.theirs.id, "notes.txt", "text/plain", b"notes"
            )


@pytest.fixture
def world(h, work, people) -> World:
    return World(h, work, people)


def writes(world: World) -> dict[str, Callable[[], Any]]:
    """Each schedule write, by its operation, with the action it needs."""
    work, schedule = world.work, world.schedule.id
    return {
        "create_schedule": lambda: work.create_schedule(
            world.web.id, NewSchedule("Other", "@daily", "UTC")
        ),
        "update_schedule": lambda: work.update_schedule(
            schedule, ScheduleChanges(title="Weekly report")
        ),
        "pause_schedule": lambda: work.pause_schedule(schedule),
        "resume_schedule": lambda: work.resume_schedule(schedule),
        "run_schedule": lambda: work.run_schedule(schedule),
        "hand_over_schedule": lambda: work.hand_over_schedule(
            schedule, world.people["admin"].id
        ),
        "add_schedule_file": lambda: work.add_schedule_file(
            schedule, "more.md", "text/markdown", b"more"
        ),
        "remove_schedule_file": lambda: work.remove_schedule_file(
            schedule, world.file.id
        ),
        "delete_schedule": lambda: work.delete_schedule(schedule),
    }


ACTIONS = {
    "create_schedule": "CreateSchedule",
    "update_schedule": "UpdateSchedule",
    "pause_schedule": "UpdateSchedule",
    "resume_schedule": "UpdateSchedule",
    "run_schedule": "UpdateSchedule",
    "hand_over_schedule": "UpdateSchedule",
    "add_schedule_file": "UpdateSchedule",
    "remove_schedule_file": "UpdateSchedule",
    "delete_schedule": "DeleteSchedule",
}


def reads(world: World) -> dict[str, Callable[[], Any]]:
    work, schedule = world.work, world.schedule.id
    return {
        "get_schedule": lambda: work.get_schedule(schedule),
        "read_schedule_file": lambda: work.read_schedule_file(schedule, world.file.id),
    }


def test_a_viewer_lists_and_reads_schedules_and_changes_none(world):
    h, work = world.h, world.work
    with h.as_(world.people["viewer"]):
        assert [s.id for s in work.list_schedules(WS)] == [world.schedule.id]
        assert [s.id for s in work.list_schedules(WS, world.api.id)] == []
        got = work.get_schedule(world.schedule.id)
        assert (got.project_id, got.workspace_id, got.title) == (
            world.web.id,
            WS,
            "Report",
        )
        assert got.owner_id == world.people["admin"].id
        assert got.next_run == NINE
        assert [f.name for f in got.files] == ["brief.md"]
        content = work.read_schedule_file(world.schedule.id, world.file.id)
        assert content.data == b"# Brief"
        assert work.preview_schedule(WS, "0 8 * * 1", "Europe/Paris", 2)[0] > T0
        for write in writes(world).values():
            with pytest.raises(PermissionDeniedError):
                write()
    with h.as_(world.people["member"]):
        for write in writes(world).values():
            with pytest.raises(PermissionDeniedError):
                write()


@pytest.mark.parametrize("operation", sorted(ACTIONS))
def test_each_write_is_refused_without_its_action(world, operation):
    h, admin = world.h, world.people["admin"]
    h.grant(
        admin.id,
        statement("Deny", [f"work:{ACTIONS[operation]}"], ["*"]),
        scope=world.people["workspace"],
    )
    with h.as_(admin), pytest.raises(PermissionDeniedError):
        writes(world)[operation]()


@pytest.mark.parametrize("operation", ["get_schedule", "read_schedule_file"])
def test_each_read_is_refused_without_get_schedule(world, operation):
    h, viewer = world.h, world.people["viewer"]
    h.grant(
        viewer.id,
        statement("Deny", ["work:GetSchedule"], ["*"]),
        scope=world.people["workspace"],
    )
    with h.as_(viewer), pytest.raises((PermissionDeniedError, WorkNotFound)):
        reads(world)[operation]()


def test_a_list_is_refused_without_list_schedules(world):
    h, viewer = world.h, world.people["viewer"]
    h.grant(
        viewer.id,
        statement("Deny", ["work:ListSchedules"], ["*"]),
        scope=world.people["workspace"],
    )
    with h.as_(viewer):
        assert world.work.list_schedules(WS) == []
        with pytest.raises((PermissionDeniedError, WorkNotFound)):
            world.work.preview_schedule(WS, "@daily", "UTC")


def test_an_admin_makes_changes_and_runs_a_schedule(world):
    h, work, schedule = world.h, world.work, world.schedule.id
    with h.as_(world.people["admin"]):
        edited = work.update_schedule(
            schedule,
            ScheduleChanges(title="Weekly report", cron="0 8 * * 1"),
            version=world.schedule.version + 1,  # the file's add moved it on
        )
        assert (edited.title, edited.cron) == ("Weekly report", "0 8 * * 1")
        assert work.pause_schedule(schedule).paused
        assert work.get_schedule(schedule).next_run is None
        assert not work.resume_schedule(schedule).paused
        ran = work.run_schedule(schedule)
        assert ran.last_run is not None and ran.last_run.task_id is not None
        with pytest.raises(WorkBusy) as busy:
            work.run_schedule(schedule)
        assert busy.value.task_id == ran.last_run.task_id
        removed = work.remove_schedule_file(schedule, world.file.id)
        assert removed.id == world.file.id
        assert work.get_schedule(schedule).files == ()
        work.delete_schedule(schedule)
        with pytest.raises(WorkNotFound):
            work.get_schedule(schedule)


def test_a_stale_version_is_a_conflict_with_the_stored_version(world):
    h, work, schedule = world.h, world.work, world.schedule.id
    with h.as_(world.people["admin"]):
        stored = work.get_schedule(schedule)
        work.update_schedule(schedule, ScheduleChanges(title="Weekly"))
        with pytest.raises(WorkConflict) as changed:
            work.update_schedule(
                schedule, ScheduleChanges(title="Daily"), version=stored.version
            )
        assert changed.value.version == stored.version + 1
        assert work.get_schedule(schedule).title == "Weekly"


def test_an_invalid_schedule_says_why(world):
    h, work = world.h, world.work
    with h.as_(world.people["admin"]):
        with pytest.raises(WorkInvalid):
            work.create_schedule(
                world.web.id, NewSchedule("Report", "61 * * * *", "UTC")
            )
        with pytest.raises(WorkInvalid):
            work.update_schedule(
                world.schedule.id, ScheduleChanges(timezone="Mars/Olympus")
            )
        with pytest.raises(WorkInvalid):
            work.update_schedule(world.schedule.id, ScheduleChanges(clear=("title",)))
        with pytest.raises(WorkInvalid):
            work.preview_schedule(WS, "@never", "UTC")


def test_ids_of_another_workspace_s_schedules_and_files_are_not_found(world):
    """Ids count on the platform: a guessed id of another workspace's schedule or file gives nothing."""
    h, work = world.h, world.work
    theirs, their_file = world.theirs.id, world.their_file.id
    with h.as_(world.people["admin"]):
        attempts: dict[str, Callable[[], Any]] = {
            "get": lambda: work.get_schedule(theirs),
            "update": lambda: work.update_schedule(theirs, ScheduleChanges(title="x")),
            "pause": lambda: work.pause_schedule(theirs),
            "resume": lambda: work.resume_schedule(theirs),
            "run": lambda: work.run_schedule(theirs),
            "hand over": lambda: work.hand_over_schedule(
                theirs, world.people["admin"].id
            ),
            "add file": lambda: work.add_schedule_file(theirs, "a", "text/plain", b"a"),
            "remove file": lambda: work.remove_schedule_file(theirs, their_file),
            "read file": lambda: work.read_schedule_file(theirs, their_file),
            "delete": lambda: work.delete_schedule(theirs),
            # A file of theirs, asked for through a schedule of ours: no such file there.
            "their file, our schedule": lambda: work.read_schedule_file(
                world.schedule.id, their_file
            ),
            "remove their file, our schedule": lambda: work.remove_schedule_file(
                world.schedule.id, their_file
            ),
            "list": lambda: work.list_schedules("ws-2"),
        }
        for name, attempt in attempts.items():
            try:
                found = attempt()
            except WorkNotFound:
                continue
            assert name == "list" and found == [], name
    with h.as_(world.people["stranger"]):
        assert [f.id for f in work.get_schedule(theirs).files] == [their_file]


def test_a_move_checks_the_target_project(world):
    h, work, schedule = world.h, world.work, world.schedule.id
    admin = world.people["admin"]
    api = h.iam.container("work", "project", str(world.api.id))
    h.grant(admin.id, statement("Deny", ["work:CreateSchedule"], [f"{api}/*"]))
    with h.as_(admin):
        with pytest.raises(PermissionDeniedError):
            work.update_schedule(schedule, ScheduleChanges(project_id=world.api.id))
        assert work.get_schedule(schedule).project_id == world.web.id
        # A project of another workspace is not found, as one that does not exist: a move tells nothing of it.
        for elsewhere in (world.elsewhere.id, 999_999):
            with pytest.raises(WorkNotFound):
                work.update_schedule(schedule, ScheduleChanges(project_id=elsewhere))
    h.admin("detach_policy", *_last_grant(h, admin.id))
    with h.as_(admin):
        moved = work.update_schedule(schedule, ScheduleChanges(project_id=world.api.id))
        assert moved.project_id == world.api.id
        # Its file moved with it, and its IAM checks are on its new project now.
        assert [f.id for f in moved.files] == [world.file.id]


def test_a_move_needs_an_owner_who_works_on_the_target_project(world):
    h, work, schedule = world.h, world.work, world.schedule.id
    member = world.people["member"]
    api = h.iam.container("work", "project", str(world.api.id))
    with h.as_(world.people["admin"]):
        work.hand_over_schedule(schedule, member.id)
    h.grant(member.id, statement("Deny", ["work:CreateTask"], [f"{api}/*"]))
    with h.as_(world.people["admin"]):
        with pytest.raises(WorkInvalid, match="work:CreateTask"):
            work.update_schedule(schedule, ScheduleChanges(project_id=world.api.id))
        assert work.get_schedule(schedule).project_id == world.web.id
    h.admin("detach_policy", *_last_grant(h, member.id))
    with h.as_(world.people["admin"]):
        moved = work.update_schedule(schedule, ScheduleChanges(project_id=world.api.id))
        assert moved.project_id == world.api.id


def test_a_project_iam_has_no_container_for_is_named_for_the_owner_as_for_the_caller(
    world, clock
):
    """The caller's checks name such a project under its workspace: so does the owner check. A schedule made there
    is handed over, and fires, and its owner is not lost."""
    h, work = world.h, world.work
    member = world.people["member"]
    with h.as_(world.people["admin"]):
        bare = work.create_project(WS, NewProject("bare"))
    with as_service_account("engine"):
        assert h.iam.delete_container("work", "project", str(bare.id))
    assert h.iam.container("work", "project", str(bare.id)) is None
    with h.as_(world.people["admin"]):
        schedule = work.create_schedule(
            bare.id, NewSchedule("Bare report", "0 * * * *", "UTC")
        ).id
        work.hand_over_schedule(schedule, member.id)
    work.host.run_tick()  # its entry, due at once, waits for 09:00
    clock.now = NINE + timedelta(seconds=5)
    assert work.host.run_tick().fired >= 1
    with h.as_(world.people["admin"]):
        fired = work.get_schedule(schedule)
    assert not fired.paused, fired.paused_reason
    assert fired.last_run is not None
    assert fired.last_run.outcome.startswith("created #"), fired.last_run.outcome


def _last_grant(h: IAMHarness, principal_id: str) -> tuple[str, str]:
    with as_service_account("engine"):
        attachments = h.iam.list_attachments(principal_id=principal_id)
    found = [a for a in attachments if a.policy_id.startswith("pol_")]
    return found[-1].policy_id, principal_id


def test_a_hand_over_needs_a_new_owner_who_works_on_the_project(world):
    h, work, schedule = world.h, world.work, world.schedule.id
    with h.as_(world.people["admin"]):
        with pytest.raises(WorkInvalid, match="work:CreateTask"):
            work.hand_over_schedule(schedule, world.people["viewer"].id)
        with pytest.raises(WorkInvalid):
            work.hand_over_schedule(schedule, world.people["stranger"].id)
        handed = work.hand_over_schedule(schedule, world.people["member"].id)
        assert handed.owner_id == world.people["member"].id


def test_with_the_work_service_capped_at_read_every_write_is_refused_and_reads_work(
    world,
):
    h = world.h
    with as_service_account("engine"):
        cap = h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        for who in ("admin", "member", "viewer"):
            h.iam.attach_policy(cap.id, world.people[who].id, world.people["workspace"])
    with h.as_(world.people["admin"]):
        for write in writes(world).values():
            with pytest.raises(PermissionDeniedError):
                write()
        for read in reads(world).values():
            read()
        assert [s.id for s in world.work.list_schedules(WS)] == [world.schedule.id]
        assert world.work.preview_schedule(WS, "@daily", "UTC")


def test_an_owner_who_loses_their_project_has_it_paused_until_iam_gives_it_back(
    world, clock
):
    h, work, schedule = world.h, world.work, world.schedule.id
    member = world.people["member"]
    host = work.host
    with h.as_(world.people["admin"]):
        work.hand_over_schedule(schedule, member.id)
    host.run_tick()  # its entry, due at once, waits for 09:00
    host.run_settled()
    with as_service_account("engine"):
        h.iam.detach_policy("builtin.member", member.id, world.people["workspace"])

    clock.now = NINE + timedelta(seconds=5)
    host.run_tick()
    host.run_settled()
    with h.as_(world.people["admin"]):
        paused = work.get_schedule(schedule)
        assert paused.paused and paused.paused_reason == OWNER_LOST
        assert work.list_schedules(WS)[0].next_run is None
        with pytest.raises(WorkInvalid):
            work.resume_schedule(schedule)

    assert not host.run_tick().owners_checking  # IAM did not change: nothing is checked
    with as_service_account("engine"):
        h.iam.attach_policy("builtin.member", member.id, world.people["workspace"])
    ticked = host.run_tick()  # IAM's revision moved: the owner is back
    assert ticked.owners_checking
    host.run_settled()
    with h.as_(world.people["admin"]):
        back = work.get_schedule(schedule)
        assert back.paused and back.paused_reason is None
        resumed = work.resume_schedule(schedule)
        assert not resumed.paused


# A project's delete while it has schedules


def test_a_project_with_schedules_is_not_deleted_paused_ones_included(world):
    h, work, schedule = world.h, world.work, world.schedule.id
    with h.as_(world.people["admin"]):
        work.pause_schedule(schedule)
        with pytest.raises(WorkInvalid, match="has schedules"):
            work.delete_project(world.web.id)
        # Its schedule is still there, and so is its project's IAM container.
        assert work.get_schedule(schedule).project_id == world.web.id
        assert h.iam.container("work", "project", str(world.web.id)) is not None
        # Moved away, it no longer holds the project back; deleted, it no longer holds its new one.
        work.update_schedule(schedule, ScheduleChanges(project_id=world.api.id))
        work.delete_project(world.web.id)
        with pytest.raises(WorkInvalid, match="has schedules"):
            work.delete_project(world.api.id)
        work.delete_schedule(schedule)
        work.delete_project(world.api.id)
        assert work.list_projects(WS) == []
        assert work.list_schedules(WS) == []


def test_a_schedule_made_while_its_project_is_deleted_is_refused_or_holds_it_back(
    world,
):
    """The delete holds the schedules' changes while it checks and deletes: a create waits for it, then finds no
    project; or the delete finds the schedule. Never a schedule in a project that is gone."""
    h, work = world.h, world.work
    admin = world.people["admin"]
    with h.as_(admin):
        bare = work.create_project(WS, NewProject("bare"))
    host = work.host
    loop = host._loop
    assert loop is not None
    schedules = host.run(lambda: _schedules_of(work)).schedules
    held = asyncio.Event()
    release = asyncio.Event()
    holding = threading.Event()

    async def hold() -> None:
        async with schedules.still():
            holding.set()
            held.set()
            await release.wait()

    holder = asyncio.run_coroutine_threadsafe(hold(), loop)
    assert holding.wait(10)
    outcomes: dict[str, Any] = {}

    def create() -> None:
        with h.as_(admin):
            try:
                outcomes["create"] = work.create_schedule(
                    bare.id, NewSchedule("Late", "@daily", "UTC")
                )
            except Exception as refused:  # noqa: BLE001 - the outcome is checked below
                outcomes["create"] = refused

    def delete() -> None:
        with h.as_(admin):
            try:
                work.delete_project(bare.id)
                outcomes["delete"] = "deleted"
            except Exception as refused:  # noqa: BLE001 - the outcome is checked below
                outcomes["delete"] = refused

    threads = [threading.Thread(target=delete), threading.Thread(target=create)]
    for thread in threads:
        thread.start()
    wait_for(lambda: len(schedules._edits._waiters or ()) >= 2)
    loop.call_soon_threadsafe(release.set)
    holder.result(10)
    for thread in threads:
        thread.join(30)

    with h.as_(admin):
        listed = work.list_schedules(WS)
        projects = {p.id for p in work.list_projects(WS)}
    if outcomes["delete"] == "deleted":
        assert bare.id not in projects
        assert isinstance(outcomes["create"], (WorkInvalid, WorkNotFound))
        assert all(s.project_id != bare.id for s in listed)
    else:
        assert isinstance(outcomes["delete"], WorkInvalid), outcomes
        assert bare.id in projects
        assert [s.id for s in listed if s.project_id == bare.id] == [
            outcomes["create"].id
        ]


async def _schedules_of(work: WorkService) -> Any:
    return await work.host.workspace(WS)


# The owner check for a workspace that IAM does not know


def test_an_owner_in_a_workspace_iam_does_not_know_works_on_nothing(world):
    owners = world.work.owner_access()
    assert owners is not None
    admin = world.people["admin"].id
    assert owners.in_workspace(WS).works_on_now(admin, world.web.id)
    # No container for the project, nor for its workspace: no one works on it, and nothing raises.
    assert not owners.in_workspace("ws-gone").works_on_now(admin, 999_999)
    assert not asyncio.run(owners.in_workspace("ws-gone").works_on(admin, 999_999))


def test_a_schedule_whose_workspace_iam_forgot_is_paused_for_its_owner(world, clock):
    """IAM no longer knows the project nor its workspace: the fire pauses the schedule ("owner lost"), and does not
    raise at each tick."""
    h, work = world.h, world.work
    admin = world.people["admin"]
    gone = h.register("ws-gone")
    h.attach("builtin.admin", admin.id, gone)
    with h.as_(admin):
        project = work.create_project("ws-gone", NewProject("old"))
        schedule = work.create_schedule(
            project.id, NewSchedule("Old report", "0 * * * *", "UTC")
        ).id
    work.host.run_tick()  # its entry, due at once, waits for 09:00
    with as_service_account("engine"):
        assert h.iam.delete_container("work", "project", str(project.id))
    with as_service_account("api"):
        assert h.iam.delete_container("nexus", "workspace", "ws-gone")
    assert h.iam.container("nexus", "workspace", "ws-gone") is None

    clock.now = NINE + timedelta(seconds=5)
    ticked = work.host.run_tick()

    assert ticked.failed == 0
    paused = work.host.run(lambda: _schedule_in("ws-gone", work, schedule))
    assert paused.paused and paused.paused_reason == OWNER_LOST
    assert paused.last_run is None


async def _schedule_in(workspace: str, work: WorkService, schedule_id: int) -> Any:
    return await (await work.host.workspace(workspace)).schedules.schedule(schedule_id)


# A move that saves while another change of the schedule waits for the lock


def test_a_delete_that_waited_for_a_move_does_not_delete_the_moved_schedule(world):
    """The delete's caller may delete schedules of `web` only. Its check and its first look at the schedule are on
    `web`; a move to `api` holds the schedules' changes and saves meanwhile. The delete, once it has the lock, finds
    the schedule in `api` and is refused (WorkConflict): it never deletes in a project its caller was not checked on."""
    h, work, schedule = world.h, world.work, world.schedule.id
    admin, member = world.people["admin"], world.people["member"]
    web = h.iam.container("work", "project", str(world.web.id))
    h.grant(member.id, statement("Allow", ["work:DeleteSchedule"], [f"{web}/*"]))
    host = work.host
    loop = host._loop
    assert loop is not None
    schedules = host.run(lambda: _schedules_of(work)).schedules
    repository = schedules._repository
    save = repository.save
    saving = threading.Event()
    release = asyncio.Event()

    async def held_save(changed):
        if changed.template.project_id == world.api.id and not release.is_set():
            saving.set()  # the move holds the schedules' changes now
            await release.wait()
        return await save(changed)

    repository.save = held_save
    outcomes: dict[str, Any] = {}

    def move() -> None:
        with h.as_(admin):
            outcomes["move"] = work.update_schedule(
                schedule, ScheduleChanges(project_id=world.api.id)
            )

    def delete() -> None:
        with h.as_(member):
            try:
                work.delete_schedule(schedule)
                outcomes["delete"] = "deleted"
            except Exception as refused:  # noqa: BLE001 - the outcome is checked below
                outcomes["delete"] = refused

    mover = threading.Thread(target=move)
    mover.start()
    assert saving.wait(10)
    deleter = threading.Thread(target=delete)
    deleter.start()
    # The delete passed its IAM check and its first look (still in `web`), and waits for the lock.
    wait_for(lambda: len(schedules._edits._waiters or ()) == 1)
    loop.call_soon_threadsafe(release.set)
    mover.join(30)
    deleter.join(30)
    repository.save = save

    assert outcomes["move"].project_id == world.api.id
    assert isinstance(outcomes["delete"], WorkConflict), outcomes["delete"]
    with h.as_(admin):
        assert work.get_schedule(schedule).project_id == world.api.id
    # In `api`, the member may not delete it.
    with h.as_(member), pytest.raises(PermissionDeniedError):
        work.delete_schedule(schedule)


# A run now that the board refuses


def test_a_run_now_the_board_refuses_is_recorded_before_it_is_refused(
    world, object_storage
):
    h, work, schedule = world.h, world.work, world.schedule.id
    history = work._history
    with as_service_account("engine"):
        object_storage.delete_object(f"work/schedules/{schedule}", str(world.file.id))
    with h.as_(world.people["admin"]):
        with pytest.raises(WorkInvalid, match="brief.md can't be read"):
            work.run_schedule(schedule)
        stored = work.get_schedule(schedule)
    assert stored.last_run is not None and stored.last_run.task_id is None
    assert stored.last_run.outcome == "failed: brief.md can't be read."
    actor, action, attributes = history.records[-1]
    assert (actor, action) == (world.people["admin"].id, "run_schedule")
    assert attributes == {
        "workspace": WS,
        "project": world.web.id,
        "schedule": schedule,
        "failed": "brief.md can't be read.",
    }


# A preview checked on a project


def test_a_preview_for_a_project_is_checked_on_that_project(world):
    """A person with a role on one project only makes schedules there, and gets the preview there too."""
    h, work = world.h, world.work
    one = h.user("one-project")
    web = h.iam.container("work", "project", str(world.web.id))
    h.attach("builtin.admin", one.id, web)
    with h.as_(one):
        due = work.preview_schedule(WS, "0 8 * * 1", "UTC", 2, project_id=world.web.id)
        assert len(due) == 2 and due[0] > T0
        assert work.create_schedule(
            world.web.id, NewSchedule("Mine", "0 8 * * 1", "UTC")
        )
        # On the workspace, where they have no role: refused (not found, as they do not see it).
        with pytest.raises((PermissionDeniedError, WorkNotFound)):
            work.preview_schedule(WS, "0 8 * * 1", "UTC")
        with pytest.raises((PermissionDeniedError, WorkNotFound)):
            work.preview_schedule(WS, "0 8 * * 1", "UTC", project_id=world.api.id)
    with h.as_(world.people["admin"]):
        # A project of another workspace, or none: not found.
        for elsewhere in (world.elsewhere.id, 999_999):
            with pytest.raises(WorkNotFound):
                work.preview_schedule(WS, "@daily", "UTC", project_id=elsewhere)
    with h.as_(world.people["viewer"]):
        assert work.preview_schedule(WS, "@daily", "UTC", project_id=world.api.id)
