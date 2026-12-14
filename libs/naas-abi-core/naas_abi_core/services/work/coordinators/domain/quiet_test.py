import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_requests import (
    InMemoryCoordinatorRequests,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_quiet_tasks import (
    STANDARD,
    SUBTASKS,
    InMemoryQuietTasks,
)
from naas_abi_core.services.work.coordinators.domain.conversations_test import Chat
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    API,
    ORG,
    WEB,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_REASON,
    CoordinatorConfig,
    CoordinatorSettings,
    EntryKind,
    StartRefused,
)
from naas_abi_core.services.work.coordinators.domain.quiet import (
    QuietProjects,
    candidates,
    quiet_text,
)
from naas_abi_core.services.work.coordinators.domain.quiet_models import (
    Candidate,
    QuietColumn,
    QuietTask,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    RequestDraft,
    RequestState,
    Step,
    StepKind,
)
from naas_abi_core.services.work.waits.domain.models import Holder, On, Wait, WaitKind

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
ON = (
    CoordinatorConfig(WEB, enabled=True),
    CoordinatorConfig(ACME, enabled=True),
    CoordinatorConfig(ORG, enabled=True),
)


def task(
    task_id: int,
    stage: str = "ready",
    project_id: int = 3,
    title: str | None = None,
    **changes,
) -> QuietTask:
    return QuietTask(
        task_id,
        project_id,
        title or f"Task {task_id}",
        stage,
        STANDARD,
        **{"owner_id": "ann", **changes},
    )


def on_coordinator(
    task_id: int = 44,
    holder: Holder = Holder("project", 3, "Coordinator · acme/web", person="ann"),
) -> Wait:
    return Wait(
        f"task:{task_id}:held",
        WaitKind.HELD,
        task_id,
        3,
        "w1",
        T0,
        on=On.COORDINATOR,
        holder=holder,
        person="ann",
        task_owner="ann",
    )


class Quiet(Chat):
    """The quiet-project wakes over in-memory coordinators, chats, requests and tasks, on a clock of its own."""

    def __init__(self, *configs, quiet_minutes: int = 10, tasks=(task(41),)) -> None:
        super().__init__(*(configs or ON))
        self.parts.store._settings = CoordinatorSettings(quiet_minutes=quiet_minutes)
        self.now = T0
        self.tasks = InMemoryQuietTasks(*tasks)
        self.requests = InMemoryCoordinatorRequests()
        # Projects ann works in, set by a test before `at`, which reads them as the waits service would.
        self.working: set[int] = set()
        self.worked: dict[int, datetime] = {}
        self._was: set[int] = set()
        self.waits: list[Wait] = []
        self.quiet = QuietProjects(
            self.coordinators,
            self.conversations,
            self.parts.places,
            self.tasks,
            self.requests,
            lambda: {(project, "ann") for project in self.working},
            lambda: {(project, "ann"): at for project, at in self.worked.items()},
            lambda: self.waits,
            clock=lambda: self.now,
        )
        self.coordinators.on_change(self.quiet.coordinators_changed)
        self.coordinators.on_switch(self.quiet.switched)

    async def at(self, moment: datetime) -> None:
        """Time passes to `moment`, the waits service reads the projects working (`last_worked`), and something changes."""
        self.now = moment
        for project_id in self._was | self.working:
            self.worked[project_id] = moment
        self._was = set(self.working)
        self.quiet.changed()
        await self.settled()

    async def settled(self) -> None:
        for _ in range(3):
            await self.quiet.settled()
            await self.coordinators.settled()

    async def woke(self, key=WEB) -> list[str]:
        woken = [e for e in await self.entries(key) if e.kind is EntryKind.WOKE]
        assert all(e.task_id is None for e in woken), (
            "a quiet project's wake is about no task"
        )
        return [e.text for e in woken]

    async def ask(self, task_id: int, key=WEB) -> int:
        draft = RequestDraft(
            key,
            task_id,
            (Step(StepKind.MOVE, "in_progress", "In progress"),),
            "Next.",
            "ready",
            T0,
        )
        return (await self.requests.add(draft, self.now)).id

    def due(self) -> datetime | None:
        timer = self.quiet._timer
        return timer[0] if timer is not None else None


