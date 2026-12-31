"""When the session of a run closes, and its sandbox with it: each row of the rule, then what applies it."""

import asyncio
import dataclasses
from datetime import timedelta

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_sandboxes import (
    InMemoryRunSandboxes,
)
from naas_abi_core.services.work.runs.domain.closing import (
    CAME_BACK,
    GOES,
    LOOK,
    NOTHING,
    ONLY_COPY,
    Closing,
    Fate,
    fate,
)
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    Kept,
    KeysStay,
    LandingStatus,
    Origin,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SandboxUnread,
    SessionFailed,
    SessionState,
    TakeOverRefused,
    Taker,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.service import CLOSED, PERSON_LEFT
from naas_abi_core.services.work.runs.domain.service_test import (
    BRANCH,
    T0,
    moved,
    setup,
    started,
    task,
)

pytestmark = pytest.mark.anyio

HOUR = timedelta(hours=1)
ADMIN = Taker("root", "Root Admin", "root@example.com")


def a_run(**changes) -> Run:
    base = Run(
        "r1",
        12,
        10,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STOPPED,
        T0,
        "in_progress",
        "build",
        session_id="s1",
        branch=BRANCH,
        base="main",
        cloned=True,
        ended_at=T0 + HOUR,
        person="ada",
    )
    return dataclasses.replace(base, **changes)


def a_plan() -> Run:
    """A run of Scoping: no branch, so no clone."""
    return a_run(role=Role.PLANS, branch=None, base=None, cloned=False)


def a_landing(status, **changes) -> TaskLanding:
    base = TaskLanding(
        12,
        10,
        status,
        BRANCH,
        T0 + 2 * HOUR,
        "main",
        ended_at=T0 + 3 * HOUR,
        commit="abc",
        onto="def",
    )
    return dataclasses.replace(base, **changes)


def stays(why) -> Fate:
    return Fate(why=why)


DONE = task(stage="done")
OFF = task(stage="done", lands=False)
L = LandingStatus


@pytest.mark.parametrize(
    ("run", "the_task", "landing", "expected"),
    [
        # Archived or deleted: goes, whatever it holds and wherever the task is.
        (a_run(cloned=False), None, None, GOES),
        (a_run(cloned=False), task(stage="done", archived=True), None, GOES),
        (a_run(), task(stage="review", archived=True), a_landing(L.FAILED), GOES),
        # Landed, or discarded: goes.
        (a_run(), DONE, a_landing(L.LANDED), GOES),
        (a_run(), DONE, a_landing(L.DISCARDED), GOES),
        (a_run(cloned=False), DONE, a_landing(L.DISCARDED), GOES),
        # Nothing to land, in a project with a repository: goes once a look finds no work.
        (a_run(), DONE, a_landing(L.LANDED, onto="abc"), LOOK),
        (a_run(role=Role.REVIEWS, branch=None), DONE, None, LOOK),
        # Nothing to land, with no repository: stays.
        (
            a_run(cloned=False),
            DONE,
            a_landing(L.LANDED, nothing=NO_REPOSITORY),
            ONLY_COPY,
        ),
        # The project names a repository since: no record says "no repository", but the work is nowhere else.
        (a_run(cloned=False), DONE, a_landing(L.LANDED), ONLY_COPY),
        (a_run(cloned=False), DONE, a_landing(L.FAILED), ONLY_COPY),
        (a_run(cloned=False), DONE, None, ONLY_COPY),
        (a_run(cloned=False), OFF, a_landing(L.NOT_LANDED), ONLY_COPY),
        # A build stored before that was recorded: a look finds whether it had a clone.
        (a_run(cloned=None, base=None), DONE, a_landing(L.LANDED), LOOK),
        (a_run(cloned=None), DONE, a_landing(L.LANDED), GOES),
        # An agent that works on no branch has no clone in a project with a repository either: the record decides.
        (a_plan(), DONE, a_landing(L.LANDED), GOES),
        (a_plan(), DONE, a_landing(L.LANDED, onto="abc"), LOOK),
        (a_plan(), DONE, None, LOOK),
        (a_plan(), DONE, a_landing(L.FAILED), stays(Kept.FAILED)),
        (a_plan(), DONE, a_landing(L.LANDED, nothing=NO_REPOSITORY), ONLY_COPY),
        # Failed, in conflict, off, or in progress: stays.
        (a_run(), DONE, a_landing(L.FAILED), stays(Kept.FAILED)),
        (a_run(), DONE, a_landing(L.CONFLICT), stays(Kept.CONFLICT)),
        (a_run(), OFF, a_landing(L.NOT_LANDED), stays(Kept.NOT_LANDED)),
        (a_run(), OFF, None, stays(Kept.NOT_LANDED)),
        (a_run(), DONE, a_landing(L.LANDING), stays(Kept.LANDING)),
        (a_run(), DONE, a_landing(L.DISCARDING), stays(Kept.LANDING)),
        (a_run(), DONE, None, stays(Kept.LANDING)),
        # Not finished: its next round goes on in it.
        (a_run(), task(stage="review"), None, stays(Kept.IN_WORK)),
        (a_run(), task(stage="review"), a_landing(L.LANDED), stays(Kept.IN_WORK)),
        # The person left: the same, by the work. What went on without them is another build's.
        (a_run(left_at=T0), DONE, a_landing(L.LANDED), LOOK),
        (a_run(left_at=T0), DONE, a_landing(L.FAILED), stays(Kept.FAILED)),
        (a_run(left_at=T0), task(stage="review"), None, stays(Kept.IN_WORK)),
        # Taken over: nothing of it is only there.
        (a_run(left_at=T0, saved="abc"), task(stage="review"), None, GOES),
    ],
)
def test_the_rule(run, the_task, landing, expected):
    assert fate(run, the_task, [run], landing) == expected


