"""Starts and resumes that find no free place: they wait in one queue and begin by themselves, in their order."""

import contextlib
import contextvars
import dataclasses
import itertools
from datetime import timedelta

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    Caller,
    ForgeInfo,
    NotAsked,
    Recipient,
    RunRefused,
    RunStatus,
    SessionFailed,
    SessionState,
    SessionUnavailable,
)
from naas_abi_core.services.work.runs.domain.places import StartQueue
from naas_abi_core.services.work.runs.domain.service import (
    ASKER_NOT_READ,
    BUILT_ANEW,
    NO_WAIT_FOR_A_KEY,
    RunService,
)
from naas_abi_core.services.work.runs.domain.service_test import (
    BRANCH,
    ON_THE_FORGE,
    T0,
    WEB,
    Defaults,
    all_sessions,
    at_rest,
    brief_of,
    moved,
    session,
    setup,
    started,
    started_for,
    subtask,
    task,
)

pytestmark = pytest.mark.anyio

_person = contextvars.ContextVar("person", default="ada")


_caller: contextvars.ContextVar[Caller | None] = contextvars.ContextVar(
    "caller",
    default=Caller(),  # noqa: B039 - frozen
)


class Person:
    """`Acting` on a person and a caller of the test's own."""

    def who(self):
        return _person.get()

    def caller(self):
        return _caller.get()

    @contextlib.contextmanager
    def acting_for(self, person, caller=None):
        token, limits = _person.set(person), _caller.set(caller)
        try:
            yield
        finally:
            _person.reset(token)
            _caller.reset(limits)


class Sessions(InMemoryRuns):
    """`places` live agents at most. A person in `refused` may start nothing."""

    def __init__(self, places=1):
        super().__init__()
        self.places = places
        self.refused = {}
        self.starts = []  # whom each start or resume that took place was for
        self.callers = []  # and in whose call
        self.rights_asked = []  # whether it asked again for the right to start runs

    async def recipient(self, spec):
        return Recipient(_person.get(), ("KEY",))

    async def start(self, spec):
        if (why := self.refused.get(_person.get())) is not None:
            raise SessionFailed(why)
        given = await super().start(spec)
        self.rights_asked.append(spec.ask_right)
        self.starts.append((_person.get(), spec.task_id, spec.agent))
        self.callers.append(_caller.get())
        return dataclasses.replace(given, secret_keys=("KEY",))

    async def resume(
        self, session_id, prompt, task_id=None, asker=None, ask_right=False
    ):
        given = await super().resume(session_id, prompt, task_id, asker=asker)
        self.rights_asked.append(ask_right)
        self.starts.append((_person.get(), task_id, "resumed"))
        self.callers.append(_caller.get())
        return given


def ticking():
    """Each read of the time is a second later."""
    seconds = itertools.count(1)
    return lambda: T0 + timedelta(seconds=next(seconds))


async def world(*tasks, places=1, **settings):
    """The tasks of one workspace, in an engine with `places` places, all taken by agents of no task."""
    sessions = settings.pop("sessions", None) or Sessions(places)
    queue = settings.pop("queue", None) or StartQueue(0.0)
    w = await setup(
        *tasks,
        sessions=sessions,
        places=queue,
        acting=Person(),
        clock=settings.pop("clock", None) or ticking(),
        **settings,
    )
    w.queue = queue
    return w


async def rest(*worlds):
    for _ in range(3):
        for w in worlds:
            await w.service.settled()
            await w.queue.settled()


async def frees(w, run):
    """The run's agent stops: its place is free."""
    await w.service.stop(run.id)
    await rest(w)


async def shown(w, task_id=12):
    [run, *_] = await all_sessions(w, task_id)
    return run.shown.value, run.ahead


def change(w, task_id=12, **changes):
    w.tasks.by_id[task_id] = dataclasses.replace(w.tasks.by_id[task_id], **changes)


OTHER = {"id": 7, "title": "Another task"}


async def full(*tasks, **settings):
    """A world whose only place has the agent of task 7."""
    w = await world(*tasks, task(**OTHER), **settings)
    w.holder = await started(w, "scoping", 7)
    assert w.holder.status is RunStatus.RUNNING
    return w


