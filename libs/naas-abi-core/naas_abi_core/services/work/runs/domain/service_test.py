import asyncio
import dataclasses
import itertools
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.branches import branch_name
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    cut_points,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_source import (
    InMemorySecretSource,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.briefs import instructions_text
from naas_abi_core.services.work.runs.domain.models import (
    By,
    Column,
    DefaultBranchUnknown,
    Edge,
    FileInfo,
    ForgeInfo,
    InstructionLayer,
    InstructionLevel,
    LandingStatus,
    NoChanges,
    NoDefaultBranch,
    NoteInfo,
    Origin,
    Phase,
    ProjectInfo,
    Recipient,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SecretInfo,
    SessionFailed,
    SessionFailure,
    SessionState,
    SessionUnavailable,
    StageAgent,
    StageRecipe,
    Start,
    Summary,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.service import (
    BUILT_ANEW,
    NOT_RECORDED,
    RunService,
)
from naas_abi_core.services.work.store.ops import new_op_id, op_document_id, stage_op

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
ACME_RULES = InstructionLayer(InstructionLevel.WORKSPACE, "acme", "Never push to main.")
WEB_RULES = InstructionLayer(InstructionLevel.PROJECT, "web", "Use pnpm.")
WEB = ProjectInfo(10, "web", "acme", (ACME_RULES, WEB_RULES), workspace_id="acme")
INSTRUCTIONS = instructions_text(WEB.instructions)
ON_ENTRY, SUBTASKS = (
    seeded()
)  # as the work service seeds Standard: its QA helper starts on entry
BRANCH = "work/12-fix-the-login-redirect"


def helper_start(workflow, start):
    """The workflow with its QA helper starting `start`."""
    columns = tuple(
        dataclasses.replace(
            c,
            agents=tuple(dataclasses.replace(a, start=start) for a in c.agents),
        )
        if c.id == "qa"
        else c
        for c in workflow.columns
    )
    return dataclasses.replace(workflow, columns=columns)


# Most tests run Standard with its QA helper started by hand, so entering QA starts nothing for them to count.
STANDARD = helper_start(ON_ENTRY, Start.BY_HAND)
# A copy of Standard for a project that turned the Review and Security agents off.
NO_REVIEWERS = dataclasses.replace(
    STANDARD,
    id=3,
    name="Standard, no Review or Security agent",
    columns=tuple(
        dataclasses.replace(c, agents=()) if c.id in ("review", "security") else c
        for c in STANDARD.columns
    ),
)
COLUMNS = "Incoming → Scoping → Ready → In progress → Review → Security → QA → Done"
FLOW = f"The task follows the Standard workflow now, whose columns are {COLUMNS}."
REVIEW = StageRecipe("claude", None, "high", "Use the code-review skill.")


class Tasks:
    """The board as runs see it. Like the board, it announces links and unlinks, and moves a task by the stage-change
    protocol: the run a move starts is written between its events and its card."""

    def __init__(self, *tasks: TaskInfo) -> None:
        self.by_id = {t.id: t for t in tasks}
        self.on_link = self.on_unlink = lambda *args: None
        self.written: dict[int, list[NoteInfo]] = {}
        self.attached: dict[int, list[FileInfo]] = {}
        self.taken_over: list[
            int
        ] = []  # held tasks you took over by starting or resuming one of their agents
        self.stays: dict[
            str, tuple[str | None, datetime | None]
        ] = {}  # what each agent was linked for
        self.acting: dict[
            str, str | None
        ] = {}  # the agent of the workflow each one acts as
        self.build_entered = T0 + timedelta(
            seconds=1
        )  # when a build started by hand moves its task to In progress
        self.begun_by: Actor | None = None
        self.begin_fails: Exception | None = None  # before the card is saved
        self.fails_after_card: Exception | None = (
            None  # once the card is saved (marking events real, a listener)
        )
        self.take_over_fails: Exception | None = None
        self.in_flight_twice = False  # an attempt's write repeated, as a repeat of the same op and version does
        self.bases: list[tuple] = []

    async def task(self, task_id):
        if task_id not in self.by_id:
            raise LookupError(task_id)
        task = self.by_id[task_id]
        if task.parent_id is not None:
            parent = self.by_id[task.parent_id]
            # A subtask builds and lands on its family branch, else on its parent's base.
            base = parent.family_branch or parent.base or task.base
            return dataclasses.replace(
                task,
                target=parent.target,
                base=base,
                family_branch=parent.family_branch,
            )
        return task

    async def project_ids(self):
        return sorted({t.project_id for t in self.by_id.values()})

    async def tasks_in(self, project_id):
        return [
            await self.task(t.id)
            for t in self.by_id.values()
            if t.project_id == project_id and not t.archived
        ]

    async def link_agent(self, task_id, session_id, stage=None, since=None, agent=None):
        task = await self.task(task_id)
        if task.archived:
            raise LookupError("archived")
        if any(session_id in t.agents for t in self.by_id.values() if t.id != task_id):
            raise ValueError("That agent already works on another task.")
        if session_id not in task.agents:
            self.by_id[task_id] = dataclasses.replace(
                self.by_id[task_id], agents=(session_id, *task.agents)
            )
            self.stays[session_id] = (stage, since)
            self.acting[session_id] = agent
            self.on_link(task_id, session_id, by_hand=stage is None)

    async def unlink_agent(self, task_id, session_id):
        task = await self.task(task_id)
        if session_id in task.agents:
            self.by_id[task_id] = dataclasses.replace(
                self.by_id[task_id],
                agents=tuple(a for a in task.agents if a != session_id),
            )
            self.on_unlink(task_id, session_id)

    async def notes(self, task_id):
        await self.task(task_id)
        return list(self.written.get(task_id, []))

    async def files(self, task_id):
        await self.task(task_id)
        return list(self.attached.get(task_id, []))

    async def add_note(self, task_id, body):
        await self.task(task_id)
        self.written.setdefault(task_id, []).append(NoteInfo("work", body, T0))

    async def begin(self, task_id, waiting, column, by=None, in_flight=None):
        self.begun_by = by
        task = self.by_id[task_id]
        if task.stage != waiting:
            raise ValueError("The task left Ready while starting.")
        op = new_op_id()
        if in_flight is not None:
            await in_flight(task.version, op)
            if self.in_flight_twice:
                await in_flight(task.version, op)
        if self.begin_fails is not None:
            raise self.begin_fails
        self.by_id[task_id] = dataclasses.replace(
            task,
            stage=column,
            stage_since=self.build_entered,
            version=task.version + 1,
            stage_ops=(*task.stage_ops, stage_op(op, task.version)),
        )
        if self.fails_after_card is not None:
            raise self.fails_after_card
        return self.build_entered

    async def take_over(self, task_id):
        if self.take_over_fails is not None:
            raise self.take_over_fails
        task = self.by_id[task_id]
        self.by_id[task_id] = dataclasses.replace(task, held=None)
        self.taken_over.append(task_id)

    async def record_base(
        self,
        task_id,
        base,
        family_base=None,
        made_from=None,
        base_remote=None,
        family_base_remote=None,
    ):
        self.bases.append((task_id, base, family_base, made_from))
        task = self.by_id[task_id]
        owner = self.by_id[task.parent_id] if task.parent_id is not None else task
        if (
            owner.new_branch
            and made_from
            and owner.made_from is None
            and (base or family_base)
        ):
            self.by_id[owner.id] = dataclasses.replace(owner, made_from=made_from)
        task = self.by_id[task_id]
        if task.parent_id is not None:
            parent = self.by_id[task.parent_id]
            if parent.family_branch is not None:
                if base is not None and base != parent.family_branch:
                    raise ValueError(
                        f"Cut from {base}, but its family builds on {parent.family_branch}."
                    )
                if family_base is not None and parent.base is None:
                    self.by_id[parent.id] = dataclasses.replace(
                        parent, base=family_base, base_remote=family_base_remote
                    )
        if task.base is None and base is not None:
            self.by_id[task_id] = dataclasses.replace(
                task, base=base, base_remote=base_remote
            )

    async def fix_family_branch(self, task_id):
        task = self.by_id[task_id]
        if task.parent_id is None:
            raise ValueError(f"{task_id} isn't a subtask.")
        parent = self.by_id[task.parent_id]
        if parent.family_branch is None:
            if parent.base is not None:
                return (
                    None  # its subtasks land on its base, fixed before family branches
                )
            self.by_id[parent.id] = parent = dataclasses.replace(
                parent, family_branch=branch_name(parent.id, parent.title)
            )
        return parent.family_branch

    def note(self, author, body, at=T0, task_id=12):
        self.written.setdefault(task_id, []).append(NoteInfo(author, body, at))

    def agents(self, task_id=12):
        return self.by_id[task_id].agents

    def put_in(self, stage, task_id=12):
        previous = self.by_id[task_id].stage
        self.by_id[task_id] = dataclasses.replace(self.by_id[task_id], stage=stage)
        return previous


class Projects:
    def __init__(self, project=WEB):
        self.the_project = project

    async def project(self, project_id):
        return self.the_project


class Recipes:
    """What project web runs for each agent: its own recipe for the agents of the columns named here, the agent's
    otherwise."""

    def __init__(self, **by_column):
        self.by_column = by_column

    async def recipe_for(self, project_id, agent, choice=None):
        column = STANDARD.column_of(agent.id)
        recipe = self.by_column.get(column.id if column else "", agent.recipe)
        if choice:
            return dataclasses.replace(
                recipe,
                provider=choice.provider,
                model=choice.model,
                effort=choice.effort,
            )
        return recipe


def task(**changes):
    base = {
        "id": 12,
        "project_id": 10,
        "title": "Fix the login redirect",
        "description": "Users land on /home.",
        "agents": (),
        "choices": {},
        "stage": "scoping",
    }
    workflow = SUBTASKS if changes.get("parent_id") is not None else STANDARD
    return TaskInfo(**{**base, "workflow": workflow, **changes})


async def setup(
    *tasks,
    project=WEB,
    recipes=None,
    workflow=None,
    stop_wait=1.0,
    wake_wait=0.05,
    clock=None,
    secrets=None,
    pulls=None,
    waiting=False,
    profiles=None,
    rounds=None,
    heads=None,
    defaults=None,
    sessions=None,
    places=None,
    acting=None,
):
    """`waiting`: started and resumed sessions stop at a request before they take their prompt. `profiles`: the
    engine's map from agent providers to profiles."""
    sessions = sessions or InMemoryRuns()
    sessions.waiting = waiting
    tasks = tasks or (task(),)
    if workflow is not None:
        tasks = tuple(dataclasses.replace(t, workflow=workflow) for t in tasks)
    source = Tasks(*tasks)
    runs = InMemoryRunRepository()
    landings = InMemoryLandingRepository()
    projects = Projects(project)
    ids = itertools.count(34)
    service = RunService(
        source,
        projects,
        sessions,
        runs,
        clock=clock or (lambda: T0),
        new_id=lambda: f"ab12cd{next(ids)}",
        stop_wait=stop_wait,
        wake_wait=wake_wait,
        poll=0.001,
        recipes=recipes or Recipes(),
        landings=landings,
        secrets=secrets if secrets is not None else InMemorySecretSource(),
        pulls=pulls,
        profiles=profiles,
        rounds=rounds,
        heads=heads,
        defaults=defaults,
        places=places,
        acting=acting,
    )
    # Wired as the API's composition does with the board.
    source.on_link = service.agent_linked
    source.on_unlink = service.agent_unlinked
    return SimpleNamespace(
        service=service,
        tasks=source,
        sessions=sessions,
        runs=runs,
        projects=projects,
        landings=landings,
        secrets=service._secrets,
    )


class Defaults:
    """`DefaultBranches`: every repository's default branch is `name`; with None, the forge answers that there is none,
    or gives no answer while `down`."""

    def __init__(self, name="trunk", down=False):
        self.name, self.down = name, down
        self.asked = []

    async def default_branch(self, repository):
        self.asked.append(repository)
        if self.down:
            raise DefaultBranchUnknown("the forge does not answer.")
        if self.name is None:
            raise NoDefaultBranch("it has no branch yet.")
        return self.name


ON_THE_FORGE = dataclasses.replace(WEB, forge=ForgeInfo("acme/web"))


async def started(w, agent="build", task_id=12) -> Run:
    run = await w.service.start(task_id, agent)
    await w.service.settled()
    return await w.runs.get(run.id)


async def moved(w, stage, task_id=12, since=None, entered=None):
    previous = w.tasks.put_in(stage, task_id)
    w.service.task_moved(task_id, stage, previous, since, entered)
    await w.service.settled()


async def session(w, run_id) -> Run:
    return await w.runs.get(run_id)


async def all_sessions(w, task_id=12) -> list[Run]:
    return await w.service.sessions(task_id)


def at_rest(w, *runs):
    """The agents of these runs ended their turn."""
    for run in runs:
        w.sessions.set_state(run.session_id, SessionState.IDLE)


def brief_of(w, run) -> str:
    return w.sessions.sessions[run.session_id].spec.brief


def started_for(w, agent):
    return [spec for spec in w.sessions.started if spec.agent == agent]


async def built(w):
    """A task built on its own branch, cut from main, whose builder's turn ended."""
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    at_rest(w, build)
    return await session(w, build.id)


def phase_of(w, agent):
    return next(r for r in w.runs._runs.values() if r.agent == agent)


# Where the changes are


async def test_a_tasks_changes_are_its_builds_branch_and_whether_it_came_back_to_build_follows_its_workflow():
    w = await setup(
        task(stage="ready"), project=dataclasses.replace(WEB, default_branch="main")
    )
    with pytest.raises(NoChanges, match="no branch"):
        await w.service.changes_place(12)
    await built(w)
    await moved(w, "review")

    place = await w.service.changes_place(12)

    assert (place.branch, place.cut_from) == (BRANCH, ("main",))
    # The move asked about is judged, not the column the task is in by now (it is in Review here).
    moves = [
        ("review", "in_progress"),
        ("security", "in_progress"),
        ("in_progress", "review"),
        ("ready", "in_progress"),
        ("review", "security"),
    ]
    assert [
        await w.service.came_back_to_build(12, previous, stage)
        for previous, stage in moves
    ] == [True, True, False, False, False]
    with pytest.raises(LookupError):
        await w.service.changes_place(99)


# Starting


async def test_a_build_starts_an_agent_session_on_the_task_s_branch_and_links_it():
    w = await setup(
        task(
            stage="in_progress",
            choices={"build": AgentPreset("codex", "gpt-6.1-sol", "high")},
        )
    )

    run = await w.service.start(12, "build")
    assert run.status is RunStatus.STARTING
    await w.service.settled()

    [spec] = w.sessions.started
    assert (
        spec.branch,
        spec.preset.provider,
        spec.workspace_id,
        spec.project_id,
        spec.task_id,
    ) == (
        BRANCH,
        "codex",
        "acme",
        10,
        12,
    )
    assert (spec.phase, spec.agent, spec.run_id) == (Phase.BUILD, "build", run.id)
    assert "Users land on /home." in spec.brief and spec.brief.endswith(
        f"\n\n{INSTRUCTIONS}"
    )
    assert spec.brief.count(INSTRUCTIONS) == 1
    live = await session(w, run.id)
    assert w.tasks.agents() == (live.session_id,)
    assert (live.status, live.origin, live.branch, live.project_id) == (
        RunStatus.RUNNING,
        Origin.STARTED,
        BRANCH,
        10,
    )


async def test_tasks_without_a_choice_get_claude_with_its_defaults_and_scope_on_no_branch():
    w = await setup()

    run = await started(w, "scoping")

    [spec] = w.sessions.started
    assert (spec.preset, spec.branch, spec.phase) == (
        AgentPreset("claude"),
        None,
        Phase.SCOPING,
    )
    assert "`task.describe" in spec.brief
    assert run.branch is None


async def test_an_agent_stopped_at_a_request_needs_you():
    w = await setup(waiting=True)

    assert (await started(w, "scoping")).status is RunStatus.NEEDS_YOU


async def test_one_live_session_per_agent():
    w = await setup()
    await started(w, "scoping")

    with pytest.raises(RunRefused, match="already has a live Scoping agent session"):
        await w.service.start(12, "scoping")
    await started(w, "build")  # another agent is fine

    assert len(w.tasks.agents()) == 2


async def test_an_agent_you_linked_counts_as_the_live_session_of_its_agent():
    w = await setup(task(stage="in_progress"))
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()

    with pytest.raises(
        RunRefused, match="An agent you linked is this task's live Build agent session"
    ):
        await w.service.start(12, "build")


async def test_an_agent_you_linked_in_ready_counts_as_the_live_build_session():
    w = await setup(task(stage="ready"))
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()

    [linked] = await w.runs.of_task(12)
    assert (linked.column, linked.agent, linked.role, linked.origin) == (
        "ready",
        "build",
        Role.BUILDS,
        Origin.LINKED,
    )
    with pytest.raises(
        RunRefused, match="An agent you linked is this task's live Build agent session"
    ):
        await w.service.start(12, "build")


async def test_failed_starts_keep_their_reason():
    w = await setup(task(stage="in_progress"))
    w.sessions.fail("start", "no sandbox left")

    failed = await started(w)

    assert (failed.status, failed.error) == (RunStatus.FAILED, "no sandbox left")
    assert w.tasks.agents() == ()


async def test_a_failed_build_can_be_tried_again():
    w = await setup(task(stage="in_progress"))
    w.sessions.fail("start", "no sandbox left")
    await started(w)

    again = await started(w)

    assert again.status is RunStatus.RUNNING and len(w.sessions.started) == 1


async def test_listeners_hear_each_session_change():
    w = await setup()
    heard = []
    w.service.on_change(lambda: heard.append(1))

    await started(w, "scoping")

    assert len(heard) == 3  # written, whom it starts for recorded, then live


async def test_the_sessions_of_a_project_by_task_newest_first():
    w = await setup(task(), task(id=13, title="Other"))
    scoping = await started(w, "scoping")
    other = await started(w, "scoping", task_id=13)

    sessions = await w.service.project_sessions(10)

    assert {task_id: [r.id for r in runs] for task_id, runs in sessions.items()} == {
        12: [scoping.id],
        13: [other.id],
    }
    # The same for a caller that read the tasks: they are not read again.
    w.service._tasks = None
    stage_ops = {12: (), 13: ()}
    assert await w.service.sessions_of([10, 11], stage_ops) == sessions


async def test_starting_an_agent_by_hand_refuses_one_the_task_s_workflow_doesn_t_have():
    w = await setup()

    with pytest.raises(RunRefused, match="follows Standard, which has no agent 'perf'"):
        await w.service.start(12, "perf")


async def test_an_archived_task_gets_no_new_or_resumed_session():
    w = await setup(task(archived=True))

    with pytest.raises(RunRefused, match="archived"):
        await w.service.start(12, "scoping")


# Starting from Ready: the run is written with the move


async def test_a_build_started_by_hand_from_ready_moves_the_task_and_its_run_is_written_with_the_move():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    w.tasks.build_entered = T0 + timedelta(seconds=3)
    you = Actor("principal-1", "Ada")

    run = await w.service.start(12, "build", by=you)
    await w.service.settled()

    moved_task = w.tasks.by_id[12]
    [op_entry] = moved_task.stage_ops
    op, version = op_entry.split("@")
    assert run.id == op_document_id(12, int(version), op, "run")
    live = await session(w, run.id)
    assert (live.op, live.task_version, live.real) == (op, 0, True)
    assert (moved_task.stage, w.tasks.begun_by) == ("in_progress", you)
    # Linked as of the move, or it could change nothing on its own task.
    assert run.started_at == T0
    assert w.tasks.stays[live.session_id] == ("in_progress", T0 + timedelta(seconds=3))
    assert live.asked_at == T0 + timedelta(seconds=3)


async def test_a_move_that_fails_leaves_no_run_and_starts_nothing():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    w.tasks.begin_fails = ValueError("The task left Ready while starting.")

    with pytest.raises(RunRefused, match="left Ready"):
        await w.service.start(12, "build")
    await w.service.settled()

    assert (await w.runs.of_task(12), w.sessions.started) == ([], [])


async def test_a_move_that_fails_once_its_card_is_saved_keeps_the_run_its_card_names_and_starts_it():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    w.tasks.fails_after_card = RuntimeError("the history could not be marked real")

    run = await w.service.start(12, "build")
    await w.service.settled()

    live = await session(w, run.id)
    assert (live.real, live.status) == (True, RunStatus.RUNNING)
    assert w.tasks.by_id[12].stage == "in_progress"
    assert [r.id for r in await all_sessions(w)] == [run.id]
    assert len(w.sessions.started) == 1


async def test_a_held_task_that_can_t_be_taken_over_fails_the_run_it_started_with_its_move():
    w = await setup(
        task(stage="ready", held="Sent back 3 times."), workflow=NO_REVIEWERS
    )
    w.tasks.take_over_fails = ValueError("The task was archived.")

    with pytest.raises(RunRefused, match="archived"):
        await w.service.start(12, "build")
    await w.service.settled()

    [failed] = await all_sessions(w)
    assert (failed.status, failed.error, failed.real) == (
        RunStatus.FAILED,
        "The task was archived.",
        True,
    )
    assert w.sessions.started == []
    w.tasks.take_over_fails = None
    assert (await started(w)).status is RunStatus.RUNNING  # it holds the agent no more


async def test_a_repeated_write_of_the_same_attempt_keeps_one_run_and_starts_it():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    w.tasks.in_flight_twice = True

    run = await w.service.start(12, "build")
    await w.service.settled()

    live = await session(w, run.id)
    assert (live.real, live.status) == (True, RunStatus.RUNNING)
    assert [r.id for r in await w.runs.of_task(12)] == [run.id]


async def test_a_run_of_a_move_that_never_saved_is_not_a_session_of_the_task():
    w = await setup(task(stage="in_progress", version=3))
    op = new_op_id()
    orphan = Run(
        op_document_id(12, 2, op, "run"),
        12,
        10,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STARTING,
        T0,
        "in_progress",
        "build",
        op=op,
        task_version=2,
        real=False,
    )
    await w.runs.save(orphan)

    assert await all_sessions(w) == []
    await started(w)  # it does not hold the agent


async def test_a_run_of_a_move_that_never_saved_holds_no_resume_and_no_stop():
    w = await setup(task(stage="in_progress", version=3), stop_wait=5.0)
    build = await started(w)
    at_rest(w, build)
    await w.service.stop(build.id)
    op = new_op_id()
    await w.runs.save(
        Run(
            op_document_id(12, 3, op, "run"),
            12,
            10,
            Role.BUILDS,
            AgentPreset("claude"),
            RunStatus.STARTING,
            T0,
            "in_progress",
            "build",
            op=op,
            task_version=3,
            real=False,
        )
    )

    await w.service.resume(build.id)
    await w.service.settled()
    at_rest(w, build)
    await moved(w, "review")  # does not wait on the orphan, which is still starting

    assert (await session(w, build.id)).status is RunStatus.STOPPED
    assert [sid for sid, _ in w.sessions.resumed] == [build.session_id]


async def test_a_build_already_in_progress_is_linked_as_of_its_start():
    w = await setup(task(stage="in_progress"))

    run = await started(w)

    assert w.tasks.stays[run.session_id] == ("in_progress", T0) and run.asked_at == T0


# Moving through stages


async def test_moving_a_task_into_in_progress_starts_its_build():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)

    await moved(w, "in_progress")
    await moved(w, "review")

    assert [s.phase for s in w.sessions.started] == [Phase.BUILD]


async def test_an_automatic_start_that_is_refused_still_says_why():
    w = await setup(
        task(stage="ready", starts_after=None, parent_id=None, new_branch=True)
    )

    await moved(w, "in_progress")

    [run] = await all_sessions(w)
    assert (run.status, w.sessions.started) == (RunStatus.FAILED, [])
    assert "new branch has no name" in run.error


async def test_scoping_hands_off_to_the_build_and_both_sessions_stay_on_the_task():
    w = await setup()
    scoping = await started(w, "scoping")
    at_rest(w, scoping)

    await moved(w, "in_progress")

    assert [s.phase for s in w.sessions.started] == [Phase.SCOPING, Phase.BUILD]
    assert {r.phase for r in await all_sessions(w)} == {Phase.SCOPING, Phase.BUILD}
    assert w.sessions.stopped == [scoping.session_id]
    stopped = await session(w, scoping.id)
    assert (stopped.status, stopped.end_reason, stopped.session_id) == (
        RunStatus.STOPPED,
        "the task left Scoping",
        scoping.session_id,
    )
    assert scoping.session_id not in w.tasks.agents()
    assert len(w.tasks.agents()) == 1


async def test_a_stop_on_leaving_waits_for_the_agent_to_finish_its_turn():
    w = await setup(task(stage="scoping"), stop_wait=5.0)
    scoping = await started(w, "scoping")  # its turn runs

    previous = w.tasks.put_in("ready")
    w.service.task_moved(12, "ready", previous)
    await asyncio.sleep(0.05)
    assert w.sessions.stopped == []

    at_rest(w, scoping)
    await w.service.settled()

    assert w.sessions.stopped == [scoping.session_id]


async def test_the_wait_is_bounded():
    w = await setup(stop_wait=0.05)
    scoping = await started(w, "scoping")

    await moved(w, "ready")

    assert (await session(w, scoping.id)).status is RunStatus.STOPPED


async def test_a_task_back_in_its_stage_before_the_stop_gets_a_session_of_its_own():
    """The session of the stay that ended can change the task no more: it stops, and the new stay resumes it afresh,
    linked for that stay."""
    w = await setup(stop_wait=5.0)
    scoping = await started(w, "scoping")
    w.service.task_moved(12, "ready", w.tasks.put_in("ready"))
    await asyncio.sleep(0.02)

    w.service.task_moved(12, "scoping", w.tasks.put_in("scoping"), T0)
    at_rest(w, scoping)
    await w.service.settled()

    assert w.sessions.stopped == [scoping.session_id]
    [(resumed_id, note)] = w.sessions.resumed
    assert resumed_id == scoping.session_id
    assert note.startswith("Task #12 is back in Scoping, sent back from Ready.")
    assert "`task.show`" in note and note.endswith(FLOW)
    resumed = await session(w, scoping.id)
    assert resumed.status.live and w.tasks.agents() == (resumed.session_id,)
    assert w.tasks.stays[resumed.session_id][0] == "scoping"


async def test_each_session_is_linked_for_its_stage_as_of_when_it_was_asked_for():
    clock = [T0]
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS, clock=lambda: clock[0])
    clock[0] = T0 + timedelta(minutes=1)
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    at_rest(w, build)
    await moved(w, "review")
    clock[0] = T0 + timedelta(minutes=9)

    await moved(w, "in_progress")

    assert w.tasks.stays[build.session_id] == ("in_progress", T0 + timedelta(minutes=9))


