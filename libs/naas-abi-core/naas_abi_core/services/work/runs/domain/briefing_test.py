import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.runs.adapters.contracts.runs_contract import spec
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_brief_repository import (
    InMemoryBriefRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
    Session,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.briefing import RESTARTED, BriefingService
from naas_abi_core.services.work.runs.domain.models import (
    Availability,
    BriefStatus,
    FileInfo,
    InstructionLayer,
    InstructionLevel,
    NoteInfo,
    ProjectInfo,
    RunRefused,
    SecretInfo,
    SessionBlocked,
    SessionFailed,
    SessionState,
    TaskInfo,
    availability,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
WEB = ProjectInfo(
    10,
    "web",
    "Acme",
    (InstructionLayer(InstructionLevel.PROJECT, "web", "Use pnpm."),),
    workspace_id="acme",
)
AGENT = "session-agent"
REVIEWER = "session-reviewer"


class Tasks:
    def __init__(self, *tasks: TaskInfo) -> None:
        self.tasks = {t.id: t for t in tasks}
        self.written: dict[int, list[NoteInfo]] = {}
        self.attached: dict[int, list[FileInfo]] = {}
        self.projects = [10]

    async def task(self, task_id):
        if task_id not in self.tasks:
            raise LookupError(task_id)
        return self.tasks[task_id]

    async def project_ids(self):
        return list(self.projects)

    async def notes(self, task_id):
        await self.task(task_id)
        return self.written.get(task_id, [])

    async def files(self, task_id):
        await self.task(task_id)
        return self.attached.get(task_id, [])

    def change(self, task_id, **changes):
        self.tasks[task_id] = dataclasses.replace(self.tasks[task_id], **changes)


class Projects:
    async def project(self, project_id):
        return WEB


class Secrets:
    def __init__(self, by_project) -> None:
        self.by_project = by_project

    async def secrets(self, project_id):
        return list(self.by_project.get(project_id, []))


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self):
        return self.now


class Sessions(InMemoryRuns):
    """The agent sessions linked by hand: each idle unless told otherwise."""

    def __init__(self) -> None:
        super().__init__()
        for session_id in (AGENT, REVIEWER):
            self.sessions[session_id] = Session(
                session_id, spec(session_id), SessionState.IDLE
            )

    def put(self, session_id: str, state: SessionState | None) -> None:
        """The session's state, or None: the agent session service knows it no more."""
        if state is None:
            self.sessions.pop(session_id, None)
        else:
            self.set_state(session_id, state)


STANDARD, _ = seeded()


def task(**changes):
    base = {
        "id": 12,
        "project_id": 10,
        "title": "Fix the login redirect",
        "description": "Users land on /home.",
        "agents": (AGENT,),
        "choices": {},
        "stage": "in_progress",
        "workflow": STANDARD,
    }
    return TaskInfo(**{**base, **changes})


async def setup(*tasks, sessions=None, briefs=None, secrets=None):
    source, clock = Tasks(*(tasks or (task(),))), Clock()
    sessions = sessions if sessions is not None else Sessions()
    briefs = briefs if briefs is not None else InMemoryBriefRepository()
    service = BriefingService(
        source, Projects(), sessions, briefs, clock=clock, secrets=secrets
    )
    changes: list[None] = []
    service.on_change(lambda: changes.append(None))
    return service, source, sessions, briefs, clock, changes


async def recheck(service):
    service.recheck()
    await service.settled()


def prompts(sessions):
    return [session_id for session_id, _ in sessions.prompted]


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (SessionState.IDLE, Availability.READY),
        (SessionState.READY, Availability.READY),
        (SessionState.RUNNING, Availability.WORKING),
        (SessionState.WAITING, Availability.BLOCKED),
        (SessionState.STARTING, Availability.UNKNOWN),
        (SessionState.RESUMING, Availability.UNKNOWN),
        (SessionState.CLOSED, Availability.GONE),
        (SessionState.FAILED, Availability.GONE),
        (None, Availability.GONE),  # a session the agent session service doesn't know
    ],
)
def test_whether_an_agent_can_take_a_brief_comes_from_its_session_s_state(
    state, expected
):
    assert availability(state) is expected