async def test_a_start_with_no_free_place_waits_then_begins_by_itself():
    w = await full(task())
    at_rest(w, w.holder)  # an idle agent keeps its place

    run = await started(w, "scoping")
    await rest(w)

    assert (run.status, run.person, run.wait.ahead) == (RunStatus.WAITING, "ada", 0)
    assert (run.live, run.session_id, run.error) == (True, None, None)
    assert w.sessions.stopped == [] and w.sessions.cancelled == []

    await frees(w, w.holder)

    now = await session(w, run.id)
    assert (now.status, now.wait, now.ahead) == (RunStatus.RUNNING, None, None)
    assert now.secret_keys == ("KEY",)
    assert w.tasks.agents() == (now.session_id,)
    assert w.sessions.starts[-1] == ("ada", 12, "scoping")


async def test_three_starts_of_two_workspaces_begin_in_their_order():
    sessions, queue, clock = Sessions(), StartQueue(0.0), ticking()
    shared = {"sessions": sessions, "queue": queue, "clock": clock}
    one = await full(task(), task(id=14, title="Third"), **shared)
    two = await world(task(id=13, title="Second"), **shared)
    for w, number in ((one, 12), (two, 13), (one, 14)):
        await started(w, "scoping", number)
    await rest(one, two)
    assert await shown(one) == ("waiting", 0)
    assert await shown(two, 13) == ("waiting", 1)
    assert await shown(one, 14) == ("waiting", 2)

    order = []
    running = (one, one.holder)
    for w, number in ((one, 12), (two, 13), (one, 14)):
        await running[0].service.stop(running[1].id)
        await rest(one, two)
        [run] = await all_sessions(w, number)
        assert run.status is RunStatus.RUNNING
        order.append(queue.size)
        running = (w, run)
        if number == 12:  # the numbers of the others are saved again
            assert await shown(two, 13) == ("waiting", 0)
            assert await shown(one, 14) == ("waiting", 1)

    assert order == [2, 1, 0]
    assert [number for _, number, _ in sessions.starts] == [7, 12, 13, 14]


async def test_a_new_start_goes_behind_those_that_wait():
    w = await full(task(), task(id=13, title="Second"))
    await started(w, "scoping")
    await rest(w)
    w.queue._opened = False  # the place is free, and the first start not tried yet
    w.sessions.places = 2

    await started(w, "scoping", 13)

    assert await shown(w, 13) == ("waiting", 1)
    assert [number for _, number, _ in w.sessions.starts] == [7]


async def test_a_waiting_build_holds_no_branch_and_is_made_from_the_task_as_it_is_then():
    w = await full(task(stage="ready"))
    run = await started(w, "build")
    await rest(w)
    assert (await session(w, run.id)).status is RunStatus.WAITING
    assert w.tasks.by_id[12].stage == "in_progress"
    waiting = await session(w, run.id)
    assert (waiting.branch, waiting.base, waiting.secret_keys) == (None, None, ())
    change(w, target="release", description="Users land on /start.")
    w.tasks.note("you", "Keep the old route.", T0 + timedelta(minutes=5))

    await frees(w, w.holder)

    now = await session(w, run.id)
    assert (now.status, now.branch, now.base) == (RunStatus.RUNNING, BRANCH, "release")
    assert "Users land on /start." in brief_of(w, now)
    assert "Keep the old route." in brief_of(w, now)


async def test_a_build_that_waited_is_cut_from_the_forge_s_default_as_it_is_then():
    defaults = Defaults()
    w = await full(task(stage="ready"), project=ON_THE_FORGE, defaults=defaults)
    run = await started(w, "build")
    await rest(w)
    assert (await session(w, run.id)).status is RunStatus.WAITING
    defaults.name = "next"

    await frees(w, w.holder)

    now = await session(w, run.id)
    assert (now.status, now.base) == (RunStatus.RUNNING, "next")
    assert w.tasks.by_id[12].base == "next"