async def test_the_review_round_trip_keeps_the_builder_s_conversation():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    at_rest(w, build)

    await moved(w, "review")
    assert (await session(w, build.id)).status is RunStatus.STOPPED
    assert w.tasks.agents() == ()

    await moved(w, "in_progress")

    [(resumed_id, note)] = w.sessions.resumed
    assert resumed_id == build.session_id
    assert note.startswith("Task #12 is back in In progress, sent back from Review.")
    assert "`task.summary`" in note and "`task.attach`" in note
    resumed = await session(w, build.id)
    assert [r.id for r in await all_sessions(w)] == [build.id]
    assert (resumed.status, resumed.ended_at) == (RunStatus.RUNNING, None)
    assert w.tasks.agents() == (build.session_id,)


async def test_with_nothing_to_resume_a_new_build_starts():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    w.sessions.fail("start", "no sandbox left")
    await moved(w, "in_progress")
    await moved(w, "review")

    await moved(w, "in_progress")

    assert w.sessions.resumed == [] and len(w.sessions.started) == 1
    assert len(await all_sessions(w)) == 2


@pytest.mark.parametrize("named", [True, False])
async def test_a_build_with_no_clone_starts_anew_once_its_project_names_a_repository(
    named,
):
    """A session gets its clone only when it starts: resumed, it could push nothing."""
    w = await setup(task(stage="in_progress"))
    w.sessions.repository = False
    first = await started(w)
    assert first.cloned is False
    at_rest(w, first)
    await moved(w, "review")
    if named:
        w.sessions.repository = True
        w.projects.the_project = dataclasses.replace(
            WEB, forge=ForgeInfo("acme/web"), default_branch="main"
        )

    await moved(w, "in_progress", since=T0)

    builds = [spec for spec in w.sessions.started if spec.phase is Phase.BUILD]
    told = [note.body for note in await w.tasks.notes(12)]
    if named:
        assert len(builds) == 2 and w.sessions.resumed == []
        assert told.count(BUILT_ANEW) == 1 and BUILT_ANEW in builds[1].brief
        cloned = [r.cloned for r in w.runs._runs.values() if r.agent == "build"]
        assert cloned == [False, True]
    else:
        assert len(builds) == 1 and BUILT_ANEW not in told
        assert [resumed for resumed, _ in w.sessions.resumed] == [first.session_id]


async def test_a_resume_that_fails_falls_back_to_a_new_build():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    at_rest(w, build)
    await moved(w, "review")
    w.sessions.fail("resume", "its sandbox is gone")

    await moved(w, "in_progress")

    old = await session(w, build.id)
    assert (old.status, old.error) == (
        RunStatus.STOPPED,
        "Couldn't resume it: its sandbox is gone",
    )
    [new] = [r for r in await all_sessions(w) if r.id != build.id]
    assert new.status is RunStatus.RUNNING and len(w.sessions.started) == 2


async def test_an_agent_you_linked_keeps_the_task_and_is_never_stopped_for_you():
    w = await setup(task(stage="ready"))
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()

    await moved(w, "in_progress")
    await moved(w, "review")

    assert (w.sessions.started, w.sessions.stopped) == ([], [])
    [linked] = await all_sessions(w)
    assert (linked.origin, linked.status) == (Origin.LINKED, RunStatus.RUNNING)


async def test_a_task_moved_on_from_a_column_its_workflow_lacks_comes_back_moved_not_sent_back():
    w = await setup(task(stage="in_progress"), workflow=NO_REVIEWERS)
    build = await started(w)
    at_rest(w, build)
    await moved(w, "perf")  # a column of an older copy of its workflow
    w.tasks.put_in("perf")

    await moved(w, "in_progress")

    [(_, note)] = w.sessions.resumed
    assert "sent back" not in note


# Review and Security


async def test_review_starts_on_its_own_on_the_task_s_branch_once_the_build_is_done():
    w = await setup(
        task(stage="ready"), project=dataclasses.replace(WEB, default_branch="main")
    )
    build = await built(w)

    await moved(w, "review")

    [_, spec] = w.sessions.started
    assert (spec.phase, spec.preset, spec.branch, spec.setup) == (
        Phase.REVIEW,
        AgentPreset("claude", None, "high"),
        BRANCH,
        "",
    )
    assert "main...HEAD" in spec.brief and "Use the code-review skill." in spec.brief
    assert "`task.move security`" in spec.brief and "Use pnpm." in spec.brief
    review = phase_of(w, "review")
    assert (review.branch, review.base) == (build.branch, "main")
    assert (await session(w, build.id)).end_reason == "the task left In progress"
    assert w.tasks.agents() == (review.session_id,)


