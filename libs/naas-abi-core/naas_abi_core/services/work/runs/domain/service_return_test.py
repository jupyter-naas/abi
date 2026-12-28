"""An agent whose session ended by itself (an idle stop) and that its person answers: when its run goes on, when it may
not, and what a write that fails leaves."""

import asyncio
import dataclasses

import pytest

from naas_abi_core.services.work.runs.domain.landing import LandingStatus
from naas_abi_core.services.work.runs.domain.models import (
    Recipient,
    RunRefused,
    RunStatus,
    SessionState,
)
from naas_abi_core.services.work.runs.domain.service_test import (
    BRANCH,
    STANDARD,
    in_done,
    in_qa,
    landed,
    landing_failed,
    moved,
    phase_of,
    session,
    setup,
    started,
    subtask,
    task,
)

pytestmark = pytest.mark.anyio


async def away(w, run):
    """The agent waited for its person past the idle limit."""
    w.sessions.set_state(run.session_id, SessionState.CLOSED)
    await w.service.report(run.task_id, run.session_id)
    await w.service.settled()
    assert (await session(w, run.id)).status is RunStatus.EXITED
    assert w.tasks.agents() == ()
    return await session(w, run.id)


async def answered(w, run):
    """Its person answers in the session, and the bus reports it."""
    w.sessions.set_state(run.session_id, SessionState.RUNNING)
    await w.service.report(run.task_id, run.session_id)
    await w.service.settled()


async def goes_on(w, run):
    now = await session(w, run.id)
    assert (now.status, now.ended_at, now.end_reason) == (RunStatus.RUNNING, None, None)
    assert w.tasks.agents() == (run.session_id,)
    assert w.tasks.stays[run.session_id][0] == run.column
    assert await w.service.why_no_task(10, run.session_id) is None
    assert w.service._half_back == {}


async def stays_away(w, ended, *words):
    """Its run is as it had ended, its task has no agent, and its tools say why."""
    assert await session(w, ended.id) == dataclasses.replace(
        ended, version=(await session(w, ended.id)).version
    )
    assert w.tasks.agents() == ()
    task_id, why = await w.service.why_no_task(10, ended.session_id)
    assert task_id == 12
    for said in words:
        assert said in why
    assert "Tell your person" in why
    return why


def change(w, **changes):
    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], **changes)


async def a_start_says(w, agent):
    with pytest.raises(RunRefused) as refused:
        await w.service.start(12, agent)
    said = str(refused.value)
    return said[0].lower() + said[1:]


async def building(w):
    await moved(w, "in_progress")
    return phase_of(w, "build")


async def test_an_agent_its_person_answers_goes_on_in_its_stay():
    w = await setup(task(stage="ready"))
    run = await building(w)
    ended = await away(w, run)

    await answered(w, ended)

    await goes_on(w, run)


@pytest.mark.parametrize("interrupted", [False, True], ids=["at once", "interrupted"])
async def test_a_run_that_comes_back_keeps_its_person_and_its_keys_as_recorded(
    interrupted,
):
    """The secret scan of its branch reads them: a return is no new start, so it records nothing again, whatever the
    person could get by now."""
    recorded = Recipient("ada", ("ORG_KEY", "GH_TOKEN"))
    w = await setup(task(stage="ready"))
    w.sessions.starts_for = recorded
    ended = await away(w, await building(w))
    assert Recipient(ended.person, ended.secret_keys) == recorded
    w.sessions.starts_for = Recipient("grace", ())

    if interrupted:  # the board does not answer: the return is undone
        fails(w, "link_agent", 1)
        with pytest.raises(ConnectionError):
            await answered(w, ended)
        await w.service.settled()
        undone = await session(w, ended.id)
        assert undone.status is RunStatus.EXITED
        assert Recipient(undone.person, undone.secret_keys) == recorded
    await answered(w, ended)

    await goes_on(w, ended)
    back = await session(w, ended.id)
    assert Recipient(back.person, back.secret_keys) == recorded


# What a start of the agent is refused for


async def test_a_builder_whose_task_got_a_subtask_does_not_come_back_until_it_landed():
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    w.tasks.by_id[13] = subtask(13)
    change(w, subtasks=(13,))

    await answered(w, ended)

    await stays_away(w, ended, "#12 is split into subtasks", "(0 of 1 so far)")
    await stays_away(w, ended, await a_start_says(w, "build"))
    # Also after a sweep. Once the subtask landed, the agent's next call brings it back.
    await w.service.follow_up(10)
    w.tasks.by_id[13] = dataclasses.replace(w.tasks.by_id[13], stage="done")
    await landed(w, 13)
    await w.service.bring_back(ended.session_id)
    await goes_on(w, ended)


async def test_a_builder_whose_task_starts_after_another_does_not_come_back_until_then():
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    change(w, starts_after="Starts after #9 lands")

    await answered(w, ended)

    await stays_away(w, ended, "starts after #9 lands", "Remove the link")
    await stays_away(w, ended, await a_start_says(w, "build"))
    change(w, starts_after=None)
    await w.service.bring_back(ended.session_id)
    await goes_on(w, ended)


async def test_a_landing_agent_does_not_come_back_while_its_task_lands_again():
    w = await setup(task(stage="ready"))
    await in_done(w)
    await landing_failed(w)
    ended = await away(w, phase_of(w, "landing"))
    failed = await w.landings.get(12)
    again = await w.landings.save(
        dataclasses.replace(failed, status=LandingStatus.LANDING, error=None)
    )
    w.service.landing_started(12)

    await answered(w, ended)

    await stays_away(w, ended, "it is landing already")
    await stays_away(w, ended, await a_start_says(w, "landing"))
    await w.landings.save(
        dataclasses.replace(again, status=LandingStatus.FAILED, error="x")
    )
    await answered(w, ended)
    await goes_on(w, ended)