async def test_a_build_that_waited_for_a_repository_with_no_default_branch_fails_once():
    defaults = Defaults()
    w = await full(task(stage="ready"), project=ON_THE_FORGE, defaults=defaults)
    run = await started(w, "build")
    await rest(w)
    defaults.name = None

    await frees(w, w.holder)

    [failed] = await all_sessions(w)
    assert (failed.id, failed.status) == (run.id, RunStatus.FAILED)
    assert "it has no branch yet. Start the build again" in failed.error
    assert (w.tasks.by_id[12].base, w.queue.size) == (None, 0)


@pytest.mark.parametrize("free", [False, True], ids=["no free place", "a free place"])
async def test_builds_that_wait_keep_their_positions_while_the_forge_does_not_answer(
    free,
):
    defaults = Defaults()
    builds = (task(stage="ready"), task(id=13, stage="ready"))
    w = await full(*builds, project=ON_THE_FORGE, defaults=defaults)
    runs = [await started(w, "build", number) for number in (12, 13)]
    await rest(w)
    defaults.down, defaults.asked = True, []

    if free:
        await frees(w, w.holder)
    else:
        w.queue.poke()
        await rest(w)

    assert defaults.asked  # a pass took place
    for ahead, (number, run) in enumerate(zip((12, 13), runs, strict=True)):
        [waits] = await all_sessions(w, number)
        assert (waits.id, waits.error) == (run.id, None)
        assert await shown(w, number) == ("waiting", ahead)
        assert (waits.branch, waits.base, waits.wait.since) == (
            None,
            None,
            run.wait.since,
        )
        assert w.tasks.by_id[number].base is None

    # The forge answers: the first one takes the place, then the next one.
    defaults.down = False
    if free:
        w.queue.poke()
        await rest(w)
    else:
        await frees(w, w.holder)
    first = await session(w, runs[0].id)
    assert (first.status, first.base) == (RunStatus.RUNNING, "trunk")
    assert await shown(w, 13) == ("waiting", 0)
    await frees(w, first)
    assert (await session(w, runs[1].id)).status is RunStatus.RUNNING


async def reviewed_once(**settings):
    """Task 12 was in Review once, its agent stopped as it left, and it comes back while no place is free."""
    w = await world(task(stage="ready"), task(**OTHER), places=2, **settings)
    build = await started(w, "build")
    at_rest(w, build)
    await moved(w, "review", since=T0)
    [review] = [r for r in await all_sessions(w) if r.agent == "review"]
    at_rest(w, review)
    await moved(w, "in_progress", since=T0)
    [build] = [r for r in await all_sessions(w) if r.agent == "build"]
    at_rest(w, build)
    review = await session(w, review.id)
    assert review.status is RunStatus.STOPPED
    w.sessions.places = 1
    w.holder = await started(w, "scoping", 7)
    if w.holder.status is not RunStatus.RUNNING:  # the builder's place
        w.sessions.places = 2
        w.service.place_free()
        await rest(w)
        w.holder = await session(w, w.holder.id)
        w.sessions.places = 1
    await moved(w, "review", since=T0 + timedelta(minutes=1))
    await rest(w)
    return w, review


async def test_a_second_round_with_no_free_place_waits_then_hears_the_notes_of_its_wait():
    w, before = await reviewed_once()
    waiting = await session(w, before.id)
    assert (waiting.status, waiting.session_id) == (
        RunStatus.WAITING,
        before.session_id,
    )
    assert waiting.secret_keys == before.secret_keys == ("KEY",)
    w.tasks.note("you", "Look at the redirect too.", T0 + timedelta(minutes=9))

    await frees(w, w.holder)

    now = await session(w, before.id)
    assert (now.status, now.session_id) == (RunStatus.RUNNING, before.session_id)
    assert (now.secret_keys, now.ended_at) == (("KEY",), None)
    session_id, told = w.sessions.resumed[-1]
    assert session_id == before.session_id
    assert "Look at the redirect too." in told
    assert len(started_for(w, "review")) == 1


MINE, COORDINATOR = Asker(("a_kind",)), Asker((), "sa_1", "coordinator")