@pytest.fixture
async def quiet():
    quiet = Quiet()
    await quiet.quiet.start()
    yield quiet
    await quiet.quiet.close()
    await quiet.coordinators.close()


async def make(*configs, **options) -> Quiet:
    quiet = Quiet(*configs, **options)
    await quiet.quiet.start()
    return quiet


async def close(quiet: Quiet) -> None:
    await quiet.quiet.close()
    await quiet.coordinators.close()


# The wake


async def test_a_project_quiet_for_the_quiet_time_wakes_its_coordinator_naming_the_candidates(
    quiet,
):
    await quiet.at(T0 + 9 * MIN)
    assert await quiet.woke() == []
    assert quiet.due() == T0 + 10 * MIN, "a timer waits for the moment it falls due"

    await quiet.at(T0 + 10 * MIN)

    [woke] = await quiet.woke()
    assert woke.startswith(
        "web is quiet: none of its task agents has worked for 10 minutes. Keep work going:"
    )
    assert woke.endswith(
        'Candidates, in the board\'s order:\n- #41 "Task 41" (Ready): --step move:in_progress'
    )
    assert [(r.task_id, r.message) for r in await quiet.parts.reasons.pending(WEB)] == [
        (None, False)
    ]
    assert quiet.parts.launcher.launches, "the coordinator starts"
    assert quiet.due() is None


async def test_the_timer_checks_again_when_the_project_falls_due_with_nothing_else_changing(
    quiet,
):
    quiet.now = T0 + 3 * MIN - timedelta(seconds=0.05)
    await quiet.coordinators.configure_settings(
        CoordinatorSettings(quiet_minutes=3)
    )  # armed again, due in 0.1 s
    await quiet.settled()
    quiet.now = T0 + 3 * MIN  # time passes, nothing changes

    await asyncio.sleep(0.3)
    await quiet.settled()

    assert len(await quiet.woke()) == 1


async def test_only_the_project_s_own_coordinator_is_woken():
    quiet = await make()
    await quiet.at(T0 + 10 * MIN)

    assert [await quiet.woke(key) for key in (ACME, ORG)] == [[], []]
    assert len(await quiet.woke()) == 1
    await close(quiet)


async def test_quiet_since_the_last_time_an_agent_of_the_project_was_seen_working(
    quiet,
):
    quiet.working = {3}
    await quiet.at(T0 + 5 * MIN)
    await quiet.at(T0 + 20 * MIN)
    assert await quiet.woke() == [], "it works all along"

    quiet.working = set()
    await quiet.at(T0 + 25 * MIN)  # last seen working now
    await quiet.at(T0 + 34 * MIN)
    assert await quiet.woke() == []
    assert quiet.due() == T0 + 35 * MIN

    await quiet.at(T0 + 35 * MIN)
    assert len(await quiet.woke()) == 1


async def test_an_agent_of_another_project_working_keeps_none_of_this_one_busy(quiet):
    quiet.working = {4}
    await quiet.at(T0 + 10 * MIN)

    assert len(await quiet.woke()) == 1


async def test_a_coordinator_switched_on_counts_from_then():
    quiet = await make(*(c for c in ON if c.key != WEB))
    await quiet.at(T0 + 30 * MIN)
    assert await quiet.woke() == [], "its coordinator is off"

    await quiet.coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    await quiet.settled()
    await quiet.at(T0 + 39 * MIN)
    assert await quiet.woke() == []

    await quiet.at(T0 + 40 * MIN)
    assert len(await quiet.woke()) == 1
    await close(quiet)


async def test_the_quiet_time_is_a_setting_read_again_when_it_changes(quiet):
    await quiet.coordinators.configure_settings(CoordinatorSettings(quiet_minutes=3))
    await quiet.settled()
    assert quiet.due() == T0 + 3 * MIN, "the timer follows the setting"

    await quiet.at(T0 + 3 * MIN)
    assert len(await quiet.woke()) == 1


# Per person


async def test_quiet_is_per_person_each_coordinator_offered_its_person_s_tasks_alone():
    """bob's agent working in web keeps no quiet from ann's coordinator, whose candidates are ann's tasks alone."""
    quiet = await make(tasks=(task(41), task(42, owner_id="bob")))
    try:
        quiet.quiet._working = lambda: {(3, "bob")}
        await quiet.at(T0 + 30 * MIN)

        [woke] = await quiet.woke()
        assert "#41" in woke and "#42" not in woke
        assert (
            await quiet.woke(WEB.of("bob")) == []
        )  # bob's coordinator was never switched on
    finally:
        await quiet.coordinators.close()


