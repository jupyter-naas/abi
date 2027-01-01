import asyncio
import contextlib
import dataclasses
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.builds import has_landed
from naas_abi_core.services.work.runs.domain.landing import (
    DISCARD_BROKE,
    LAND_BROKE,
    LINKED_AFTER_MOVE,
    NAMED_MEANWHILE,
    NO_HEAD_KEPT,
    NO_PERSON_LIFTED,
    NOTHING_LANDED,
    SAVED_ELSEWHERE,
    LandingService,
    family_work,
    held_lifted,
    nothing_landed,
)
from naas_abi_core.services.work.runs.domain.models import (
    CLEAR,
    NO_REPOSITORY,
    Caller,
    Cleared,
    DiscardResult,
    DiscardSpec,
    ForgeInfo,
    GitRefused,
    LandingChanged,
    LandingFailed,
    LandingStatus,
    LandResult,
    LandSpec,
    MovedIn,
    NoteInfo,
    NotPushed,
    Origin,
    Phase,
    ProjectInfo,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SandboxUnreachable,
    SecretFound,
    TaskChanged,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
T1 = datetime(2026, 10, 12, 9, 1, tzinfo=UTC)
WEB = ProjectInfo(10, "web", "acme", (), workspace_id="acme")
STANDARD, SUBTASKS = seeded()
BRANCH = "work/12-fix-login"
BUILD = Run(
    "b1",
    12,
    10,
    Role.BUILDS,
    AgentPreset("claude"),
    RunStatus.STOPPED,
    T0,
    "in_progress",
    "build",
    branch=BRANCH,
    base="main",
    session_id="5b1c0a4e-1111-4222-8333-944445555666",
)


def stored(id, task_id, phase, preset, status, started_at, **fields) -> Run:
    """A session of Standard's agent named after `phase`, for its column."""
    agent = STANDARD.agent(phase.value)
    assert agent is not None
    column = STANDARD.column_of(agent.id)
    assert column is not None
    return Run(
        id,
        task_id,
        10,
        agent.role,
        preset,
        status,
        started_at,
        column.id,
        agent.id,
        **fields,
    )


async def stop(w, run: Run) -> None:
    """The session stopped: saved over the stored one, at its version."""
    current = await w.runs.get(run.id)
    await w.runs.save(dataclasses.replace(current, status=RunStatus.STOPPED))


async def put(w, landing: TaskLanding) -> TaskLanding:
    """Saves the task's landing over the stored one, at its version."""
    current = await w.landings.get(landing.task_id)
    return await w.landings.save(
        dataclasses.replace(landing, version=current.version if current else 0)
    )


class Tasks:
    def __init__(self, stage="done", target=None, lands=True):
        self.task_info = TaskInfo(
            12, 10, "Fix login", "", (), {}, stage=stage, target=target, lands=lands, workflow=STANDARD
        )  # fmt: skip
        self.written: list[str] = []
        self.sent_back = 0
        self.refusals = 0
        self.archive_on_land = False  # you archive the task while its branch lands
        self.landed: list[int] = []
        self.parent: TaskInfo | None = (
            None  # task 12's parent, task 31, once it is a subtask
        )
        self.others: list[TaskInfo] = []  # the project's other tasks on the board
        # The newest move of task 12 into its column: when, and the person who made it.
        self.moved: MovedIn | None = None

    async def moved_in(self, task_id):
        if task_id != 12:
            raise LookupError(task_id)
        return self.moved

    async def project_ids(self):
        return [10]

    async def tasks_in(self, project_id):
        on_board = [] if self.task_info.archived else [self.task_info]
        return [*on_board, *self.others]

    async def archived_in(self, project_id):
        return [self.task_info] if self.task_info.archived else []

    async def landing_refused(self, task_id):
        if task_id != 12:
            raise LookupError(task_id)
        self.refusals += 1

    async def task_landed(self, task_id):
        if task_id != 12:
            raise LookupError(task_id)
        self.refusals = 0
        self.landed.append(task_id)

    def choose_landing(self, lands):
        self.task_info = dataclasses.replace(self.task_info, lands=lands)

    def move(self, stage):
        self.task_info = dataclasses.replace(self.task_info, stage=stage)

    async def task(self, task_id):
        if task_id == 31 and self.parent is not None:
            return self.parent
        if task_id != 12:
            raise LookupError(task_id)
        if self.parent is not None:
            return dataclasses.replace(
                self.task_info,
                target=self.parent.target,
                base=self.parent.base or self.task_info.base,
            )
        return self.task_info

    def landing(self):
        if self.archive_on_land:
            self.task_info = dataclasses.replace(self.task_info, archived=True)

    async def add_note(self, task_id, body):
        if self.task_info.archived:
            raise LookupError(
                "archived"
            )  # as the board's adapter answers for an archived task
        self.written.append(body)

    async def send_back(self, task_id, column):
        if self.task_info.archived:
            raise LookupError("archived")
        self.sent_back += 1
        self.task_info = dataclasses.replace(self.task_info, stage=column)

    async def notes(self, task_id):
        return [NoteInfo("work", body, T0) for body in self.written]


class Projects:
    async def project(self, project_id):
        return WEB


class Lander:
    """Git in the task's sandbox, as landing sees it: it lands what it is asked to, or answers with a conflict or a
    failure (a string: git refused it)."""

    def __init__(self, conflicts=(), fail=None, found=(), landed=None, discarded=None):
        self.conflicts, self.fail, self.found = conflicts, fail, tuple(found)
        self.landed, self.discarded = (
            landed,
            discarded,
        )  # what it answers instead of a plain landing, or discard
        self.lands: list[LandSpec] = []
        self.discards: list[DiscardSpec] = []
        self.gate: asyncio.Event | None = None
        self.tasks: Tasks | None = (
            None  # told when it lands, to archive the task meanwhile
        )

    async def head(self, repository, branch):
        return None

    async def land(self, spec):
        self.lands.append(spec)
        if self.tasks:
            self.tasks.landing()
        if self.gate:
            await self.gate.wait()
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            raise GitRefused(self.fail)
        if self.found:
            return LandResult(spec.base or "main", secrets_found=self.found)
        if self.conflicts:
            return LandResult(spec.base or "main", conflicts=self.conflicts)
        return self.landed or LandResult(
            spec.base or "main", "1a2b3c4d5e6f", "origin/main", onto="0dd5"
        )

    async def discard(self, spec):
        self.discards.append(spec)
        if self.gate:
            await self.gate.wait()
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            raise GitRefused(self.fail)
        return self.discarded or DiscardResult()


# The pull request a landing on the forge opens: the task's title, and its body.
PULL = {"title": "Fix login", "body": "Task #12"}


async def setup(
    *runs,
    stage="done",
    lander=None,
    stop_wait=1.0,
    projects=None,
    target=None,
    lands=True,
    acting=None,
    clearance=None,
):
    lander = lander or Lander()
    repository = InMemoryRunRepository()
    for run in runs or (BUILD,):
        await repository.save(run)
    tasks = Tasks(stage, target, lands)
    lander.tasks = tasks
    landings = InMemoryLandingRepository()
    service = LandingService(
        tasks, projects or Projects(), lander, repository, landings, clock=lambda: T0, stop_wait=stop_wait, poll=0.001,
        acting=acting, clearance=clearance, held_every=0.001,
    )  # fmt: skip
    heard = SimpleNamespace(starts=[], failures=[], landed=[])
    service.on_start(heard.starts.append)
    service.on_failure(heard.failures.append)
    service.on_landed(heard.landed.append)
    return SimpleNamespace(
        service=service, tasks=tasks, lander=lander, runs=repository, landings=landings, heard=heard
    )  # fmt: skip


async def entered_done(w):
    w.service.task_moved(12, "done", "security")
    await w.service.settled()
    return await w.landings.get(12)


async def test_moving_a_task_to_done_lands_its_branch_onto_its_base():
    w = await setup()

    landed = await entered_done(w)

    assert w.lander.lands == [LandSpec(12, 10, "work/12-fix-login", "main", **PULL)]
    assert landed == TaskLanding(
        12,
        10,
        LandingStatus.LANDED,
        "work/12-fix-login",
        T0,
        "main",
        "1a2b3c4d5e6f",
        "origin/main",
        ended_at=T0,
        onto="0dd5",
    )
    assert w.heard.landed == w.tasks.landed == [12]


async def test_a_branch_with_nothing_to_land_lands_as_nothing_to_land_with_one_note():
    # The rebase, fast-forward and push did nothing, so the base's head is both where it landed onto and what.
    w = await setup(
        lander=Lander(landed=LandResult("main", "0dd5", "origin/main", onto="0dd5"))
    )

    landed = await entered_done(w)

    assert (landed.status, landed.commit, landed.onto, landed.error) == (
        LandingStatus.LANDED,
        "0dd5",
        "0dd5",
        None,
    )
    assert nothing_landed(landed)
    assert w.tasks.written == [
        (
            "Nothing to land: `work/12-fix-login` had no commits ahead of `main`, so the work service finished it without "
            "landing; its checkout and branch are gone."
        )
    ]
    assert w.heard.landed == w.tasks.landed == [12] and w.heard.failures == []


async def test_nothing_to_land_on_a_branch_left_unpushed_says_so_in_its_note():
    unpushed = "The project has no remote to push 125-fix-login to."
    w = await setup(
        lander=Lander(
            landed=LandResult("125-fix-login", "0dd5", onto="0dd5", unpushed=unpushed)
        ),
        target="125-fix-login",
    )

    landed = await entered_done(w)

    assert nothing_landed(landed) and landed.branch_note == unpushed
    assert w.tasks.written == [
        (
            "Nothing to land: `work/12-fix-login` had no commits ahead of `125-fix-login`, so the work service finished it "
            f"without landing; its checkout and branch are gone. {unpushed}"
        )
    ]


async def test_nothing_to_land_on_the_remote_branch_ends_as_nothing_to_land_with_one_note():
    """A base that tracks a remote branch lands there first. An empty branch pushes nothing and is landed onto the
    remote branch's head, as on the local base, with one note, even when git also says the checkout couldn't go."""
    left = "The work service couldn't remove the task's checkout and branch: busy."
    w = await setup(
        lander=Lander(
            landed=LandResult(
                "main", "0dd5", "origin/main", onto="0dd5", note=left, against=None
            )
        )
    )

    landed = await entered_done(w)

    assert (landed.status, landed.commit, landed.onto, landed.pushed_to) == (
        LandingStatus.LANDED,
        "0dd5",
        "0dd5",
        "origin/main",
    )
    assert nothing_landed(landed) and landed.branch_note == left
    assert w.tasks.written == [
        (
            "Nothing to land: `work/12-fix-login` had no commits ahead of `main`, so the work service finished it without "
            f"landing. {left}"
        )
    ]
    assert w.heard.landed == w.tasks.landed == [12] and w.heard.failures == []


async def test_a_branch_that_landed_work_or_a_landing_without_its_onto_gets_no_note():
    w = await setup()
    unknown = await setup(
        lander=Lander(landed=LandResult("main", "0dd5", "origin/main"))
    )

    assert not nothing_landed(await entered_done(w))
    assert not nothing_landed(await entered_done(unknown))
    assert w.tasks.written == unknown.tasks.written == []


async def test_a_retry_after_a_rejected_push_that_lands_the_work_is_no_nothing_to_land():
    # The first try fast-forwarded main, then the remote rejected the push. The retry moves nothing here and pushes
    # the work: it reports where that work starts, so the landing keeps its commit and gets no note.
    w = await setup(
        lander=Lander(fail="origin/main rejected the push (pre-receive hook declined).")
    )
    failed = await entered_done(w)
    assert failed.status is LandingStatus.FAILED and failed.git_refused
    w.lander.fail = None
    w.lander.landed = LandResult(
        "main", "1a2b3c4d5e6f", "origin/main", onto="5747a0b1c2d3"
    )

    await w.service.land(12)
    await w.service.settled()
    landed = await w.landings.get(12)

    assert (landed.status, landed.commit, landed.onto) == (
        LandingStatus.LANDED,
        "1a2b3c4d5e6f",
        "5747a0b1c2d3",
    )
    assert not nothing_landed(landed) and w.tasks.written == []


def test_nothing_landed_is_a_landed_landing_whose_head_did_not_move():
    landed = TaskLanding(
        12, 10, LandingStatus.LANDED, "b", T0, "main", "0dd5", onto="0dd5"
    )

    assert nothing_landed(landed)
    assert not nothing_landed(dataclasses.replace(landed, commit="c0ffee"))
    assert not nothing_landed(dataclasses.replace(landed, onto=None, commit=None))
    assert not nothing_landed(dataclasses.replace(landed, status=LandingStatus.FAILED))
    assert not nothing_landed(None)


async def test_only_a_landing_that_landed_is_heard_as_landed():
    w = await setup(lander=Lander(conflicts=("app.py",)))
    await entered_done(w)
    failing = await setup(lander=Lander(fail="push rejected"))
    await entered_done(failing)

    assert (w.heard.landed, failing.heard.landed) == ([], [])


async def test_a_build_with_no_recorded_base_lands_onto_the_project_s_checked_out_branch():
    # Cut, as its agent session started, but the base it was cut from wasn't recorded: git lands it on what the
    # project's checkout has checked out.
    w = await setup(dataclasses.replace(BUILD, base=None, cloned=True))

    landed = await entered_done(w)

    assert (w.lander.lands[0].base, landed.base) == (None, "main")


async def test_a_landing_shows_while_it_lands():
    w = await setup()
    w.lander.gate = asyncio.Event()
    heard = []
    w.service.on_change(lambda: heard.append(1))

    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.01)
    assert (await w.landings.get(12)).status is LandingStatus.LANDING

    w.lander.gate.set()
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED and len(heard) == 2