async def test_a_new_build_records_the_branch_it_was_cut_from():
    w = await setup(
        task(stage="ready"), project=dataclasses.replace(WEB, default_branch="main")
    )

    assert (await built(w)).base == "main"
    # It fixes the task's branch, and fills it in for a task that chose none.
    assert w.tasks.by_id[12].base == "main"
    assert w.sessions.started[0].base == "main"


async def test_an_agent_session_has_the_whole_title_and_the_words_of_the_board():
    title = "Orders export loses rows at a page border when two orders have one date"
    w = await setup(task(stage="ready", title=title))

    await built(w)

    (started,) = w.sessions.started
    assert started.label == f"#12 {title}"
    # The words of its column and of its agent there: two sessions of one task are different.
    assert (started.stage_label, started.agent_label) == ("In progress", "Build")


async def test_a_build_on_a_chosen_branch_is_cut_from_it_and_lands_there():
    w = await setup(task(stage="ready", target="release-2.3"))

    build = await built(w)

    assert w.sessions.started[0].base == "release-2.3"
    assert (build.base, w.tasks.by_id[12].base) == ("release-2.3", "release-2.3")


async def test_a_build_reads_the_task_s_branch_only_once_it_holds_it():
    w = await setup(task(stage="ready", target="develop"))
    held = []
    read = w.tasks.task

    async def task_read(task_id):
        current = await read(task_id)
        runs = await w.runs.of_task(task_id)
        held.append(
            any(r.role is Role.BUILDS and r.status is RunStatus.STARTING for r in runs)
        )
        return current

    w.tasks.task = task_read
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], target="release")

    await built(w)

    assert w.sessions.started[0].base == "release"
    assert True in held


async def test_a_task_whose_build_fixed_its_branch_builds_from_it_again():
    w = await setup(
        task(stage="in_progress", base="develop", base_remote="origin/develop")
    )

    await started(w)

    [spec] = w.sessions.started
    assert (spec.base, spec.base_fixed, spec.base_remote) == (
        "develop",
        True,
        "origin/develop",
    )


async def test_a_build_cut_from_its_base_s_remote_branch_records_it_and_its_reviewers_compare_with_it():
    w = await setup(task(stage="ready", target="main"))
    w.sessions.cut = SimpleNamespace(
        base="main",
        base_remote="origin/main",
        family_base=None,
        family_base_remote=None,
        made_from=None,
    )

    build = await built(w)
    await moved(w, "review")

    assert (build.base, build.base_remote) == ("main", "origin/main")
    review = phase_of(w, "review")
    assert review.base_remote == "origin/main"
    assert "origin/main...HEAD" in brief_of(w, review)


async def test_a_build_that_failed_once_its_branch_was_cut_fixes_the_task_s_branch():
    w = await setup(task(stage="in_progress", target="develop"))
    w.sessions.fail("start", SessionFailed("setup failed", base="develop"))

    failed = await started(w)

    assert (failed.status, failed.base) == (RunStatus.FAILED, "develop")
    assert w.tasks.by_id[12].base == "develop"


MAY_GET = Recipient("ada", ("ORG_KEY", "GH_TOKEN"))


def recorded(run: Run) -> tuple[str | None, tuple[str, ...] | None]:
    return run.person, run.secret_keys


async def test_a_run_records_its_person_and_the_keys_they_could_get_before_its_start_call():
    w = await setup(task(stage="in_progress"))
    w.sessions.starts_for = MAY_GET
    before: list[tuple[str | None, tuple[str, ...] | None]] = []
    at_the_call: list[tuple[str | None, tuple[str, ...] | None]] = []
    recipient, start = w.sessions.recipient, w.sessions.start

    async def asked(spec):
        before.append(recorded(await w.runs.get(spec.run_id)))
        return await recipient(spec)

    async def called(spec):
        at_the_call.append(recorded(await w.runs.get(spec.run_id)))
        return await start(spec)

    w.sessions.recipient, w.sessions.start = asked, called

    await started(w)

    assert before == [(None, ())]  # nothing was given yet
    assert at_the_call == [("ada", ("ORG_KEY", "GH_TOKEN"))]


async def test_a_run_that_started_has_the_keys_its_session_got():
    w = await setup(task(stage="in_progress"))
    w.sessions.starts_for = MAY_GET
    start = w.sessions.start

    async def on_a_login(spec):
        return dataclasses.replace(await start(spec), secret_keys=("GH_TOKEN",))

    w.sessions.start = on_a_login

    assert recorded(await started(w)) == ("ada", ("GH_TOKEN",))


async def test_a_refused_start_gave_no_key():
    w = await setup(task(stage="in_progress"))
    w.sessions.starts_for = MAY_GET
    w.sessions.fail("start", "This engine runs 4 live agents already")

    failed = await started(w)

    assert (failed.status, failed.session_id) == (RunStatus.FAILED, None)
    assert failed.secret_keys == ()


@pytest.mark.parametrize("cut", ["base", "family_base", "made_from"])
async def test_a_start_refused_once_its_sandbox_cut_a_branch_keeps_the_keys(cut):
    w = await setup(task(stage="in_progress", target="develop"))
    w.sessions.starts_for = MAY_GET
    w.sessions.fail("start", SessionFailed("setup failed", **{cut: "develop"}))

    assert recorded(await started(w)) == ("ada", ("ORG_KEY", "GH_TOKEN"))


async def test_a_start_with_no_answer_keeps_the_keys_its_session_may_have():
    w = await setup(task(stage="in_progress"))
    w.sessions.starts_for = MAY_GET
    w.sessions.fail("start", TimeoutError("no answer"))

    failed = await started(w)

    assert (failed.status, failed.session_id) == (RunStatus.FAILED, None)
    assert failed.error == "The agent session service did not answer."
    assert recorded(failed) == ("ada", ("ORG_KEY", "GH_TOKEN"))


@pytest.mark.parametrize("keys", [("ORG_KEY",), None, ()])
async def test_a_start_cut_short_by_a_restart_keeps_what_it_recorded(keys):
    w = await setup()
    await w.runs.save(
        stored("cut", 12, "build", RunStatus.STARTING, person="ada", secret_keys=keys)
    )

    await w.service.adopt()

    cut = await session(w, "cut")
    assert cut.status is RunStatus.FAILED
    assert recorded(cut) == ("ada", keys)


async def test_keys_that_can_t_be_read_are_recorded_as_not_known_and_the_agent_starts():
    w = await setup(task(stage="in_progress"))
    w.sessions.starts_for = Recipient("ada", None)

    run = await started(w)

    assert run.status is RunStatus.RUNNING
    assert recorded(run) == ("ada", None)


async def test_a_start_that_can_t_be_recorded_is_not_made_and_the_run_says_so():
    w = await setup(task(stage="in_progress"))
    w.sessions.starts_for = MAY_GET
    save = w.runs.save

    async def refuses(run):
        if run.person is not None:
            raise OSError("the store does not answer")
        return await save(run)

    w.runs.save = refuses

    failed = await started(w)

    assert w.sessions.started == []
    assert (failed.status, failed.error) == (RunStatus.FAILED, NOT_RECORDED)
    assert failed.asked_at == failed.started_at
    assert recorded(failed) == (None, ())


async def test_a_run_whose_start_the_work_service_refused_gave_no_key():
    w = await setup(task(stage="ready", new_branch=True))  # it has no name: no build

    await moved(w, "in_progress")

    [refusal] = await all_sessions(w)
    assert refusal.status is RunStatus.FAILED and "no name" in refusal.error
    assert recorded(refusal) == (None, ())


async def test_the_keys_of_an_agent_you_linked_are_not_known():
    w = await setup(task(agents=("yours",)))

    await w.service.adopt()

    [linked] = await all_sessions(w)
    assert (linked.session_id, linked.secret_keys) == ("yours", None)


async def test_a_build_makes_the_task_s_new_branch_from_its_from_then_cuts_its_branch_from_it():
    w = await setup(
        task(
            stage="in_progress",
            target="feature/login",
            new_branch=True,
            new_from="develop",
        )
    )

    await started(w)

    [spec] = w.sessions.started
    assert (spec.base, spec.new_branch, spec.new_from) == (
        "feature/login",
        True,
        "develop",
    )
    assert w.tasks.by_id[12].made_from == "develop"


async def test_a_new_branch_with_no_name_is_never_built():
    w = await setup(task(stage="in_progress", new_branch=True))

    with pytest.raises(RunRefused, match="new branch has no name"):
        await w.service.start(12, "build")
    assert w.sessions.started == []


async def test_a_new_branch_with_no_from_is_made_from_the_project_s_default_branch():
    w = await setup(
        task(stage="in_progress", target="feature/login", new_branch=True),
        project=dataclasses.replace(WEB, default_branch="develop"),
    )

    await started(w)

    assert w.sessions.started[0].new_from == "develop"


async def test_a_task_with_no_branch_chosen_builds_on_its_project_s_default_branch():
    w = await setup(
        task(stage="in_progress"),
        project=dataclasses.replace(WEB, default_branch="develop"),
    )

    await started(w)

    [spec] = w.sessions.started
    assert (spec.base, spec.base_fixed) == ("develop", False)


async def test_with_no_default_branch_either_the_sandbox_chooses_where_a_task_is_built():
    w = await setup(task(stage="in_progress"))

    await started(w)

    assert w.sessions.started[0].base is None


async def test_with_no_branch_named_a_build_is_cut_from_the_forge_s_default_and_records_it():
    w = await setup(
        task(stage="in_progress"), project=ON_THE_FORGE, defaults=Defaults()
    )

    run = await started(w)

    [spec] = w.sessions.started
    assert (spec.base, spec.base_fixed, run.base) == ("trunk", False, "trunk")
    assert w.tasks.by_id[12].base == "trunk"
    assert w.service._defaults.asked == ["acme/web"]


async def test_a_later_build_keeps_the_recorded_base_and_does_not_ask_the_forge():
    w = await setup(
        task(stage="in_progress"), project=ON_THE_FORGE, defaults=Defaults()
    )
    first = await started(w)
    await w.service.stop(first.id)
    w.service._defaults.name = "next"

    await started(w)

    assert [spec.base for spec in w.sessions.started] == ["trunk", "trunk"]
    assert w.service._defaults.asked == ["acme/web"]


@pytest.mark.parametrize(
    ("fields", "default", "base", "new_from"),
    [
        ({}, "develop", "develop", None),
        ({"target": "release"}, None, "release", None),
        ({"base": "release"}, None, "release", None),
        (
            {"target": "login", "new_branch": True, "new_from": "release"},
            None,
            "login",
            "release",
        ),
        ({"target": "login", "new_branch": True}, "develop", "login", "develop"),
        (
            {
                "target": "login",
                "new_branch": True,
                "base": "login",
                "made_from": "main",
            },
            None,
            "login",
            "main",
        ),
    ],
    ids=[
        "the project's",
        "chosen",
        "recorded",
        "a new one's from",
        "a new one from the project's",
        "a new one recorded",
    ],
)
async def test_a_build_whose_branch_is_known_does_not_ask_the_forge(
    fields, default, base, new_from
):
    w = await setup(
        task(stage="in_progress", **fields),
        project=dataclasses.replace(ON_THE_FORGE, default_branch=default),
        defaults=Defaults(),
    )

    await started(w)

    [spec] = w.sessions.started
    assert (spec.base, spec.new_from) == (base, new_from)
    assert w.service._defaults.asked == []


async def test_a_build_of_a_project_with_no_repository_does_not_ask_for_its_default_branch():
    w = await setup(task(stage="in_progress"), defaults=Defaults())

    await started(w)

    assert w.sessions.started[0].base is None
    assert w.service._defaults.asked == []


async def test_a_new_branch_is_made_from_the_forge_s_default_when_nobody_chose_another():
    w = await setup(
        task(stage="in_progress", target="feature/login", new_branch=True),
        project=ON_THE_FORGE,
        defaults=Defaults(),
    )

    await started(w)

    [spec] = w.sessions.started
    assert (spec.base, spec.new_from) == ("feature/login", "trunk")
    assert w.tasks.by_id[12].made_from == "trunk"
    assert w.service._defaults.asked == ["acme/web"]


async def test_a_first_subtask_s_family_branch_is_cut_from_the_forge_s_default():
    w = await setup(
        *family(subtask(13, stage="in_progress")),
        project=ON_THE_FORGE,
        defaults=Defaults(),
    )

    await started(w, task_id=13)

    [spec] = w.sessions.started
    assert (spec.family, spec.base) == (
        branch_name(12, "Fix the login redirect"),
        "trunk",
    )
    assert w.tasks.by_id[12].base == "trunk"


@pytest.mark.parametrize("by_hand", [True, False], ids=["by hand", "on entry"])
@pytest.mark.parametrize(
    "fields", [{}, {"target": "login", "new_branch": True}], ids=["alone", "new branch"]
)
@pytest.mark.parametrize(
    ("down", "why"),
    [(False, "it has no branch yet."), (True, "the forge does not answer.")],
    ids=["none", "no answer"],
)
async def test_a_build_whose_default_branch_nobody_says_fails_once_and_says_what_to_do(
    by_hand, fields, down, why
):
    defaults = Defaults(None, down)
    w = await setup(
        task(stage="ready", **fields),
        project=ON_THE_FORGE,
        defaults=defaults,
    )

    if by_hand:
        with pytest.raises(RunRefused, match=why):
            await w.service.start(12, "build")
        await w.service.settled()
    else:
        await moved(w, "in_progress")

    [failed] = await all_sessions(w)
    assert (failed.status, failed.base) == (RunStatus.FAILED, None)
    assert failed.error == (
        "The project names no branch, and the default branch of acme/web is not known: "
        f"{why} Start the build again, or choose a branch in the project's settings."
    )
    assert (w.sessions.started, w.tasks.bases) == ([], [])
    assert w.tasks.by_id[12].base is None

    # The forge says it: a new start works.
    defaults.name, defaults.down = "trunk", False
    assert (await started(w)).status is RunStatus.RUNNING
    assert w.tasks.by_id[12].base == fields.get("target", "trunk")


async def test_review_sends_the_task_back_and_the_builder_resumes_with_its_findings():
    w = await setup(task(stage="ready"))
    build = await built(w)
    await moved(w, "review")
    review = phase_of(w, "review")
    w.tasks.note(
        "review", "The redirect loses the query string.", T0 + timedelta(minutes=5)
    )
    at_rest(w, review)

    await moved(w, "in_progress", since=T0)

    [(resumed_id, note)] = w.sessions.resumed
    assert resumed_id == build.session_id
    assert "The redirect loses the query string." in note
    assert (await session(w, review.id)).status is RunStatus.STOPPED


async def test_agents_start_with_the_task_s_files_in_their_brief():
    w = await setup(task(stage="in_progress"))
    w.tasks.attached[12] = [FileInfo("screen.png", 2048, T0)]

    run = await started(w)

    assert "screen.png" in brief_of(w, run)


async def test_a_resumed_builder_hears_of_the_files_attached_meanwhile():
    w = await setup(task(stage="ready"))
    await built(w)
    await moved(w, "review")
    w.tasks.attached[12] = [FileInfo("trace.txt", 512, T0 + timedelta(minutes=5))]
    at_rest(w, phase_of(w, "review"))

    await moved(w, "in_progress", since=T0)

    [(_, note)] = w.sessions.resumed
    assert "trace.txt" in note


async def test_a_reviewer_resumes_when_the_task_comes_back_and_reads_the_changes_again():
    w = await setup(
        task(stage="ready"), project=dataclasses.replace(WEB, default_branch="main")
    )
    await built(w)
    await moved(w, "review")
    review = phase_of(w, "review")
    at_rest(w, review)
    await moved(w, "in_progress", since=T0)
    at_rest(w, phase_of(w, "build"))

    await moved(w, "review", since=T0)

    [_, (resumed_id, note)] = w.sessions.resumed
    assert resumed_id == review.session_id
    assert "Read its changes again" in note and "main...HEAD" in note