@pytest.mark.parametrize("asker", [MINE, COORDINATOR, None])
async def test_a_start_that_waited_says_who_asked_for_it(asker):
    w = await full(task())
    w.sessions.asks = asker
    run = await started(w, "scoping")
    await rest(w)
    assert (await session(w, run.id)).wait.asker == asker
    w.sessions.asks = Asker(("another",))  # only the first ask counts

    await frees(w, w.holder)

    assert (await session(w, run.id)).status is RunStatus.RUNNING
    assert w.sessions.started[-1].asker == asker
    assert w.sessions.started[0].asker is None  # it found a place at once


async def test_a_resume_that_waited_says_who_asked_for_it():
    sessions = Sessions()
    sessions.asks = MINE
    w, before = await reviewed_once(sessions=sessions)
    assert (await session(w, before.id)).wait.asker == MINE

    await frees(w, w.holder)

    assert (await session(w, before.id)).status is RunStatus.RUNNING
    assert w.sessions.resumed_for[-1] == MINE


async def stopped_by_you(*tasks, agent="scoping", **settings):
    """Task 12's agent, which you stopped, in an engine whose only place another agent has."""
    w = await world(*tasks, task(**OTHER), places=2, **settings)
    run = await started(w, agent)
    await rest(w)
    await w.service.stop(run.id)
    w.sessions.places = 1
    w.holder = await started(w, "scoping", 7)
    assert w.holder.status is RunStatus.RUNNING
    return w, await session(w, run.id)


async def test_only_what_you_asked_for_by_hand_asks_for_your_right_again():
    """A start or a resume by hand, once it waited. One of the service for a move did not need it with no wait."""
    w = await full(task())
    await started(w, "scoping")
    await rest(w)
    await frees(w, w.holder)
    assert w.sessions.rights_asked == [False, True]

    w, run = await stopped_by_you(task())
    await w.service.resume(run.id)
    await rest(w)
    await frees(w, w.holder)
    assert w.sessions.rights_asked == [False, False, True]

    w, before = await reviewed_once()
    await frees(w, w.holder)
    assert (await session(w, before.id)).status is RunStatus.RUNNING
    assert w.sessions.rights_asked[-1] is False


@pytest.mark.parametrize("resumes", [False, True], ids=["start", "resume"])
async def test_a_wait_for_someone_who_can_not_be_read_fails_and_says_so(resumes):
    w, before = await stopped_by_you(task())
    asker = w.sessions.asker

    async def fails(workspace_id, project_id):
        raise ConnectionError("no answer")

    w.sessions.asker = fails
    if resumes:
        run = await w.service.resume(before.id)
    else:
        run = await started(w, "scoping")
    await rest(w)

    now = await session(w, run.id)
    if resumes:
        why = "Couldn't resume it: " + ASKER_NOT_READ[0].lower() + ASKER_NOT_READ[1:]
        kept = dataclasses.replace(before, error=why, version=now.version)
        assert now == kept
    else:
        assert (now.status, now.error) == (RunStatus.FAILED, ASKER_NOT_READ)
    assert w.queue.size == 0
    # It can be asked for again.
    w.sessions.asker = asker
    again = await started(w, "scoping")
    await rest(w)
    assert (await session(w, again.id)).status is RunStatus.WAITING


@pytest.mark.parametrize("places", [2, 1], ids=["a place", "no place"])
async def test_a_builder_of_a_split_task_that_you_resume_runs_also_after_a_wait(places):
    w, build = await stopped_by_you(task(stage="ready"), agent="build")
    w.tasks.by_id[13] = subtask(13)
    change(w, subtasks=(13,))
    w.sessions.places = places

    await w.service.resume(build.id)
    await rest(w)
    w.service.board_changed()
    await rest(w)
    if places == 1:
        assert (await shown(w))[0] == "waiting"
        await frees(w, w.holder)

    now = await session(w, build.id)
    assert (now.status, now.error) == (RunStatus.RUNNING, None)


@pytest.mark.parametrize("places", [2, 1], ids=["a place", "no place"])
async def test_an_agent_its_workflow_lost_that_you_resume_runs_also_after_a_wait(
    places,
):
    w, run = await stopped_by_you(task())
    flow = w.tasks.by_id[12].workflow
    columns = tuple(
        dataclasses.replace(
            column, agents=tuple(a for a in column.agents if a.id != "scoping")
        )
        for column in flow.columns
    )
    change(w, workflow=dataclasses.replace(flow, columns=columns))
    w.sessions.places = places

    await w.service.resume(run.id)
    await rest(w)
    if places == 1:
        assert (await shown(w))[0] == "waiting"
        await frees(w, w.holder)

    assert (await session(w, run.id)).status is RunStatus.RUNNING