async def test_a_conflict_sends_the_task_back_with_a_note_naming_the_files():
    w = await setup(lander=Lander(conflicts=("app.py", "src/login.py")))

    landing = await entered_done(w)

    assert (landing.status, landing.conflicts, landing.commit) == (
        LandingStatus.CONFLICT,
        ("app.py", "src/login.py"),
        None,
    )
    [note] = w.tasks.written
    assert "`app.py`" in note and "`src/login.py`" in note and "git rebase main" in note
    assert "task.move review" in note
    assert w.tasks.sent_back == 1


async def test_other_failures_keep_the_task_in_done_with_the_reason_and_a_retry_lands_it():
    reason = "The project's checkout is on spike, not main: check out main there, then Retry."
    w = await setup(lander=Lander(fail=reason))

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (LandingStatus.FAILED, reason)
    assert w.tasks.sent_back == 0
    w.lander.fail = None

    retrying = await w.service.land(12)
    assert retrying.status is LandingStatus.LANDING
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_git_refusing_a_landing_is_counted_on_the_task_and_heard():
    w = await setup(
        lander=Lander(fail="origin/main rejected the push of main (fetch first).")
    )

    failed = await entered_done(w)

    assert (failed.status, failed.git_refused) == (LandingStatus.FAILED, True)
    assert (w.tasks.refusals, w.heard.failures) == (1, [failed])
    await w.service.land(12)
    await w.service.settled()
    assert w.tasks.refusals == 2 and len(w.heard.failures) == 2


async def test_each_landing_is_heard_before_it_waits_for_the_task_s_agent_sessions():
    lander = stored(
        "l1", 12, Phase.LANDING, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-landing"
    )  # fmt: skip
    w = await setup(
        BUILD,
        lander,
        lander=Lander(
            fail="The task's checkout has changes that aren't committed: out.txt."
        ),
    )

    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.01)
    assert (w.heard.starts, w.lander.lands) == (
        [12],
        [],
    )  # its landing agent is asked to leave
    await stop(w, lander)
    await w.service.settled()
    await w.service.land(12)
    await w.service.settled()

    assert (w.heard.starts, len(w.lander.lands)) == ([12, 12], 2)


# git may still be landing it, a slow pre-push hook say: a Retry once it's done finds it landed.
NO_ANSWER = (
    "The task's sandbox did not answer. A slow git hook may keep it landing a while: Retry once it's done, and a "
    "landing that went through counts as landed."
)


@pytest.mark.parametrize(
    ("lander", "stop_wait", "agent", "reason"),
    [
        (Lander(fail=SandboxUnreachable("no answer")), 1.0, False, NO_ANSWER),
        (
            None,
            0.02,
            True,
            "An agent session still works in its sandbox (y-session): stop it, then Retry.",
        ),
        (
            Lander(fail=LandingFailed("The task's checkout is gone.")),
            1.0,
            False,
            "The task's checkout is gone.",
        ),
        (
            Lander(fail=LandingFailed("Unexpected failure: Too many open files")),
            1.0,
            False,
            "Unexpected failure: Too many open files",
        ),
        (
            Lander(fail=RuntimeError("the adapter broke")),
            1.0,
            False,
            LAND_BROKE,
        ),
    ],
    ids=["no-answer", "agent-left", "checkout-gone", "git-crashed", "adapter-broke"],
)
async def test_failures_that_need_a_retry_are_not_git_s_and_are_not_counted(
    lander, stop_wait, agent, reason
):
    yours = stored(
        "y1", 12, Phase.BUILD, AgentPreset("codex"), RunStatus.RUNNING, T0, session_id="y-session", origin=Origin.LINKED
    )  # fmt: skip
    w = await setup(
        *((BUILD, yours) if agent else ()), lander=lander, stop_wait=stop_wait
    )

    failed = await entered_done(w)

    assert (failed.status, failed.error, failed.git_refused, w.tasks.refusals) == (
        LandingStatus.FAILED,
        reason,
        False,
        0,
    )
    assert w.heard.failures == [failed]


async def test_a_task_that_lands_is_no_longer_held_for_the_refusals_before():
    w = await setup(
        lander=Lander(fail="origin/main rejected the push of main (fetch first).")
    )
    await entered_done(w)
    await w.service.land(12)
    await w.service.settled()
    assert w.tasks.refusals == 2
    w.lander.fail = None

    await w.service.land(12)
    await w.service.settled()

    assert ((await w.landings.get(12)).status, w.tasks.refusals) == (
        LandingStatus.LANDED,
        0,
    )


async def test_a_coordinators_retry_refuses_a_held_task_and_your_retry_lands_it():
    w = await setup(
        lander=Lander(fail="origin/main rejected the push of main (fetch first).")
    )
    await entered_done(w)
    w.lander.fail = None
    held = (
        "Landing failed 3 times. The work service stopped starting agents on it: read why it failed and the notes, "
        "then Retry."
    )
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, held=held)

    with pytest.raises(RunRefused) as refused:
        await w.service.land(12, allow_held=False)

    assert str(refused.value) == f"#12 is held, a hold only the owner lifts: {held}"
    assert (await w.landings.get(12)).status is LandingStatus.FAILED
    assert w.lander.lands == [w.lander.lands[0]]
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_coordinators_retry_of_a_task_that_isnt_held_lands_it_and_its_failure_counts():
    w = await setup(
        lander=Lander(fail="origin/main rejected the push of main (fetch first).")
    )
    await entered_done(w)

    await w.service.land(12, allow_held=False)
    await w.service.settled()

    assert ((await w.landings.get(12)).status, w.tasks.refusals) == (
        LandingStatus.FAILED,
        2,
    )
    w.lander.fail = None
    await w.service.land(12, allow_held=False)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_conflict_or_a_landing_is_not_a_failure():
    landed = await setup()
    conflict = await setup(lander=Lander(conflicts=("app.py",)))

    await entered_done(landed)
    await entered_done(conflict)

    assert (
        landed.heard.failures,
        conflict.heard.failures,
        conflict.tasks.refusals,
    ) == (
        [],
        [],
        0,
    )


async def test_shared_checkout_builds_and_tasks_the_work_service_never_built_have_nothing_to_land():
    shared = await setup(dataclasses.replace(BUILD, branch=None, base=None))
    never = await setup(
        dataclasses.replace(
            BUILD, role=Role.PLANS, column="scoping", agent="scoping", branch=None
        )
    )

    assert (await entered_done(shared), shared.lander.lands) == (None, [])
    assert (await entered_done(never), never.lander.lands) == (None, [])
    for w in (shared, never):
        with pytest.raises(
            RunRefused,
            match="Nothing to land: the work service never built this task on a branch of its own.",
        ):
            await w.service.land(12)


async def test_landing_waits_for_the_task_s_agent_sessions_to_stop():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer)

    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.02)
    assert w.lander.lands == []
    await stop(w, reviewer)
    await w.service.settled()

    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_validating_from_qa_lands_once_the_qa_helper_has_stopped():
    """Moving a task from QA to Done is your validation. Its QA helper stops as the task leaves QA; landing waits for
    it, whatever it ran there."""
    helper = stored(
        "q1", 12, Phase.QA, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-qa"
    )  # fmt: skip
    w = await setup(BUILD, helper)

    w.service.task_moved(12, "done", "qa")
    await asyncio.sleep(0.02)
    assert w.lander.lands == []
    await stop(w, helper)
    await w.service.settled()

    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_an_agent_session_still_live_fails_the_landing_once_the_wait_is_over():
    yours = stored(
        "y1", 12, Phase.BUILD, AgentPreset("codex"), RunStatus.RUNNING, T0, session_id="y-session", origin=Origin.LINKED
    )  # fmt: skip
    w = await setup(BUILD, yours, stop_wait=0.02)

    failed = await entered_done(w)

    assert (failed.status, failed.error, w.lander.lands) == (
        LandingStatus.FAILED,
        "An agent session still works in its sandbox (y-session): stop it, then Retry.",
        [],
    )


async def test_a_run_whose_card_was_not_saved_does_not_hold_landing_back():
    """The rule for readers: a run written with a move that stopped before its card isn't a session of the task."""
    orphan = stored(
        "o1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-orphan", op="op-1",
        task_version=4, real=False,
    )  # fmt: skip
    w = await setup(BUILD, orphan, stop_wait=0.02)

    assert (await entered_done(w)).status is LandingStatus.LANDED


async def test_an_agent_you_linked_may_not_land_the_task_since_landing_would_wait_for_it():
    yours = stored(
        "y1", 12, Phase.LANDING, AgentPreset("codex"), RunStatus.RUNNING, T0, session_id="y-session",
        origin=Origin.LINKED,
    )  # fmt: skip
    w = await setup(BUILD, yours)
    failed = await w.landings.save(
        TaskLanding(
            12, 10, LandingStatus.FAILED, BRANCH, T0, "main", error="x", git_refused=True
        )
    )  # fmt: skip

    with pytest.raises(
        RunRefused,
        match=r"^Only a landing agent the work service started can land the task: .* Ask for a Retry instead\.$",
    ):
        await w.service.land(12, by="y-session")
    assert (await w.landings.get(12), w.heard.starts) == (failed, [])

    await stop(w, yours)
    assert (
        await w.service.land(12, by="y-session")
    ).status is LandingStatus.LANDING  # it stopped
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_retries_are_refused_while_landing_once_landed_or_outside_done():
    w = await setup()
    w.lander.gate = asyncio.Event()
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.01)

    with pytest.raises(RunRefused, match="It is landing already."):
        await w.service.land(12)
    w.lander.gate.set()
    await w.service.settled()
    with pytest.raises(RunRefused, match="It has landed already."):
        await w.service.land(12)
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, stage="security")
    with pytest.raises(RunRefused, match="Move the task to Done to land it."):
        await w.service.land(12)
    with pytest.raises(LookupError):
        await w.service.land(99)


async def test_a_task_back_in_done_after_a_conflict_lands_again():
    w = await setup(lander=Lander(conflicts=("app.py",)))
    await entered_done(w)
    w.lander.conflicts = ()
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, stage="done")

    assert (await entered_done(w)).status is LandingStatus.LANDED


async def test_a_landing_cut_short_by_a_restart_has_failed():
    w = await setup()
    await w.landings.save(
        TaskLanding(12, 10, LandingStatus.LANDING, "work/12-fix-login", T0)
    )

    await w.service.adopt()

    landing = await w.landings.get(12)
    assert (landing.status, landing.error, landing.git_refused) == (
        LandingStatus.FAILED,
        "The work service restarted while it was landing: Retry.",
        False,
    )


async def test_a_deleted_task_s_landing_is_forgotten():
    w = await setup()
    await entered_done(w)

    w.service.task_deleted(12)
    await w.service.settled()

    assert await w.landings.of_project(10) == []


async def test_a_task_s_landing_and_whether_it_had_anything_to_land():
    built = await setup()
    shared = await setup(dataclasses.replace(BUILD, branch=None))

    assert (
        await built.service.landing(12),
        await built.service.nothing_to_land(12),
    ) == (
        None,
        False,
    )
    assert await shared.service.nothing_to_land(12)
    landed = await entered_done(built)
    assert await built.service.landing(12) == landed