def test_a_build_after_the_landing_ended_is_not_settled_by_it():
    before = a_run()
    again = a_run(id="r2", session_id="s2", started_at=T0 + 4 * HOUR)
    runs = [again, before]
    for run in runs:
        assert fate(run, DONE, runs, a_landing(L.LANDED)) == LOOK
        assert fate(run, DONE, runs, a_landing(L.DISCARDED)) == stays(Kept.LANDING)


def test_a_landing_does_not_settle_the_work_of_an_older_build_in_its_own_sandbox():
    older = a_run()
    review = a_run(id="r3", session_id="s3", role=Role.REVIEWS)
    lands = a_run(id="r2", session_id="s2", started_at=T0 + HOUR)
    runs = [review, lands, older]
    assert fate(older, DONE, runs, a_landing(L.LANDED)) == LOOK
    for run in (lands, review):
        assert fate(run, DONE, runs, a_landing(L.LANDED)) == GOES
    # A round before, in the session that landed, or work that was discarded: nothing to look for.
    same = dataclasses.replace(older, session_id="s2")
    assert fate(same, DONE, [lands, same], a_landing(L.LANDED)) == GOES
    assert fate(older, DONE, runs, a_landing(L.DISCARDED)) == GOES


# What applies it


class Board:
    def __init__(self):
        self.owners = {}
        self.files = {}

    async def hand_over(self, task_id, person):
        self.owners[task_id] = person

    async def add_file(self, task_id, name, data):
        self.files[name] = data
        return name


async def world(*tasks, soon=(0.0,), limit=1000, **settings):
    """A build that ran on the task, then ended; `gone`: the people with no role in the workspace."""
    w = await setup(*(tasks or (task(stage="in_progress"),)), **settings)
    w.boxes = InMemoryRunSandboxes()
    w.board = Board()
    w.gone = set()
    w.unread = False
    w.now = T0

    async def member(person):
        if w.unread:
            raise ConnectionError("IAM does not answer")
        return person not in w.gone

    w.closing = Closing(
        w.service,
        w.tasks,
        w.runs,
        w.landings,
        w.boxes,
        member,
        w.board.hand_over,
        w.board.add_file,
        limit,
        clock=lambda: w.now,
        soon=soon,
    )
    return w


async def built(w, stop=True, **changes) -> Run:
    run = await started(w)
    if stop:
        run = await w.service.stop(run.id)
    await w.service.settled()
    run = await w.runs.get(run.id)
    return await w.runs.save(
        dataclasses.replace(
            run,
            **{
                "person": "ada",
                "cloned": True,
                "base": "main",
                "branch": BRANCH,
                **changes,
            },
        )
    )


async def settle(w, task_id=12):
    w.closing.task_settled(task_id)
    await w.closing.settled()


def in_done(w, **changes):
    w.tasks.by_id[12] = dataclasses.replace(
        w.tasks.by_id[12], stage="done", agents=(), **changes
    )


async def landed(w, status=L.LANDED, **changes):
    await w.landings.save(a_landing(status, **changes))