async def test_an_idle_agent_is_briefed_at_once_in_its_session():
    service, _, sessions, briefs, _, changes = await setup()

    brief = await service.brief(12, AGENT)

    [(session_id, text)] = sessions.prompted
    assert session_id == AGENT
    assert '"Fix the login redirect"' in text and "Users land on /home." in text
    assert "The task is in the In progress stage." in text
    assert "task.move review" in text
    assert "Use pnpm." in text
    assert (
        brief.status,
        brief.project_id,
        brief.session_id,
        brief.requested_at,
        brief.sent_at,
    ) == (BriefStatus.SENT, 10, AGENT, T0, T0)
    assert await briefs.of_task(12) == [brief]
    assert changes


async def test_the_brief_carries_the_task_s_notes():
    service, tasks, sessions, *_ = await setup()
    tasks.written[12] = [NoteInfo("review", "`login.py:12` leaks the token", T0)]

    await service.brief(12, AGENT)

    [(_, text)] = sessions.prompted
    assert "leaks the token" in text


async def test_the_brief_lists_the_task_s_files():
    service, tasks, sessions, *_ = await setup()
    tasks.attached[12] = [FileInfo("spec.pdf", 2048, T0)]

    await service.brief(12, AGENT)

    [(_, text)] = sessions.prompted
    assert "- spec.pdf, 2 KB, attached by me" in text and "task.files" in text


async def test_the_brief_lists_the_project_s_secrets_by_name():
    secret = SecretInfo("STRIPE_KEY", "project", "Stripe test key", T0)
    service, _, sessions, *_ = await setup(secrets=Secrets({10: [secret]}))

    await service.brief(12, AGENT)

    [(_, text)] = sessions.prompted
    assert "STRIPE_KEY" in text and "Stripe test key" in text


async def test_an_agent_joining_a_task_in_the_column_that_lands_hears_of_no_secrets():
    secret = SecretInfo("STRIPE_KEY", "project", "Stripe test key", T0)
    service, _, sessions, *_ = await setup(
        task(stage="done"), secrets=Secrets({10: [secret]})
    )

    await service.brief(12, AGENT)

    [(_, text)] = sessions.prompted
    assert "STRIPE_KEY" not in text


async def test_the_brief_of_a_subtask_knows_its_family():
    parent = task(id=31, title="Big job", agents=(), subtasks=(12,))
    service, _, sessions, *_ = await setup(task(parent_id=31), parent)

    await service.brief(12, AGENT)

    [(_, text)] = sessions.prompted
    assert '"Big job"' in text and "task.family" in text


async def test_each_agent_of_a_task_is_briefed_on_its_own():
    service, _, sessions, briefs, *_ = await setup(
        task(agents=(AGENT, REVIEWER), stage="review")
    )
    sessions.put(AGENT, SessionState.RUNNING)

    building = await service.brief(12, AGENT)
    reviewing = await service.brief(12, REVIEWER)

    assert prompts(sessions) == [REVIEWER]
    assert (building.status, reviewing.status) == (
        BriefStatus.WAITING,
        BriefStatus.SENT,
    )
    assert await briefs.of_task(12) == [building, reviewing]


@pytest.mark.parametrize("state", [SessionState.RUNNING, SessionState.STARTING])
async def test_a_busy_agent_gets_its_brief_once_idle_with_the_task_as_it_is_then(
    state,
):
    service, tasks, sessions, briefs, clock, _ = await setup()
    sessions.put(AGENT, state)

    waiting = await service.brief(12, AGENT)
    await recheck(service)  # still busy: nothing goes out
    assert (waiting.status, sessions.prompted) == (BriefStatus.WAITING, [])

    tasks.change(12, description="Users land on /home, then /login.", stage="review")
    sessions.put(AGENT, SessionState.IDLE)
    clock.now = T0 + timedelta(minutes=3)
    await recheck(service)

    [(_, text)] = sessions.prompted
    assert "Users land on /home, then /login." in text and "task.move security" in text
    [sent] = await briefs.of_task(12)
    assert (sent.status, sent.requested_at, sent.sent_at) == (
        BriefStatus.SENT,
        T0,
        T0 + timedelta(minutes=3),
    )
    assert await briefs.waiting(10) == []


@pytest.mark.parametrize(
    ("the_task", "state", "reason"),
    [
        (task(agents=()), SessionState.IDLE, "This agent isn't linked to the task."),
        (
            task(agents=(REVIEWER,)),
            SessionState.IDLE,
            "This agent isn't linked to the task.",
        ),
        (task(), SessionState.WAITING, "Answer its request first."),
        (task(), SessionState.CLOSED, "The agent is gone."),
        (task(), None, "The agent is gone."),
    ],
)
async def test_briefs_that_cannot_go_out_are_refused_with_the_reason(
    the_task, state, reason
):
    service, _, sessions, briefs, *_ = await setup(the_task)
    sessions.put(AGENT, state)

    with pytest.raises(RunRefused, match=reason):
        await service.brief(12, AGENT)

    assert (sessions.prompted, await briefs.of_task(12)) == ([], [])