async def test_reviewers_read_the_builder_s_summary_and_a_builder_sent_back_updates_it():
    w = await setup(task(stage="ready"))
    await built(w)
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], summary=Summary("Kept the query string.", "build", T0)
    )

    await moved(w, "review")

    assert "Kept the query string." in brief_of(w, phase_of(w, "review"))
    at_rest(w, phase_of(w, "review"))
    await moved(w, "in_progress", since=T0)
    [(_, note)] = w.sessions.resumed
    assert "summary" in note


async def test_passing_review_starts_security_which_approves_and_then_stops_once_idle():
    w = await setup(task(stage="ready"))
    await built(w)
    await moved(w, "review")
    at_rest(w, phase_of(w, "review"))
    await moved(w, "security")
    security = phase_of(w, "security")
    assert security.status is RunStatus.RUNNING
    assert "`task.approve`" in brief_of(w, security)

    w.service.task_approved(12, "security")
    at_rest(w, security)
    await w.service.settled()

    stopped = await session(w, security.id)
    assert (stopped.status, stopped.end_reason) == (
        RunStatus.STOPPED,
        "it approved the task",
    )


async def test_an_approval_of_a_task_that_moved_on_leaves_its_stopping_to_the_move():
    w = await setup(task(stage="security"))
    security = await started(w, "security")
    w.tasks.put_in("qa")

    w.service.task_approved(12, "security")
    await w.service.settled()

    assert (await session(w, security.id)).status is RunStatus.RUNNING


async def test_a_workflow_without_a_security_agent_starts_none():
    w = await setup(task(stage="ready"), workflow=NO_REVIEWERS)
    await built(w)

    await moved(w, "review")
    await moved(w, "security")

    assert [s.phase for s in w.sessions.started] == [Phase.BUILD]


async def test_a_project_s_own_review_recipe():
    w = await setup(
        task(stage="ready"), recipes=Recipes(review=StageRecipe("codex", "gpt-6.1-sol"))
    )
    await built(w)

    await moved(w, "review")

    assert w.sessions.started[1].preset == AgentPreset("codex", "gpt-6.1-sol")


async def test_a_build_that_failed_before_its_session_started_is_no_build_for_its_reviewers():
    w = await setup(task(stage="in_progress"))
    w.sessions.fail("start", "no sandbox left")
    failed = await started(w)
    assert (failed.status, failed.branch, failed.session_id) == (
        RunStatus.FAILED,
        BRANCH,
        None,
    )
    w.tasks.put_in("review")

    review = await started(w, "review")

    assert review.branch is None and w.sessions.started[0].branch is None
    with pytest.raises(NoChanges):
        await w.service.changes_place(12)


async def test_a_task_never_built_is_reviewed_with_no_branch():
    w = await setup(task(stage="review"))

    review = await started(w, "review")

    assert review.branch is None and w.sessions.started[0].branch is None


async def test_a_task_sent_back_too_often_gets_no_agent_on_its_own():
    w = await setup(task(stage="ready", held="Sent back 3 times."))

    await moved(w, "in_progress")

    assert w.sessions.started == []


async def test_an_agent_you_link_in_review_is_its_review_session():
    w = await setup(task(stage="review"))

    await w.tasks.link_agent(12, "yours")
    await w.service.settled()

    [linked] = await all_sessions(w)
    assert (linked.agent, linked.role, linked.column, linked.preset) == (
        "review",
        Role.REVIEWS,
        "review",
        AgentPreset("unknown"),
    )


# Stopping and resuming by hand


async def test_stopping_by_hand_ends_the_session_and_keeps_its_conversation():
    w = await setup()
    run = await started(w, "scoping")

    stopped = await w.service.stop(run.id)

    assert w.sessions.stopped == [run.session_id]
    assert (
        stopped.status,
        stopped.end_reason,
        stopped.session_id,
        stopped.ended_at,
    ) == (
        RunStatus.STOPPED,
        "you stopped it",
        run.session_id,
        T0,
    )
    assert w.tasks.agents() == ()


async def test_an_agent_you_linked_can_be_stopped_by_hand():
    w = await setup(task(stage="in_progress"))
    w.sessions.sessions["yours"] = SimpleNamespace(state=SessionState.RUNNING)
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()
    [linked] = await all_sessions(w)

    stopped = await w.service.stop(linked.id)

    assert stopped.status is RunStatus.STOPPED and w.tasks.agents() == ()


async def test_a_session_service_that_refuses_a_stop_leaves_the_session_live_and_says_so():
    w = await setup()
    run = await started(w, "scoping")
    w.sessions.fail("stop", "the session service is down")

    with pytest.raises(
        RunRefused, match="Couldn't stop it: the session service is down"
    ):
        await w.service.stop(run.id)

    kept = await session(w, run.id)
    assert (kept.status, kept.error) == (
        RunStatus.RUNNING,
        "Couldn't stop it: the session service is down",
    )


async def test_only_running_sessions_can_be_stopped():
    w = await setup()
    run = await started(w, "scoping")
    await w.service.stop(run.id)

    with pytest.raises(RunRefused, match="already ended"):
        await w.service.stop(run.id)
    with pytest.raises(LookupError):
        await w.service.stop("nope")


async def test_resuming_by_hand_opens_the_conversation_again():
    w = await setup()
    run = await started(w, "scoping")
    await w.service.stop(run.id)

    resumed = await w.service.resume(run.id)
    assert resumed.status is RunStatus.STARTING
    await w.service.settled()

    [(resumed_id, _)] = w.sessions.resumed
    assert resumed_id == run.session_id
    live = await session(w, run.id)
    assert (live.status, live.ended_at, live.end_reason) == (
        RunStatus.RUNNING,
        None,
        None,
    )
    assert w.tasks.agents() == (run.session_id,)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"status": RunStatus.FAILED}, "failed to start"),
        ({"preset": AgentPreset("nope")}, "can't resume nope agents"),
        ({"session_id": None}, "never started"),
    ],
)
async def test_sessions_that_cannot_resume_say_why(change, reason):
    w = await setup()
    run = await started(w, "scoping")
    stopped = await w.service.stop(run.id)
    await w.runs.save(dataclasses.replace(stopped, **change))

    with pytest.raises(RunRefused, match=reason):
        await w.service.resume(run.id)


CLAUDE_CODE = {"claude": "claude-code"}


async def test_a_session_on_the_profile_of_a_provider_resumes_as_that_provider_s():
    # Recipes name profiles: `claude-code` is Claude's on the engine's map, and Claude resumes.
    w = await setup(
        profiles=CLAUDE_CODE, recipes=Recipes(scoping=StageRecipe("claude-code"))
    )
    run = await started(w, "scoping")
    assert run.preset.provider == "claude-code"
    await w.service.stop(run.id)

    assert await w.service.resume_blocker(await session(w, run.id)) is None
    await w.service.resume(run.id)
    await w.service.settled()
    assert [sid for sid, _ in w.sessions.resumed] == [run.session_id]


async def test_a_profile_that_the_map_does_not_give_says_why_it_cannot_resume():
    w = await setup(recipes=Recipes(scoping=StageRecipe("claude-code")))
    run = await started(w, "scoping")
    await w.service.stop(run.id)

    with pytest.raises(RunRefused, match="can't resume claude-code agents"):
        await w.service.resume(run.id)


async def test_a_session_started_on_a_provider_resumes_once_its_recipe_names_the_provider_s_profile():
    # A workflow saved again stores `claude-code` where it said `claude`: the same agent, so its session resumes.
    recipes = Recipes()
    w = await setup(profiles=CLAUDE_CODE, recipes=recipes)
    first = await started(w, "scoping")
    assert first.preset.provider == "claude"
    at_rest(w, first)
    await moved(w, "ready")
    recipes.by_column["scoping"] = dataclasses.replace(
        STANDARD.agent("scoping").recipe, provider="claude-code"
    )

    await moved(w, "scoping", since=T0)

    assert [sid for sid, _ in w.sessions.resumed] == [first.session_id]
    assert [s.preset.provider for s in w.sessions.started] == ["claude"]


async def test_resuming_is_refused_while_another_session_of_its_agent_is_live():
    w = await setup()
    first = await started(w, "scoping")
    await w.service.stop(first.id)
    await started(w, "scoping")

    with pytest.raises(RunRefused, match="already has a live Scoping agent session"):
        await w.service.resume(first.id)


async def test_a_failed_resume_keeps_the_session_as_it_was_with_the_reason():
    w = await setup()
    run = await started(w, "scoping")
    stopped = await w.service.stop(run.id)
    w.sessions.fail("resume", "its sandbox is gone")

    await w.service.resume(run.id)
    await w.service.settled()

    kept = await session(w, run.id)
    assert (kept.status, kept.ended_at, kept.end_reason, kept.error) == (
        RunStatus.STOPPED,
        stopped.ended_at,
        "you stopped it",
        "Couldn't resume it: its sandbox is gone",
    )


async def test_a_session_resumed_in_the_same_stay_hears_the_notes_written_since_it_stopped():
    clock = [T0]
    w = await setup(task(stage="in_progress"), clock=lambda: clock[0])
    run = await started(w)
    clock[0] = T0 + timedelta(minutes=5)
    await w.service.stop(run.id)
    w.tasks.note("you", "Keep the old URL working.", T0 + timedelta(minutes=6))
    w.tasks.note("you", "Before it stopped.", T0 + timedelta(minutes=1))

    await w.service.resume(run.id)
    await w.service.settled()

    [(_, note)] = w.sessions.resumed
    assert "Keep the old URL working." in note and "Before it stopped." not in note


async def test_a_session_resumed_after_its_task_moved_on_hears_where_it_is():
    w = await setup()
    scoping = await started(w, "scoping")
    await w.service.stop(scoping.id)
    w.tasks.put_in("ready")
    w.tasks.note("you", "Scope the logout too.", at=T0 + timedelta(minutes=1))
    w.tasks.attached[12] = [FileInfo("spec.pdf", 10, T0 + timedelta(minutes=1))]

    await w.service.resume(scoping.id)
    await w.service.settled()

    [(_, note)] = w.sessions.resumed
    assert note.startswith(
        "Task #12 is in Ready now, with these notes written since you stopped (newest last):"
    )
    assert "Scope the logout too." in note and "spec.pdf, 10 B, attached by me" in note


async def test_a_reviewer_resumed_by_hand_after_the_task_came_back_reads_the_changes_again():
    clock = [T0]
    w = await setup(task(stage="review"), clock=lambda: clock[0])
    review = await started(w, "review")
    clock[0] = T0 + timedelta(minutes=5)
    await w.service.stop(review.id)
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], stage_since=T0 + timedelta(minutes=10)
    )

    await w.service.resume(review.id)
    await w.service.settled()

    [(_, note)] = w.sessions.resumed
    assert "Read its changes again" in note


async def test_starting_or_resuming_an_agent_yourself_takes_a_held_task_over():
    w = await setup(task(stage="in_progress", held="Sent back 3 times."))

    run = await started(w)
    await w.service.stop(run.id)
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], held="Sent back 3 times."
    )
    await w.service.resume(run.id)
    await w.service.settled()

    assert w.tasks.taken_over == [12, 12]


async def test_a_start_refused_before_starting_leaves_the_task_held():
    w = await setup(
        task(stage="in_progress", held="Sent back 3 times.", new_branch=True)
    )

    with pytest.raises(RunRefused):
        await w.service.start(12, "build")

    assert w.tasks.taken_over == []


@pytest.mark.parametrize("resume", [False, True])
async def test_a_start_or_resume_that_may_not_lift_a_hold_refuses_a_held_task_and_leaves_it_held(
    resume,
):
    w = await setup(task(stage="in_progress"))
    run = await started(w)
    await w.service.stop(run.id)
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], held="Sent back 3 times."
    )

    with pytest.raises(RunRefused, match="a hold only the owner lifts"):
        if resume:
            await w.service.resume(run.id, lift_hold=False)
        else:
            await w.service.start(12, "build", lift_hold=False)

    assert w.tasks.taken_over == [] and w.tasks.by_id[12].held


async def test_the_work_service_s_own_starts_and_resumes_never_take_a_held_task_over():
    w = await setup(task(stage="ready"))
    await moved(w, "in_progress")

    assert w.tasks.taken_over == []


# Following the agent sessions


async def test_a_session_whose_agent_session_ended_exits_and_is_unlinked():
    w = await setup()
    run = await started(w, "scoping")

    await w.service.session_changed(12, run.session_id, SessionState.CLOSED)

    exited = await session(w, run.id)
    assert (exited.status, exited.end_reason, exited.ended_at) == (
        RunStatus.EXITED,
        "its agent session ended",
        T0,
    )
    assert w.tasks.agents() == ()


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        ("No login of yours can run it.", "No login of yours can run it."),
        (None, "Its agent did not start."),
    ],
    ids=["its last error", "not read"],
)
async def test_a_session_whose_agent_never_started_fails_its_run_with_the_reason(
    reason, said
):
    w = await setup()
    run = await started(w, "scoping")
    w.sessions.fail_session(run.session_id, reason, "no_credential")

    await w.service.report(12, run.session_id)

    failed = await session(w, run.id)
    assert (failed.status, failed.error) == (RunStatus.FAILED, said)
    assert (failed.ended_at, w.tasks.agents()) == (T0, ())
    assert w.service.away == {}


@pytest.mark.parametrize("code", ["resume_failed", "conversation_lost"])
async def test_a_resume_that_fails_in_its_session_says_so_and_can_be_made_again(code):
    w = await setup()
    run = await started(w, "scoping")
    await w.service.stop(run.id)
    await w.service.resume(run.id)
    await w.service.settled()
    w.sessions.set_state(run.session_id, SessionState.CLOSED)
    w.sessions.reasons[run.session_id] = SessionFailure(
        "The gateway did not answer.", code
    )

    await w.service.report(12, run.session_id)

    ended = await session(w, run.id)
    assert ended.status is RunStatus.EXITED
    assert ended.error == "Couldn't resume it: the gateway did not answer."
    del w.sessions.reasons[run.session_id]
    await w.service.resume(run.id)
    await w.service.settled()
    again = await session(w, run.id)
    assert (again.status, again.error) == (RunStatus.RUNNING, None)


@pytest.mark.parametrize(
    ("code", "at_start", "said"),
    [
        ("no_credential", True, True),
        ("login_not_offered", True, True),
        ("login_not_usable", True, True),
        ("login_not_in_person", True, True),
        ("offer_refused", True, True),
        ("login_not_offered", False, False),  # its agent ran: nothing was resumed
        ("usage_limit", True, False),  # it goes on by itself at the reset
    ],
)
async def test_a_resume_with_no_login_or_key_to_run_on_says_why(code, at_start, said):
    w = await setup()
    run = await started(w, "scoping")
    await w.service.stop(run.id)
    await w.service.resume(run.id)
    await w.service.settled()
    w.sessions.set_state(run.session_id, SessionState.CLOSED)
    w.sessions.reasons[run.session_id] = SessionFailure(
        "You have no login.", code, at_start=at_start
    )

    await w.service.report(12, run.session_id)

    ended = await session(w, run.id)
    assert ended.status is RunStatus.EXITED
    assert ended.error == ("Couldn't resume it: you have no login." if said else None)
    await w.service.resume(run.id)
    await w.service.settled()
    assert (await session(w, run.id)).status is RunStatus.RUNNING


async def test_an_agent_that_ended_after_it_ran_says_no_old_error():
    w = await setup()
    run = await started(w, "scoping")
    w.sessions.set_state(run.session_id, SessionState.CLOSED)
    w.sessions.reasons[run.session_id] = SessionFailure("A tool failed.", "tool")

    await w.service.report(12, run.session_id)

    ended = await session(w, run.id)
    assert (ended.status, ended.error) == (RunStatus.EXITED, None)
    assert ended.end_reason == "its agent session ended"