async def test_a_landing_closes_every_session_the_runs_started_and_no_linked_one():
    w = await world()
    build = await built(w)
    helper = await w.runs.save(
        a_run(id="r8", session_id="s8", role=Role.REVIEWS, branch=None)
    )
    linked = await w.runs.save(a_run(id="r9", session_id="s9", origin=Origin.LINKED))
    w.sessions.sessions["s8"] = dataclasses.replace(
        w.sessions.sessions[build.session_id]
    )
    w.sessions.still_open.add("s8")
    in_done(w)
    await landed(w)

    await settle(w)

    assert sorted(w.sessions.closed) == sorted([build.session_id, "s8"])
    for run in (build, helper):
        assert (await w.runs.get(run.id)).closed_at == T0
    assert (await w.runs.get(linked.id)).closed_at is None


async def test_a_closed_session_never_resumes_and_a_task_back_from_done_starts_a_new_one():
    w = await world()
    build = await built(w)
    in_done(w)
    await landed(w)
    await settle(w)

    with pytest.raises(RunRefused, match="closed for good"):
        await w.service.resume(build.id)
    assert await w.service.resume_blocker(await w.runs.get(build.id)) == CLOSED

    await moved(w, "in_progress")
    newest = (await w.runs.of_task(12))[0]
    assert newest.id != build.id and newest.session_id != build.session_id
    assert not w.sessions.resumed


async def test_a_session_whose_agent_still_works_is_closed_once_it_ended():
    w = await world(soon=(0.0, 0.05))
    build = await built(w, stop=False)
    in_done(w)
    await landed(w)

    await settle(w)
    assert not w.sessions.closed

    await w.service.stop(build.id)
    await w.closing._pending[12]
    assert w.sessions.closed == [build.session_id]


async def test_work_that_is_not_on_the_forge_keeps_its_sandbox_until_it_lands():
    w = await world()
    build = await built(w)
    w.boxes.work[build.session_id] = ("2 files not committed",)
    in_done(w)
    await landed(w, onto="abc")

    await settle(w)

    assert not w.sessions.closed
    [kept] = await w.closing.kept(12)
    assert (kept.run.id, kept.why, kept.left) == (build.id, Kept.UNPUSHED, False)

    # Its agent did not run since: the sandbox is not started for one more look at each check.
    await settle(w)
    assert len(w.boxes.looks) == 1

    await w.landings.save(
        dataclasses.replace(await w.landings.get(12), onto="def", commit="abc")
    )
    await settle(w)
    assert w.sessions.closed == [build.session_id]
    assert await w.closing.kept(12) == []


@pytest.mark.parametrize("work", [("1 commit not pushed",), ()])
async def test_what_an_older_build_did_not_push_stays_when_another_build_lands(work):
    w = await world()
    older = await built(w)
    lands = await w.runs.save(
        a_run(id="r2", session_id="s2", person="bob", started_at=T0 + HOUR)
    )
    w.sessions.sessions["s2"] = dataclasses.replace(
        w.sessions.sessions[older.session_id]
    )
    w.sessions.still_open.add("s2")
    if work:
        w.boxes.work[older.session_id] = work
    in_done(w)
    await landed(w)

    await settle(w)

    assert (await w.runs.get(lands.id)).closed_at == T0
    assert w.boxes.looks == [older.session_id]
    kept = [(k.run.id, k.why) for k in await w.closing.kept(12)]
    if work:
        assert w.sessions.closed == ["s2"]
        assert kept == [(older.id, Kept.UNPUSHED)]
    else:
        assert sorted(w.sessions.closed) == sorted(["s2", older.session_id])
        assert kept == []


async def test_a_look_that_fails_closes_nothing_and_is_tried_again():
    w = await world()
    build = await built(w)
    w.boxes.fails["look"] = SandboxUnread("it did not start")
    in_done(w)
    await landed(w, onto="abc")

    await settle(w)

    assert not w.sessions.closed
    [kept] = await w.closing.kept(12)
    assert kept.why is Kept.UNREAD

    # The next look waits, twice as long each time: a sandbox that does not start is not started at each check.
    for minutes, looks in ((0.5, 1), (0.6, 2), (1.5, 2), (0.6, 3)):
        w.now += timedelta(minutes=minutes)
        assert not await w.closing.settle(10)
        assert len(w.boxes.looks) == looks

    w.boxes.fails.clear()
    w.now += timedelta(minutes=5)
    assert await w.closing.settle(10)
    assert w.sessions.closed == [build.session_id]