async def test_a_resume_of_yours_that_a_link_refuses_after_its_wait_says_why():
    w, build = await stopped_by_you(task(stage="ready"), agent="build")
    await w.service.resume(build.id)
    await rest(w)
    await comes_after(w)
    await rest(w)

    await frees(w, w.holder)

    now = await session(w, build.id)
    assert now.status is RunStatus.STOPPED and w.queue.size == 0
    assert now.error.startswith("Couldn't resume it: #12 waits for 9")


async def test_a_round_that_gets_a_new_agent_after_its_wait_says_nothing_on_the_old_one():
    """The builder built again meanwhile: a new reviewer starts, as with no wait, and nothing failed."""
    w, before = await reviewed_once()
    w.service._goes_on = lambda *args: False

    await frees(w, w.holder)

    runs = [r for r in await all_sessions(w) if r.agent == "review"]
    assert [r.status for r in runs] == [RunStatus.RUNNING, RunStatus.STOPPED]
    assert runs[1] == dataclasses.replace(before, version=runs[1].version)


async def test_a_resume_that_waited_and_is_stopped_is_the_ended_run_it_was():
    w, before = await reviewed_once()

    ended = await w.service.stop(before.id)

    now = await session(w, before.id)
    assert ended == now == dataclasses.replace(before, version=now.version)
    assert w.queue.size == 0


async def test_you_stop_a_start_that_waits_and_nothing_stays():
    w = await full(task())
    run = await started(w, "scoping")
    await rest(w)

    stopped = await w.service.stop(run.id)
    await frees(w, w.holder)

    assert (stopped.id, stopped.status) == (run.id, RunStatus.STOPPED)
    assert await all_sessions(w) == [] and w.queue.size == 0
    assert [number for _, number, _ in w.sessions.starts] == [7]


async def leaves(w):
    await moved(w, "incoming")


async def held(w):
    change(w, held="you hold it")
    w.service.board_changed()


async def archived(w):
    change(w, archived=True)
    w.service.task_archived(12)


async def deleted(w):
    del w.tasks.by_id[12]
    w.service.task_deleted(12)


async def comes_after(w):
    change(w, starts_after="Waits for 9")
    w.service.board_changed()


@pytest.mark.parametrize("ends", [leaves, held, archived, deleted])
async def test_nothing_starts_once_the_task_has_no_need_of_it(ends):
    w = await full(task())
    run = await started(w, "scoping")
    await rest(w)

    await ends(w)
    await rest(w)
    await frees(w, w.holder)

    assert await w.runs.get(run.id) is None
    assert w.queue.size == 0
    assert [number for _, number, _ in w.sessions.starts] == [7]


@pytest.mark.parametrize("ends", [comes_after, "subtask"])
async def test_a_build_that_waits_ends_when_a_link_or_a_subtask_holds_it(ends):
    w = await full(task(stage="ready"))
    run = await started(w, "build")
    await rest(w)

    if ends == "subtask":
        w.tasks.by_id[13] = subtask(13)
        change(w, subtasks=(13,))
        w.service.board_changed()
    else:
        await ends(w)
    await rest(w)

    assert await w.runs.get(run.id) is None and w.queue.size == 0


async def test_a_task_that_comes_back_to_its_column_waits_again_for_that_stay():
    w = await full(task(stage="ready"))
    await moved(w, "in_progress")
    await rest(w)
    [first] = await all_sessions(w)

    since = T0 + timedelta(minutes=1)
    w.tasks.put_in("ready")
    w.service.task_moved(12, "ready", "in_progress")
    change(w, stage="in_progress", stage_since=since)
    w.service.task_moved(12, "in_progress", "ready", entered=since)
    await rest(w)

    # The clock of the test is before the new stay: only its own start counts.
    runs = await all_sessions(w)
    assert first.id not in [run.id for run in runs]