async def test_a_task_of_no_one_is_no_coordinator_s_candidate():
    assert candidates([task(41, owner_id=None), task(42, owner_id="bob")], "ann") == []


# Nothing


async def test_nothing_while_an_agent_of_the_project_works(quiet):
    quiet.working = {3}
    await quiet.at(T0 + 30 * MIN)

    assert await quiet.woke() == [] and quiet.due() is None


@pytest.mark.parametrize(
    "holder",
    [
        Holder("project", 3, "Coordinator · acme/web", person="ann"),
        Holder("project", 3, "c", thread=7, thread_title="CI", person="ann"),
    ],
)
async def test_nothing_while_a_wait_is_on_the_coordinator_or_one_of_its_threads(
    quiet, holder
):
    quiet.waits = [on_coordinator(holder=holder)]
    await quiet.at(T0 + 30 * MIN)
    assert await quiet.woke() == []

    quiet.waits = []
    await quiet.at(T0 + 31 * MIN)
    assert len(await quiet.woke()) == 1, "once it settled the wait, it is woken"


async def test_a_wait_on_the_workspace_s_coordinator_or_on_the_owner_keeps_nothing_from_it(
    quiet,
):
    quiet.waits = [
        on_coordinator(holder=Holder("workspace", "w1", "Coordinator · acme")),
        dataclasses.replace(on_coordinator(45), on=On.YOU),
    ]
    await quiet.at(T0 + 10 * MIN)

    assert len(await quiet.woke()) == 1


async def test_nothing_while_a_suggestion_of_its_coordinator_is_open_on_a_candidate(
    quiet,
):
    request = await quiet.ask(41)
    await quiet.at(T0 + 30 * MIN)
    assert await quiet.woke() == []

    await quiet.requests.settle(
        request, RequestState.DECLINED, quiet.now, "Not now.", 0
    )
    await quiet.at(T0 + 31 * MIN)
    assert len(await quiet.woke()) == 1


async def test_a_request_on_another_task_keeps_nothing_from_it():
    quiet = await make(tasks=(task(41), task(44, "review")))
    await quiet.ask(44)
    await quiet.at(T0 + 10 * MIN)

    assert len(await quiet.woke()) == 1
    await close(quiet)


async def test_nothing_without_candidates_and_a_wake_once_one_comes():
    quiet = await make(tasks=(task(44, "review"),))
    await quiet.at(T0 + 30 * MIN)
    assert await quiet.woke() == []

    quiet.tasks.put(task(50, "incoming"))
    await quiet.at(T0 + 31 * MIN)
    [woke] = await quiet.woke()
    assert '- #50 "Task 50" (Incoming): --step move:scoping' in woke
    await close(quiet)


async def test_nothing_with_the_coordinator_off():
    quiet = await make(*(c for c in ON if c.key != WEB))
    await quiet.at(T0 + 30 * MIN)

    assert await quiet.woke() == [] and quiet.due() is None
    await close(quiet)


async def test_nothing_with_the_quiet_time_0():
    quiet = await make(quiet_minutes=0)
    await quiet.at(T0 + 24 * 60 * MIN)

    assert await quiet.woke() == [] and quiet.due() is None
    assert quiet.tasks.reads == [], "it reads no task"
    await close(quiet)


async def test_turned_off_the_timer_goes(quiet):
    assert quiet.due() == T0 + 10 * MIN

    await quiet.coordinators.configure_settings(CoordinatorSettings(quiet_minutes=0))
    await quiet.settled()

    assert quiet.due() is None


# Once per quiet stretch


async def test_one_wake_per_quiet_stretch_and_a_new_one_after_an_agent_worked(quiet):
    await quiet.at(T0 + 10 * MIN)
    await quiet.at(T0 + 30 * MIN)
    await quiet.at(T0 + 2 * 60 * MIN)
    assert len(await quiet.woke()) == 1

    quiet.working = {3}
    await quiet.at(T0 + 121 * MIN)
    quiet.working = set()
    await quiet.at(T0 + 125 * MIN)
    await quiet.at(T0 + 134 * MIN)
    assert len(await quiet.woke()) == 1

    await quiet.at(T0 + 135 * MIN)
    assert len(await quiet.woke()) == 2