async def test_a_session_that_needed_you_runs_once_its_request_is_answered():
    w = await setup(waiting=True)
    run = await started(w, "scoping")
    assert run.status is RunStatus.NEEDS_YOU

    await w.service.session_changed(12, run.session_id, SessionState.RUNNING)
    assert (await session(w, run.id)).status is RunStatus.RUNNING

    await w.service.session_changed(12, run.session_id, SessionState.WAITING)
    assert (await session(w, run.id)).status is RunStatus.NEEDS_YOU


async def test_reports_of_an_unknown_or_ended_session_change_nothing():
    w = await setup()
    run = await started(w, "scoping")
    await w.service.stop(run.id)

    await w.service.session_changed(12, run.session_id, SessionState.WAITING)
    await w.service.session_changed(12, "nope", SessionState.CLOSED)

    assert (await session(w, run.id)).status is RunStatus.STOPPED


# Agents you link


async def test_unlinking_an_agent_you_linked_detaches_it():
    w = await setup()
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()

    await w.tasks.unlink_agent(12, "yours")
    await w.service.settled()

    assert await all_sessions(w) == []


async def test_the_work_service_s_own_links_are_not_linked_sessions():
    w = await setup()

    await started(w)

    assert [r.origin for r in await all_sessions(w)] == [Origin.STARTED]


# Deleting, halting and archiving a task


async def test_deleting_a_task_stops_the_sessions_the_work_service_started_for_it():
    w = await setup()
    scoping = await started(w, "scoping")
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()
    del w.tasks.by_id[12]

    w.service.task_deleted(12)
    await w.service.settled()

    assert w.sessions.stopped == [scoping.session_id]
    # Your own agent goes on, unlinked.
    assert [r.id for r in await w.runs.of_task(12)] == [scoping.id]


async def test_an_agent_whose_task_was_deleted_while_it_started_is_stopped():
    w = await setup()

    run = await w.service.start(12, "build")
    del w.tasks.by_id[12]
    await w.service.settled()

    ended = await session(w, run.id)
    assert (ended.status, ended.end_reason) == (
        RunStatus.STOPPED,
        "the task was deleted",
    )


async def test_a_subtask_added_to_a_task_in_its_go_column_stops_its_sessions():
    w = await setup(task(stage="in_progress"))
    build = await started(w)
    at_rest(w, build)

    w.service.task_halted(12)
    await w.service.settled()

    assert w.sessions.stopped == [build.session_id]
    assert (await session(w, build.id)).end_reason == "a subtask was added to the task"


async def test_a_halted_task_s_agent_that_is_still_in_its_turn_finishes_first():
    w = await setup(task(stage="in_progress"), stop_wait=5.0)
    build = await started(w)

    w.service.task_halted(12)
    await asyncio.sleep(0.05)
    assert w.sessions.stopped == []

    at_rest(w, build)
    await w.service.settled()

    assert w.sessions.stopped == [build.session_id]


def archive(w, task_id=12):
    """As the board archives it: still there, off the board, with no agents."""
    w.tasks.by_id[task_id] = dataclasses.replace(
        w.tasks.by_id[task_id], agents=(), archived=True
    )


async def test_archiving_a_task_stops_the_sessions_the_work_service_started_and_detaches_your_agents():
    w = await setup()
    scoping = await started(w, "scoping")
    await w.tasks.link_agent(12, "yours")
    await w.service.settled()
    archive(w)

    w.service.task_archived(12)
    await w.service.settled()

    assert w.sessions.stopped == [scoping.session_id]
    # Your own agent goes on, with no task.
    [kept] = await w.runs.of_task(12)
    assert (kept.id, kept.status, kept.end_reason) == (
        scoping.id,
        RunStatus.STOPPED,
        "the task was archived",
    )


async def test_an_agent_whose_task_was_archived_while_it_started_is_stopped():
    w = await setup()

    run = await w.service.start(12, "build")
    archive(w)
    await w.service.settled()

    ended = await session(w, run.id)
    assert (ended.status, ended.end_reason) == (
        RunStatus.STOPPED,
        "the task was archived",
    )
    assert w.tasks.agents() == ()


async def test_an_archived_task_gets_no_resumed_session():
    w = await setup()
    scoping = await started(w, "scoping")
    await w.service.stop(scoping.id)
    archive(w)

    with pytest.raises(RunRefused, match="archived: unarchive it first"):
        await w.service.start(12, "build")
    with pytest.raises(RunRefused, match="archived: unarchive it first"):
        await w.service.resume(scoping.id)
    assert len(w.sessions.started) == 1


# Starting up


def stored(id, task_id, agent, status, started_at=T0, **fields) -> Run:
    """A session of Standard's agent `agent`, for its column."""
    of = STANDARD.agent(agent)
    column = STANDARD.column_of(agent)
    assert of is not None and column is not None
    return Run(
        id,
        task_id,
        10,
        of.role,
        AgentPreset("claude"),
        status,
        started_at,
        column.id,
        of.id,
        **fields,
    )


async def test_after_a_restart_a_resumed_session_is_linked_again_as_of_its_last_resume():
    w = await setup()
    resumed = stored("old", 12, "build", RunStatus.RUNNING, session_id="s-old")
    await w.runs.save(dataclasses.replace(resumed, asked_at=T0 + timedelta(hours=2)))

    await w.service.adopt()

    assert w.tasks.stays["s-old"] == ("in_progress", T0 + timedelta(hours=2))


async def test_after_a_restart_live_sessions_are_linked_again_and_cut_short_starts_have_failed():
    w = await setup(task(agents=("yours",)))
    replaced = stored("old", 12, "scoping", RunStatus.RUNNING, session_id="s-old")
    cut_short = stored("cut", 12, "build", RunStatus.STARTING)
    await w.runs.save(replaced)
    await w.runs.save(cut_short)

    await w.service.adopt()
    await w.service.settled()

    assert set(w.tasks.agents()) == {"yours", "s-old"}
    assert w.tasks.stays["s-old"] == (
        "scoping",
        T0,
    )  # the stay it was asked for, not a new one
    cut = await session(w, "cut")
    assert (cut.status, cut.error) == (
        RunStatus.FAILED,
        "The work service restarted while it was starting.",
    )
    linked = [r for r in await all_sessions(w) if r.origin is Origin.LINKED]
    assert [r.session_id for r in linked] == ["yours"]


async def test_interrupted_resumes_keep_their_own_conversation_after_a_restart():
    w = await setup()
    resuming = stored(
        "resuming",
        12,
        "build",
        RunStatus.STARTING,
        session_id="s-1",
        ended_at=T0 - timedelta(hours=1),
    )
    await w.runs.save(resuming)

    await w.service.adopt()

    kept = await session(w, "resuming")
    assert (kept.status, kept.session_id, kept.ended_at, kept.end_reason) == (
        RunStatus.STOPPED,
        "s-1",
        T0 - timedelta(hours=1),
        "the work service restarted while it was resuming",
    )


async def test_after_a_restart_live_sessions_of_archived_or_deleted_tasks_end_as_they_would_have():
    """The work service stopped before archiving or deleting a task had ended its sessions."""
    w = await setup(task(), task(id=13, archived=True))
    for sid in ("s-mine", "s-orphan"):
        w.sessions.sessions[sid] = SimpleNamespace(state=SessionState.RUNNING)
    await w.runs.save(
        stored("mine", 13, "build", RunStatus.RUNNING, session_id="s-mine")
    )
    await w.runs.save(
        stored(
            "yours",
            13,
            "build",
            RunStatus.RUNNING,
            session_id="s-yours",
            origin=Origin.LINKED,
        )
    )
    await w.runs.save(
        stored("orphan", 99, "scoping", RunStatus.RUNNING, session_id="s-orphan")
    )

    await w.service.adopt()
    await w.service.settled()

    assert sorted(w.sessions.stopped) == ["s-mine", "s-orphan"]
    assert (
        (await session(w, "mine")).end_reason,
        (await session(w, "orphan")).end_reason,
    ) == (
        "the task was archived",
        "the task was deleted",
    )
    assert await session(w, "yours") is None  # your agent goes on, with no task
    assert w.tasks.agents(13) == ()


async def test_at_start_a_run_of_a_move_its_card_names_is_marked_real():
    op = new_op_id()
    w = await setup(task(stage="in_progress", version=4, stage_ops=(stage_op(op, 3),)))
    in_flight = stored(
        op_document_id(12, 3, op, "run"),
        12,
        "build",
        RunStatus.RUNNING,
        session_id="s-1",
        op=op,
        task_version=3,
        real=False,
    )
    await w.runs.save(in_flight)

    await w.service.adopt()

    adopted = await session(w, in_flight.id)
    assert adopted.real and adopted.status is RunStatus.RUNNING
    assert w.tasks.agents() == ("s-1",)


async def test_at_start_every_run_of_a_move_its_card_doesn_t_name_is_deleted_whatever_its_version():
    w = await setup(task(stage="ready", version=4))
    orphan_op, flying_op = new_op_id(), new_op_id()
    orphan = stored(
        op_document_id(12, 3, orphan_op, "run"),
        12,
        "build",
        RunStatus.STARTING,
        op=orphan_op,
        task_version=3,
        real=False,
    )
    flying = stored(
        op_document_id(12, 4, flying_op, "run"),
        12,
        "build",
        RunStatus.STARTING,
        op=flying_op,
        task_version=4,
        real=False,
    )
    await w.runs.save(orphan)
    await w.runs.save(flying)

    await w.service.adopt()

    # At start nothing is in flight: one engine writes the runs of a board. A run on the card's version is an
    # orphan too.
    assert await session(w, orphan.id) is None
    assert await session(w, flying.id) is None


async def test_after_a_restart_each_project_is_read_on_its_own():
    w = await setup(task(), task(id=13, project_id=11, title="Other"))
    await w.runs.save(stored("a", 12, "build", RunStatus.STARTING))
    await w.runs.save(
        dataclasses.replace(stored("b", 13, "build", RunStatus.STARTING), project_id=11)
    )
    read = []
    live_of = w.runs.live_of_project

    async def reading(project_id):
        read.append(project_id)
        return await live_of(project_id)

    w.runs.live_of_project = reading

    await w.service.adopt()

    assert read == [10, 11]
    assert {(await session(w, "a")).status, (await session(w, "b")).status} == {
        RunStatus.FAILED
    }


# Creating a task


AGENT_OF = {
    "scoping": "scoping",
    "in_progress": "build",
    "review": "review",
    "security": "security",
}


@pytest.mark.parametrize("stage", ["scoping", "in_progress", "review", "security"])
async def test_every_column_starts_its_resolved_recipe_and_prompt(stage):
    recipe = StageRecipe("codex", None, "high", "Column-specific prompt.")
    w = await setup(
        task(
            stage=stage,
            choices={AGENT_OF[stage]: AgentPreset("claude", "sonnet", "low")},
        ),
        recipes=Recipes(**{stage: recipe}),
    )
    w.service.task_created(12)
    await w.service.settled()

    [spec] = w.sessions.started
    [run] = await w.runs.of_task(12)
    assert spec.preset == run.preset == AgentPreset("claude", "sonnet", "low")
    assert spec.brief.index("Column-specific prompt.") < spec.brief.index(INSTRUCTIONS)
    assert spec.brief.endswith(INSTRUCTIONS)


@pytest.mark.parametrize("stage", ["scoping", "in_progress", "review", "security"])
async def test_created_tasks_record_failed_starts_with_the_resolved_preset(stage):
    w = await setup(
        task(stage=stage),
        recipes=Recipes(**{stage: StageRecipe("codex", effort="high")}),
    )
    w.sessions.fail("start", "no sandbox left")

    w.service.task_created(12)
    await w.service.settled()

    [run] = await w.runs.of_task(12)
    assert (run.status, run.preset, run.error) == (
        RunStatus.FAILED,
        AgentPreset("codex", effort="high"),
        "no sandbox left",
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"stage": "ready"},
        {"stage": "done"},
        {"held": "Waiting for you"},
        {"agents": ("yours",)},
    ],
)
async def test_creation_skips_columns_that_start_no_agent_held_tasks_and_existing_links(
    changes,
):
    w = await setup(task(**changes))

    w.service.task_created(12)
    await w.service.settled()

    assert await w.runs.of_task(12) == [] and w.sessions.started == []


async def test_moving_ready_back_to_scoping_resumes_with_the_back_note():
    w = await setup()
    first = await started(w, "scoping")
    at_rest(w, first)
    await moved(w, "ready")
    w.tasks.note("you", "Clarify the acceptance criteria.")

    await moved(w, "scoping", since=T0)

    [(resumed_id, note)] = w.sessions.resumed
    assert resumed_id == first.session_id
    assert "back in Scoping, sent back from Ready" in note
    assert "Clarify the acceptance criteria." in note


async def test_a_changed_recipe_starts_fresh_instead_of_resuming_a_different_agent():
    w = await setup()
    first = await started(w, "scoping")
    at_rest(w, first)
    await moved(w, "ready")
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], choices={"scoping": AgentPreset("codex")}
    )

    await moved(w, "scoping", since=T0)

    assert w.sessions.resumed == []
    assert [s.preset.provider for s in w.sessions.started] == ["claude", "codex"]


# Done: the landing agent


PUSH_REJECTED = "origin/main rejected the push of main (fetch first)."


async def in_done(w):
    """A task built on its own branch and moved to Done: landing it starts no agent."""
    build = await built(w)
    await moved(w, "done")
    return build


async def landing_failed(w, reason=PUSH_REJECTED, git_refused=True):
    landing = TaskLanding(
        12,
        10,
        LandingStatus.FAILED,
        BRANCH,
        T0,
        "main",
        error=reason,
        ended_at=T0,
        git_refused=git_refused,
    )
    there = await w.landings.get(12)
    landing = await w.landings.save(
        dataclasses.replace(landing, version=there.version if there else 0)
    )
    w.service.landing_failed(landing)
    await w.service.settled()
    return landing


async def landing_again(w):
    """You click Retry, or the landing agent asks to land again."""
    w.service.landing_started(12)
    await w.service.settled()


def lands(w, on):
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], lands=on)


async def test_entering_done_lands_the_task_and_starts_no_agent():
    w = await setup(task(stage="ready"))

    await in_done(w)

    assert [spec.phase for spec in w.sessions.started] == [Phase.BUILD]


async def test_git_refusing_a_landing_starts_the_done_agent_on_the_task_s_branch():
    w = await setup(
        task(stage="ready"),
        recipes=Recipes(
            done=StageRecipe("claude", "sonnet", "low", "Never touch main.")
        ),
    )
    build = await in_done(w)

    await landing_failed(w)

    spec = w.sessions.started[-1]
    assert (spec.phase, spec.preset, spec.branch, spec.base, spec.setup) == (
        Phase.LANDING,
        AgentPreset("claude", "sonnet", "low"),
        build.branch,
        "main",
        "",
    )
    assert (
        f"Landing it failed: {PUSH_REJECTED}" in spec.brief
        and "I land the task again with Retry, or somebody who may merge into the repository does when I may not."
        in spec.brief
    )
    assert spec.brief.index("Never touch main.") < spec.brief.index(INSTRUCTIONS)
    lander = phase_of(w, "landing")
    assert (lander.status, lander.branch, lander.base) == (
        RunStatus.RUNNING,
        build.branch,
        "main",
    )
    assert w.tasks.agents() == (lander.session_id,)


async def test_landing_again_ends_the_landing_session_once_its_turn_ends():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    lander = phase_of(w, "landing")

    w.service.landing_started(12)
    await asyncio.sleep(0.02)
    assert (
        await session(w, lander.id)
    ).live  # still writing its reply after asking to land
    at_rest(w, lander)
    await w.service.settled()

    stopped = await session(w, lander.id)
    assert (stopped.status, stopped.end_reason) == (
        RunStatus.STOPPED,
        "the task is landing again",
    )
    assert w.tasks.agents() == ()