async def test_unknown_tasks():
    service, *_ = await setup()

    with pytest.raises(LookupError):
        await service.brief(99, AGENT)


async def test_asking_again_replaces_the_waiting_brief_and_it_goes_out_once():
    service, _, sessions, briefs, clock, _ = await setup()
    sessions.put(AGENT, SessionState.RUNNING)
    await service.brief(12, AGENT)
    clock.now = T0 + timedelta(minutes=1)
    await service.brief(12, AGENT)

    sessions.put(AGENT, SessionState.IDLE)
    for _ in range(5):
        service.recheck()
    await service.settled()

    assert len(sessions.prompted) == 1
    [sent] = await briefs.of_task(12)
    assert sent.requested_at == T0 + timedelta(minutes=1)


@pytest.mark.parametrize(
    "state", [SessionState.WAITING, SessionState.RESUMING, SessionState.RUNNING]
)
async def test_a_waiting_brief_keeps_waiting_while_the_agent_cannot_take_it(state):
    service, _, sessions, briefs, *_ = await setup()
    sessions.put(AGENT, SessionState.RUNNING)
    await service.brief(12, AGENT)

    sessions.put(AGENT, state)
    await recheck(service)

    assert sessions.prompted == []
    assert [b.task_id for b in await briefs.waiting(10)] == [12]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            lambda tasks, sessions: tasks.change(12, agents=(REVIEWER,)),
            "The agent was unlinked before it could be briefed.",
        ),
        # The work service unlinks an agent whose session ended: it still reads as ended.
        (
            lambda tasks, sessions: (
                tasks.change(12, agents=()),
                sessions.put(AGENT, SessionState.CLOSED),
            ),
            "The agent's session ended before it could be briefed.",
        ),
        (lambda tasks, sessions: tasks.tasks.pop(12), "The task was deleted."),
        (
            lambda tasks, sessions: tasks.change(12, agents=(), archived=True),
            "The task was archived.",
        ),
    ],
)
async def test_a_waiting_brief_fails_when_its_agent_leaves_the_task(change, reason):
    service, tasks, sessions, briefs, *_ = await setup(task(agents=(AGENT, REVIEWER)))
    sessions.put(AGENT, SessionState.RUNNING)
    await service.brief(12, AGENT)

    change(tasks, sessions)
    await recheck(service)
    if AGENT in sessions.sessions:
        sessions.put(AGENT, SessionState.IDLE)
    await recheck(service)

    [failed] = await briefs.of_task(12)
    assert (failed.status, failed.error, failed.sent_at) == (
        BriefStatus.FAILED,
        reason,
        None,
    )
    assert sessions.prompted == []


async def test_failures_to_send_are_recorded_with_their_reason():
    sessions = Sessions()
    sessions.fail("prompt", SessionFailed("The agent session has ended."))
    service, _, _, briefs, *_ = await setup(sessions=sessions)

    brief = await service.brief(12, AGENT)

    assert (brief.status, brief.error) == (
        BriefStatus.FAILED,
        "The agent session has ended.",
    )
    assert await briefs.of_task(12) == [brief]


async def test_an_agent_that_stopped_at_a_request_meanwhile_keeps_its_brief_waiting():
    sessions = Sessions()
    sessions.fail("prompt", SessionBlocked("The agent waits for an answer."))
    service, _, _, briefs, *_ = await setup(sessions=sessions)

    brief = await service.brief(12, AGENT)
    assert brief.status is BriefStatus.WAITING

    await recheck(service)
    [sent] = await briefs.of_task(12)
    assert sent.status is BriefStatus.SENT


async def test_waiting_briefs_survive_a_restart():
    briefs = InMemoryBriefRepository()
    before, _, sessions, *_ = await setup(briefs=briefs)
    sessions.put(AGENT, SessionState.RUNNING)
    await before.brief(12, AGENT)

    after, _, fresh, *_ = await setup(
        briefs=briefs
    )  # the session reads idle: done by now
    await recheck(after)

    assert len(fresh.prompted) == 1
    [sent] = await briefs.of_task(12)
    assert sent.status is BriefStatus.SENT