async def test_an_agent_whose_task_follows_a_workflow_without_it_does_not_come_back():
    w = await setup()
    ended = await away(w, await started(w, "scoping"))
    [scoping] = STANDARD.column("scoping").agents
    other = dataclasses.replace(scoping, id="shape", label="Shape")
    shaped = dataclasses.replace(
        STANDARD,
        id=9,
        name="Shaped",
        columns=tuple(
            dataclasses.replace(c, agents=(other,)) if c.id == "scoping" else c
            for c in STANDARD.columns
        ),
    )
    change(w, workflow=shaped)

    await answered(w, ended)

    await stays_away(w, ended, "#12 follows Shaped now", "no 'scoping' agent")
    await w.service.follow_up(10)
    assert ended.session_id not in w.service.away


async def test_a_helper_does_not_come_back_once_the_result_is_elsewhere():
    w = await setup(task(stage="ready"))
    build = await in_qa(w)
    assert build.branch == BRANCH
    ended = await away(w, await started(w, "qa"))
    await w.runs.save(
        dataclasses.replace(
            await session(w, build.id),
            id="later",
            branch="work/12-again",
            session_id="s-later",
            version=0,
            started_at=build.started_at.replace(year=build.started_at.year + 1),
        )
    )

    await answered(w, ended)

    await stays_away(w, ended, "checked the result somewhere else")


async def test_a_change_while_an_agent_comes_back_sends_it_away_again():
    """What stops the live agents then may have read the runs just before this one was live."""
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    link = w.tasks.link_agent

    async def meanwhile(*args):
        w.tasks.by_id[13] = subtask(13)
        change(w, subtasks=(13,))
        await link(*args)

    w.tasks.link_agent = meanwhile
    await answered(w, ended)

    await stays_away(w, ended, "#12 is split into subtasks")


# A return that is interrupted


def fails(w, name, times, error=ConnectionError):
    """The board's `name` fails `times` times, before it writes."""
    write, failed = getattr(w.tasks, name), []

    async def failing(*args):
        if len(failed) < times:
            failed.append(1)
            raise error("the store did not answer")
        return await write(*args)

    setattr(w.tasks, name, failing)
    return failed


@pytest.mark.parametrize("error", [ConnectionError, asyncio.CancelledError])
async def test_a_return_whose_link_fails_leaves_the_run_ended_and_the_next_call_does_it(
    error,
):
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    failed = fails(w, "link_agent", 1, error)

    with pytest.raises(error):
        await answered(w, ended)
    await w.service.settled()

    assert failed == [1] and w.tasks.agents() == ()
    assert (await session(w, ended.id)).status is RunStatus.EXITED
    assert w.service._half_back == {}
    await w.service.bring_back(ended.session_id)
    await goes_on(w, ended)


async def test_a_link_that_was_written_though_it_failed_is_undone():
    """The task's agent and its run agree: the board never has an agent whose run ended."""
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    link = w.tasks.link_agent

    async def written(*args):
        await link(*args)
        w.tasks.link_agent = link
        raise TimeoutError

    w.tasks.link_agent = written
    with pytest.raises(TimeoutError):
        await answered(w, ended)
    await w.service.settled()

    assert w.tasks.agents() == ()
    assert (await session(w, ended.id)).status is RunStatus.EXITED


@pytest.mark.parametrize("by", ["report", "sweep", "call"])
async def test_a_return_that_could_not_be_undone_is_gone_on_with(by):
    """The store is down for the link and for the undo: the run is live with no agent on its task, until the next
    report, sweep or tool call."""
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    fails(w, "link_agent", 1)
    fails(w, "unlink_agent", 1)
    with pytest.raises(ConnectionError):
        await answered(w, ended)
    await w.service.settled()
    assert (await session(w, ended.id)).live and w.tasks.agents() == ()

    if by == "report":
        await answered(w, ended)
    elif by == "sweep":
        await w.service.follow_up(10)
    else:
        w.service.away.clear()
        assert await w.service.why_no_task(10, ended.session_id) is None

    await goes_on(w, ended)


async def test_an_interrupted_return_whose_place_is_gone_ends_again():
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    fails(w, "link_agent", 1)
    fails(w, "unlink_agent", 1)
    with pytest.raises(ConnectionError):
        await answered(w, ended)
    await w.service.settled()
    w.tasks.by_id[13] = subtask(13)
    change(w, subtasks=(13,))

    await w.service.follow_up(10)

    await stays_away(w, ended, "#12 is split into subtasks")


async def test_a_run_stopped_after_an_interrupted_return_does_not_come_back():
    w = await setup(task(stage="ready"))
    ended = await away(w, await building(w))
    fails(w, "link_agent", 1)
    fails(w, "unlink_agent", 1)
    with pytest.raises(ConnectionError):
        await answered(w, ended)
    await w.service.settled()
    await w.service.stop(ended.id)

    await answered(w, ended)

    assert (await session(w, ended.id)).status is RunStatus.STOPPED
    assert w.tasks.agents() == ()


async def test_an_agent_linked_by_hand_before_the_run_took_no_place():
    w = await setup(task(stage="ready", agents=("mine",)))
    ended = await away_beside(w, await building(w))

    await answered(w, ended)

    assert (await session(w, ended.id)).live
    assert ended.session_id in w.tasks.agents()


async def away_beside(w, run):
    w.sessions.set_state(run.session_id, SessionState.CLOSED)
    await w.service.report(run.task_id, run.session_id)
    await w.service.settled()
    return await session(w, run.id)