async def test_an_archived_task_is_not_landed_again():
    w = await setup()
    await w.landings.save(
        TaskLanding(
            12, 10, LandingStatus.FAILED, "work/12-fix-login", T0, error="push rejected"
        )
    )
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, archived=True)

    with pytest.raises(RunRefused, match="archived: unarchive it first"):
        await w.service.land(12)
    assert w.lander.lands == []


class SlowProjects(Projects):
    """A project that answers only once let go: the landing is about to start, not recorded yet."""

    def __init__(self):
        self.gate = asyncio.Event()

    async def project(self, project_id):
        await self.gate.wait()
        return WEB


async def test_a_landing_is_starting_from_the_move_to_done_until_it_is_recorded():
    projects = SlowProjects()
    w = await setup(projects=projects)
    assert not w.service.landing_starting(12)

    w.service.task_moved(12, "done", "security")

    assert w.service.landing_starting(
        12
    )  # at once, before its landing even looks at the task
    await asyncio.sleep(0.01)
    assert (w.service.landing_starting(12), await w.landings.get(12)) == (True, None)
    projects.gate.set()
    await w.service.settled()
    assert not w.service.landing_starting(12)
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_nothing_is_starting_once_it_turns_out_there_is_nothing_to_land():
    w = await setup(dataclasses.replace(BUILD, branch=None, base=None))

    w.service.task_moved(12, "done", "security")
    await w.service.settled()

    assert not w.service.landing_starting(12)


async def test_a_task_archived_before_its_landing_looked_at_it_lands_nothing_and_fails_nothing():
    w = await setup()
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, archived=True)

    landed = await entered_done(w)

    assert (landed, w.lander.lands) == (None, [])


async def test_a_conflict_on_a_task_archived_meanwhile_keeps_it_where_it_is_with_the_conflict():
    w = await setup(lander=Lander(conflicts=("app.py",)))
    w.tasks.archive_on_land = True

    landed = await entered_done(w)

    assert (landed.status, w.tasks.written, w.tasks.sent_back) == (
        LandingStatus.CONFLICT,
        [],
        0,
    )
    assert landed.conflicts == ("app.py",)
    assert "archived meanwhile" in landed.error and "`app.py`" in landed.error


@pytest.mark.parametrize(
    ("stage", "status", "built", "landed"),
    [
        ("done", LandingStatus.LANDED, True, True),
        ("done", LandingStatus.LANDING, True, False),
        ("done", LandingStatus.FAILED, True, False),
        ("done", None, True, False),  # it just entered Done
        ("done", None, False, True),  # nothing to land
        ("review", LandingStatus.LANDED, True, False),  # it left Done since
        ("ready", None, False, False),
    ],
)
def test_a_task_has_landed_in_done_once_its_branch_landed_or_with_nothing_to_land(
    stage, status, built, landed
):
    landing = TaskLanding(12, 10, status, "work/12-fix-login", T0) if status else None

    assert has_landed(stage, landing, [BUILD] if built else [], "done") is landed


def test_a_task_has_landed_in_its_workflow_s_landing_column():
    landing = TaskLanding(12, 10, LandingStatus.LANDED, "work/12-fix-login", T0)

    assert [
        has_landed(stage, landing, [BUILD], lands)
        for stage, lands in (("ship", "ship"), ("done", "ship"), ("done", None))
    ] == [True, False, False]


async def test_after_a_restart_tasks_that_landed_before_say_so():
    w = await setup()
    await w.landings.save(
        TaskLanding(
            12,
            10,
            LandingStatus.LANDED,
            BRANCH,
            T0,
            "main",
            "1a2b3c",
            ended_at=T0,
        )
    )
    await w.landings.save(
        TaskLanding(
            99,
            10,
            LandingStatus.LANDED,
            "work/99-gone",
            T0,
            "main",
            "4d5e6f",
            ended_at=T0,
        )
    )

    await w.service.adopt()

    assert w.tasks.landed == [12]  # a task deleted since is left alone
    # One that knows already isn't told again on the next start.
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, landed=True)
    await w.service.adopt()
    assert w.tasks.landed == [12]


async def test_after_a_restart_an_archived_task_that_landed_before_says_so_too():
    w = await setup()
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, archived=True)
    await w.landings.save(
        TaskLanding(
            12,
            10,
            LandingStatus.LANDED,
            BRANCH,
            T0,
            "main",
            "1a2b3c",
            ended_at=T0,
        )
    )

    await w.service.adopt()

    assert w.tasks.landed == [12]


async def test_a_restart_reads_landings_project_by_project():
    w = await setup()
    await w.landings.save(
        TaskLanding(12, 10, LandingStatus.LANDING, BRANCH, T0, "main")
    )
    await w.landings.save(
        TaskLanding(40, 11, LandingStatus.LANDING, "work/40-other", T0, "main")
    )

    await w.service.adopt()

    assert (await w.landings.get(12)).status is LandingStatus.FAILED
    # Project 11 isn't on this board: its landing is another board's to settle.
    assert (await w.landings.get(40)).status is LandingStatus.LANDING


# Landing on a chosen branch


async def test_a_task_on_a_chosen_branch_lands_onto_the_base_its_build_was_cut_from():
    w = await setup(
        dataclasses.replace(BUILD, base="release-2.3"), target="origin/release-2.3"
    )

    landed = await entered_done(w)

    assert (w.lander.lands[0].base, landed.base, landed.status) == (
        "release-2.3",
        "release-2.3",
        LandingStatus.LANDED,
    )


# Landing off


async def test_a_task_with_landing_off_enters_done_without_landing_and_keeps_its_work():
    w = await setup(lands=False)

    kept = await entered_done(w)

    assert kept == TaskLanding(
        12, 10, LandingStatus.NOT_LANDED, BRANCH, T0, "main", ended_at=T0
    )
    assert (w.lander.lands, w.lander.discards, w.heard.starts, w.heard.failures) == (
        [],
        [],
        [],
        [],
    )


async def test_retry_and_task_land_are_refused_while_landing_is_off():
    w = await setup(lands=False)
    await entered_done(w)

    for by in (None, "s-landing"):
        with pytest.raises(RunRefused, match="^Landing is off for this task.$"):
            await w.service.land(12, by=by)
    assert w.lander.lands == []


async def test_turning_landing_off_in_done_keeps_a_failed_landing_s_work_and_back_on_lands_nothing_by_itself():
    w = await setup(
        lander=Lander(fail="origin/main rejected the push of main (fetch first).")
    )
    await entered_done(w)

    w.tasks.choose_landing(False)
    w.service.landing_chosen(12, False)
    await w.service.settled()
    kept = await w.landings.get(12)
    assert (kept.status, kept.error) == (LandingStatus.NOT_LANDED, None)

    w.tasks.choose_landing(True)
    w.service.landing_chosen(12, True)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.NOT_LANDED
    assert len(w.lander.lands) == 1

    # Land, as a Retry does.
    w.lander.fail = None
    assert (await w.service.land(12)).status is LandingStatus.LANDING
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_turning_landing_off_while_it_waits_for_the_agent_sessions_lands_nothing():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.01)

    w.tasks.choose_landing(False)
    w.service.landing_chosen(12, False)
    await stop(w, reviewer)
    await w.service.settled()

    assert ((await w.landings.get(12)).status, w.lander.lands) == (
        LandingStatus.NOT_LANDED,
        [],
    )


async def test_moving_the_task_out_of_done_ends_a_landing_waiting_for_its_agent_sessions():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.01)

    w.tasks.move("in_progress")
    w.service.task_moved(12, "in_progress", "done")
    await w.service.settled()  # without waiting for the agent

    ended = await w.landings.get(12)
    assert (ended.status, ended.error, w.lander.lands) == (
        LandingStatus.FAILED,
        "It left Done before it landed: nothing landed.",
        [],
    )
    assert w.heard.failures == [ended]


async def test_a_task_back_in_done_while_git_lands_it_leaves_that_landing_alone():
    w = await setup()
    w.lander.gate = asyncio.Event()
    w.service.task_moved(12, "done", "security")
    while not w.lander.lands:
        await asyncio.sleep(0.001)
    landing = await w.landings.get(12)

    w.tasks.move("in_progress")
    w.service.task_moved(12, "in_progress", "done")
    w.tasks.move("done")
    w.service.task_moved(12, "done", "in_progress")
    await asyncio.sleep(0.01)
    assert (
        await w.landings.get(12) == landing
    )  # not failed with "It is landing already."
    w.lander.gate.set()
    await w.service.settled()

    assert (
        (await w.landings.get(12)).status,
        len(w.lander.lands),
        w.heard.failures,
    ) == (LandingStatus.LANDED, 1, [])


@pytest.mark.parametrize("discarding", [False, True])
async def test_a_wait_for_the_agent_sessions_that_runs_out_once_the_task_left_done_ends_nothing_twice(
    discarding,
):
    w = await setup(lands=not discarding)

    async def left_then_ran_out(build, landing, again):
        # The task leaves Done just as the wait for its agents runs out.
        w.tasks.move("in_progress")
        await w.service._left_done(12, "Done")
        return f"An agent session still works in its sandbox (s-security): stop it, then {again}."

    w.service._agents_left = left_then_ran_out
    if discarding:
        await w.landings.save(
            TaskLanding(
                12, 10, LandingStatus.NOT_LANDED, BRANCH, T0, "main", ended_at=T0
            )
        )
        await w.service.discard(12)
    else:
        w.service.task_moved(12, "done", "security")
    await w.service.settled()

    ended = await w.landings.get(12)
    assert ended.error == (
        "It left Done before its work was discarded: nothing was deleted."
        if discarding
        else "It left Done before it landed: nothing landed."
    )
    # Ended once: a landing agent starts for each failure heard.
    assert w.heard.failures == ([] if discarding else [ended])
    assert (w.lander.lands, w.lander.discards) == ([], [])


async def test_a_build_starting_holds_landing_back():
    starting = stored(
        "b2", 12, Phase.BUILD, AgentPreset("claude"), RunStatus.STARTING, T1, branch=BRANCH
    )  # fmt: skip
    w = await setup(BUILD, starting, stop_wait=0.02)

    failed = await entered_done(w)

    assert (failed.status, failed.error, w.lander.lands) == (
        LandingStatus.FAILED,
        "Its build is starting in its sandbox: stop it once it runs, then Retry.",
        [],
    )


async def test_turning_landing_off_outside_done_or_once_landed_records_nothing():
    w = await setup(stage="review")
    w.tasks.choose_landing(False)
    w.service.landing_chosen(12, False)
    await w.service.settled()
    assert await w.landings.get(12) is None

    landed = await setup()
    await entered_done(landed)
    landed.tasks.choose_landing(False)
    landed.service.landing_chosen(12, False)
    await landed.service.settled()
    assert (await landed.landings.get(12)).status is LandingStatus.LANDED


# Discarding

KEPT = TaskLanding(12, 10, LandingStatus.NOT_LANDED, BRANCH, T0, "main", ended_at=T0)


async def test_discard_throws_the_checkout_and_the_branch_away_once_the_agent_sessions_stopped():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer, lands=False)
    await w.landings.save(KEPT)

    discarding = await w.service.discard(12)
    assert discarding.status is LandingStatus.DISCARDING
    await asyncio.sleep(0.01)
    assert w.lander.discards == []  # it waits for the agent session, as landing does
    await stop(w, reviewer)
    await w.service.settled()

    assert w.lander.discards == [DiscardSpec(12, 10, BRANCH)]
    assert await w.landings.get(12) == TaskLanding(
        12, 10, LandingStatus.DISCARDED, BRANCH, T0, "main", ended_at=T0
    )
    assert (w.heard.failures, w.tasks.refusals) == ([], 0)
    with pytest.raises(RunRefused, match="Its work is discarded already."):
        await w.service.discard(12)


async def test_turning_landing_back_on_while_a_discard_waits_for_the_agent_sessions_deletes_nothing():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer, lands=False)
    await w.landings.save(KEPT)
    await w.service.discard(12)
    await asyncio.sleep(0.01)

    w.tasks.choose_landing(True)
    w.service.landing_chosen(12, True)
    await stop(w, reviewer)
    await w.service.settled()

    kept = await w.landings.get(12)
    assert w.lander.discards == []
    assert (kept.status, kept.error) == (
        LandingStatus.NOT_LANDED,
        "Landing was turned back on before its work was discarded: nothing was deleted.",
    )