async def test_waiting_briefs_are_read_project_by_project():
    service, tasks, sessions, *_ = await setup()
    sessions.put(AGENT, SessionState.RUNNING)
    await service.brief(12, AGENT)
    sessions.put(AGENT, SessionState.IDLE)

    tasks.projects = []  # the board lists no project: nothing is read
    await recheck(service)
    assert sessions.prompted == []

    tasks.projects = [10]
    await recheck(service)
    assert prompts(sessions) == [AGENT]


class Slow(Sessions):
    """Takes its time over AGENT's brief, until let go."""

    def __init__(self) -> None:
        super().__init__()
        self.began = asyncio.Event()
        self.go = asyncio.Event()

    async def prompt(self, session_id, text):
        self.prompted.append((session_id, text))
        if session_id == AGENT:
            self.began.set()
            await self.go.wait()


@pytest.mark.alone
@pytest.mark.parametrize("via", ["recheck", "request"])
async def test_a_brief_cut_off_mid_send_by_a_restart_is_never_sent_again(via):
    # Its agent may have taken it already: sent again, it would read it twice.
    briefs, slow = InMemoryBriefRepository(), Slow()
    before, *_ = await setup(sessions=slow, briefs=briefs)
    request = None
    if via == "recheck":
        slow.put(AGENT, SessionState.RUNNING)
        await before.brief(12, AGENT)
        slow.put(AGENT, SessionState.IDLE)
        before.recheck()
    else:
        request = asyncio.create_task(before.brief(12, AGENT))
    await asyncio.wait_for(slow.began.wait(), 1)
    assert [b.status for b in await briefs.of_task(12)] == [BriefStatus.SENDING]
    await before.close(grace=0.01)
    if request is not None:
        request.cancel()  # the process stopping

    after, _, fresh, *_ = await setup(briefs=briefs)
    await recheck(after)
    await recheck(after)

    assert fresh.prompted == []
    [left] = await briefs.of_task(12)
    assert (left.status, left.error) == (BriefStatus.FAILED, RESTARTED)


@pytest.mark.alone
async def test_a_brief_asked_for_before_the_first_recheck_after_a_restart_is_not_sent_again_at_once():
    briefs, slow = InMemoryBriefRepository(), Slow()
    before, *_ = await setup(sessions=slow, briefs=briefs)
    request = asyncio.create_task(before.brief(12, AGENT))
    await asyncio.wait_for(slow.began.wait(), 1)
    await before.close(grace=0.01)
    request.cancel()  # the process stopping

    after, _, fresh, *_ = await setup(briefs=briefs)
    with pytest.raises(RunRefused, match="restarted while sending it"):
        await after.brief(12, AGENT)

    assert fresh.prompted == []
    [left] = await briefs.of_task(12)
    assert (left.status, left.error) == (BriefStatus.FAILED, RESTARTED)
    # Asked again, knowing it: it goes out.
    await after.brief(12, AGENT)
    assert prompts(fresh) == [AGENT]


@pytest.mark.alone
async def test_a_brief_on_its_way_holds_up_no_other_agent_and_is_not_sent_twice():
    slow = Slow()
    service, _, _, briefs, *_ = await setup(
        task(agents=(AGENT, REVIEWER)), sessions=slow
    )
    sending = asyncio.create_task(service.brief(12, AGENT))
    await asyncio.wait_for(slow.began.wait(), 1)

    with pytest.raises(
        RunRefused, match="A brief is already on its way to this agent."
    ):
        await service.brief(12, AGENT)
    other = await asyncio.wait_for(service.brief(12, REVIEWER), 1)
    await recheck(service)

    assert other.status is BriefStatus.SENT
    slow.go.set()
    assert (await sending).status is BriefStatus.SENT
    assert prompts(slow) == [AGENT, REVIEWER]
    assert {b.status for b in await briefs.of_task(12)} == {BriefStatus.SENT}


async def test_rechecks_with_nothing_waiting_change_nothing():
    service, _, sessions, _, _, changes = await setup()

    await recheck(service)

    assert (sessions.prompted, changes) == ([], [])


@pytest.mark.alone
async def test_closing_lets_a_brief_finish_but_never_waits_on_a_hung_session():
    class Hung(Sessions):
        async def prompt(self, session_id, text):
            await asyncio.Event().wait()

    hung = Hung()
    service, *_ = await setup(sessions=hung)
    hung.put(AGENT, SessionState.RUNNING)
    await service.brief(12, AGENT)
    hung.put(AGENT, SessionState.IDLE)
    service.recheck()
    await asyncio.sleep(0)

    await asyncio.wait_for(service.close(grace=0.01), 1)