async def test_a_declined_suggestion_wakes_nothing_more_in_the_same_stretch(quiet):
    await quiet.at(T0 + 10 * MIN)
    request = await quiet.ask(41)
    await quiet.requests.settle(
        request, RequestState.DECLINED, quiet.now, "Not now.", 0
    )

    await quiet.at(T0 + 60 * MIN)

    assert len(await quiet.woke()) == 1


async def test_after_a_restart_a_quiet_project_counts_from_the_start_and_is_woken_once_more(
    quiet,
):
    await quiet.at(T0 + 10 * MIN)
    await quiet.quiet.close()
    again = QuietProjects(
        quiet.coordinators,
        quiet.conversations,
        quiet.parts.places,
        quiet.tasks,
        quiet.requests,
        lambda: quiet.working,
        lambda: quiet.worked,
        lambda: quiet.waits,
        clock=lambda: quiet.now,
    )
    quiet.now = T0 + 60 * MIN
    await again.start()
    again.changed()
    await again.settled()
    assert len(await quiet.woke()) == 1

    quiet.now = T0 + 70 * MIN
    again.changed()
    await again.settled()
    await quiet.coordinators.settled()
    assert len(await quiet.woke()) == 2
    await again.close()


async def test_a_wake_that_fails_is_logged_and_tried_on_a_change_after_a_while(
    quiet, caplog, monkeypatch
):
    wake = quiet.conversations.wake

    async def refused(*args, **kwargs):
        raise StartRefused("The agent session service refused the start.")

    monkeypatch.setattr(quiet.conversations, "wake", refused)
    await quiet.at(T0 + 10 * MIN)
    assert await quiet.woke() == []
    assert "could not wake the coordinator of project 3, quiet" in caplog.text
    assert quiet.due() == T0 + 11 * MIN

    monkeypatch.setattr(quiet.conversations, "wake", wake)
    await quiet.at(T0 + 10 * MIN + 30 * timedelta(seconds=1))
    assert await quiet.woke() == [], "not before the retry"

    await quiet.at(T0 + 11 * MIN)
    assert len(await quiet.woke()) == 1


async def test_a_failed_read_of_the_tasks_is_logged_and_the_timer_tries_again_after_a_while(
    quiet, caplog
):
    """Review round 1: the timer that brought the check has fired; a failed read must arm the next one."""
    quiet.tasks.fails = OSError("disk")
    await quiet.at(T0 + 10 * MIN)
    assert (
        await quiet.woke() == []
        and "could not read the tasks of quiet projects" in caplog.text
    )
    assert quiet.due() == T0 + 11 * MIN

    quiet.tasks.fails = None
    await quiet.at(T0 + 10 * MIN + timedelta(seconds=30))
    assert await quiet.woke() == [], "not before the retry"
    await quiet.at(T0 + 11 * MIN)
    assert len(await quiet.woke()) == 1


class FailingOnce(InMemoryCoordinatorRequests):
    """Open requests whose next read for `key` fails."""

    def __init__(self, key) -> None:
        super().__init__()
        self.failing = key

    async def open(self, key=None):
        if key == self.failing:
            self.failing = None
            raise OSError("disk")
        return await super().open(key)


async def test_a_failed_read_of_one_project_s_requests_keeps_the_others_going_and_arms_its_retry(
    caplog,
):
    quiet = Quiet(
        *ON,
        CoordinatorConfig(API, enabled=True),
        tasks=(task(41), task(60, project_id=4)),
    )
    quiet.requests = FailingOnce(WEB)
    quiet.quiet._requests = quiet.requests
    await quiet.quiet.start()

    await quiet.at(T0 + 10 * MIN)

    assert await quiet.woke() == [] and len(await quiet.woke(API)) == 1, (
        "api is woken all the same"
    )
    assert "could not wake the coordinator of project 3, quiet" in caplog.text
    assert quiet.due() == T0 + 11 * MIN
    await quiet.at(T0 + 11 * MIN)
    assert len(await quiet.woke()) == 1
    await close(quiet)