@pytest.mark.parametrize("heard", [True, False])
async def test_moving_the_task_out_of_done_ends_a_discard_waiting_for_its_agent_sessions(
    heard,
):
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer, lands=False)
    await w.landings.save(KEPT)
    await w.service.discard(12)
    await asyncio.sleep(0.01)

    w.tasks.move("in_progress")
    if heard:
        w.service.task_moved(12, "in_progress", "done")
    else:
        # The board moved it, but the discard hears of it only once the agents left: it looks again first.
        await stop(w, reviewer)
    await w.service.settled()

    kept = await w.landings.get(12)
    assert w.lander.discards == []
    assert (kept.status, kept.error) == (
        LandingStatus.NOT_LANDED,
        "It left Done before its work was discarded: nothing was deleted.",
    )


async def test_a_task_back_in_done_keeps_the_work_a_discard_was_waiting_to_delete():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(BUILD, reviewer, lands=False)
    await w.landings.save(KEPT)
    await w.service.discard(12)
    await asyncio.sleep(0.01)

    gate = asyncio.Event()
    left_done = w.service._left_done

    async def delayed_left(task_id, here):
        await gate.wait()
        await left_done(task_id, here)

    w.service._left_done = delayed_left
    w.tasks.move("in_progress")
    w.service.task_moved(12, "in_progress", "done")
    w.tasks.move("done")
    w.service.task_moved(12, "done", "in_progress")
    await stop(w, reviewer)
    await asyncio.sleep(
        0.02
    )  # the discard wakes before the move callback gets its turn
    gate.set()
    await w.service.settled()

    assert w.lander.discards == []
    assert (await w.landings.get(12)).status is LandingStatus.NOT_LANDED


async def test_a_build_starting_holds_a_discard_back():
    starting = stored(
        "b2", 12, Phase.BUILD, AgentPreset("claude"), RunStatus.STARTING, T1, branch=BRANCH
    )  # fmt: skip
    w = await setup(BUILD, starting, lands=False, stop_wait=0.02)
    await w.landings.save(KEPT)

    await w.service.discard(12)
    await w.service.settled()

    kept = await w.landings.get(12)
    assert w.lander.discards == []
    assert (kept.status, kept.error) == (
        LandingStatus.NOT_LANDED,
        "Its build is starting in its sandbox: stop it once it runs, then Discard again.",
    )


async def test_moving_the_task_out_of_done_while_git_deletes_the_work_lets_it_finish():
    w = await setup(lands=False)
    await w.landings.save(KEPT)
    w.lander.gate = asyncio.Event()
    await w.service.discard(12)
    while not w.lander.discards:
        await asyncio.sleep(0.001)

    w.tasks.move("in_progress")
    w.service.task_moved(12, "in_progress", "done")
    await asyncio.sleep(0.01)
    assert (await w.landings.get(12)).status is LandingStatus.DISCARDING
    w.lander.gate.set()
    await w.service.settled()

    assert (await w.landings.get(12)).status is LandingStatus.DISCARDED


@pytest.mark.parametrize(
    ("stage", "lands", "landing", "reason"),
    [
        ("review", False, None, "Move the task to Done to discard its work."),
        ("done", True, LandingStatus.FAILED, "Turn landing off to discard its work."),
        ("done", False, LandingStatus.LANDED, "It has landed already."),
    ],
)
async def test_discard_is_refused_with_the_reason(stage, lands, landing, reason):
    w = await setup(stage=stage, lands=lands)
    if landing:
        await w.landings.save(TaskLanding(12, 10, landing, BRANCH, T0, "main"))

    with pytest.raises(RunRefused, match=f"^{reason}$"):
        await w.service.discard(12)
    assert w.lander.discards == []


@pytest.mark.parametrize(
    ("fail", "error"),
    [
        (
            LandingFailed("The project's checkout is gone."),
            "Couldn't discard its work: The project's checkout is gone.",
        ),
        (
            SandboxUnreachable("no answer"),
            "The task's sandbox did not answer: Discard again once it does.",
        ),
        (RuntimeError("the adapter broke"), DISCARD_BROKE),
    ],
    ids=["git-failed", "no-answer", "adapter-broke"],
)
async def test_a_discard_that_fails_keeps_the_work_with_the_reason(fail, error):
    w = await setup(lands=False, lander=Lander(fail=fail))
    await entered_done(w)

    await w.service.discard(12)
    await w.service.settled()

    kept = await w.landings.get(12)
    assert (kept.status, kept.error) == (LandingStatus.NOT_LANDED, error)
    assert w.heard.failures == []


async def test_a_discard_cut_short_by_a_restart_keeps_the_work():
    w = await setup(lands=False)
    await w.landings.save(
        TaskLanding(12, 10, LandingStatus.DISCARDING, BRANCH, T0, "main")
    )

    await w.service.adopt()

    kept = await w.landings.get(12)
    assert (kept.status, kept.error) == (
        LandingStatus.NOT_LANDED,
        "The work service restarted while it discarded its work: Discard again.",
    )


async def test_a_task_rebuilt_after_its_work_was_discarded_lands_its_new_work():
    later = dataclasses.replace(
        BUILD, id="b2", started_at=datetime(2026, 10, 13, tzinfo=UTC)
    )
    w = await setup(BUILD, later)
    await w.landings.save(
        TaskLanding(12, 10, LandingStatus.DISCARDED, BRANCH, T0, "main", ended_at=T0)
    )

    assert (await entered_done(w)).status is LandingStatus.LANDED


async def test_a_build_started_while_git_deleted_the_work_lands_its_new_work():
    # Its sandbox cut the build a new checkout once the old one was gone.
    meanwhile = dataclasses.replace(BUILD, id="b2", started_at=T1)
    w = await setup(BUILD, meanwhile)
    deleted = TaskLanding(
        12, 10, LandingStatus.DISCARDED, BRANCH, T0, "main",
        ended_at=datetime(2026, 10, 12, 9, 5, tzinfo=UTC),
    )  # fmt: skip
    await w.landings.save(deleted)

    assert (await entered_done(w)).status is LandingStatus.LANDED


async def test_a_task_whose_work_was_discarded_has_nothing_to_land():
    w = await setup()
    await w.landings.save(
        TaskLanding(12, 10, LandingStatus.DISCARDED, BRANCH, T0, "main", ended_at=T0)
    )

    with pytest.raises(
        RunRefused, match="Its work was discarded: there is nothing left to land."
    ):
        await w.service.land(12)
    assert (await entered_done(w)).status is LandingStatus.DISCARDED


async def test_a_subtask_cut_from_another_branch_never_lands_or_starts_a_landing_agent():
    w = await setup(BUILD)
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, parent_id=31)
    w.tasks.parent = TaskInfo(
        31, 10, "Family", "", (), {}, base="release", workflow=STANDARD
    )

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert "cut from main, but its family lands on release" in failed.error
    assert not failed.git_refused
    assert w.lander.lands == []


def shipping():
    """Standard where Done no longer lands: a Shipped column after it does, and Build works in a column named Dev."""
    columns = []
    for column in STANDARD.columns:
        if column.id == "in_progress":
            column = dataclasses.replace(column, id="dev", label="Dev")
        columns.append(
            dataclasses.replace(column, lands=False) if column.id == "done" else column
        )
    columns.append(
        dataclasses.replace(STANDARD.column("done"), id="shipped", label="Shipped")
    )
    rename = {"in_progress": "dev"}
    edges = tuple(
        dataclasses.replace(
            e,
            source=rename.get(e.source, e.source),
            target=rename.get(e.target, e.target),
        )
        for e in STANDARD.edges
    )
    return dataclasses.replace(
        STANDARD,
        id=8,
        name="Shipping",
        columns=tuple(columns),
        edges=(*edges, dataclasses.replace(edges[-1], source="shipped")),
    )


async def test_a_task_lands_on_entering_its_own_workflow_s_landing_column():
    w = await setup(dataclasses.replace(BUILD, column="dev"), stage="done")
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, workflow=shipping())

    assert await entered_done(w) is None  # Done doesn't land on this workflow
    w.tasks.move("shipped")
    w.service.task_moved(12, "shipped", "done")
    await w.service.settled()

    assert (await w.landings.get(12)).status is LandingStatus.LANDED
    assert w.service.landing_starting(12) is False


async def test_a_conflict_goes_back_to_the_column_its_builder_works_in():
    w = await setup(
        dataclasses.replace(BUILD, column="dev"),
        lander=Lander(conflicts=("app.py",)),
        stage="shipped",
    )
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, workflow=shipping())

    w.service.task_moved(12, "shipped", "qa")
    await w.service.settled()

    assert (w.tasks.task_info.stage, w.tasks.sent_back) == ("dev", 1)
    [note] = w.tasks.written
    assert "resolve the conflict, commit, then run `task.move review`." in note


async def test_leaving_the_landing_column_of_a_custom_workflow_ends_a_landing_waiting_for_its_agents():
    reviewer = stored(
        "s1", 12, Phase.SECURITY, AgentPreset("claude"), RunStatus.RUNNING, T0, session_id="s-security"
    )  # fmt: skip
    w = await setup(dataclasses.replace(BUILD, column="dev"), reviewer, stage="shipped")
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, workflow=shipping())
    w.service.task_moved(12, "shipped", "qa")
    await asyncio.sleep(0.01)

    w.tasks.move("dev")
    w.service.task_moved(12, "dev", "shipped")
    await w.service.settled()

    ended = await w.landings.get(12)
    assert (ended.status, ended.error, w.lander.lands) == (
        LandingStatus.FAILED,
        "It left Shipped before it landed: nothing landed.",
        [],
    )


# Secret values out of landed history

STRIPE_VALUE = "fake-stripe-value-landing"
FOUND = SecretFound("STRIPE_KEY", "c0ffee000001", "config.py")


async def test_a_landing_carries_no_secret_the_lander_s_scan_reads_them():
    w = await setup()

    landed = await entered_done(w)

    assert "secrets" not in {
        field.name for field in dataclasses.fields(w.lander.lands[0])
    }
    assert landed.status is LandingStatus.LANDED


async def test_a_secret_in_a_commit_sends_the_task_back_to_its_builder_with_a_note_that_never_holds_the_value():
    w = await setup(
        lander=Lander(found=[FOUND, SecretFound("STRIPE_KEY", "be4e00000002")]),
    )

    landing = await entered_done(w)

    assert (landing.status, landing.commit, landing.git_refused) == (
        LandingStatus.CONFLICT,
        None,
        False,
    )
    [note] = w.tasks.written
    assert note == (
        "Landing work/12-fix-login onto main stopped: commit c0ffee000001 holds the value of STRIPE_KEY in "
        "`config.py`; commit be4e00000002 holds the value of STRIPE_KEY in its message, so nothing merged. The value "
        "is on the forge already, in branch work/12-fix-login: the agent pushed it before the scan, and a rewrite of "
        "the branch does not take the old commits off the forge. Rotate STRIPE_KEY first: give it a new value where "
        "it is issued, and in the secret service. In your sandbox, rewrite the branch so that no commit holds the "
        "value, and refer to the secret by name instead: `git fetch`, then "
        "`git reset --soft $(git merge-base origin/main HEAD)`, take the value out of the files, commit again, check "
        "with `git log -p origin/main..` that the value is gone, and push the branch (`git push --force-with-lease`), "
        "then run `task.move review`."
    )
    assert landing.error.startswith(
        "Landing work/12-fix-login onto main stopped: commit c0ffee000001"
    )
    assert all(
        STRIPE_VALUE not in text for text in (note, landing.error, repr(landing))
    )
    # Back to In progress the way a conflict goes: a system move the loop guard doesn't count, and not a git refusal,
    # so no Done agent starts.
    assert (
        w.tasks.sent_back,
        w.tasks.task_info.stage,
        w.tasks.refusals,
        w.heard.failures,
    ) == (1, "in_progress", 0, [])


async def test_once_its_history_is_rewritten_the_task_lands():
    w = await setup(lander=Lander(found=[FOUND]))
    await entered_done(w)
    w.lander.found = ()
    w.tasks.move("done")

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and len(w.lander.lands) == 2


# A parent's family branch

FAMILY = "work/12-big-job"
SCOPING = stored("s1", 12, Phase.SCOPING, AgentPreset("claude"), RunStatus.STOPPED, T0)


def a_parent(w, **changes):
    """Task 12, split, with its family branch cut from main, where its subtasks landed."""
    w.tasks.task_info = dataclasses.replace(
        w.tasks.task_info,
        **{"subtasks": (32, 33), "family_branch": FAMILY, "base": "main", **changes},
    )


async def test_a_parent_lands_its_family_branch_opening_its_checkout_when_no_agent_did():
    w = await setup(SCOPING)
    a_parent(w)
    assert not await w.service.nothing_to_land(12)

    landed = await entered_done(w)

    assert w.lander.lands == [LandSpec(12, 10, FAMILY, "main", opens=True, **PULL)]
    assert (
        landed.status,
        landed.branch,
        landed.base,
        landed.onto,
        landed.commit,
    ) == (LandingStatus.LANDED, FAMILY, "main", "0dd5", "1a2b3c4d5e6f")
    assert w.heard.landed == [12] and w.tasks.landed == [12]