@pytest.mark.parametrize("read", ["task", "runs", "landing"])
async def test_a_failed_read_of_the_store_closes_nothing(read, monkeypatch):
    w = await world()
    build = await built(w)
    in_done(w)
    await landed(w)

    async def fails(*_args):
        raise ConnectionError("the store does not answer")

    target, name = {
        "task": (w.tasks, "task"),
        "runs": (w.runs, "of_task"),
        "landing": (w.landings, "get"),
    }[read]
    monkeypatch.setattr(target, name, fails)
    await settle(w)
    assert not w.sessions.closed
    assert not await w.closing.settle(10)

    monkeypatch.undo()
    assert await w.closing.settle(10)
    assert w.sessions.closed == [build.session_id]


async def test_a_close_that_fails_is_tried_again_and_records_nothing_before():
    w = await world()
    build = await built(w)
    in_done(w)
    await landed(w)
    w.sessions.failures["close"] = SessionFailed("the service does not answer")

    await settle(w)
    assert (await w.runs.get(build.id)).closed_at is None

    w.sessions.failures.clear()
    w.closing.sweep([10])
    await w.closing.settled()
    assert w.sessions.closed == [build.session_id]
    assert (await w.runs.get(build.id)).closed_at is not None


async def test_a_run_that_worked_since_the_look_is_not_closed_on_it(monkeypatch):
    w = await world()
    build = await built(w)
    in_done(w)
    await landed(w, onto="abc")
    look = w.boxes.look

    async def meanwhile(session_id):
        found = await look(session_id)
        run = await w.runs.get(build.id)
        await w.runs.save(dataclasses.replace(run, ended_at=T0 + 9 * HOUR))
        return found

    monkeypatch.setattr(w.boxes, "look", meanwhile)
    await settle(w)
    assert not w.sessions.closed


@pytest.mark.parametrize("cloned", [True, False])
async def test_a_task_taken_back_from_its_archive_keeps_its_work(cloned):
    """The archive needed no look, and the close waited for the task: now it needs one."""
    w = await world()
    build = await built(w, cloned=cloned, base="main" if cloned else None)
    if cloned:
        w.boxes.work[build.session_id] = ("1 commit not pushed",)
    else:
        w.boxes.without_clone.add(build.session_id)
    await landed(w, onto="abc", nothing=None if cloned else NO_REPOSITORY)
    in_done(w, archived=True)
    async with w.service._task_lock(12):
        w.closing.task_settled(12)
        await asyncio.sleep(0.05)
        w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], archived=False)
    await w.closing.settled()
    assert not w.sessions.closed

    await settle(w)
    assert not w.sessions.closed
    [kept] = await w.closing.kept(12)
    assert kept.why is (Kept.UNPUSHED if cloned else Kept.ONLY_COPY)


async def test_a_check_given_up_before_it_began_is_not_waited_for():
    w = await world()
    await built(w)
    w.closing.task_settled(12)
    w.closing.stop()
    await asyncio.wait_for(w.closing.settled(), 1)


async def test_the_only_copy_goes_with_its_task_alone():
    w = await world()
    build = await built(w, cloned=False, base=None)
    w.boxes.without_clone.add(build.session_id)
    in_done(w)
    await landed(w, nothing=NO_REPOSITORY)

    await settle(w)
    assert not w.sessions.closed
    [kept] = await w.closing.kept(12)
    assert kept.why is Kept.ONLY_COPY
    # Not even when nobody can look into it.
    w.boxes.fails = {"look": SandboxUnread("down"), "exists": SandboxUnread("down")}
    await settle(w)
    [asked] = await w.closing.kept(12, look=True)
    assert asked.only_copy is True
    assert not w.sessions.closed
    w.boxes.fails.clear()
    [asked] = await w.closing.kept(12, look=True)
    assert asked.only_copy is True

    in_done(w, archived=True)
    await settle(w)
    assert w.sessions.closed == [build.session_id]


async def test_a_build_that_ended_before_its_sandbox_came_keeps_none():
    """Its start was given up on: it cloned nothing, and there is no sandbox to keep or to show."""
    w = await world()
    build = await built(w, cloned=False, base=None)
    in_done(w)
    await landed(w, L.FAILED)
    w.boxes.gone.add(build.session_id)

    w.boxes.fails["exists"] = SandboxUnread("down")
    await settle(w)
    assert not w.sessions.closed  # nobody can tell

    w.boxes.fails.clear()
    await settle(w)
    assert w.sessions.closed == [build.session_id]
    assert await w.closing.kept(12) == []


