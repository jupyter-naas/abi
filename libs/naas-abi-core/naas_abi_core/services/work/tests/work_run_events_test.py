"""A run's events (`Work.run_events`): in the process that serves the work service, and over NATS from a client
engine (`run_events` on the transfer stream `abi.svc.work.v1.events`). The world is `work_runs_test.py`'s: the work
service with a real IAM, the `agent_session` service with the fake ACP agent, in workspace `ws-1` (`mia` and `max`
are members, `vera` a viewer; `sam` is an admin of `ws-2`).

A reader of the task gets the events of the run's current stay only: not what the session's owner does with it after
the run ended. Over NATS the serving engine keeps them, and a stream that its engine drains goes on from the next one.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionEvent,
    SessionEventStream,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.host.host import NOT_KNOWN_FENCED, NOT_KNOWN_LATE
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_runs_test import (  # noqa: F401 - fixtures
    World,
    _started_task,
    project,
    sid,
    wait_for,
    world,
)
from naas_abi_core.services.work.WorkPorts import (
    Work,
    WorkNotFound,
    WorkUnavailable,
    WorkUnknown,
)


def read_until(
    stream: SessionEventStream,
    done: Callable[[SessionEvent], bool] = lambda e: False,
    seconds: float = 20.0,
) -> list[SessionEvent]:
    """The events read until one is `done`, or the stream ends."""
    got: list[SessionEvent] = []
    end = time.monotonic() + seconds
    while not stream.ended:
        if time.monotonic() > end:
            raise AssertionError(f"Timed out: read {[e.kind.value for e in got]}")
        event = stream.read(timeout=0.2)
        if event is None:
            continue
        got.append(event)
        if done(event):
            break
    return got


def is_kind(kind: str) -> Callable[[SessionEvent], bool]:
    return lambda event: event.kind.value == kind


def cancelled(events: list[SessionEvent]) -> bool:
    """The turn the stop cancelled ended among them (a status of the session can follow it, up to the run's end)."""
    return any(
        e.kind.value == "turn_end" and e.data.get("stop_reason") == "cancelled"
        for e in events
    )


@pytest.fixture(autouse=True)
def real_time(world: World, monkeypatch) -> None:  # noqa: F811 - the fixture
    """The agent's clock follows the time of the work service: a run's stay is read by the time of its events."""
    monkeypatch.setattr(world.clock, "now", lambda: datetime.now(UTC))


@pytest.fixture
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


@pytest.fixture
def remote(world: World, nats_url: str) -> Iterator[Served]:  # noqa: F811 - the fixture
    """The serving engine's work service on NATS."""
    served = Served(world.work, nats_url)
    try:
        yield served
    finally:
        served.stop()


def as_api(world: World, who: str):  # noqa: F811 - a fixture's name
    """A call `api` makes for that person, as a client engine's Nexus does."""
    return use_call_context(
        world.h.context(actor="api", on_behalf_of=world.people[who])
    )


def fail_once(world: World, error: BaseException, monkeypatch) -> list[BaseException]:  # noqa: F811
    """The next read of a run as its caller (`_run_of`) raises `error`; the ones after it read it. Returns the
    errors not raised yet."""
    left = [error]
    read = world.work._run_of

    def run_of(task_id: int, run_id: str) -> Any:
        if left:
            raise left.pop()
        return read(task_id, run_id)

    monkeypatch.setattr(world.work, "_run_of", run_of)
    return left


def _stop(world: World, task_id: int, run_id: str) -> None:  # noqa: F811 - a fixture's name
    with world.as_("max"):
        world.work.stop_run(task_id, run_id)


# -- in the process that serves the work service ---------------------------------------------------


def test_a_reader_of_the_task_reads_its_run_s_events_until_the_run_ends(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
):
    task_id, run = _started_task(world, project)
    session_id = sid(run)
    # Vera, a viewer, may read the task: she reads the run's events, as the work service's account reads them.
    with world.as_("vera"):
        stream = world.work.run_events(task_id, run.id)
    with stream:
        brief = read_until(stream, is_kind("user_message"))
        assert {e.session_id for e in brief} == {session_id}
        _stop(world, task_id, run.id)
        rest = read_until(stream)
    # The stop cancels the turn: the stream ends after it, at the run's end.
    assert stream.ended
    assert cancelled(rest)
    # Its start point: the events after a seq, and only those.
    last = rest[-1].seq
    with world.as_("vera"), world.work.run_events(task_id, run.id, last - 1) as later:
        assert [e.seq for e in read_until(later)] == [last]


def test_what_the_owner_does_with_the_session_after_the_run_is_not_given(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
):
    task_id, run = _started_task(world, project)
    session_id = sid(run)
    _stop(world, task_id, run.id)
    wait_for(lambda: world.turn_ends(session_id) == ["cancelled"], what="the cancel")
    wait_for(lambda: world.state(session_id) == "stopped", what="the stop")
    with world.as_("mia"):
        turn = world.agent.prompt(session_id, "text")
    wait_for(lambda: len(world.turn_ends(session_id)) == 2, what="her own turn")

    with world.as_("vera"), world.work.run_events(task_id, run.id) as stream:
        events = read_until(stream)

    assert stream.ended
    assert turn not in {e.turn_id for e in events}
    assert cancelled(events)


def test_without_get_task_or_a_run_with_a_session_there_are_no_events(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
):
    task_id, run = _started_task(world, project)
    with world.as_("sam"), pytest.raises(WorkNotFound):
        world.work.run_events(task_id, run.id)
    with world.as_("vera"):
        with pytest.raises(WorkNotFound):
            world.work.run_events(task_id, "no-such-run")
        with pytest.raises(WorkNotFound):
            world.work.run_events(999_999, run.id)
    # One who lists the task but may not read it is refused.
    world.h.grant(world.people["sam"].id, statement("Allow", ["work:ListTasks"], ["*"]))
    with world.as_("sam"), pytest.raises(PermissionDeniedError):
        world.work.run_events(task_id, run.id)
    world.release(sid(run))


@pytest.mark.parametrize(
    "error",
    [
        WorkUnknown(NOT_KNOWN_LATE),
        WorkUnknown(NOT_KNOWN_FENCED),
        WorkUnavailable("not served here"),
        RuntimeError("a fault"),
    ],
    ids=["late", "fenced", "unavailable", "fault"],
)
def test_a_failed_read_of_a_live_run_does_not_end_its_stream(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    monkeypatch,
    error: BaseException,
):
    task_id, run = _started_task(world, project)
    with world.as_("vera"):
        stream = world.work.run_events(task_id, run.id)
    with stream:
        read_until(stream, is_kind("user_message"))
        left = fail_once(world, error, monkeypatch)
        world.release(sid(run))
        # Not known now: the read raises it, and the stream does not end (the reader opens it again).
        with pytest.raises(type(error)):
            read_until(stream)
        assert not left and not stream.ended
    _stop(world, task_id, run.id)


@pytest.mark.parametrize(
    "error",
    [WorkNotFound("No task"), PermissionDeniedError("work:GetTask")],
    ids=["gone", "refused"],
)
def test_a_live_run_gone_or_refused_ends_its_stream(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    monkeypatch,
    error: BaseException,
):
    task_id, run = _started_task(world, project)
    with world.as_("vera"):
        stream = world.work.run_events(task_id, run.id)
    with stream:
        read_until(stream, is_kind("user_message"))
        left = fail_once(world, error, monkeypatch)
        world.release(sid(run))
        read_until(stream)
        assert not left and stream.ended
    _stop(world, task_id, run.id)


# -- over NATS, from a client engine ------------------------------------------------------------------


def test_over_nats_a_reader_follows_the_run_s_stay_and_starts_after_a_seq(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    remote: Served,
):
    task_id, run = _started_task(world, project)
    session_id = sid(run)
    work: Work = remote.client("api")
    with as_api(world, "vera"):
        stream = work.run_events(task_id, run.id)
    with stream:
        brief = read_until(stream, is_kind("user_message"))
        assert {e.session_id for e in brief} == {session_id}
        world.release(session_id)
        turn = read_until(stream, is_kind("turn_end"))
        # The turn ended, the run did not: the stream stays open.
        assert not stream.ended
        _stop(world, task_id, run.id)
        rest = read_until(stream)
    # The stop found the agent idle (nothing to cancel): the stream ended with the run.
    assert stream.ended
    every = [e.seq for e in brief + turn + rest]
    assert every == sorted(set(every))
    with (
        as_api(world, "vera"),
        work.run_events(task_id, run.id, every[-1] - 1) as later,
    ):
        assert [e.seq for e in read_until(later)] == [every[-1]]


def test_over_nats_the_owner_s_use_after_the_run_is_not_given(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    remote: Served,
):
    task_id, run = _started_task(world, project)
    session_id = sid(run)
    _stop(world, task_id, run.id)
    wait_for(lambda: world.turn_ends(session_id) == ["cancelled"], what="the cancel")
    wait_for(lambda: world.state(session_id) == "stopped", what="the stop")
    with world.as_("mia"):
        turn = world.agent.prompt(session_id, "text")
    wait_for(lambda: len(world.turn_ends(session_id)) == 2, what="her own turn")

    work: Work = remote.client("api")
    with as_api(world, "vera"), work.run_events(task_id, run.id) as stream:
        events = read_until(stream)

    assert stream.ended and events
    assert turn not in {e.turn_id for e in events}
    assert cancelled(events)


def test_over_nats_without_get_task_the_events_are_not_found(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    remote: Served,
):
    task_id, run = _started_task(world, project)
    work: Work = remote.client("api")
    with as_api(world, "sam"), pytest.raises(WorkNotFound):
        work.run_events(task_id, run.id)
    with as_api(world, "vera"), pytest.raises(WorkNotFound):
        work.run_events(task_id, "no-such-run")
    world.h.grant(world.people["sam"].id, statement("Allow", ["work:ListTasks"], ["*"]))
    with as_api(world, "sam"), pytest.raises(PermissionDeniedError):
        work.run_events(task_id, run.id)
    world.release(sid(run))


def test_over_nats_a_stream_whose_engine_drains_goes_on_from_the_next_one(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    remote: Served,
    nats_url: str,
    monkeypatch,
):
    task_id, run = _started_task(world, project)
    work = remote.client("api")
    opens: list[int] = []
    open_events = work._rpc.open_events

    def counted(task: int, run_id: str, after_seq: int, stop: Any) -> Any:
        opens.append(after_seq)
        return open_events(task, run_id, after_seq, stop)

    monkeypatch.setattr(work._rpc, "open_events", counted)
    with as_api(world, "vera"):
        stream = work.run_events(task_id, run.id)
    with stream:
        before = read_until(stream, is_kind("user_message"))
        # A deploy: the next engine serves, this one drains (its streams end without their last frame).
        following = Served(world.work, nats_url)
        try:
            remote.run(remote.primary.stop_accepting())
            _stop(world, task_id, run.id)
            after = read_until(stream)
        finally:
            following.stop()
    assert stream.ended
    every = [e.seq for e in before] + [e.seq for e in after]
    assert every == sorted(set(every))  # no event twice
    assert cancelled(after)
    # Opened again on the next engine, after the last seq it got.
    assert len(opens) >= 2 and opens[0] == 0 and opens[1] >= before[-1].seq


def test_over_nats_a_failed_read_of_a_live_run_opens_the_stream_again(
    world: World,  # noqa: F811 - the fixture
    project,  # noqa: F811 - the fixture
    remote: Served,
    monkeypatch,
):
    task_id, run = _started_task(world, project)
    session_id = sid(run)
    work = remote.client("api")
    opens: list[int] = []
    open_events = work._rpc.open_events

    def counted(task: int, run_id: str, after_seq: int, stop: Any) -> Any:
        opens.append(after_seq)
        return open_events(task, run_id, after_seq, stop)

    monkeypatch.setattr(work._rpc, "open_events", counted)
    with as_api(world, "vera"):
        stream = work.run_events(task_id, run.id)
    with stream:
        brief = read_until(stream, is_kind("user_message"))
        # A fence at a deploy handover: the serving engine does not know the run now.
        left = fail_once(world, WorkUnknown(NOT_KNOWN_FENCED), monkeypatch)
        world.release(session_id)
        turn = read_until(stream, is_kind("turn_end"))
        assert not left and not stream.ended
        _stop(world, task_id, run.id)
        rest = read_until(stream)
    assert stream.ended
    every = [e.seq for e in brief + turn + rest]
    assert every == sorted(set(every))  # no event twice
    assert turn[-1].data.get("stop_reason") == "end_turn"
    # Opened again after the last seq it got.
    assert len(opens) >= 2 and opens[0] == 0 and opens[1] >= brief[-1].seq