@pytest.mark.parametrize(
    "phase", [Phase.REVIEW, Phase.BUILD], ids=["its final reviewer's", "its builder's"]
)
async def test_a_parent_lands_from_the_checkout_its_agents_worked_in(phase):
    worked = stored(
        "r1", 12, phase, AgentPreset("claude"), RunStatus.STOPPED, T0, branch=FAMILY, base="main", session_id="s-r1"
    )  # fmt: skip
    w = await setup(SCOPING, worked)
    a_parent(w)

    await entered_done(w)

    assert w.lander.lands == [LandSpec(12, 10, FAMILY, "main", opens=True, **PULL)]


async def test_a_parent_without_a_family_branch_has_nothing_to_land():
    w = await setup(SCOPING)
    a_parent(w, family_branch=None)

    assert await w.service.nothing_to_land(12)
    assert await entered_done(w) is None and w.lander.lands == []


async def test_a_parent_with_landing_off_keeps_its_family_branch_until_you_discard_it():
    w = await setup(SCOPING, lands=False)
    a_parent(w)

    kept = await entered_done(w)
    assert (kept.status, kept.branch, kept.base) == (
        LandingStatus.NOT_LANDED,
        FAMILY,
        "main",
    )

    await w.service.discard(12)
    await w.service.settled()

    assert w.lander.discards == [DiscardSpec(12, 10, FAMILY)]
    assert (await w.landings.get(12)).status is LandingStatus.DISCARDED


def test_a_parent_with_a_family_branch_has_landed_only_once_it_did():
    assert not has_landed("done", None, [], "done", family=True)
    assert has_landed("done", None, [], "done")


async def test_a_parent_whose_landed_subtasks_were_deleted_still_lands_its_family_branch():
    """Deleting the subtasks once they landed must not strand the whole job on a local branch."""
    reviewed = stored(
        "r1", 12, Phase.REVIEW, AgentPreset("claude"), RunStatus.STOPPED, T0, branch=FAMILY, base="main",
        session_id="s-r1",
    )  # fmt: skip
    w = await setup(SCOPING, reviewed)
    a_parent(w, subtasks=())
    assert not await w.service.nothing_to_land(12)

    landed = await entered_done(w)

    assert w.lander.lands == [LandSpec(12, 10, FAMILY, "main", opens=True, **PULL)]
    assert landed.status is LandingStatus.LANDED


async def test_a_parent_whose_whole_job_holds_a_secret_goes_back_to_its_builder_on_its_family_branch():
    """The note names the family branch and the parent's base, never a build branch it never had."""
    w = await setup(SCOPING, lander=Lander(found=[FOUND]))
    a_parent(w)

    landing = await entered_done(w)

    [spec] = w.lander.lands
    assert (spec.branch, spec.base, spec.opens) == (FAMILY, "main", True)
    assert (landing.status, landing.branch, landing.git_refused) == (
        LandingStatus.CONFLICT,
        FAMILY,
        False,
    )
    [note] = w.tasks.written
    assert note.startswith(
        f"Landing {FAMILY} onto main stopped: commit c0ffee000001 holds the value of STRIPE_KEY in `config.py`"
    )
    assert "`git reset --soft $(git merge-base origin/main HEAD)`" in note
    assert "`git log -p origin/main..`" in note
    assert f"The value is on the forge already, in branch {FAMILY}:" in note
    assert "work/12-fix-login" not in note and STRIPE_VALUE not in note
    assert (w.tasks.sent_back, w.tasks.task_info.stage) == (1, "in_progress")


# New branches

NEW = "12-fix-login"
LINK = "https://github.com/acme/web/pull/new/12-fix-login"
ON_NEW = dataclasses.replace(BUILD, base=NEW)


def on_a_new_branch(w, **changes):
    w.tasks.task_info = dataclasses.replace(
        w.tasks.task_info,
        **{
            "target": NEW,
            "base": NEW,
            "new_branch": True,
            "made_from": "main",
            **changes,
        },
    )


async def test_a_task_on_a_new_branch_lands_there_and_keeps_where_it_was_pushed_and_its_pull_request_link():
    pushed = LandResult(
        NEW, "1a2b3c4d5e6f", f"origin/{NEW}", onto="0dd5", pull_request=LINK
    )
    w = await setup(ON_NEW, lander=Lander(landed=pushed))
    on_a_new_branch(w)

    landed = await entered_done(w)

    assert w.lander.lands == [
        LandSpec(
            12,
            10,
            BRANCH,
            NEW,
            new_branch=True,
            made_from="main",
            create_from="main",
            **PULL,
        )
    ]
    assert (
        landed.status,
        landed.base,
        landed.pushed_to,
        landed.pull_request,
        landed.branch_note,
    ) == (LandingStatus.LANDED, NEW, f"origin/{NEW}", LINK, None)


async def test_a_new_branch_with_no_remote_lands_in_the_project_s_checkout_and_the_landing_says_why():
    why = f"The project has no remote to push {NEW} to: it stays in the project's checkout."
    w = await setup(
        ON_NEW,
        lander=Lander(
            landed=LandResult(NEW, "1a2b3c4d5e6f", onto="0dd5", unpushed=why)
        ),
    )
    on_a_new_branch(w)

    landed = await entered_done(w)

    assert (
        landed.status,
        landed.pushed_to,
        landed.pull_request,
        landed.branch_note,
    ) == (LandingStatus.LANDED, None, None, why)
    assert w.tasks.landed == [12]


async def test_a_parent_on_a_new_branch_lands_the_whole_job_there():
    w = await setup(SCOPING)
    a_parent(w, target=NEW, base=NEW, new_branch=True, made_from="develop")

    await entered_done(w)

    assert w.lander.lands == [
        LandSpec(
            12,
            10,
            FAMILY,
            NEW,
            opens=True,
            new_branch=True,
            made_from="develop",
            create_from="develop",
            **PULL,
        )
    ]


async def test_a_subtask_lands_on_its_family_branch_as_before_whatever_its_family_lands_on():
    w = await setup(dataclasses.replace(BUILD, base=FAMILY))
    # The fake reads a subtask's base from its parent's first: the board gives it FAMILY.
    w.tasks.parent = TaskInfo(
        31, 10, "Big job", "", (), {}, target=NEW, family_branch=FAMILY, new_branch=True, workflow=STANDARD
    )  # fmt: skip
    w.tasks.task_info = dataclasses.replace(
        w.tasks.task_info, parent_id=31, target=NEW, base=FAMILY, family_branch=FAMILY, new_branch=True,
        workflow=SUBTASKS,
    )  # fmt: skip

    await entered_done(w)

    assert [(spec.base, spec.new_branch) for spec in w.lander.lands] == [
        (FAMILY, False)
    ]


# A subtask landing while its parent's checkout is open


def a_subtask_of_31(w):
    w.tasks.parent = TaskInfo(
        31, 10, "Big job", "", (), {}, family_branch=FAMILY, workflow=STANDARD
    )
    w.tasks.task_info = dataclasses.replace(
        w.tasks.task_info,
        parent_id=31,
        base=FAMILY,
        family_branch=FAMILY,
        workflow=SUBTASKS,
    )


def opened_by(task_id, phase, **fields):
    return stored(
        f"p{task_id}{phase.value}", task_id, phase, AgentPreset("claude"), RunStatus.STOPPED, T0, branch=FAMILY,
        base="main", session_id=f"s-p{task_id}", **fields,
    )  # fmt: skip


@pytest.mark.parametrize(
    "phase",
    [Phase.REVIEW, Phase.BUILD],
    ids=["its final reviewer's", "its own build's"],
)
async def test_a_subtask_lands_inside_its_parent_s_checkout_when_its_agents_opened_one(
    phase,
):
    w = await setup(dataclasses.replace(BUILD, base=FAMILY), opened_by(31, phase))
    a_subtask_of_31(w)

    landed = await entered_done(w)

    assert w.lander.lands == [
        LandSpec(12, 10, "work/12-fix-login", FAMILY, family_task=31, **PULL)
    ]
    assert landed.status is LandingStatus.LANDED


async def test_a_subtask_whose_parent_opened_no_checkout_lands_in_its_own():
    w = await setup(dataclasses.replace(BUILD, base=FAMILY))
    a_subtask_of_31(w)

    landed = await entered_done(w)

    assert w.lander.lands == [LandSpec(12, 10, "work/12-fix-login", FAMILY, **PULL)]
    assert landed.status is LandingStatus.LANDED


async def test_another_task_s_checkout_on_the_family_branch_name_is_not_the_parent_s():
    w = await setup(
        dataclasses.replace(BUILD, base=FAMILY), opened_by(40, Phase.REVIEW)
    )
    a_subtask_of_31(w)

    await entered_done(w)

    assert w.lander.lands[0].family_task is None


async def test_a_new_branch_with_no_name_never_lands_on_the_branch_its_build_was_cut_from():
    w = await setup(BUILD)
    on_a_new_branch(w, target=None, base="main")

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (
        LandingStatus.FAILED,
        "Its new branch has no name, so it can't land: turn landing off, then discard its work.",
    )
    assert w.lander.lands == []


@pytest.mark.parametrize(
    "landing", [None, LandingStatus.NOT_LANDED, LandingStatus.DISCARDED]
)
@pytest.mark.parametrize(
    "on_it",
    [
        {"target": NEW, "new_branch": True},  # the same new branch
        {"target": NEW},  # picked from the Branch select as an ordinary target
        {
            "base": NEW
        },  # no target, cut from it while the project's checkout had it checked out
    ],
)
async def test_discard_keeps_a_new_branch_another_task_still_lands_on(landing, on_it):
    """Two tasks chose the same new branch: discarding one must not delete it under the other's build. Nor when a task
    picked it as its target."""
    w = await setup(ON_NEW, lands=False)
    on_a_new_branch(w, lands=False)
    other = TaskInfo(
        13,
        10,
        "Same branch",
        "",
        (),
        {},
        stage="in_progress",
        workflow=STANDARD,
        **on_it,
    )
    landed = dataclasses.replace(other, id=14, landed=True)
    elsewhere = dataclasses.replace(other, id=15, target="15-other", base="15-other")
    w.tasks.others = [other, landed, elsewhere]
    if landing is not None:
        await w.landings.save(
            TaskLanding(13, 10, landing, "work/13-same-branch", T0, NEW, ended_at=T0)
        )
    await entered_done(w)

    await w.service.discard(12)
    await w.service.settled()

    [spec] = w.lander.discards
    discarded = await w.landings.get(12)
    if (
        landing is LandingStatus.DISCARDED
    ):  # its work is gone too: nobody lands there any more
        assert (spec.new_branch, discarded.branch_note) == (True, None)
    else:
        assert (spec.base, spec.new_branch) == (None, False)
        assert (discarded.status, discarded.branch_note) == (
            LandingStatus.DISCARDED,
            f"{NEW} stays: #13 lands on it too.",
        )


@pytest.mark.parametrize(
    "kept", [None, f"{NEW} has commits main doesn't have: the work service kept it."]
)
async def test_discarding_a_task_s_work_takes_its_new_branch_with_it_unless_it_holds_work(
    kept,
):
    w = await setup(ON_NEW, lands=False, lander=Lander(discarded=DiscardResult(kept)))
    on_a_new_branch(w, lands=False)
    await entered_done(w)

    await w.service.discard(12)
    await w.service.settled()

    assert w.lander.discards == [
        DiscardSpec(12, 10, BRANCH, NEW, new_branch=True, made_from="main")
    ]
    discarded = await w.landings.get(12)
    assert (discarded.status, discarded.branch_note, discarded.error) == (
        LandingStatus.DISCARDED,
        kept,
        None,
    )


# A started task moved onto another branch


async def test_a_task_moved_onto_another_branch_lands_there_even_if_its_landing_read_its_build_before():
    # The board saved the task's new base while its landing waited for its agents; its sessions followed after.
    w = await setup()
    w.tasks.task_info = dataclasses.replace(
        w.tasks.task_info, base="feat/permission-system"
    )

    landed = await entered_done(w)

    assert w.lander.lands[0].base == "feat/permission-system"
    assert landed.base == "feat/permission-system"