async def test_what_an_archive_takes_away_is_looked_at_before():
    w = await world()
    build = await built(w)
    [asked] = await w.closing.kept(12, look=True)
    assert asked.only_copy is False

    w.boxes.work[build.session_id] = ("1 commit not pushed",)
    [asked] = await w.closing.kept(12, look=True)
    assert asked.only_copy is True

    w.boxes.fails["look"] = SandboxUnread("down")
    [asked] = await w.closing.kept(12, look=True)
    assert asked.only_copy is None
    # On its page, a task at work keeps nothing special.
    assert await w.closing.kept(12) == []


async def test_a_deleted_task_closes_its_sessions():
    w = await world()
    build = await built(w)
    del w.tasks.by_id[12]
    await settle(w)
    assert w.sessions.closed == [build.session_id]


# A person who left


async def test_the_agent_of_a_person_who_left_stops_and_its_keys_go():
    w = await world()
    build = await built(w, stop=False)
    w.boxes.keys[build.session_id] = {"login", "git"}
    w.gone.add("ada")

    await w.closing.check_people([10])

    run = await w.runs.get(build.id)
    assert run.status is RunStatus.STOPPED and run.left_at and run.stripped
    assert w.sessions.stopped == [build.session_id]
    assert not w.boxes.keys
    assert not w.sessions.closed  # the work is not settled
    [kept] = await w.closing.kept(12)
    assert (kept.why, kept.left) == (Kept.IN_WORK, True)
    assert await w.service.resume_blocker(run) == PERSON_LEFT


async def test_settled_work_of_a_person_who_left_goes():
    w = await world()
    build = await built(w)
    in_done(w)
    await landed(w)
    w.gone.add("ada")
    await w.closing.check_people([10])
    await w.closing.settled()
    assert w.sessions.closed == [build.session_id]


@pytest.mark.parametrize("slow", ["look", "strip"])
async def test_a_slow_sandbox_holds_up_no_other_person(slow):
    w = await world(task(stage="in_progress"), task(id=13, stage="in_progress"))
    first = await built(w)
    in_done(w)
    await landed(w)
    second = await started(w, task_id=13)
    second = await w.service.stop(second.id)
    await w.runs.save(dataclasses.replace(second, person="bob"))
    w.boxes.keys = {first.session_id: {"ada"}, second.session_id: {"bob"}}
    w.gone |= {"ada", "bob"}
    w.closing._call_wait = 0.05
    go = asyncio.Event()
    real = getattr(w.boxes, slow)

    async def waits(session_id):
        if session_id == first.session_id:
            await go.wait()
        return await real(session_id)

    setattr(w.boxes, slow, waits)
    await w.closing.check_people([10])
    assert second.session_id not in w.boxes.keys
    assert (await w.runs.get(second.id)).stripped
    await w.closing.check_people(
        [10]
    )  # the next one does not wait for it, nor doubles it
    assert len(w.closing._ending) == (slow == "strip")
    go.set()
    await w.closing.settled()
    assert not w.boxes.keys and w.sessions.closed == [first.session_id]


async def test_only_the_runs_of_that_person_change():
    w = await world(task(stage="in_progress"), task(id=13, stage="in_progress"))
    theirs = await built(w, stop=False)
    other = await started(w, task_id=13)
    other = await w.runs.save(dataclasses.replace(other, person="bob"))
    w.gone.add("ada")
    await w.closing.check_people([10])
    assert (await w.runs.get(theirs.id)).left_at is not None
    assert await w.runs.get(other.id) == other


async def test_a_role_that_is_not_read_takes_nothing_away():
    w = await world()
    build = await built(w, stop=False)
    w.boxes.keys[build.session_id] = {"login"}
    w.gone.add("ada")
    w.unread = True

    await w.closing.check_people([10])

    assert await w.runs.get(build.id) == build
    assert w.boxes.keys and not w.sessions.stopped

    w.unread = False
    await w.closing.check_people([10])
    assert not w.boxes.keys and w.sessions.stopped


@pytest.mark.parametrize("what", ["stop", "strip"])
async def test_a_stop_or_a_revoke_that_fails_is_tried_again(what):
    w = await world()
    build = await built(w, stop=False)
    w.boxes.keys[build.session_id] = {"login"}
    w.gone.add("ada")
    if what == "stop":
        w.sessions.failures["stop"] = SessionFailed("no answer")
    else:
        w.boxes.fails["strip"] = SandboxUnread("the forge does not answer")

    await w.closing.check_people([10])
    run = await w.runs.get(build.id)
    assert run.left_at is not None and not run.stripped
    assert w.boxes.keys

    w.sessions.failures.clear()
    w.boxes.fails.clear()
    await w.closing.check_people([10])
    assert (await w.runs.get(build.id)).stripped
    assert not w.boxes.keys