async def test_a_place_and_a_start_that_fails_the_next_one_is_tried():
    w = await full(*(task(id=n, title=f"Task {n}") for n in (12, 13, 14)))
    for number in (12, 13, 14):
        await started(w, "scoping", number)
    await rest(w)
    w.sessions.fail("start", "The gateway did not answer.")

    await frees(w, w.holder)

    [failed] = await all_sessions(w, 12)
    assert (failed.status, failed.error) == (
        RunStatus.FAILED,
        "The gateway did not answer.",
    )
    assert (failed.wait, failed.secret_keys) == (None, ())
    assert failed.ended_at is not None
    assert (await shown(w, 13), await shown(w, 14)) == (
        ("running", None),
        ("waiting", 0),
    )


async def test_a_start_that_fails_with_places_free_never_waits():
    w = await world(task(), places=4)
    w.sessions.fail("start", SessionUnavailable("This engine runs no agents."))

    run = await started(w, "scoping")
    await rest(w)

    assert (run.status, run.error) == (RunStatus.FAILED, "This engine runs no agents.")
    assert w.queue.size == 0


@pytest.mark.parametrize(
    "error",
    [NotAsked("No project."), SessionUnavailable("Not served now.")],
    ids=["a read of the work service", "the service does not serve"],
)
async def test_a_try_that_asks_nothing_changes_nothing(error):
    w = await full(task(), task(id=13, title="Second"))
    await started(w, "scoping")
    await started(w, "scoping", 13)
    await rest(w)
    w.sessions.fail("start", error)

    await frees(w, w.holder)

    first = await shown(w)
    assert first == ("waiting", 0)
    [run] = await all_sessions(w)
    assert (run.branch, run.secret_keys, run.error) == (None, (), None)

    if (await shown(w, 13))[0] == "running":  # the pass went on
        [second] = await all_sessions(w, 13)
        await w.service.stop(second.id)
    w.service.place_free()
    await rest(w)
    assert await shown(w) == ("running", None)


async def test_a_board_that_can_not_be_read_decides_nothing():
    w = await full(task())
    run = await started(w, "scoping")
    await rest(w)
    read = w.tasks.notes

    async def fails(task_id):
        raise ConnectionError("no store")

    w.tasks.notes = fails
    await frees(w, w.holder)
    assert await shown(w) == ("waiting", 0)

    w.tasks.notes = read
    w.service.place_free()
    await rest(w)
    assert (await session(w, run.id)).status is RunStatus.RUNNING


async def test_a_resume_of_yours_that_waited_and_fails_says_why_and_can_be_made_again():
    w = await full(task())
    w.sessions.places = 2
    run = await started(w, "scoping")
    await w.service.stop(run.id)
    w.sessions.places = 1
    await w.service.resume(run.id)
    await rest(w)
    assert await shown(w) == ("waiting", 0)
    w.sessions.fail("resume", "The gateway did not answer.")

    await frees(w, w.holder)

    ended = await session(w, run.id)
    assert ended.status is RunStatus.STOPPED
    assert ended.error == "Couldn't resume it: The gateway did not answer."
    assert ended.secret_keys == ("KEY",)
    await w.service.resume(run.id)
    await rest(w)
    assert (await session(w, run.id)).status is RunStatus.RUNNING


async def test_a_round_whose_resume_fails_gets_a_new_agent_at_its_position():
    w, before = await reviewed_once()
    w.sessions.fail("resume", "The sandbox is gone.")

    await frees(w, w.holder)

    runs = [r for r in await all_sessions(w) if r.agent == "review"]
    assert [r.status for r in runs] == [RunStatus.RUNNING, RunStatus.STOPPED]
    assert runs[1].id == before.id and runs[1].error.startswith("Couldn't resume it")
    assert runs[0].session_id != before.session_id


@contextlib.contextmanager
def made_by(caller):
    token = _caller.set(caller)
    try:
        yield
    finally:
        _caller.reset(token)