async def test_rebasing_a_task_s_landing_names_the_new_branch_unless_it_landed_or_is_at_work():
    w = await setup()
    for task_id, status in (
        (12, LandingStatus.FAILED),
        (13, LandingStatus.LANDED),
        (14, LandingStatus.LANDING),
        (15, LandingStatus.NOT_LANDED),
    ):
        await w.landings.save(
            TaskLanding(task_id, 10, status, f"work/{task_id}-t", T0, base="main")
        )
    await w.landings.save(
        TaskLanding(16, 10, LandingStatus.FAILED, "work/16-t", T0, base="develop")
    )

    await w.service.rebase((12, 13, 14, 15, 16, 17), "main", "feat/x")

    assert [(await w.landings.get(t)).base for t in (12, 13, 14, 15, 16)] == [
        "feat/x",
        "main",
        "main",
        "feat/x",
        "develop",
    ]


async def test_a_landing_you_approved_from_a_request_starts_only_on_the_task_as_it_was():
    """`expect` and `unchanged_since` are checked under the task's landing lock: a task that moved or was saved again
    since lands nothing."""
    w = await setup(
        lander=Lander(fail="origin/main rejected the push of main (fetch first).")
    )
    await entered_done(w)
    w.lander.fail = None
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, updated_at=T0)

    with pytest.raises(TaskChanged, match="moved from Review to Done meanwhile"):
        await w.service.land(12, expect="review")
    with pytest.raises(TaskChanged, match="changed meanwhile"):
        await w.service.land(
            12, expect="done", unchanged_since=T0 - timedelta(seconds=1)
        )
    assert len(w.lander.lands) == 1  # the first, failed one only

    assert (
        await w.service.land(12, expect="done", unchanged_since=T0)
    ).status is LandingStatus.LANDING
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


# Tasks that land after others


LANDS_AFTER = "Lands after #41 (acme / web)"


async def test_a_task_that_lands_after_another_waits_in_done_without_landing_or_failing():
    w = await setup()
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=LANDS_AFTER)

    assert await entered_done(w) is None
    assert (w.lander.lands, w.heard.starts, w.heard.failures) == ([], [], [])


async def test_a_retry_while_it_lands_after_another_is_refused_with_what_it_waits_for():
    w = await setup()
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=LANDS_AFTER)

    with pytest.raises(
        RunRefused,
        match=r"#12 lands after #41 \(acme / web\): it lands by itself then. Remove the link to land it now.",
    ):
        await w.service.land(12)


async def test_once_its_last_link_lifts_it_lands_by_itself():
    w = await setup()
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=LANDS_AFTER)
    await entered_done(w)

    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=None)
    w.service.links_lifted(12)
    await w.service.settled()

    assert (await w.landings.get(12)).status is LandingStatus.LANDED
    assert w.heard.landed == [12]


class Acting:
    """`runs.Acting` as a call's person: `who` is the caller, `acting_for` makes a person the caller while it holds.
    Each landing records whom its lander acted for (`for_whom`)."""

    def __init__(self, caller: str | None) -> None:
        self.person = caller

    def who(self):
        return self.person

    def caller(self):
        return Caller()

    @contextlib.contextmanager
    def acting_for(self, person, caller=None):
        before, self.person = self.person, person
        try:
            yield
        finally:
            self.person = before


class ActingLander(Lander):
    def __init__(self, acting: Acting) -> None:
        super().__init__()
        self.acting = acting
        self.for_whom: list[str | None] = []

    async def head(self, repository, branch):
        return None

    async def land(self, spec):
        self.for_whom.append(self.acting.who())
        return await super().land(spec)


MOVED_AT = T0 - timedelta(minutes=1)  # Ada moved task 12 into Done then


async def lifted_by(
    caller: str | None,
    moved_in: str | None,
    *,
    linked_at: datetime | None = MOVED_AT - timedelta(hours=1),
    before=None,
    held: str | None = None,
):
    """Task 12 entered Done held by a link, moved in by `moved_in` at MOVED_AT; `caller` lifts the link, made at
    `linked_at`. `before(w)` runs first, on the world: a landing stored before the lift."""
    acting = Acting("user:ada")
    w = await setup(lander=ActingLander(acting), acting=acting)
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=LANDS_AFTER)
    await entered_done(w)
    if before is not None:
        await before(w)
    w.tasks.moved = MovedIn(MOVED_AT, moved_in)
    w.tasks.task_info = dataclasses.replace(
        w.tasks.task_info, lands_after=None, held=held
    )
    acting.person = caller
    w.service.links_lifted(12, linked_at=linked_at)
    acting.person = (
        "user:nobody"  # what runs in the background copies nothing from here on
    )
    await w.service.settled()
    return w


@pytest.mark.parametrize(
    "caller",
    [
        "service:work",  # the refresh moved the task it waited for into Done: its pull request merged by hand
        "user:quinn",  # another person landed the task it waited for
    ],
)
async def test_a_task_that_lands_once_its_link_lifts_lands_for_the_person_who_moved_it_into_done(
    caller,
):
    w = await lifted_by(caller, moved_in="user:ada")

    landing = await w.landings.get(12)
    assert landing.status is LandingStatus.LANDED
    assert landing.acting_for == "user:ada"
    assert w.lander.for_whom == ["user:ada"]


async def test_a_task_that_no_person_moved_into_done_fails_for_a_retry_once_its_link_lifts():
    w = await lifted_by("service:work", moved_in=None)

    landing = await w.landings.get(12)
    assert landing.status is LandingStatus.FAILED
    assert landing.error == NO_PERSON_LIFTED
    assert landing.acting_for is None
    assert w.lander.for_whom == []
    assert w.heard.landed == []


def failed_at(started_at: datetime):
    """A landing of task 12 that failed, started at `started_at`."""

    async def store(w) -> None:
        await put(
            w,
            TaskLanding(
                12,
                10,
                LandingStatus.FAILED,
                BRANCH,
                started_at,
                "main",
                ended_at=started_at,
                error="The forge did not answer.",
            ),
        )

    return store


async def test_a_lift_after_a_landing_that_ran_since_the_move_leaves_it_for_a_retry():
    # Someone with only LinkTasks adds a link to a task whose landing failed, then removes it: nothing lands for Ada.
    w = await lifted_by("user:mallory", "user:ada", linked_at=T0, before=failed_at(T0))

    landing = await w.landings.get(12)
    assert (landing.status, landing.error) == (
        LandingStatus.FAILED,
        "The forge did not answer.",
    )
    assert landing.acting_for is None
    assert w.lander.for_whom == []
    assert w.heard.starts == [] and w.heard.landed == []


async def test_a_landing_from_before_the_move_does_not_stop_the_lift():
    w = await lifted_by(
        "service:work", "user:ada", before=failed_at(MOVED_AT - timedelta(hours=2))
    )

    assert (await w.landings.get(12)).status is LandingStatus.LANDED
    assert w.lander.for_whom == ["user:ada"]


async def test_a_link_made_after_the_move_lends_no_one_s_rights():
    w = await lifted_by(
        "user:mallory", "user:ada", linked_at=MOVED_AT + timedelta(seconds=1)
    )

    landing = await w.landings.get(12)
    assert (landing.status, landing.error) == (LandingStatus.FAILED, LINKED_AFTER_MOVE)
    assert landing.acting_for is None
    assert w.lander.for_whom == []


async def test_a_held_task_does_not_land_once_its_link_lifts():
    w = await lifted_by("service:work", "user:ada", held="Waits for the owner.")

    landing = await w.landings.get(12)
    assert (landing.status, landing.error) == (
        LandingStatus.FAILED,
        held_lifted("Waits for the owner."),
    )
    assert w.lander.for_whom == []


async def test_a_lift_on_a_task_that_left_the_column_that_lands_lands_nothing():
    w = await setup(stage="qa")

    w.service.links_lifted(12)
    await w.service.settled()

    assert (w.lander.lands, await w.landings.get(12)) == ([], None)


# A base that tracks a remote branch lands there first; the local base follows when it can.

LOCAL_NOTE = (
    "Landed on origin/main (1a2b3c4). main in the project's checkout stays at def5678: uncommitted files there are in "
    "the way: README.md. Update it there with `git pull --ff-only` once they're out of the way."
)


async def test_a_landing_whose_local_base_couldn_t_follow_lands_and_the_task_gets_the_note_from_the_work_service():
    landed_on_remote = LandResult(
        "main", "1a2b3c4d5e6f", "origin/main", onto="0dd5", note=LOCAL_NOTE
    )
    w = await setup(lander=Lander(landed=landed_on_remote))

    landed = await entered_done(w)

    assert (landed.status, landed.commit, landed.pushed_to, landed.branch_note) == (
        LandingStatus.LANDED,
        "1a2b3c4d5e6f",
        "origin/main",
        LOCAL_NOTE,
    )
    assert w.tasks.written == [LOCAL_NOTE] and w.tasks.landed == [12]
    assert (w.tasks.sent_back, w.tasks.refusals) == (0, 0)


async def test_a_landing_whose_local_base_followed_writes_no_note():
    w = await setup()

    landed = await entered_done(w)

    assert (landed.status, landed.branch_note, w.tasks.written) == (
        LandingStatus.LANDED,
        None,
        [],
    )


async def test_a_conflict_with_the_remote_branch_says_to_rebase_onto_it():
    w = await setup(
        lander=Lander(
            landed=LandResult("main", conflicts=("app.py",), against="origin/main")
        )
    )

    landing = await entered_done(w)

    assert landing.status is LandingStatus.CONFLICT
    [note] = w.tasks.written
    assert note.startswith(
        "Landing work/12-fix-login onto origin/main stopped at a conflict in `app.py`, so nothing landed."
    )
    assert (
        "Rebase the branch onto origin/main (`git fetch`, then `git rebase origin/main`), resolve the conflict, commit"
        in note
    )


async def test_a_secret_found_against_the_remote_branch_gives_the_recipe_on_that_branch():
    found = LandResult("main", secrets_found=(FOUND,), against="origin/main")
    w = await setup(lander=Lander(landed=found))

    landing = await entered_done(w)

    assert (landing.status, landing.base) == (LandingStatus.CONFLICT, "main")
    [note] = w.tasks.written
    assert note.startswith(
        "Landing work/12-fix-login onto origin/main stopped: commit c0ffee000001 holds the value of STRIPE_KEY"
    )
    assert (
        "`git fetch`, then `git reset --soft $(git merge-base origin/main HEAD)`"
        in note
    )
    assert "`git log -p origin/main..` that the value is gone" in note


def test_a_parent_s_family_work_with_no_checkout_opened_keeps_the_remote_branch_its_family_was_cut_from():
    """The landing agent's brief and the comparisons read it from this stand-in."""
    parent = SimpleNamespace(
        id=31,
        project_id=10,
        parent_id=None,
        family_branch="work/31-big-job",
        base="main",
        base_remote="origin/main",
    )

    work = family_work(parent, [])

    assert (work.branch, work.base, work.base_remote, work.project_id) == (
        "work/31-big-job",
        "main",
        "origin/main",
        10,
    )


# A landing saved elsewhere meanwhile (CAS)


async def test_a_landing_saved_elsewhere_meanwhile_is_not_overwritten(caplog):
    """Another process saved the task's landing while git landed it: the end of this landing is refused and logged,
    and the stored one stays as it is."""
    w = await setup()
    w.lander.gate = asyncio.Event()
    w.service.task_moved(12, "done", "security")
    while not w.lander.lands:
        await asyncio.sleep(0.001)
    elsewhere = await put(
        w, dataclasses.replace(await w.landings.get(12), error="saved elsewhere")
    )

    w.lander.gate.set()
    with caplog.at_level(logging.WARNING):
        await w.service.settled()

    assert await w.landings.get(12) == elsewhere
    assert "saved elsewhere meanwhile" in caplog.text


def lose_next_save(landings) -> None:
    """Another process saves the task's landing just before the next save here: that one is refused (CAS)."""
    save = landings.save

    async def lost(landing):
        landings.save = save
        raise LandingChanged(f"the landing of #{landing.task_id} changed")

    landings.save = lost


async def test_a_retry_whose_start_is_saved_elsewhere_meanwhile_is_refused_and_lands_nothing():
    w = await setup(lander=Lander(fail="rejected"))
    await entered_done(w)
    w.lander.fail = None
    lose_next_save(w.landings)

    with pytest.raises(RunRefused, match=f"^{SAVED_ELSEWHERE}$"):
        await w.service.land(12)
    await w.service.settled()

    assert len(w.lander.lands) == 1 and w.heard.starts == [12]
    assert (await w.landings.get(12)).status is LandingStatus.FAILED