async def test_a_person_who_comes_back_has_their_run_back():
    w = await world()
    build = await built(w)
    w.gone.add("ada")
    await w.closing.check_people([10])
    w.gone.clear()
    await w.closing.check_people([10])
    run = await w.runs.get(build.id)
    assert run.left_at is None and not run.stripped
    assert await w.service.resume_blocker(run) is None


async def test_a_run_stored_without_its_person_is_found_by_its_session():
    w = await world()
    build = await built(w, person=None)
    w.gone.add("ada")

    w.boxes.fails["owner"] = SandboxUnread("not read")
    await w.closing.check_people([10])
    assert (await w.runs.get(build.id)).left_at is None

    w.boxes.fails.clear()
    w.boxes.owners[build.session_id] = "ada"
    await w.closing.check_people([10])
    assert (await w.runs.get(build.id)).left_at is not None


# Taking work over


async def left_behind(w, **changes) -> Run:
    build = await built(w, **changes)
    w.boxes.work[build.session_id] = ("1 commit not pushed",)
    w.gone.add("ada")
    await w.closing.check_people([10])
    return build


async def test_an_admin_takes_the_work_over_and_the_next_run_is_new():
    w = await world()
    build = await left_behind(w)

    taken = await w.closing.take_over(12, ADMIN)
    await w.closing.settled()

    assert (taken.run.id, taken.file) == (build.id, None) and taken.commit
    assert w.boxes.saved == [(build.session_id, BRANCH, ADMIN)]
    assert w.board.owners == {12: "root"}
    assert w.sessions.closed == [build.session_id]
    [note] = await w.tasks.notes(12)
    assert "Root Admin took over the work" in note.body and BRANCH in note.body

    await moved(w, "review")
    await moved(w, "in_progress")
    assert (await w.runs.of_task(12))[0].session_id != build.session_id


async def test_with_no_repository_the_work_folder_goes_in_the_files_of_the_task():
    w = await world()
    build = await left_behind(w, cloned=False, base=None)
    taken = await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert taken.file == "task-12-work.tar.gz" and taken.commit is None
    assert w.board.files == {taken.file: b"the work folder"}
    assert w.sessions.closed == [build.session_id]


async def test_a_work_folder_that_is_too_large_keeps_the_sandbox():
    w = await world(limit=3)
    await left_behind(w, cloned=False, base=None)
    with pytest.raises(TakeOverRefused, match="too large"):
        await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert not w.sessions.closed and not w.board.owners and not w.board.files


@pytest.mark.parametrize("what", ["save", "strip", "member"])
async def test_a_take_over_that_fails_changes_nothing_and_the_keys_go_at_the_next_check(
    what,
):
    w = await world()
    build = await left_behind(w)
    if what == "member":
        w.unread = True
    else:
        w.boxes.fails[what] = SandboxUnread("down")
        if what == "strip":
            await w.service.to_strip(build.id)

    with pytest.raises(TakeOverRefused):
        await w.closing.take_over(12, ADMIN)

    run = await w.runs.get(build.id)
    assert run.saved is None and not w.sessions.closed and not w.board.owners
    w.unread = False
    w.boxes.fails.clear()
    await w.closing.check_people([10])
    assert (await w.runs.get(build.id)).stripped
    await w.closing.take_over(12, ADMIN)


async def test_a_take_over_says_which_credential_could_not_be_taken_away():
    w = await world()
    build = await left_behind(w)
    await w.service.to_strip(build.id)
    w.boxes.fails["strip"] = KeysStay("the git token `abi-ada-1` still works")
    await w.closing.check_people([10])
    assert not (await w.runs.get(build.id)).stripped
    with pytest.raises(TakeOverRefused, match="`abi-ada-1` still works.*tries again"):
        await w.closing.take_over(12, ADMIN)
    w.boxes.fails["strip"] = SandboxUnread("down")
    with pytest.raises(TakeOverRefused, match="can't be read now"):
        await w.closing.take_over(12, ADMIN)
    w.boxes.fails.clear()
    await w.closing.check_people([10])
    await w.closing.take_over(12, ADMIN)