@pytest.mark.parametrize("fails", [False, True], ids=["resumed", "a new agent"])
async def test_what_an_account_asked_for_is_tried_as_that_account(fails):
    """Also the new agent in the place of one that could not be resumed."""
    coordinator = Caller("sa_1", "coordinator")
    with made_by(coordinator):
        w, _ = await reviewed_once()
        w.sessions.callers.clear()
    if fails:
        w.sessions.fail("resume", "The sandbox is gone.")

    await frees(w, w.holder)

    [review, *_] = [r for r in await all_sessions(w) if r.agent == "review"]
    assert review.status is RunStatus.RUNNING
    assert w.sessions.callers == [coordinator]


@pytest.mark.parametrize("others", [False, True], ids=["no place", "others wait"])
@pytest.mark.parametrize("resumes", [False, True], ids=["start", "resume"])
async def test_a_call_whose_limits_end_with_it_never_waits(resumes, others):
    w, before = await stopped_by_you(task(), task(id=8, title="Third"))
    if others:
        await started(w, "scoping", 8)
        await rest(w)
    waiting = w.queue.size
    with made_by(None):
        if resumes:
            run = await w.service.resume(before.id)
        else:
            run = await started(w, "scoping")
        await rest(w)

    now = await session(w, run.id)
    if resumes:
        why = (
            f"Couldn't resume it: {NO_WAIT_FOR_A_KEY[0].lower()}{NO_WAIT_FOR_A_KEY[1:]}"
        )
        assert now == dataclasses.replace(before, error=why, version=now.version)
    else:
        assert (now.status, now.error) == (RunStatus.FAILED, NO_WAIT_FOR_A_KEY)
        assert (now.cloned, now.secret_keys) == (False, ())
    assert w.queue.size == waiting == int(others)
    # Another call may ask for it again.
    again = await started(w, "scoping")
    await rest(w)
    assert (await session(w, again.id)).status is RunStatus.WAITING


async def test_a_builder_that_waited_starts_anew_once_its_project_names_a_repository():
    """As with no wait: a session gets its clone only when it starts."""
    w = await world(task(stage="ready"), task(**OTHER), places=2)
    w.sessions.repository = False
    first = await started(w, "build")
    at_rest(w, first)
    await moved(w, "review")
    await rest(w)
    for run in await all_sessions(w):
        if run.live:
            at_rest(w, run)
            await w.service.stop(run.id)
    w.holder = await started(w, "scoping", 7)
    w.sessions.places = 1
    await moved(w, "in_progress", since=T0 + timedelta(minutes=1))
    await rest(w)
    assert (await session(w, first.id)).status is RunStatus.WAITING
    w.sessions.repository = True
    w.projects.the_project = dataclasses.replace(
        WEB, forge=ForgeInfo("acme/web"), default_branch="main"
    )

    await frees(w, w.holder)

    old, new = sorted(
        (r for r in await all_sessions(w) if r.agent == "build"),
        key=lambda r: r.started_at,
    )
    assert (old.id, old.cloned, old.error) == (first.id, False, None)
    assert not old.live and (new.status, new.cloned) == (RunStatus.RUNNING, True)
    told = [note.body for note in await w.tasks.notes(12)]
    assert told.count(BUILT_ANEW) == 1 and BUILT_ANEW in brief_of(w, new)


async def test_a_build_that_another_person_sends_back_says_that_it_starts_anew():
    """Another person never gets the session of the one before: the note is there all the same, as the earlier work is
    not in the clone of the new build."""
    w = await world(task(stage="ready"), places=2)
    w.sessions.repository = False
    first = await started(w, "build")
    at_rest(w, first)
    await moved(w, "review")
    await rest(w)
    w.sessions.repository = True
    w.projects.the_project = dataclasses.replace(
        WEB, forge=ForgeInfo("acme/web"), default_branch="main"
    )
    token = _person.set("grace")
    try:
        await moved(w, "in_progress", since=T0 + timedelta(minutes=1))
        await rest(w)
    finally:
        _person.reset(token)

    builds = [r for r in await all_sessions(w) if r.agent == "build"]
    [new] = [r for r in builds if r.id != first.id]
    assert (new.person, new.cloned) == ("grace", True)
    told = [note.body for note in await w.tasks.notes(12)]
    assert told.count(BUILT_ANEW) == 1 and BUILT_ANEW in brief_of(w, new)