async def test_a_discard_whose_start_is_saved_elsewhere_meanwhile_is_refused_and_deletes_nothing():
    w = await setup(lands=False)
    await entered_done(w)
    lose_next_save(w.landings)

    with pytest.raises(RunRefused, match=f"^{SAVED_ELSEWHERE}$"):
        await w.service.discard(12)
    await w.service.settled()

    assert w.lander.discards == []


async def test_a_failure_whose_end_is_saved_elsewhere_meanwhile_is_not_heard():
    """No landing agent starts for a failure the store doesn't hold."""
    w = await setup(lander=Lander(fail="rejected"))
    w.lander.gate = asyncio.Event()
    w.service.task_moved(12, "done", "security")
    while not w.lander.lands:
        await asyncio.sleep(0.001)
    elsewhere = await put(
        w, dataclasses.replace(await w.landings.get(12), error="saved elsewhere")
    )

    w.lander.gate.set()
    await w.service.settled()

    assert await w.landings.get(12) == elsewhere
    assert w.heard.failures == []


async def test_a_landing_whose_end_is_saved_elsewhere_meanwhile_tells_nobody_it_landed():
    w = await setup()
    w.lander.gate = asyncio.Event()
    w.service.task_moved(12, "done", "security")
    while not w.lander.lands:
        await asyncio.sleep(0.001)
    await put(w, dataclasses.replace(await w.landings.get(12), error="saved elsewhere"))

    w.lander.gate.set()
    await w.service.settled()

    assert (w.heard.landed, w.tasks.landed, w.tasks.written) == ([], [], [])


async def test_the_store_failing_while_the_landing_waits_for_the_agent_sessions_fails_it_for_a_retry():
    """Not left landing until a restart: a Retry lands it."""
    w = await setup()
    of_task, reads = w.runs.of_task, []

    async def failing(task_id):
        reads.append(task_id)
        if (
            len(reads) > 1
        ):  # the landing's own read is the first: the store fails after it saved the landing
            raise RuntimeError("the store broke")
        return await of_task(task_id)

    w.runs.of_task = failing

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (LandingStatus.FAILED, LAND_BROKE)
    assert w.heard.failures == [failed] and w.lander.lands == []
    w.runs.of_task = of_task
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


# A project that names no repository

UNCLONED = dataclasses.replace(BUILD, base=None, cloned=False)
OF_32 = dataclasses.replace(UNCLONED, id="b32", task_id=32, branch="work/32-first")
ON_A_FORGE = dataclasses.replace(WEB, forge=ForgeInfo("acme/web"))


class OnAForge(Projects):
    async def project(self, project_id):
        return ON_A_FORGE


async def test_with_no_repository_and_no_clone_a_task_has_nothing_to_land():
    w = await setup(UNCLONED)

    landed = await entered_done(w)

    assert (landed.status, landed.nothing) == (LandingStatus.LANDED, NO_REPOSITORY)
    assert (landed.error, landed.commit, landed.onto) == (None, None, None)
    assert w.lander.lands == []
    assert w.tasks.written == [NOTHING_LANDED]
    # Those that wait for it are told; the board isn't: its work is on no branch, and it can still be built on one.
    assert (w.heard.landed, w.tasks.landed, w.heard.failures) == ([12], [], [])


async def test_a_note_that_can_t_be_written_does_not_keep_the_task_from_finishing():
    w = await setup(UNCLONED)

    async def fails(task_id, body):
        raise ConnectionError("the store did not answer")

    w.tasks.add_note = fails

    landed = await entered_done(w)

    assert (landed.status, landed.nothing) == (LandingStatus.LANDED, NO_REPOSITORY)
    assert w.heard.landed == [12]


@pytest.mark.parametrize(
    "build",
    [
        dataclasses.replace(UNCLONED, cloned=True),
        dataclasses.replace(BUILD, cloned=None),
    ],
    ids=["recorded", "stored before, with the base it was cut from"],
)
async def test_with_no_repository_now_a_task_whose_build_cloned_one_is_not_finished(
    build,
):
    """Its work may be on a branch of the repository that the project named: the lander says why it can't land."""
    w = await setup(build, lander=Lander(fail="The project names no repository"))

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.nothing is None
    assert "names no repository" in failed.error
    assert w.heard.landed == [] and w.tasks.written == []


async def test_an_older_build_that_cloned_keeps_the_task_from_finishing_too():
    older = dataclasses.replace(
        BUILD, id="b0", cloned=True, started_at=T0 - timedelta(hours=1)
    )
    w = await setup(older, UNCLONED, lander=Lander(fail="no repository"))

    assert (await entered_done(w)).status is LandingStatus.FAILED


async def test_a_project_that_names_a_repository_never_has_nothing_to_land():
    """A build from before the project named it cloned nothing: only a new build can land, and the landing says so."""
    w = await setup(UNCLONED, projects=OnAForge())

    failed = await entered_done(w)

    assert (failed.status, failed.git_refused) == (LandingStatus.FAILED, False)
    assert "no clone of the repository" in failed.error
    assert "Move the task to In progress: a new build starts there" in failed.error
    assert w.lander.lands == []


async def test_a_subtask_with_no_clone_is_not_counted_as_git_s_refusal():
    """It has a base, its family branch, so the forge is asked: no agent could push the branch that it lacks."""
    w = await setup(
        UNCLONED,
        projects=OnAForge(),
        lander=Lander(fail=NotPushed("The agent did not push its branch")),
    )
    a_subtask_of_31(w)

    failed = await entered_done(w)

    assert (failed.status, failed.git_refused) == (LandingStatus.FAILED, False)
    assert "no clone of the repository" in failed.error
    assert w.tasks.refusals == 0


class NamedMeanwhile(Projects):
    """It names a repository after the landing started."""

    reads = 0

    async def project(self, project_id):
        self.reads += 1
        return WEB if self.reads == 1 else ON_A_FORGE


async def test_a_repository_named_while_the_landing_waited_lands_only_with_a_retry():
    """The move asked for no right to land in a repository, as there was none: the Retry asks for it."""
    w = await setup(dataclasses.replace(BUILD, cloned=True), projects=NamedMeanwhile())

    failed = await entered_done(w)

    assert (failed.status, failed.error, failed.nothing) == (
        LandingStatus.FAILED,
        NAMED_MEANWHILE,
        None,
    )
    assert w.lander.lands == [] and w.heard.landed == [] and w.tasks.written == []

    await w.service.land(12)
    await w.service.settled()

    assert [spec.repository for spec in w.lander.lands] == ["acme/web"]


async def test_a_repository_named_while_the_landing_waited_has_a_task_with_no_clone_built_again():
    """No Retry can land it, so the reason does not ask for one."""
    w = await setup(UNCLONED, projects=NamedMeanwhile())

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and w.lander.lands == []
    assert "no clone of the repository" in failed.error
    assert "Retry" not in failed.error


@pytest.mark.parametrize("read", ["project", "runs"])
async def test_a_read_that_fails_finishes_nothing_and_a_retry_does(read):
    class Fails(Projects):
        reads, on = 0, read == "project"

        async def project(self, project_id):
            self.reads += 1
            if self.on and self.reads == 2:
                raise ConnectionError("the store did not answer")
            return WEB

    w = await setup(UNCLONED, projects=Fails())
    of_tasks = w.runs.of_tasks

    async def broken(task_ids):
        raise ConnectionError("the store did not answer")

    if read == "runs":
        w.runs.of_tasks = broken

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.nothing is None
    assert w.heard.landed == [] and w.lander.lands == []

    w.runs.of_tasks = of_tasks
    await w.service.land(12)
    await w.service.settled()

    landed = await w.landings.get(12)
    assert (landed.status, landed.nothing) == (LandingStatus.LANDED, NO_REPOSITORY)


async def test_a_task_that_leaves_while_it_is_decided_finishes_nothing():
    w = await setup(UNCLONED)
    of_tasks = w.runs.of_tasks

    async def leaves(task_ids):
        w.tasks.move("in_progress")
        w.service.task_moved(12, "in_progress", "done")
        return await of_tasks(task_ids)

    w.runs.of_tasks = leaves

    left = await entered_done(w)

    assert (left.status, left.nothing) == (LandingStatus.FAILED, None)
    assert "left Done" in left.error
    assert w.heard.landed == [] and w.tasks.written == []


async def test_with_no_repository_and_landing_off_the_work_is_kept():
    w = await setup(UNCLONED, lands=False)

    kept = await entered_done(w)

    assert (kept.status, kept.nothing) == (LandingStatus.NOT_LANDED, None)


async def test_a_parent_whose_subtasks_cloned_nothing_has_nothing_to_land():
    w = await setup(SCOPING, OF_32)
    a_parent(w, base=None)

    landed = await entered_done(w)

    assert (landed.status, landed.branch, landed.nothing) == (
        LandingStatus.LANDED,
        FAMILY,
        NO_REPOSITORY,
    )
    assert w.lander.lands == [] and w.tasks.written == [NOTHING_LANDED]


async def test_a_restart_does_not_mark_a_task_with_nothing_to_land_as_landed():
    w = await setup(UNCLONED)
    await entered_done(w)

    await w.service.adopt()

    assert w.tasks.landed == []


async def finished_with_nothing(w):
    landed = await entered_done(w)
    assert landed.nothing == NO_REPOSITORY
    return landed


async def test_a_task_that_goes_back_to_work_is_no_longer_finished():
    w = await setup(UNCLONED)
    await finished_with_nothing(w)

    w.tasks.move("in_progress")
    w.service.task_moved(12, "in_progress", "done")
    await w.service.settled()

    assert await w.landings.get(12) is None


async def test_a_restart_forgets_the_finish_of_a_task_that_went_back_to_work_as_the_service_stopped():
    w = await setup(UNCLONED)
    finished = await finished_with_nothing(w)

    await w.service.adopt()
    assert await w.landings.get(12) == finished

    w.tasks.move("in_progress")
    await w.service.adopt()
    assert await w.landings.get(12) is None


async def test_a_retry_of_a_finished_task_is_refused_until_a_build_of_it_has_a_clone():
    """It would fail, and what waits for the task would no longer go on: the refusal leaves it finished."""
    w = await setup(UNCLONED)
    finished = await finished_with_nothing(w)
    with pytest.raises(RunRefused, match="landed already"):
        await w.service.land(12)

    w.service._projects = OnAForge()
    await w.service.adopt()
    with pytest.raises(RunRefused, match="Move the task to In progress: a new build"):
        await w.service.land(12)
    await w.service.settled()
    assert await w.landings.get(12) == finished and w.heard.failures == []

    await w.runs.save(
        dataclasses.replace(
            BUILD,
            id="b2",
            cloned=True,
            started_at=BUILD.started_at + timedelta(hours=1),
        )
    )
    await w.service.land(12)
    await w.service.settled()
    landed = await w.landings.get(12)
    assert (landed.status, landed.nothing) == (LandingStatus.LANDED, None)
    assert [spec.repository for spec in w.lander.lands] == ["acme/web"]


async def test_a_task_that_leaves_while_its_note_is_written_is_no_longer_finished():
    w = await setup(UNCLONED)
    notes, reading, answer = w.tasks.notes, asyncio.Event(), asyncio.Event()

    async def slow(task_id):
        reading.set()
        await answer.wait()
        return await notes(task_id)

    w.tasks.notes = slow
    w.service.task_moved(12, "done", "security")
    await reading.wait()
    assert (await w.landings.get(12)).nothing == NO_REPOSITORY

    w.tasks.move("in_progress")
    w.service.task_moved(12, "in_progress", "done")
    for _ in range(100):
        await asyncio.sleep(0)
    assert await w.landings.get(12) is None

    answer.set()
    await w.service.settled()
    assert await w.landings.get(12) is None


@pytest.mark.parametrize("phase", [None, Phase.REVIEW])
async def test_a_parent_with_no_clone_is_sent_where_its_workflow_builds(phase):
    """Its work to land is its family branch, which its final reviewer opened, or no agent: neither column builds."""
    opened = (
        []
        if phase is None
        else [dataclasses.replace(opened_by(12, phase), base=None, cloned=False)]
    )
    w = await setup(SCOPING, OF_32, *opened, projects=OnAForge())
    a_parent(w, base=None)

    failed = await entered_done(w)

    assert (failed.status, failed.git_refused) == (LandingStatus.FAILED, False)
    assert "Move the task to In progress: a new build starts there" in failed.error
    assert "in those of its subtasks" in failed.error
    assert w.lander.lands == []