async def test_nothing_touches_a_sandbox_whose_work_is_being_taken_over():
    """No check takes the credential of the push away, gives the run back, looks into the sandbox or closes it."""
    w = await world()
    build = await left_behind(w)
    save, seen = w.boxes.save_on_branch, []

    async def during(session_id, *arguments):
        w.boxes.keys[session_id] = {"the push"}
        await w.closing.check_people([10])
        w.gone.clear()
        await w.closing.check_people([10])
        in_done(w, archived=True)
        assert not await w.closing.settle_task(12)
        [asked] = await w.closing.kept(12, look=True)
        run = await w.runs.get(build.id)
        seen.append((set(w.boxes.keys[session_id]), run.stripped, run.left_at is None))
        assert asked.only_copy is None
        in_done(w, archived=False)
        w.gone.add("ada")
        return await save(session_id, *arguments)

    w.boxes.save_on_branch = during
    await w.closing.take_over(12, ADMIN)
    assert seen == [({"the push"}, False, False)]
    assert not w.boxes.keys and not w.boxes.looks
    await w.closing.settled()
    assert w.sessions.closed == [build.session_id]


async def test_a_take_over_waits_for_the_check_that_takes_the_keys_away():
    w = await world()
    build = await built(w)
    w.boxes.keys[build.session_id] = {"ada"}
    w.gone.add("ada")
    w.closing._call_wait = 0.01
    go, strip, order = asyncio.Event(), w.boxes.strip, []

    async def slow(session_id):
        order.append("strip")
        await go.wait()
        order.append("stripped")
        await strip(session_id)

    async def save(*_arguments):
        order.append("save")
        raise TakeOverRefused("enough")

    w.boxes.strip, w.boxes.save_on_branch = slow, save
    await w.closing.check_people([10])
    assert await w.closing.take_over(12, ADMIN) is None
    go.set()
    await w.closing.settled()
    await asyncio.wait({w.closing._taking[12]}) if 12 in w.closing._taking else None
    assert order[:3] == ["strip", "stripped", "save"]


@pytest.mark.parametrize("what", ["task", "run", "refusal"])
async def test_a_take_over_saved_but_not_handed_over_says_so_and_ends_at_the_next_try(
    what, monkeypatch
):
    w = await world()
    build = await left_behind(w)

    async def fails(*_arguments):
        raise ConnectionError("the store does not answer")

    if what == "run":
        monkeypatch.setattr(w.service, "work_saved", fails)
    else:
        monkeypatch.setattr(w.closing, "_hand_over", fails)
    if what == "refusal":
        record = w.service.not_taken

        async def not_taken(run_id, why):
            return await (record(run_id, why) if why is None else fails())

        monkeypatch.setattr(w.service, "not_taken", not_taken)

    with pytest.raises(TakeOverRefused, match="is saved"):
        await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    [kept] = await w.closing.kept(12)
    assert "is saved" in kept.refused and not kept.taking
    assert (await w.runs.get(build.id)).saved is None and not w.sessions.closed

    monkeypatch.undo()
    assert await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert w.board.owners == {12: "root"}
    assert w.sessions.closed == [build.session_id]


async def test_work_that_cannot_be_pushed_safely_goes_in_the_files_of_the_task():
    """Its sandbox can start programs of the person who left: no credential of the admin goes in it."""
    w = await world()
    build = await left_behind(w)
    w.boxes.unsafe.add(build.session_id)
    taken = await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert taken.commit is None and taken.file == "task-12-work.bundle"
    assert not w.boxes.saved and w.board.owners == {12: "root"}
    left_at = (await w.runs.get(build.id)).left_at
    assert w.boxes.bundled == [(build.session_id, build.branch, ("main",), left_at)]
    assert w.sessions.closed == [build.session_id]
    note = (await w.tasks.notes(12))[0].body
    assert f"`git fetch task-12-work.bundle {build.branch}:{build.branch}`" in note
    assert f"it is not on `{build.branch}`" in note


async def test_what_a_bundle_does_not_have_keeps_the_sandbox():
    w = await world()
    build = await left_behind(w)
    w.boxes.unsafe.add(build.session_id)
    w.boxes.unsaved = ("1 file not committed in `/elsewhere/tree`",)
    taken = await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert taken.file and taken.left == w.boxes.unsaved
    assert not w.sessions.closed
    assert (await w.runs.get(build.id)).saved is None
    assert "/elsewhere/tree" in (await w.tasks.notes(12))[0].body