async def restart(w):
    """The work service stops as it is, and another process adopts its board."""
    w.queue.drop()
    queue = StartQueue(0.0, opened=False)
    service = RunService(
        w.tasks,
        w.projects,
        w.sessions,
        w.runs,
        clock=ticking(),
        new_id=lambda: "after",
        recipes=w.service._recipes,
        landings=w.landings,
        secrets=w.secrets,
        places=queue,
        acting=Person(),
        poll=0.001,
        stop_wait=1.0,
    )
    w.tasks.on_link, w.tasks.on_unlink = service.agent_linked, service.agent_unlinked
    w.service, w.queue = service, queue
    token = _person.set(None)  # the engine
    try:
        await service.adopt()
        queue.open()
        await rest(w)
    finally:
        _person.reset(token)


async def test_a_restart_keeps_the_waits_their_order_and_their_person():
    w = await full(task(), task(id=13, title="Second"))
    token = _person.set("grace")
    first = await started(w, "scoping")
    _person.reset(token)
    second = await started(w, "scoping", 13)
    await rest(w)

    await restart(w)

    assert (await shown(w), await shown(w, 13)) == (("waiting", 0), ("waiting", 1))
    w.sessions.places = 3
    w.service.place_free()
    await rest(w)
    assert w.sessions.starts[1:] == [
        ("grace", 12, "scoping"),
        ("ada", 13, "scoping"),
    ]
    assert (await session(w, first.id)).person == "grace"
    assert (await session(w, second.id)).status is RunStatus.RUNNING


async def test_a_person_who_lost_the_right_meanwhile_starts_nothing():
    w = await full(task())
    run = await started(w, "scoping")
    await rest(w)
    await restart(w)
    w.sessions.refused["ada"] = "You may not start agents here."

    await frees(w, w.holder)

    failed = await session(w, run.id)
    assert (failed.status, failed.error) == (
        RunStatus.FAILED,
        "You may not start agents here.",
    )


async def test_a_restart_during_a_start_call_does_not_make_it_twice():
    w = await full(task())
    run = await started(w, "scoping")
    await rest(w)
    waiting = await session(w, run.id)
    await w.runs.save(
        dataclasses.replace(
            waiting,
            status=RunStatus.STARTING,
            wait=dataclasses.replace(waiting.wait, calling=True),
        )
    )

    await restart(w)

    failed = await session(w, run.id)
    assert (failed.status, failed.wait) == (RunStatus.FAILED, None)
    assert "restarted while it was starting" in failed.error


async def test_a_restart_during_a_resume_call_leaves_the_run_resumable():
    w, before = await reviewed_once()
    waiting = await session(w, before.id)
    await w.runs.save(
        dataclasses.replace(
            waiting,
            status=RunStatus.STARTING,
            wait=dataclasses.replace(waiting.wait, calling=True),
        )
    )

    await restart(w)

    ended = await session(w, before.id)
    assert (ended.status, ended.wait) == (RunStatus.STOPPED, None)
    assert (ended.ended_at, ended.secret_keys) == (before.ended_at, ("KEY",))


async def test_another_start_of_a_waiting_agent_and_its_reminder_say_that_it_waits():
    w = await full(task())
    run = await started(w, "scoping")
    await rest(w)

    with pytest.raises(RunRefused, match="waits for a free place already"):
        await w.service.start(12, "scoping")
    with pytest.raises(RunRefused, match="waits for a free place"):
        await w.service.remind(run.id)


async def test_an_agent_linked_by_hand_ends_the_wait_of_its_column_s_own_agent():
    w = await full(task(stage="ready"))
    await moved(w, "in_progress")
    await rest(w)
    [run] = await all_sessions(w)
    assert run.wait.entry

    await w.tasks.link_agent(12, "box:mine")
    w.service.board_changed()
    await rest(w)

    assert await w.runs.get(run.id) is None and w.queue.size == 0


async def test_an_agent_that_ends_by_itself_gives_its_place_back():
    w = await full(task())
    await started(w, "scoping")
    await rest(w)

    w.sessions.set_state(w.holder.session_id, SessionState.CLOSED)
    await w.service.report(7, w.holder.session_id)
    await rest(w)

    assert await shown(w) == ("running", None)