async def test_a_finished_task_whose_landing_is_turned_off_is_kept_once_its_project_names_a_repository():
    w = await setup(UNCLONED)
    finished = await finished_with_nothing(w)
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands=False)

    async def turned_off():
        w.service.landing_chosen(12, False)
        await w.service.settled()
        return await w.landings.get(12)

    assert await turned_off() == finished
    with pytest.raises(RunRefused, match="landed already"):
        await w.service.discard(12)

    class Broken(Projects):
        async def project(self, project_id):
            raise ConnectionError("the store did not answer")

    w.service._projects = Broken()
    assert await turned_off() == finished  # not read: nothing changes

    w.service._projects = OnAForge()
    kept = await turned_off()
    assert (kept.status, kept.nothing) == (LandingStatus.NOT_LANDED, None)
    await w.service.discard(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.DISCARDED


@pytest.mark.parametrize(
    ("build", "base"),
    [(dataclasses.replace(OF_32, cloned=True), None), (OF_32, "main")],
    ids=["a subtask's build cloned", "it recorded the base of its family branch"],
)
async def test_a_parent_with_a_clone_in_its_family_is_not_finished(build, base):
    w = await setup(SCOPING, build, lander=Lander(fail="no repository"))
    a_parent(w, base=base)

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and w.heard.landed == []


async def test_a_subtask_with_no_clone_has_nothing_to_land():
    """Its base is its family branch, which it has with no clone."""
    w = await setup(UNCLONED)
    a_subtask_of_31(w)

    landed = await entered_done(w)

    assert (landed.status, landed.nothing) == (LandingStatus.LANDED, NO_REPOSITORY)


@pytest.mark.parametrize(("base", "status"), [("main", "failed"), (None, "landed")])
async def test_an_old_subtask_s_build_cloned_when_its_parent_recorded_a_base(
    base, status
):
    """Such a build recorded neither its clone nor its base: the base of its family branch went to the parent."""
    w = await setup(
        dataclasses.replace(BUILD, base=None), lander=Lander(fail="no repository")
    )
    a_subtask_of_31(w)
    w.tasks.parent = dataclasses.replace(w.tasks.parent, base=base)
    task = w.tasks.task

    async def as_the_board(task_id):
        info = await task(task_id)
        return dataclasses.replace(info, base=FAMILY) if task_id == 12 else info

    w.tasks.task = as_the_board

    assert (await entered_done(w)).status.value == status


# A subtask's base


async def test_a_subtask_whose_build_recorded_no_base_lands_on_its_family_branch_with_a_retry():
    w = await setup(dataclasses.replace(BUILD, base=None), projects=NamesAForge())
    a_subtask_of_31(w)
    await w.landings.save(
        TaskLanding(
            12,
            10,
            LandingStatus.FAILED,
            BRANCH,
            T0,
            error="Its checkout was cut from None, but its family lands on work/12-big-job.",
            ended_at=T0,
        )
    )

    await w.service.land(12)
    await w.service.settled()

    landed = await w.landings.get(12)
    assert (landed.status, landed.error) == (LandingStatus.LANDED, None)
    assert [spec.base for spec in w.lander.lands] == [FAMILY]


@pytest.mark.parametrize(
    ("parent", "made_from"),
    [
        ({"target": "develop"}, "develop"),
        ({"base": "main", "target": "develop"}, "main"),
        ({"target": NEW, "new_branch": True, "new_from": "develop"}, "develop"),
        (
            {"target": NEW, "base": NEW, "new_branch": True, "made_from": "develop"},
            "develop",
        ),
        ({}, "trunk"),
    ],
    ids=["its target", "its base", "a new branch", "a new branch made", "the default"],
)
async def test_the_first_subtask_makes_the_family_branch_from_where_its_family_is_cut(
    parent, made_from
):
    class Trunk(Projects):
        async def project(self, project_id):
            return dataclasses.replace(ON_A_FORGE, default_branch="trunk")

    w = await setup(dataclasses.replace(BUILD, base=FAMILY), projects=Trunk())
    a_subtask_of_31(w)
    w.tasks.parent = dataclasses.replace(w.tasks.parent, **parent)
    # The fake reads a subtask's base from its parent's first: the board gives it the family branch.
    task = w.tasks.task

    async def as_the_board(task_id):
        info = await task(task_id)
        return dataclasses.replace(info, base=FAMILY) if task_id == 12 else info

    w.tasks.task = as_the_board

    await entered_done(w)

    assert [(spec.base, spec.create_from) for spec in w.lander.lands] == [
        (FAMILY, made_from)
    ]


# A push after the approval


class NamesAForge(Projects):
    async def project(self, project_id):
        return dataclasses.replace(WEB, forge=ForgeInfo("acme/web"))


class Heads:
    """The head of task 12's branch on the forge, which a push moves; None: the forge does not answer."""

    def __init__(self, w, head: str | None = "a" * 40):
        self.now = head
        w.lander.head = self.read

    async def read(self, repository, branch):
        assert (repository, branch) == ("acme/web", "work/12-fix-login")
        if self.now is None:
            raise LandingFailed("The forge did not answer.")
        return self.now


async def approved_at(head: str | None, *runs, **given):
    """Task 12 about to enter Done, by Ada's move at the head `head`, and the forge at that head."""
    w = await setup(*runs, projects=NamesAForge(), **given)
    w.tasks.moved = MovedIn(MOVED_AT, "user:ada", head)
    return w, Heads(w)


async def test_a_landing_lands_the_head_kept_with_the_move_and_nothing_pushed_since():
    live = dataclasses.replace(
        BUILD, id="live", status=RunStatus.RUNNING, session_id="s-live", ended_at=None
    )
    w, heads = await approved_at("a" * 40, BUILD, live)
    heads.now = "b" * 40  # pushed before the landing looks at the task
    w.service.task_moved(12, "done", "security")
    for _ in range(5):
        await asyncio.sleep(0.002)
    heads.now = "c" * 40  # its agent pushes while it stops
    kept = await w.runs.get("live")
    await w.runs.save(dataclasses.replace(kept, status=RunStatus.STOPPED, ended_at=T0))
    await w.service.settled()

    assert [spec.approved for spec in w.lander.lands] == ["a" * 40]
    assert (await w.landings.get(12)).approved == "a" * 40


@pytest.mark.parametrize("acting", [None, "user:ada"])
async def test_a_task_that_waited_for_a_link_lands_the_head_kept_with_its_move(acting):
    w, heads = await approved_at("a" * 40, acting=acting and Acting(acting))
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=LANDS_AFTER)
    await entered_done(w)
    assert w.lander.lands == []

    heads.now = "b" * 40  # pushed while it waits
    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, lands_after=None)
    w.service.links_lifted(12, linked_at=MOVED_AT - timedelta(hours=1))
    await w.service.settled()

    assert [spec.approved for spec in w.lander.lands] == ["a" * 40]


@pytest.mark.parametrize("linked", [False, True])
async def test_a_move_with_no_head_kept_lands_nothing_until_a_person_s_retry(linked):
    w, heads = await approved_at(None, acting=Acting("user:ada"))
    if linked:
        w.service.links_lifted(12)
        await w.service.settled()
        failed = await w.landings.get(12)
    else:
        failed = await entered_done(w)
    assert (failed.status, failed.error) == (LandingStatus.FAILED, NO_HEAD_KEPT)

    # An agent can't say what the person approved.
    for agent in ({"by": "s-landing"}, {"allow_held": False}):
        await w.service.land(12, **agent)
        await w.service.settled()
        assert (await w.landings.get(12)).error == NO_HEAD_KEPT
    assert w.lander.lands == []

    await w.service.land(12)
    await w.service.settled()
    assert [spec.approved for spec in w.lander.lands] == [heads.now]


async def test_a_forge_that_does_not_answer_lands_nothing_and_says_so():
    w, heads = await approved_at(None)
    heads.now = None
    failed = await entered_done(w)
    assert (failed.status, failed.error) == (
        LandingStatus.FAILED,
        "The forge did not answer.",
    )
    assert w.lander.lands == []
    assert await w.service.head_now(12) is None


@pytest.mark.parametrize("agent", [{"by": "s-landing"}, {"allow_held": False}])
async def test_only_a_person_s_retry_takes_a_new_head(agent):
    """`by`: the landing agent's `task.land`. `allow_held=False`: a coordinator's retry."""
    w, heads = await approved_at("a" * 40)
    w.lander.fail = LandingFailed("It was pushed to.")
    await entered_done(w)
    heads.now = "b" * 40

    await w.service.land(12, **agent)
    await w.service.settled()
    await w.service.land(12)  # a person read what changed
    await w.service.settled()
    heads.now = "c" * 40
    await w.service.land(12, **agent)
    await w.service.settled()

    assert [spec.approved for spec in w.lander.lands] == [
        "a" * 40,
        "a" * 40,
        "b" * 40,
        "b" * 40,
    ]


async def test_an_agent_s_retry_lands_the_head_of_a_move_that_came_after_the_last_landing():
    w, _ = await approved_at("a" * 40)
    w.lander.fail = LandingFailed("It was pushed to.")
    await entered_done(w)
    # Sent back, built again, and moved into Done again, where a link held it: no landing was recorded.
    w.tasks.moved = MovedIn(T0 + timedelta(hours=1), "user:ada", "b" * 40)
    await w.service.land(12, allow_held=False)
    await w.service.settled()
    assert w.lander.lands[-1].approved == "b" * 40


async def test_the_head_of_a_task_is_read_on_the_branch_of_its_build():
    w, heads = await approved_at("a" * 40)
    assert await w.service.head_now(12) == heads.now
    assert await (await setup()).service.head_now(12) is None  # no repository
    never = dataclasses.replace(BUILD, branch=None)
    w = await setup(never, projects=NamesAForge())
    Heads(w)
    assert await w.service.head_now(12) is None

    assert [spec.approved for spec in w.lander.lands] == ["a" * 40]


# A landing with no pull request asks whether its person may still land, right before the merge (`Clearance`)


class Answers:
    """`Clearance`: the answers of a merge, in order; the last one stays."""

    def __init__(self, *answers: Cleared):
        self.answers = list(answers)
        self.asked: list[int] = []

    async def merge(self, task_id):
        self.asked.append(task_id)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


STOPPED = Cleared(held="All agents are stopped.")
NOT_READ = Cleared(held="It could not be read.", unread=True)


async def held(w, why):
    """Until the landing waits for `why`, and asked again since."""
    async with asyncio.timeout(5):
        while (found := await w.landings.get(12)) is None or found.waiting != why:
            await asyncio.sleep(0.001)
        asked = len(w.service._clearance.asked)
        while len(w.service._clearance.asked) < asked + 2:
            await asyncio.sleep(0.001)
    return found


@pytest.mark.parametrize("answer", [STOPPED, NOT_READ])
async def test_a_merge_that_may_not_go_on_now_waits_and_then_lands(answer):
    clearance = Answers(answer)
    w = await setup(clearance=clearance)
    w.service.task_moved(12, "done", "security")

    waits = await held(w, answer.held)

    assert waits.status is LandingStatus.LANDING and waits.pull_number is None
    assert w.lander.lands == [] and w.heard.failures == []
    clearance.answers = [CLEAR]
    await w.service.settled()
    landed = await w.landings.get(12)
    assert (landed.status, landed.waiting) == (LandingStatus.LANDED, None)
    assert len(w.lander.lands) == 1


async def test_a_merge_its_person_may_not_make_any_more_fails_with_the_reason():
    w = await setup(clearance=Answers(Cleared(refused="You may not land it.")))

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (
        LandingStatus.FAILED,
        "You may not land it.",
    )
    assert w.lander.lands == [] and w.heard.landed == []


async def test_a_held_merge_ends_when_its_task_leaves_the_column():
    w = await setup(clearance=Answers(STOPPED))
    w.service.task_moved(12, "done", "security")
    await held(w, STOPPED.held)

    w.tasks.stage = "qa"
    w.service.task_moved(12, "qa", "done")
    async with asyncio.timeout(5):
        await w.service.settled()

    assert w.lander.lands == []
    ended = await w.landings.get(12)
    assert ended is None or ended.status is not LandingStatus.LANDING


async def test_a_held_merge_with_no_pull_request_is_for_a_retry_after_a_restart():
    """What its branch holds by then is not what was there when the landing began."""
    w = await setup(clearance=Answers(CLEAR))
    await put(
        w,
        TaskLanding(
            12,
            10,
            LandingStatus.LANDING,
            "work/12-fix-login",
            T0,
            "main",
            waiting=STOPPED.held,
        ),
    )

    await w.service.adopt()
    await w.service.settled()

    failed = await w.landings.get(12)
    assert failed.status is LandingStatus.FAILED and "Retry" in failed.error
    assert w.lander.lands == []