async def test_a_take_over_of_work_that_the_forge_has_adds_no_file():
    w = await world()
    build = await left_behind(w)
    w.boxes.unsafe.add(build.session_id)
    w.boxes.on_forge.add(build.session_id)
    taken = await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert (taken.commit, taken.file, taken.left) == (None, None, ())
    assert w.board.owners == {12: "root"}
    assert w.sessions.closed == [build.session_id]
    assert "nothing to save" in (await w.tasks.notes(12))[0].body


async def test_what_a_take_over_could_not_save_keeps_the_sandbox():
    w = await world()
    build = await left_behind(w)
    w.boxes.unsaved = ("stashed changes",)
    taken = await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert taken.left == ("stashed changes",)
    assert not w.sessions.closed
    assert (await w.runs.get(build.id)).saved is None
    assert "stashed changes" in (await w.tasks.notes(12))[0].body


async def test_a_person_who_comes_back_gets_no_run_back_that_can_hold_a_loan():
    """ABI stopped in the middle of a take-over: the token of the admin may be in the sandbox still."""
    w = await world()
    build = await left_behind(w)
    await w.service.to_strip(build.id)
    w.boxes.keys[build.session_id] = {"the admin's git token"}
    w.gone.clear()
    w.boxes.fails["strip"] = SandboxUnread("the forge is down")
    await w.closing.check_people([10])
    assert (await w.runs.get(build.id)).left_at is not None
    w.boxes.fails.clear()
    await w.closing.check_people([10])
    assert not w.boxes.keys.get(build.session_id)
    await w.closing.check_people([10])
    assert (await w.runs.get(build.id)).left_at is None


async def test_the_work_of_a_person_who_is_here_or_came_back_is_not_taken_over():
    w = await world()
    await built(w)
    with pytest.raises(TakeOverRefused, match="nothing to take over"):
        await w.closing.take_over(12, ADMIN)
    w.gone.add("ada")
    await w.closing.check_people([10])
    w.gone.clear()
    with pytest.raises(TakeOverRefused) as refused:
        await w.closing.take_over(12, ADMIN)
    assert str(refused.value) == CAME_BACK
    assert not w.boxes.saved


async def test_their_other_sandbox_goes_with_the_take_over_only_when_it_holds_no_work():
    w = await world()
    build = await left_behind(w)
    for name in ("s8", "s9"):
        w.sessions.sessions[name] = dataclasses.replace(
            w.sessions.sessions[build.session_id], state=SessionState.CLOSED
        )
        w.sessions.still_open.add(name)
    clean = await w.runs.save(
        a_run(id="r8", session_id="s8", role=Role.REVIEWS, left_at=T0, stripped=True)
    )
    await w.runs.save(
        a_run(id="r9", session_id="s9", role=Role.REVIEWS, left_at=T0, stripped=True)
    )
    w.boxes.work["s9"] = ("1 file not committed",)
    await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert sorted(w.sessions.closed) == sorted([build.session_id, "s8"])
    assert (await w.runs.get(clean.id)).saved == NOTHING


async def test_a_long_take_over_goes_on_after_the_call_and_the_page_follows_it():
    w = await world()
    build = await left_behind(w)
    w.closing._call_wait = 0.01
    go = asyncio.Event()
    save = w.boxes.save_on_branch

    async def slow(*arguments):
        await go.wait()
        return await save(*arguments)

    w.boxes.save_on_branch = slow
    assert await w.closing.take_over(12, ADMIN) is None
    [kept] = await w.closing.kept(12)
    assert kept.taking
    with pytest.raises(TakeOverRefused, match="already"):
        await w.closing.take_over(12, ADMIN)

    w.boxes.fails["save"] = TakeOverRefused("The forge refused the push.")
    job = w.closing._taking[12]
    go.set()
    await asyncio.wait({job})
    await asyncio.sleep(0)
    [kept] = await w.closing.kept(12)
    assert not kept.taking and kept.refused == "The forge refused the push."

    w.boxes.fails.clear()
    w.closing._call_wait = 5.0
    assert await w.closing.take_over(12, ADMIN)
    await w.closing.settled()
    assert w.sessions.closed == [build.session_id]


async def test_a_look_that_takes_long_is_not_known_yet():
    w = await world()
    await built(w)
    w.closing._call_wait = 0.01
    go = asyncio.Event()
    look = w.boxes.look

    async def slow(session_id):
        await go.wait()
        return await look(session_id)

    w.boxes.look = slow
    [asked] = await w.closing.kept(12, look=True)
    assert asked.only_copy is None
    go.set()
    await asyncio.sleep(0)