async def test_a_failed_read_of_the_coordinators_is_tried_again_by_the_timer(caplog):
    quiet = Quiet()
    failing = quiet.coordinators.switched_on

    async def fails():
        raise OSError("disk")

    quiet.coordinators.switched_on = fails
    await quiet.quiet.start()
    assert "could not read the coordinators" in caplog.text and quiet.due() == T0 + MIN

    quiet.coordinators.switched_on = failing
    await quiet.at(T0 + MIN)
    assert quiet.due() == T0 + 10 * MIN, (
        "read at last: the project falls due 10 minutes after the start"
    )
    await quiet.at(T0 + 10 * MIN)
    assert len(await quiet.woke()) == 1
    await close(quiet)


async def test_switched_off_and_on_between_two_reads_begins_a_new_stretch(quiet):
    """Review round 1: the switch is heard as it happens, not compared between two reads."""
    await quiet.at(T0 + 10 * MIN)
    assert len(await quiet.woke()) == 1
    quiet.now = T0 + 20 * MIN
    await quiet.coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")
    await quiet.coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    await quiet.settled()

    await quiet.at(T0 + 29 * MIN)
    assert len(await quiet.woke()) == 1
    await quiet.at(T0 + 30 * MIN)
    assert len(await quiet.woke()) == 2


def hold_places(quiet: Quiet) -> tuple[asyncio.Event, asyncio.Event]:
    """Holds the next read of the places open until `release` is set; `reading` is set once it waits."""
    reading, release = asyncio.Event(), asyncio.Event()
    places = quiet.parts.places.places

    async def held(person):
        reading.set()
        await release.wait()
        return await places(person)

    quiet.parts.places.places = held
    return reading, release


async def test_a_coordinator_switched_on_while_the_coordinators_are_read_counts_from_its_switch():
    """The read under way neither drops the project switched on meanwhile nor ends up older."""
    quiet = Quiet(*(c for c in ON if c.key != WEB))
    reading, release = hold_places(quiet)
    starting = asyncio.create_task(quiet.quiet.start())
    await reading.wait()

    quiet.now = T0 + 5 * MIN
    await quiet.coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    quiet.now = T0 + 7 * MIN
    release.set()
    await starting
    await quiet.settled()

    assert quiet.due() == T0 + 15 * MIN, (
        "quiet since its switch, not since a later read"
    )
    await quiet.at(T0 + 15 * MIN)
    assert len(await quiet.woke()) == 1
    await close(quiet)


async def test_the_quiet_time_changed_while_the_coordinators_are_read_is_read_again():
    """A settings change heard during a read marks them stale again."""
    quiet = Quiet()
    reading, release = hold_places(quiet)
    starting = asyncio.create_task(quiet.quiet.start())
    await reading.wait()

    await quiet.coordinators.configure_settings(CoordinatorSettings(quiet_minutes=3))
    release.set()
    await starting
    await quiet.settled()

    assert quiet.due() == T0 + 3 * MIN
    await close(quiet)


async def test_closing_stops_the_timer(quiet):
    await quiet.at(T0 + MIN)
    timer = quiet.quiet._timer
    assert timer is not None

    await quiet.quiet.close()

    assert timer[1].done() and quiet.quiet._timer is None


async def test_work_that_started_and_stopped_between_two_checks_begins_a_new_stretch(
    quiet,
):
    """Review round 1: what the waits service saw counts, not what the detector happened to sample."""
    await quiet.at(T0 + 10 * MIN)
    assert len(await quiet.woke()) == 1

    quiet.worked[3] = T0 + 12 * MIN  # a burst of work the detector never saw as working
    await quiet.at(T0 + 21 * MIN)
    assert len(await quiet.woke()) == 1
    await quiet.at(T0 + 22 * MIN)
    assert len(await quiet.woke()) == 2


# Candidates and the text


def test_ready_candidates_come_before_incoming_ones_each_in_the_board_s_order():
    found = candidates([task(50, "incoming"), task(41), task(52, "incoming"), task(42)])

    assert [(c.id, c.ready, c.step) for c in found] == [
        (41, True, "move:in_progress"),
        (42, True, "move:in_progress"),
        (50, False, "move:scoping"),
        (52, False, "move:scoping"),
    ]