async def test_each_new_refusal_resumes_the_same_landing_session_with_the_reason_and_the_notes_since():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    lander = phase_of(w, "landing")
    at_rest(w, lander)
    w.tasks.note(
        "landing", "I rebased main onto origin/main.", at=T0 - timedelta(minutes=1)
    )
    await landing_again(w)
    w.tasks.note(
        "you", "I pushed my own commit to main meanwhile.", at=T0 + timedelta(minutes=1)
    )

    await landing_failed(w, "Not possible to fast-forward, aborting.")

    [(resumed_id, note)] = w.sessions.resumed
    assert resumed_id == lander.session_id
    assert note.startswith(
        "Landing task #12 failed again: Not possible to fast-forward, aborting."
    )
    assert (
        "I pushed my own commit to main meanwhile." in note
        and "I rebased main" not in note
    )
    assert len(await w.runs.of_task(12)) == 2  # the build and one landing session


async def test_a_new_refusal_with_another_agent_chosen_starts_a_fresh_landing_session():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    at_rest(w, phase_of(w, "landing"))
    await landing_again(w)
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], choices={"landing": AgentPreset("codex")}
    )

    await landing_failed(w)

    assert w.sessions.resumed == []
    assert w.sessions.started[-1].preset == AgentPreset("codex")


async def test_failures_that_need_a_retry_start_no_agent():
    w = await setup(task(stage="ready"))
    await in_done(w)

    await landing_failed(
        w, "An agent still works on its branch: stop it, then Retry.", git_refused=False
    )

    assert [spec.phase for spec in w.sessions.started] == [Phase.BUILD]


@pytest.mark.parametrize(
    "why", ["held", "linked", "live", "moved_on", "deleted", "archived"]
)
async def test_no_landing_agent_starts_on_its_own_when(why):
    w = await setup(task(stage="ready"))
    await in_done(w)
    if why == "held":
        w.tasks.by_id[12] = dataclasses.replace(
            w.tasks.by_id[12], held="Landing failed 3 times."
        )
    elif why == "linked":
        await w.tasks.link_agent(12, "yours")
        await w.service.settled()
    elif why == "live":
        await landing_failed(w)
    elif why == "moved_on":
        w.tasks.put_in("security")
    elif why == "archived":
        archive(w)
    else:
        del w.tasks.by_id[12]
    launched = len(w.sessions.started)

    await landing_failed(w)

    assert len(w.sessions.started) == launched
    assert all(run.status is not RunStatus.FAILED for run in await w.runs.of_task(12))


async def test_a_task_held_after_three_refusals_can_still_get_its_agent_by_hand():
    w = await setup(task(stage="ready"))
    await in_done(w)
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], held="Landing failed 3 times."
    )
    await landing_failed(w)

    run = await started(w, "landing")

    assert (run.phase, run.status) == (Phase.LANDING, RunStatus.RUNNING)


async def test_the_done_agent_is_refused_without_a_failed_landing_in_done():
    w = await setup(task(stage="ready"))
    await built(w)

    with pytest.raises(RunRefused, match="Move the task to Done first"):
        await w.service.start(12, "landing")
    await moved(w, "done")
    with pytest.raises(RunRefused, match="Its landing hasn't failed"):
        await w.service.start(12, "landing")


async def test_a_task_never_built_on_a_branch_has_no_landing_agent():
    w = await setup(task(stage="done"))

    with pytest.raises(RunRefused, match="never built this task on a branch"):
        await w.service.start(12, "landing")


async def test_resuming_the_done_agent_by_hand_tells_it_why_landing_failed():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    lander = phase_of(w, "landing")
    await w.service.stop(lander.id)

    await w.service.resume(lander.id)
    await w.service.settled()

    [(_, note)] = w.sessions.resumed
    assert note.startswith(f"Landing task #12 failed again: {PUSH_REJECTED}")


async def test_turning_landing_off_stops_the_landing_session_once_its_turn_ends():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    lander = phase_of(w, "landing")

    lands(w, False)
    w.service.landing_chosen(12, False)
    await asyncio.sleep(0.02)
    assert (await session(w, lander.id)).live  # it finishes what it was saying
    at_rest(w, lander)
    await w.service.settled()

    stopped = await session(w, lander.id)
    assert (stopped.status, stopped.end_reason) == (
        RunStatus.STOPPED,
        "landing was turned off",
    )


async def test_turning_landing_back_on_before_it_stops_keeps_the_landing_session():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    lander = phase_of(w, "landing")

    lands(w, False)
    w.service.landing_chosen(12, False)
    await asyncio.sleep(0.01)
    lands(w, True)
    w.service.landing_chosen(12, True)
    at_rest(w, lander)
    await w.service.settled()

    assert (await session(w, lander.id)).live


async def test_no_landing_agent_starts_or_resumes_while_landing_is_off():
    w = await setup(task(stage="ready"))
    await in_done(w)
    lands(w, False)

    await landing_failed(w)

    assert [spec.phase for spec in w.sessions.started] == [Phase.BUILD]
    with pytest.raises(RunRefused, match="Landing is off"):
        await w.service.start(12, "landing")


async def test_the_landing_agent_s_brief_has_no_secrets():
    secret = SecretInfo("STRIPE_KEY", "project", "Stripe test key", T0)
    w = await setup(task(stage="ready"), secrets=InMemorySecretSource({10: [secret]}))
    await in_done(w)

    await landing_failed(w)

    assert "STRIPE_KEY" in w.sessions.started[0].brief
    assert "STRIPE_KEY" not in w.sessions.started[-1].brief


# QA


async def in_qa(w):
    """A task built on its own branch, past Review and Security, in QA."""
    build = await built(w)
    for stage in ("review", "security"):
        await moved(w, stage)
        at_rest(w, phase_of(w, stage))
    await moved(w, "qa")
    return build


async def test_entering_qa_starts_no_helper_and_ends_security_s_session():
    w = await setup(task(stage="ready"))
    await in_qa(w)

    assert "qa" not in [spec.agent for spec in w.sessions.started]
    assert (await session(w, phase_of(w, "security").id)).status is RunStatus.STOPPED


async def test_you_start_the_qa_helper_on_the_build_s_branch():
    w = await setup(
        task(stage="ready"), project=dataclasses.replace(WEB, default_branch="main")
    )
    build = await in_qa(w)

    helper = await started(w, "qa")

    spec = w.sessions.started[-1]
    assert (spec.phase, spec.branch, spec.base) == (Phase.REVIEW, build.branch, "main")
    assert (helper.branch, helper.base) == (build.branch, "main")
    assert "main...HEAD" in spec.brief


async def test_the_qa_helper_starts_only_in_qa_where_the_result_is():
    w = await setup(task(stage="ready"))
    await built(w)

    with pytest.raises(RunRefused, match="Move the task to QA first"):
        await w.service.start(12, "qa")


async def test_a_task_never_built_has_nothing_for_its_helper_to_check():
    w = await setup(task(stage="qa"))

    with pytest.raises(RunRefused, match="Nothing to check"):
        await w.service.start(12, "qa")


async def test_a_discarded_build_leaves_nothing_to_check():
    w = await setup(task(stage="ready"))
    await in_qa(w)
    await w.landings.save(
        TaskLanding(12, 10, LandingStatus.DISCARDED, BRANCH, T0 + timedelta(minutes=1))
    )

    with pytest.raises(RunRefused, match="discarded"):
        await w.service.start(12, "qa")


async def test_leaving_qa_has_its_helper_stop_what_it_started_before_its_session_ends():
    w = await setup(task(stage="ready"), wake_wait=5.0)
    await in_qa(w)
    helper = await started(w, "qa")
    at_rest(w, helper)

    w.service.task_moved(12, "done", w.tasks.put_in("done"))  # you validate it
    await asyncio.sleep(0.02)
    [(sid, note)] = w.sessions.prompted
    assert sid == helper.session_id
    assert note.startswith(
        "Task #12 left QA: it is in Done now. Stop everything you started for QA, right away"
    )
    assert (await session(w, helper.id)).live  # it is tearing down
    at_rest(w, helper)
    await w.service.settled()

    stopped = await session(w, helper.id)
    assert (stopped.status, stopped.end_reason) == (
        RunStatus.STOPPED,
        "the task left QA",
    )
    assert w.tasks.agents() == ()


async def test_a_helper_whose_state_is_not_read_is_not_taken_to_have_its_note():
    """No answer is no telling: the helper may not have begun its turn on the note yet."""
    w = await setup(task(stage="ready"), wake_wait=5.0, stop_wait=5.0)
    await in_qa(w)
    helper = await started(w, "qa")
    at_rest(w, helper)
    read = w.sessions.state
    unanswered = [helper.session_id]

    async def state(session_id):
        if w.sessions.prompted and unanswered:
            unanswered.pop()
            # The turn on the note has not begun: the next read finds it at rest.
            w.sessions.set_state(session_id, SessionState.IDLE)
            raise SessionUnavailable("the agent session service does not answer")
        return await read(session_id)

    w.sessions.state = state
    w.service.task_moved(12, "done", w.tasks.put_in("done"))
    await asyncio.sleep(0.05)
    assert not unanswered
    assert (await session(w, helper.id)).live  # it is still to take the note
    w.sessions.set_state(helper.session_id, SessionState.RUNNING)  # it takes it
    await asyncio.sleep(0.02)
    at_rest(w, helper)  # it stopped what it started
    await w.service.settled()

    assert (await session(w, helper.id)).status is RunStatus.STOPPED


async def test_a_helper_asking_you_to_allow_its_teardown_waits_for_you():
    w = await setup(task(stage="ready"), wake_wait=5.0, stop_wait=5.0)
    await in_qa(w)
    helper = await started(w, "qa")
    at_rest(w, helper)

    w.service.task_moved(
        12, "in_progress", w.tasks.put_in("in_progress")
    )  # sent back by you
    await asyncio.sleep(0.02)
    w.sessions.set_state(
        helper.session_id, SessionState.WAITING
    )  # it asks to run its teardown
    await asyncio.sleep(0.05)
    assert (await session(w, helper.id)).live
    at_rest(w, helper)
    await w.service.settled()

    assert (await session(w, helper.id)).status is RunStatus.STOPPED
    assert "it is in In progress now" in w.sessions.prompted[0][1]


@pytest.mark.alone
async def test_a_helper_that_keeps_its_turn_is_stopped_one_stop_wait_after_the_move():
    """The wind-down and the stop share one deadline: a helper that never ends its turn is cancelled `stop_wait` after
    the task left QA, not twice that. The landing waits that long, and a little more, for the task's agents."""
    w = await setup(task(stage="ready"), stop_wait=0.5)
    await in_qa(w)
    helper = await started(w, "qa")
    assert (await w.sessions.state(helper.session_id)) is SessionState.RUNNING
    loop = asyncio.get_running_loop()
    moved_at = loop.time()

    w.service.task_moved(12, "done", w.tasks.put_in("done"))  # its turn goes on
    await w.service.settled()
    took = loop.time() - moved_at

    [(sid, _)] = w.sessions.prompted  # it was asked to wind down first
    assert sid == helper.session_id
    stopped = await session(w, helper.id)
    assert (stopped.status, stopped.end_reason) == (
        RunStatus.STOPPED,
        "the task left QA",
    )
    assert w.sessions.stopped[-1] == helper.session_id  # in its turn
    assert 0.5 <= took < 0.9, (
        took
    )  # the wind-down's wait and then the stop's wait took 1.0


async def test_a_helper_that_can_t_be_told_is_stopped_as_it_is_and_says_why():
    w = await setup(task(stage="ready"))
    await in_qa(w)
    helper = await started(w, "qa")
    at_rest(w, helper)
    w.sessions.fail("prompt", "the session service is down")

    await moved(w, "done")

    stopped = await session(w, helper.id)
    assert stopped.status is RunStatus.STOPPED
    assert stopped.end_reason == (
        "the task left QA, and it couldn't be asked to stop what it started (the session service is down)"
    )


async def test_sent_back_from_qa_the_builder_resumes_with_the_helper_s_findings():
    w = await setup(task(stage="ready"))
    build = await in_qa(w)
    helper = await started(w, "qa")
    w.tasks.note(
        "qa", "The login page is blank on Safari.", at=T0 + timedelta(minutes=3)
    )
    at_rest(w, helper)

    await moved(w, "in_progress", since=T0)

    resumed = [note for sid, note in w.sessions.resumed if sid == build.session_id]
    assert len(resumed) == 1 and "The login page is blank on Safari." in resumed[0]


async def test_you_resume_the_qa_helper_where_the_result_is_with_the_notes_since_it_stopped():
    clock = [T0]
    w = await setup(task(stage="ready"), clock=lambda: clock[0])
    await in_qa(w)
    helper = await started(w, "qa")
    clock[0] = T0 + timedelta(minutes=5)
    await w.service.stop(helper.id)
    w.tasks.note("you", "Check the logout too.", at=T0 + timedelta(minutes=6))

    await w.service.resume(helper.id)
    await w.service.settled()

    [(_, note)] = w.sessions.resumed
    assert "Check the logout too." in note


async def test_a_qa_helper_resumes_only_on_the_result_it_checked():
    w = await setup(task(stage="ready"))
    await in_qa(w)
    helper = await started(w, "qa")
    stopped = await w.service.stop(helper.id)
    await w.runs.save(dataclasses.replace(stopped, branch="work/12-elsewhere"))

    with pytest.raises(RunRefused, match="checked the result somewhere else"):
        await w.service.resume(helper.id)


# Custom workflows and several agents per column


PERF = StageAgent(
    "perf", "Perf check", Role.REVIEWS, Start.ON_ENTRY, StageRecipe("codex")
)


def with_perf(workflow=STANDARD):
    """Standard with a Perf check reviewing beside Security."""
    columns = tuple(
        dataclasses.replace(c, agents=(*c.agents, PERF)) if c.id == "security" else c
        for c in workflow.columns
    )
    return dataclasses.replace(workflow, columns=columns)


async def test_entering_a_column_starts_each_of_its_agents_in_a_session_of_its_own():
    w = await setup(task(stage="review"), workflow=with_perf())

    await moved(w, "security")

    assert sorted(spec.agent for spec in w.sessions.started) == ["perf", "security"]
    assert len({spec.run_id for spec in w.sessions.started}) == 2


async def test_a_column_s_agents_resume_side_by_side():
    w = await setup(task(stage="review"), workflow=with_perf())
    await moved(w, "security")
    at_rest(w, *[r for r in await all_sessions(w)])
    await moved(w, "review")
    at_rest(w, *[r for r in await all_sessions(w) if r.live])

    await moved(w, "security")

    assert sorted(sid for sid, _ in w.sessions.resumed) == sorted(
        r.session_id for r in await all_sessions(w) if r.agent in ("perf", "security")
    )


async def test_leaving_the_column_stops_every_agent_of_it():
    w = await setup(task(stage="review"), workflow=with_perf())
    await moved(w, "security")
    at_rest(w, *await all_sessions(w))

    await moved(w, "qa")

    assert {r.status for r in await all_sessions(w)} == {RunStatus.STOPPED}


async def test_an_agent_started_by_hand_doesn_t_start_on_entry_but_you_can_start_it():
    by_hand = dataclasses.replace(PERF, start=Start.BY_HAND)
    workflow = with_perf()
    workflow = dataclasses.replace(
        workflow,
        columns=tuple(
            dataclasses.replace(c, agents=(c.agents[0], by_hand))
            if c.id == "security"
            else c
            for c in workflow.columns
        ),
    )
    w = await setup(task(stage="review"), workflow=workflow)

    await moved(w, "security")
    assert [spec.agent for spec in w.sessions.started] == ["security"]

    await started(w, "perf")
    assert [spec.agent for spec in w.sessions.started] == ["security", "perf"]


async def test_a_custom_landing_column_lands_and_its_agent_clears_the_way_when_git_refuses():
    lander = StageAgent("lander", "Lander", Role.LANDS, Start.ON_LANDING_REFUSAL)
    ship = Column("ship", "Ship", (lander,), lands=True, final=True)
    workflow = dataclasses.replace(
        STANDARD,
        columns=tuple(c for c in STANDARD.columns if c.id != "done") + (ship,),
        edges=(*STANDARD.edges, Edge("qa", "ship", By.YOU)),
    )
    w = await setup(task(stage="ready"), workflow=workflow)
    await built(w)
    await moved(w, "ship")

    await landing_failed(w)

    assert w.sessions.started[-1].agent == "lander"


# A workflow for each task


async def test_a_session_of_an_agent_the_new_workflow_s_column_has_too_keeps_running_and_the_agents_it_gains_start():
    w = await setup(task(stage="security"))
    security = await started(w, "security")
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], workflow=with_perf())

    w.service.workflow_changed(12, moved=False)
    await w.service.settled()

    assert (await session(w, security.id)).status is RunStatus.RUNNING
    assert [spec.agent for spec in w.sessions.started] == ["security", "perf"]


async def test_the_sessions_of_agents_the_new_workflow_s_column_lacks_stop_saying_the_task_moved():
    w = await setup(task(stage="security"))
    security = await started(w, "security")
    at_rest(w, security)
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], workflow=NO_REVIEWERS)

    w.service.workflow_changed(12, moved=False)
    await w.service.settled()

    stopped = await session(w, security.id)
    assert (stopped.status, stopped.end_reason) == (
        RunStatus.STOPPED,
        "the task moved to Standard, no Review or Security agent",
    )


async def test_a_held_task_starts_no_agent_the_new_workflow_gives_its_column():
    w = await setup(task(stage="security", held="Sent back 3 times."))
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], workflow=with_perf())

    w.service.workflow_changed(12, moved=False)
    await w.service.settled()

    assert w.sessions.started == []


async def test_a_task_that_entered_the_first_column_of_the_new_workflow_is_a_move_for_its_sessions():
    w = await setup(task(stage="security"))
    await started(w, "security")

    w.service.workflow_changed(12, moved=True)
    await w.service.settled()

    assert len(w.sessions.started) == 1 and w.sessions.stopped == []


# Secrets


async def test_agents_start_with_the_project_s_secrets_in_their_brief():
    secret = SecretInfo("STRIPE_KEY", "project", "Stripe test key", T0)
    w = await setup(
        task(stage="in_progress"), secrets=InMemorySecretSource({10: [secret]})
    )

    run = await started(w)

    brief = brief_of(w, run)
    assert "STRIPE_KEY" in brief and "Stripe test key" in brief


async def test_a_resumed_builder_hears_of_the_secrets_added_meanwhile():
    secrets = InMemorySecretSource()
    w = await setup(task(stage="ready"), secrets=secrets)
    await built(w)
    await moved(w, "review")
    at_rest(w, phase_of(w, "review"))
    secrets.projects[10] = [
        SecretInfo("NEW_TOKEN", "project", "", T0 + timedelta(minutes=5))
    ]

    await moved(w, "in_progress", since=T0)

    [(_, note)] = w.sessions.resumed
    assert "NEW_TOKEN" in note


# Rebasing


async def test_rebasing_moves_the_sessions_cut_from_the_old_base_onto_the_new_one():
    w = await setup(task(stage="ready", target="develop"))
    build = await built(w)

    await w.service.rebase([12], "develop", "release")

    moved_on = await session(w, build.id)
    assert (moved_on.base, moved_on.base_remote) == ("release", None)


# Reminding a reviewer whose turn ended on its report


async def reviewing(stage="security", **changes):
    """A task in `stage` whose on-entry reviewer is live, its turn ended: it stopped on its report."""
    w = await setup(task(stage="ready", **changes))
    await built(w)
    await moved(w, stage)
    reviewer = phase_of(w, stage)
    at_rest(w, reviewer)
    return w, await session(w, reviewer.id)


async def test_a_reminder_is_sent_to_the_reviewer_once_and_recorded():
    w, security = await reviewing()

    reminded = await w.service.remind(security.id)

    assert w.sessions.prompted == [
        (
            security.session_id,
            (
                "#12 is still in Security, and you haven't moved or approved it. If it needs changes, put your "
                "findings in a note with `task.note`, then run `task.move in_progress`. If it's good, run "
                "`task.approve`."
            ),
        )
    ]
    assert reminded.reminded_at == T0
    assert (await session(w, security.id)).reminded_at == T0


async def test_the_review_agent_is_reminded_to_move_the_task_on():
    w, review = await reviewing("review")

    await w.service.remind(review.id)

    text = w.sessions.prompted[-1][1]
    assert text.startswith("#12 is still in Review, and you haven't moved it.")
    assert text.endswith("If it's good, run `task.move security`.")


async def test_two_presses_at_once_send_one_reminder():
    w, security = await reviewing()
    prompt = w.sessions.prompt

    async def slowly(session_id, text):
        await asyncio.sleep(0.01)
        return await prompt(session_id, text)

    w.sessions.prompt = slowly

    results = await asyncio.gather(
        w.service.remind(security.id),
        w.service.remind(security.id),
        return_exceptions=True,
    )

    assert len(w.sessions.prompted) == 1
    assert sorted(type(r).__name__ for r in results) == ["Run", "RunRefused"]


async def test_resuming_a_session_forgets_its_reminder():
    w, security = await reviewing()
    await w.service.remind(security.id)
    at_rest(w, security)
    await w.service.stop(security.id)

    await w.service.resume(security.id)
    await w.service.settled()

    assert (await session(w, security.id)).reminded_at is None


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (SessionState.RUNNING, "Its agent is working"),
        (SessionState.WAITING, "waits for an answer"),
        (SessionState.RESUMING, "still coming up"),
    ],
)
async def test_an_agent_whose_turn_has_not_ended_is_not_reminded(state, reason):
    w, security = await reviewing()
    w.sessions.set_state(security.session_id, state)

    with pytest.raises(RunRefused, match=reason):
        await w.service.remind(security.id)
    assert w.sessions.prompted == []


async def test_a_session_that_ended_or_is_linked_by_hand_is_not_reminded():
    w, security = await reviewing()
    await w.service.stop(security.id)

    with pytest.raises(RunRefused, match="has ended"):
        await w.service.remind(security.id)


async def test_a_helper_or_an_agent_that_does_not_review_is_not_reminded():
    w = await setup(task(stage="in_progress"))
    build = await started(w)
    at_rest(w, build)

    with pytest.raises(RunRefused, match="doesn't review"):
        await w.service.remind(build.id)


async def test_a_session_whose_task_left_its_column_or_is_held_is_not_reminded():
    w, security = await reviewing()
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], held="Sent back 3 times."
    )
    with pytest.raises(RunRefused, match="held"):
        await w.service.remind(security.id)

    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], held=None, stage="qa")
    with pytest.raises(RunRefused, match="in QA now, not Security"):
        await w.service.remind(security.id)


async def test_an_agent_that_voted_in_this_stay_is_not_reminded():
    w, security = await reviewing()
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], votes={"security": "qa"})

    with pytest.raises(RunRefused, match="already voted"):
        await w.service.remind(security.id)


async def test_a_session_service_that_refuses_the_reminder_says_why():
    w, security = await reviewing()
    w.sessions.fail("prompt", "the session service is down")

    with pytest.raises(
        RunRefused, match="Couldn't remind it: the session service is down"
    ):
        await w.service.remind(security.id)


async def test_an_unknown_session_is_not_found():
    w = await setup()

    with pytest.raises(LookupError):
        await w.service.remind("nope")


# A start or a resume the task left behind


async def test_an_agent_whose_column_the_task_left_before_its_start_ran_never_starts():
    w = await setup(task(stage="ready"))
    w.tasks.put_in("in_progress")
    w.service.task_moved(12, "in_progress", "ready")
    w.tasks.put_in("review")  # moved on before the start ran
    await w.service.settled()

    assert "build" not in [spec.agent for spec in w.sessions.started]
    assert [r for r in await all_sessions(w) if r.agent == "build"] == []


async def test_a_session_that_comes_live_after_its_task_left_its_column_ends_at_once():
    w = await setup(task(stage="ready"))
    start = w.sessions.start

    async def slow_start(spec):
        started_session = await start(spec)
        w.tasks.put_in("review")  # the task moves on while its agent starts
        return started_session

    w.sessions.start = slow_start

    await moved(w, "in_progress")

    [build] = [r for r in await all_sessions(w) if r.agent == "build"]
    assert (build.status, build.end_reason) == (
        RunStatus.STOPPED,
        "the task left In progress while its agent was starting",
    )


async def test_a_session_linked_after_its_task_left_its_column_is_not_taken_for_one_linked_by_hand():
    """The work service links the session it started before it sees that the task left: the link is its own, and
    stopping the session ends it. The next column's agents start: no session linked by hand keeps the task."""
    w = await setup(task(stage="ready"))
    start, save = w.sessions.start, w.runs.save

    async def slow_start(spec):
        started_session = await start(spec)
        w.tasks.put_in("review")  # the task moves on while its agent starts
        return started_session

    async def slow_save(run):
        if run.origin is Origin.LINKED:
            # A slow write, as on a database: the unlink that stopping the session made is heard before it ends.
            for _ in range(20):
                await asyncio.sleep(0)
        return await save(run)

    w.sessions.start, w.runs.save = slow_start, slow_save
    await moved(w, "in_progress")
    w.sessions.start = start
    w.service.task_moved(12, "review", "in_progress")
    await w.service.settled()

    assert [spec.agent for spec in w.sessions.started] == ["build", "review"]
    assert [r.origin for r in await all_sessions(w)] == [Origin.STARTED] * 2


# Subtasks


def family(*subtasks, parent_changes=None):
    parent = task(
        stage="in_progress",
        subtasks=tuple(s.id for s in subtasks),
        **(parent_changes or {}),
    )
    return (parent, *subtasks)


def subtask(id, **changes):
    base = {"id": id, "title": f"Part {id}", "parent_id": 12, "stage": "ready"}
    return task(**{**base, **changes})


async def test_the_go_starts_no_builder_on_a_parent_whose_subtasks_have_not_landed():
    w = await setup(*family(subtask(13)))

    await moved(w, "in_progress")
    with pytest.raises(
        RunRefused,
        match="split into subtasks: its builder starts once they have all landed",
    ):
        await w.service.start(12, "build")

    assert w.sessions.started == []


async def test_a_subtask_s_first_build_fixes_its_family_branch_and_cuts_it_from_where_the_job_lands():
    w = await setup(
        *family(subtask(13, stage="in_progress"), parent_changes={"target": "develop"})
    )

    await started(w, task_id=13)

    [spec] = w.sessions.started
    family_branch = branch_name(12, "Fix the login redirect")
    assert (spec.branch, spec.family, spec.base, spec.parent_id) == (
        branch_name(13, "Part 13"),
        family_branch,
        "develop",
        12,
    )
    assert w.tasks.by_id[12].family_branch == family_branch
    assert w.tasks.by_id[12].base == "develop"


async def test_a_subtask_whose_family_branch_was_cut_from_another_branch_is_stopped_and_failed():
    w = await setup(*family(subtask(13, stage="in_progress")))
    w.sessions.cut = SimpleNamespace(
        base="main",
        base_remote=None,
        family_base=None,
        family_base_remote=None,
        made_from=None,
    )

    run = await started(w, task_id=13)

    assert run.status is RunStatus.FAILED and "its family builds on" in run.error
    assert w.sessions.stopped == [run.session_id]


async def test_a_subtask_s_builder_knows_its_family():
    w = await setup(*family(subtask(13, stage="in_progress"), subtask(14)))

    run = await started(w, task_id=13)

    brief = brief_of(w, run)
    assert "Part 14" in brief and "Fix the login redirect" in brief


# A split task and its family


def big_job(parent_stage="ready", a_stage="ready", b_stage="ready", **parent):
    return (
        task(
            id=31,
            title="Big job",
            description="The whole job.",
            stage=parent_stage,
            subtasks=(32, 33),
            **parent,
        ),
        task(
            id=32,
            title="Board model",
            description="Fields.",
            stage=a_stage,
            parent_id=31,
        ),
        task(
            id=33,
            title="Conductor",
            description="Starts subtasks.",
            stage=b_stage,
            parent_id=31,
            after=(32,),
        ),
    )


async def landed(w, task_id, onto="0f1e2d3c4b5a6978", commit="1a2b3c4d5e6f7081"):
    """Built on its branch and landed: what the conductor and landing leave behind."""
    branch = f"work/{task_id}-x"
    await w.runs.save(
        dataclasses.replace(
            stored(
                f"b{task_id}",
                task_id,
                "build",
                RunStatus.STOPPED,
                session_id=f"s-{task_id}",
            ),
            branch=branch,
            base="main",
        )
    )
    await w.landings.save(
        TaskLanding(
            task_id,
            10,
            LandingStatus.LANDED,
            branch,
            T0,
            "main",
            commit,
            onto=onto,
            ended_at=T0,
        )
    )
    w.tasks.put_in("done", task_id)


async def test_a_parent_whose_subtasks_all_landed_gets_no_builder_on_the_go_but_one_when_sent_back():
    w = await setup(*big_job())
    await landed(w, 32)
    await landed(w, 33)

    await moved(
        w, "in_progress", task_id=31
    )  # the conductor sends it to its final review instead
    assert w.sessions.started == []

    w.tasks.put_in("review", 31)
    await moved(w, "in_progress", task_id=31)  # its reviewer sent it back

    [spec] = w.sessions.started
    assert (spec.phase, spec.branch) == (Phase.BUILD, "work/31-big-job")
    assert (
        "#31 was split into subtasks, which landed on main before this build"
        in spec.brief
    )
    assert "- #32 Board model: `0f1e2d3c4b5a..1a2b3c4d5e6f`" in spec.brief


async def test_a_subtask_builds_on_its_own_branch_knowing_its_family():
    w = await setup(*big_job(parent_stage="in_progress"))
    await landed(w, 32)

    await moved(w, "in_progress", task_id=33)

    [spec] = w.sessions.started
    assert (spec.task_id, spec.branch) == (33, "work/33-conductor")
    assert (
        'one subtask of #31 "Big job"' in spec.brief
        and "> The whole job." in spec.brief
    )
    assert "- #32 Board model landed as 0f1e2d3c4b5a..1a2b3c4d5e6f" in spec.brief
    assert "- #33 Conductor (this task): In progress, after #32" in spec.brief


async def test_the_parent_s_final_review_reads_every_range_before_family_branches():
    w = await setup(*big_job(parent_stage="in_progress", base="main"))
    await landed(w, 32)
    await landed(w, 33, onto="aaaabbbbcccc", commit="ddddeeeeffff")

    await moved(w, "review", task_id=31)

    [spec] = w.sessions.started
    assert (spec.phase, spec.branch) == (Phase.REVIEW, None)
    assert spec.brief.startswith(
        'You\'re reviewing task #31 "Big job" for acme / web as a whole'
    )
    assert "- #33 Conductor: `aaaabbbbcccc..ddddeeeeffff`" in spec.brief

    at_rest(w, phase_of(w, "review"))
    await moved(w, "security", task_id=31)
    last = w.sessions.started[-1].brief
    assert "`task.approve`" in last and "as a whole" in last


async def test_the_parent_s_review_after_its_own_build_reads_its_diff_and_its_subtasks():
    w = await setup(*big_job(parent_stage="review"))
    await landed(w, 32)
    await landed(w, 33)
    await moved(w, "in_progress", task_id=31)
    at_rest(w, *[r for r in await w.runs.of_task(31) if r.live])

    await moved(w, "review", task_id=31)

    spec = w.sessions.started[-1]
    assert spec.phase is Phase.REVIEW and spec.branch == "work/31-big-job"
    assert "#31 was split into subtasks" in spec.brief