def test_held_link_held_subtask_and_linked_tasks_are_left_out():
    found = candidates(
        [
            task(41, held="Sent back 3 times"),
            task(42, starts_after=True),
            task(43, parent_id=40),
            task(44, linked=True),
            task(
                45, "incoming", starts_after=True
            ),  # moving it to Scoping starts no build
            task(46, "incoming", held="PR #3 was merged"),
        ]
    )

    assert [c.id for c in found] == [45]


def test_only_columns_left_of_the_first_that_builds_without_agents_that_neither_split_nor_take_incoming_tasks():
    stages = [
        "incoming",
        "scoping",
        "ready",
        "in_progress",
        "review",
        "security",
        "qa",
        "done",
    ]

    found = candidates([task(i, stage) for i, stage in enumerate(stages, start=1)])

    assert [(c.id, c.column) for c in found] == [(3, "Ready"), (1, "Incoming")]


def test_a_workflow_with_its_own_columns_names_its_own_steps():
    columns = (
        QuietColumn("inbox", "Inbox", incoming=True),
        QuietColumn("triage", "Triage"),
        QuietColumn("backlog", "Backlog"),
        QuietColumn("build", "Build", agents=True, builds=True),
    )
    found = candidates(
        [
            QuietTask(1, 3, "A", "triage", columns),
            QuietTask(2, 3, "B", "backlog", columns),
            QuietTask(3, 3, "C", "inbox", columns),
        ]
    )

    assert [(c.id, c.step) for c in found] == [
        (1, "move:build"),
        (2, "move:build"),
        (3, "move:triage"),
    ]


def test_a_workflow_that_never_builds_has_no_ready_candidates_and_a_lone_incoming_column_none():
    never = (QuietColumn("todo", "To do"), QuietColumn("done", "Done"))
    lone = (QuietColumn("incoming", "Incoming", incoming=True),)

    assert (
        candidates(
            [
                QuietTask(1, 3, "A", "todo", never),
                QuietTask(2, 3, "B", "incoming", lone),
            ]
        )
        == []
    )


def test_a_subtask_workflow_s_ready_is_no_candidate_for_a_top_level_task_only():
    assert candidates([QuietTask(1, 3, "A", "ready", SUBTASKS, parent_id=9)]) == []


def test_the_text_fits_max_reason_saying_how_many_more():
    found = [
        Candidate(i, "x" * 300, "Ready", "in_progress", True) for i in range(1, 200)
    ]

    text = quiet_text("web", 12 * MIN, found)

    assert len(text) <= MAX_REASON
    listed = text.count("\n- #")
    assert 0 < listed < len(found)
    assert text.endswith(
        f"\n- and {len(found) - listed} more: `coordinator.status` lists them."
    )
    assert f'- #1 "{"x" * 99}…" (Ready): --step move:in_progress' in text


def test_the_text_says_how_long_in_minutes_then_hours():
    one = [Candidate(41, "Export", "Ready", "in_progress", True)]

    assert "worked for 1 minute." in quiet_text("api", MIN, one)
    assert "worked for 119 minutes." in quiet_text("api", 119 * MIN, one)
    assert "worked for 3 hours." in quiet_text("api", 200 * MIN, one)


async def test_a_long_list_of_candidates_wakes_within_max_reason():
    quiet = await make(tasks=[task(i, title="t" * 200) for i in range(1, 300)])
    await quiet.at(T0 + 10 * MIN)

    [woke] = await quiet.woke()
    assert len(woke) <= MAX_REASON and "more: `coordinator.status` lists them." in woke
    await close(quiet)


async def test_projects_are_read_together_and_each_coordinator_hears_of_its_own():
    quiet = await make(
        *ON,
        CoordinatorConfig(API, enabled=True),
        tasks=(task(41), task(60, project_id=4)),
    )
    await quiet.at(T0 + 10 * MIN)

    assert quiet.tasks.reads == [[3, 4]]
    assert '#41 "Task 41"' in (await quiet.woke())[0]
    [api] = await quiet.woke(API)
    assert (
        api.startswith("api is quiet") and '#60 "Task 60"' in api and "#41" not in api
    )
    await close(quiet)