async def test_a_subtask_s_reviewer_knows_its_family():
    w = await setup(*big_job(parent_stage="in_progress", b_stage="in_progress"))
    await landed(w, 32)
    await moved(w, "in_progress", task_id=33)
    at_rest(w, *[r for r in await w.runs.of_task(33) if r.live])

    await moved(w, "review", task_id=33)

    assert 'one subtask of #31 "Big job"' in w.sessions.started[-1].brief


async def test_the_parent_s_review_after_its_own_build_is_a_fresh_reviewer_not_the_final_one_resumed():
    """The final review read the subtasks' ranges on the base; resumed after the parent's own build, it would read
    none of the builder's work."""
    w = await setup(*big_job(parent_stage="in_progress", base="main"))
    await landed(w, 32)
    await landed(w, 33)
    await moved(w, "review", task_id=31)
    final = phase_of(w, "review")
    at_rest(w, final)
    await moved(w, "in_progress", task_id=31)  # sent back with findings
    build = next(r for r in await w.runs.of_task(31) if r.agent == "build")
    at_rest(w, build)

    await moved(w, "review", task_id=31)

    assert [sid for sid, _ in w.sessions.resumed] == []
    spec = w.sessions.started[-1]
    assert (spec.phase, spec.branch) == (Phase.REVIEW, "work/31-big-job")


async def test_a_reviewer_still_resumes_on_the_same_branch():
    w = await setup(task(stage="ready"))
    await built(w)
    await moved(w, "review")
    review = phase_of(w, "review")
    at_rest(w, review)
    await moved(w, "in_progress")
    at_rest(w, *[r for r in await w.runs.of_task(12) if r.live])

    await moved(w, "review")

    assert w.sessions.resumed[-1][0] == review.session_id


async def test_a_final_reviewer_resumed_on_the_parent_reads_the_subtasks_ranges_again():
    w = await setup(*big_job(parent_stage="in_progress", base="main"))
    await landed(w, 32)
    await moved(w, "review", task_id=31)  # by hand, before every subtask landed
    final = phase_of(w, "review")
    at_rest(w, final)
    await moved(w, "in_progress", task_id=31)
    await landed(w, 33, onto="aaaabbbbcccc", commit="ddddeeeeffff")

    await moved(w, "review", task_id=31)

    [(resumed_id, again)] = w.sessions.resumed
    assert resumed_id == final.session_id
    assert "- #33 Conductor: `aaaabbbbcccc..ddddeeeeffff`" in again


async def test_a_family_s_first_build_makes_its_parent_s_new_branch_then_the_family_branch_from_it():
    w = await setup(
        *big_job(
            parent_stage="in_progress",
            a_stage="in_progress",
            target="feature/big",
            new_branch=True,
            new_from="develop",
        )
    )

    await started(w, task_id=32)

    [spec] = w.sessions.started
    assert (spec.family, spec.base, spec.new_branch, spec.new_from) == (
        "work/31-big-job",
        "feature/big",
        True,
        "develop",
    )
    assert w.tasks.by_id[31].made_from == "develop"


async def test_a_subtask_build_that_failed_once_its_family_branch_was_cut_fixes_where_the_job_lands():
    w = await setup(
        *big_job(parent_stage="in_progress", a_stage="in_progress", target="develop")
    )
    w.sessions.fail("start", SessionFailed("setup failed", family_base="develop"))

    failed = await started(w, task_id=32)

    assert failed.status is RunStatus.FAILED
    assert w.tasks.by_id[31].base == "develop"


async def test_the_parent_s_final_review_reads_the_whole_job_on_its_family_branch():
    w = await setup(
        *big_job(parent_stage="in_progress", family_branch="work/31-big-job")
    )
    await landed(w, 32)
    await landed(w, 33)

    await moved(w, "review", task_id=31)

    [spec] = w.sessions.started
    assert (spec.phase, spec.branch) == (Phase.REVIEW, "work/31-big-job")
    assert "as a whole" in spec.brief
    review = phase_of(w, "review")
    assert review.branch == "work/31-big-job"


async def test_a_parent_sent_back_from_its_final_review_builds_on_its_family_branch():
    w = await setup(
        *big_job(parent_stage="in_progress", family_branch="work/31-big-job")
    )
    await landed(w, 32)
    await landed(w, 33)
    await moved(w, "review", task_id=31)
    at_rest(w, phase_of(w, "review"))

    await moved(w, "in_progress", task_id=31)

    spec = w.sessions.started[-1]
    assert (spec.phase, spec.branch) == (Phase.BUILD, "work/31-big-job")


async def test_a_parent_s_qa_helper_checks_the_whole_job_on_its_family_branch():
    w = await setup(
        *big_job(
            parent_stage="in_progress", family_branch="work/31-big-job", base="main"
        )
    )
    await landed(w, 32)
    await landed(w, 33)
    await moved(w, "review", task_id=31)
    at_rest(w, phase_of(w, "review"))
    w.tasks.put_in("qa", 31)

    helper = await started(w, "qa", task_id=31)

    assert (helper.branch, helper.base) == ("work/31-big-job", "main")
    assert "work/31-big-job" in w.sessions.started[-1].brief


async def test_a_parent_whose_subtasks_have_not_all_landed_has_nothing_to_check_yet():
    w = await setup(*big_job(parent_stage="qa", family_branch="work/31-big-job"))
    await landed(w, 32)

    with pytest.raises(RunRefused, match="Not every subtask has landed"):
        await w.service.start(31, "qa")


async def test_a_parent_whose_landed_subtasks_were_deleted_is_still_reviewed_on_its_family_branch():
    w = await setup(
        task(
            id=31,
            title="Big job",
            stage="in_progress",
            family_branch="work/31-big-job",
            base="main",
        )
    )

    await moved(w, "review", task_id=31)

    [spec] = w.sessions.started
    assert spec.branch == "work/31-big-job" and "main...HEAD" in spec.brief


async def test_a_subtask_s_landing_agent_rebases_onto_its_family_branch_which_tracks_no_remote():
    w = await setup(
        *big_job(
            parent_stage="in_progress", a_stage="done", family_branch="work/31-big-job"
        )
    )
    await w.runs.save(
        dataclasses.replace(
            stored("b32", 32, "build", RunStatus.STOPPED, session_id="s-32"),
            branch="work/32-board-model",
            base="work/31-big-job",
        )
    )
    landing = TaskLanding(
        32,
        10,
        LandingStatus.FAILED,
        "work/32-board-model",
        T0,
        "work/31-big-job",
        error="conflict",
        git_refused=True,
    )
    await w.landings.save(landing)

    w.service.landing_failed(landing)
    await w.service.settled()

    spec = w.sessions.started[-1]
    assert (spec.phase, spec.branch, spec.base) == (
        Phase.LANDING,
        "work/32-board-model",
        "work/31-big-job",
    )
    assert "family branch" in spec.brief


async def test_the_parent_s_landing_agent_works_on_its_family_branch_with_no_build_of_its_own():
    w = await setup(
        *big_job(parent_stage="done", family_branch="work/31-big-job", base="main")
    )
    await w.runs.save(
        dataclasses.replace(
            stored("final", 31, "review", RunStatus.STOPPED, session_id="s-final"),
            branch="work/31-big-job",
            base="main",
        )
    )
    landing = TaskLanding(
        31,
        10,
        LandingStatus.FAILED,
        "work/31-big-job",
        T0,
        "main",
        error=PUSH_REJECTED,
        git_refused=True,
    )
    await w.landings.save(landing)

    w.service.landing_failed(landing)
    await w.service.settled()

    spec = w.sessions.started[-1]
    assert (spec.phase, spec.branch, spec.base) == (
        Phase.LANDING,
        "work/31-big-job",
        "main",
    )


# A project with a repository: each session has a clone, made from what is on the forge

ON_FORGE = dataclasses.replace(WEB, default_branch="main", forge=ForgeInfo("acme/web"))
PUSH = "`git push -u origin HEAD`"
FETCH = (
    "`git fetch origin`, then `git reset --hard origin/work/12-fix-the-login-redirect`"
)


@pytest.mark.parametrize("project, pushes", [(ON_FORGE, True), (WEB, False)])
async def test_a_build_pushes_its_branch_and_the_next_agents_fetch_it(project, pushes):
    """Each session has its own sandbox and clone: what a build does not push, no other agent sees. A project with no
    repository has no clone, so nobody pushes or fetches."""
    w = await setup(task(stage="ready"), project=project)
    await built(w)
    build = phase_of(w, "build")
    assert (PUSH in brief_of(w, build)) is pushes
    await moved(w, "review")
    review = phase_of(w, "review")
    assert ("your own clone" in brief_of(w, review)) is pushes
    assert FETCH not in brief_of(w, review)  # its clone is new
    at_rest(w, review)

    await moved(w, "in_progress", since=T0)
    at_rest(w, phase_of(w, "build"))
    await moved(w, "review", since=T0)

    [(builder, back), (reviewer, again)] = w.sessions.resumed
    assert (builder, reviewer) == (build.session_id, review.session_id)
    assert (PUSH in back) is pushes
    assert (FETCH in again) is pushes
    if pushes:
        assert again.index(FETCH) < again.index("Read its changes again")


def compares_with(text: str) -> list[str]:
    """The branches a text says to compare with, in order, each once."""
    found = re.findall(r"git diff (\S+?)\.\.\.HEAD|compare with `([^`]+)`", text)
    return list(dict.fromkeys(diff or other for diff, other in found))


async def test_the_reviewers_of_a_new_branch_s_task_compare_with_the_branch_it_is_made_from():
    """The forge has no such branch in Review, and has it at the task's own head from QA on."""
    new = task(stage="ready", target="login", new_branch=True, new_from="develop")
    w = await setup(new, project=ON_FORGE)
    await built(w)
    assert w.tasks.by_id[12].base == "login"
    await moved(w, "review")
    review = phase_of(w, "review")
    assert compares_with(brief_of(w, review)) == ["origin/develop"]
    at_rest(w, review)
    await moved(w, "in_progress", since=T0)
    at_rest(w, phase_of(w, "build"))
    await moved(w, "review", since=T0)
    assert compares_with(w.sessions.resumed[-1][1]) == ["origin/develop"]

    at_rest(w, phase_of(w, "review"))
    w.tasks.put_in("qa")
    helper = await started(w, "qa")
    assert compares_with(w.sessions.started[-1].brief) == ["origin/develop"]
    assert (helper.branch, helper.base) == (review.branch, "login")


@pytest.mark.parametrize(
    "parent",
    [
        {"target": "develop"},
        {"target": "big", "new_branch": True, "new_from": "develop"},
    ],
)
async def test_the_reviewers_of_a_subtask_compare_with_its_family_branch_else_with_where_that_is_cut(
    parent,
):
    w = await setup(*big_job(parent_stage="in_progress", **parent), project=ON_FORGE)
    await moved(w, "in_progress", task_id=32)
    at_rest(w, phase_of(w, "build"))
    asked = ["origin/work/31-big-job", "origin/develop"]

    await moved(w, "review", task_id=32)
    review = phase_of(w, "review")
    told = brief_of(w, review)
    assert compares_with(told) == asked and "default branch" not in told
    at_rest(w, review)
    await moved(w, "in_progress", task_id=32, since=T0)
    at_rest(w, phase_of(w, "build"))
    await moved(w, "review", task_id=32, since=T0)
    session_id, again = w.sessions.resumed[-1]
    assert session_id == review.session_id and compares_with(again) == asked


@pytest.mark.parametrize(
    "parent",
    [
        {"target": "develop"},
        {"target": "big", "new_branch": True, "new_from": "develop"},
    ],
)
async def test_each_agent_of_a_subtask_cuts_its_branch_where_its_build_did(parent):
    """The forge lacks the branch when the build did not push it, and the family branch before the first subtask lands:
    the sandbox of each agent starts all the same."""
    w = await setup(*big_job(parent_stage="in_progress", **parent), project=ON_FORGE)
    await moved(w, "in_progress", task_id=32)
    build = phase_of(w, "build")
    at_rest(w, build)
    await moved(w, "review", task_id=32)
    at_rest(w, phase_of(w, "review"))
    w.tasks.put_in("done", 32)
    failed = TaskLanding(
        32,
        10,
        LandingStatus.FAILED,
        build.branch,
        T0,
        "work/31-big-job",
        error="did not push its branch",
        git_refused=True,
    )
    await w.landings.save(failed)
    w.service.landing_failed(failed)
    await w.service.settled()

    of_32 = [spec for spec in w.sessions.started if spec.task_id == 32]
    assert [spec.phase for spec in of_32] == [Phase.BUILD, Phase.REVIEW, Phase.LANDING]
    assert [cut_points(spec) for spec in of_32] == [("work/31-big-job", "develop")] * 3


async def test_the_whole_job_on_a_new_branch_is_compared_with_the_branch_that_one_is_made_from():
    w = await setup(
        *big_job(
            parent_stage="in_progress",
            family_branch="work/31-big-job",
            target="big",
            base="big",
            new_branch=True,
            made_from="develop",
        ),
        project=ON_FORGE,
    )
    await landed(w, 32)
    await landed(w, 33)

    await moved(w, "review", task_id=31)
    final = phase_of(w, "review")
    assert compares_with(brief_of(w, final)) == ["origin/develop"]
    at_rest(w, final)
    w.tasks.put_in("qa", 31)
    await started(w, "qa", task_id=31)
    assert compares_with(w.sessions.started[-1].brief) == ["origin/develop"]
    w.tasks.put_in("review", 31)
    await moved(w, "in_progress", task_id=31)
    assert compares_with(w.sessions.started[-1].brief) == ["origin/develop"]


async def test_a_session_may_be_starting_only_until_its_run_links_it():
    """A call of a session waits for its link while a run starts or resumes; a run that works on without its link never
    gets it back, so nothing waits for it."""
    w = await setup(task(stage="ready"))
    seen = []
    start, link = w.sessions.start, w.tasks.link_agent

    async def starting(spec):
        seen.append(await w.service.may_be_starting(WEB.id, "ses_any"))
        return await start(spec)

    async def linking(task_id, session_id, *rest):
        # The run knows its session already: another one is not it.
        seen.append(await w.service.may_be_starting(WEB.id, session_id))
        seen.append(await w.service.may_be_starting(WEB.id, "ses_any"))
        return await link(task_id, session_id, *rest)

    w.sessions.start, w.tasks.link_agent = starting, linking
    await built(w)

    assert seen == [True, True, False]
    build = phase_of(w, "build")
    assert build.live and build.session_id
    assert not await w.service.may_be_starting(WEB.id, build.session_id)


# Whether a run's session cloned a repository


@pytest.mark.parametrize("repository", [True, False], ids=["a repository", "none"])
async def test_a_run_records_whether_its_session_cloned_a_repository(repository):
    w = await setup(task(stage="in_progress"))
    w.sessions.repository = repository
    at_the_call: list[bool | None] = []
    start = w.sessions.start

    async def called(spec):
        at_the_call.append((await w.runs.get(spec.run_id)).cloned)
        return await start(spec)

    w.sessions.start = called

    run = await started(w)

    assert (at_the_call, run.cloned) == ([repository], repository)


async def test_a_refused_start_cloned_nothing_and_one_that_cut_a_branch_did():
    for error, expected in (
        ("This engine runs 4 live agents already", False),
        (SessionFailed("setup failed", base="develop"), True),
    ):
        w = await setup(task(stage="in_progress", target="develop"))
        w.sessions.fail("start", error)

        assert (await started(w)).cloned is expected


async def test_a_start_with_no_answer_may_have_cloned():
    w = await setup(task(stage="in_progress"))
    w.sessions.fail("start", TimeoutError("no answer"))

    assert (await started(w)).cloned is True
