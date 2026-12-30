"""A stop of a session's agent: its place is free when the call returns, and the
session starts again with its conversation. And the place of a start: held before
its session is written, so a start that finds none leaves nothing."""

from __future__ import annotations

import threading

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    CapacityError,
    EventKind,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.tests.agent_session_races_test import (
    FlakyStore,
    SlowTransport,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_TUI,
    assert_numbered,
    build,
    of_kind,
    turn_ended,
    wait_for,
    wait_state,
    wait_turn_end,
)

ONE = RunnerSettings(idle_check_seconds=0, max_live_agents=1)


@pytest.fixture
def make(tmp_path):
    made = []

    def make_service(**kwargs):
        kwargs.setdefault("settings", RunnerSettings(idle_check_seconds=0))
        service = build(tmp_path, **kwargs)
        service.start_runner("engine-1")
        made.append(service)
        return service

    yield make_service
    for service in made:
        service.stop_runner()


def started(service, prompt: str = "text", profile: str = "fake"):
    session = service.start(workspace_id="ws-1", profile_id=profile, prompt=prompt)
    [turn] = wait_for(lambda: of_kind(service, session.id, EventKind.TURN_START))
    return session, turn.data["turn_id"]


def test_a_stop_of_an_idle_agent_frees_its_place_and_keeps_its_conversation(make):
    service = make(settings=ONE)
    session, turn = started(service)
    wait_turn_end(service, session.id, turn)
    wait_state(service, session.id, "idle")
    told = len(of_kind(service, session.id, EventKind.TEXT))

    stopped = service.stop(session.id)

    assert stopped.state == SessionState.STOPPED and stopped.runner is None
    assert stopped.acp_session_id is not None
    assert service.runner.live_count() == 0
    other, turn = started(service)  # at once: no wait for the place
    wait_turn_end(service, other.id, turn)
    service.stop(other.id)

    turn = service.prompt(session.id, "mode")  # loads the same agent session
    assert wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
    again = service.get(session.id)
    assert again.acp_session_id == stopped.acp_session_id
    assert len(of_kind(service, session.id, EventKind.TEXT)) == told + 1
    assert_numbered(service, session.id)


@pytest.mark.parametrize("word", ["wait", "permission"])
def test_a_stop_cancels_the_turn_and_closes_its_requests(make, word):
    service = make(settings=ONE)
    session, turn = started(service, word)
    wait_state(service, session.id, "waiting" if word == "permission" else "running")

    stopped = service.stop(session.id)

    assert stopped.state == SessionState.STOPPED and stopped.open_requests == ()
    assert stopped.current_turn_id is None
    assert service.runner.live_count() == 0
    end = turn_ended(service, session.id, turn)  # written before the stop returned
    assert end is not None and end.data["stop_reason"] == "cancelled"
    assert service.waits.open_keys == set()
    if word == "permission":
        [answer] = of_kind(service, session.id, EventKind.PERMISSION_ANSWER)
        assert answer.data["outcome"] == "cancelled"
    assert_numbered(service, session.id)


def test_an_agent_that_does_not_end_its_turn_is_stopped_all_the_same(make, monkeypatch):
    service = make(
        settings=RunnerSettings(
            idle_check_seconds=0, max_live_agents=1, takeover_cancel_seconds=0.1
        )
    )
    session, turn = started(service, "wait")
    wait_state(service, session.id, "running")
    live = service.runner._lives[session.id]

    async def deaf(**_: object) -> None:
        """The agent does not hear the cancel."""

    monkeypatch.setattr(live.client, "cancel", deaf)
    assert service.stop(session.id).state == SessionState.STOPPED
    end = turn_ended(service, session.id, turn)
    assert end is not None and end.data["stop_reason"] == "cancelled"
    assert service.runner.live_count() == 0


def test_a_stop_before_the_agent_is_up_leaves_a_failed_session(make, tmp_path):
    service = make(
        settings=ONE, transport=SlowTransport(tmp_path / "agents", open_delay=0.5)
    )
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="text")

    stopped = service.stop(session.id)

    # It never had an agent session: a resume has nothing to load.
    assert stopped.state == SessionState.FAILED
    assert service.runner.live_count() == 0
    [end] = of_kind(service, session.id, EventKind.TURN_END)
    assert end.data["stop_reason"] == "cancelled"
    assert_numbered(service, session.id)


def test_a_stop_during_a_resume_leaves_it_stopped(make, tmp_path):
    transport = SlowTransport(tmp_path / "agents")
    service = make(settings=ONE, transport=transport)
    session, turn = started(service)
    wait_turn_end(service, session.id, turn)
    service.stop(session.id)
    transport.open_delay = 0.5
    service.resume(session.id)

    assert service.stop(session.id).state == SessionState.STOPPED
    assert service.runner.live_count() == 0
    transport.open_delay = 0
    turn = service.prompt(session.id, "text")
    wait_turn_end(service, session.id, turn)


def test_a_second_stop_and_a_stop_of_an_ended_session_change_nothing(make):
    service = make()
    session, turn = started(service)
    wait_turn_end(service, session.id, turn)
    service.stop(session.id)
    before = service.get(session.id)
    assert service.stop(session.id) == before
    closed = service.close(session.id)
    assert service.stop(session.id) == closed


def test_a_stop_waits_for_an_agent_that_stops_already(make, tmp_path):
    clock = FakeClock()
    service = make(
        clock=clock,
        transport=SlowTransport(tmp_path / "agents", close_delay=0.5),
        settings=RunnerSettings(
            idle_check_seconds=0, max_live_agents=1, idle_stop_seconds=60
        ),
    )
    session, turn = started(service)
    wait_turn_end(service, session.id, turn)
    wait_state(service, session.id, "idle")
    clock.advance(61)
    idle = threading.Thread(target=service.runner.check_idle)
    idle.start()
    wait_for(lambda: service.runner._lives[session.id].stopping)

    assert service.stop(session.id).state == SessionState.STOPPED
    assert service.runner.live_count() == 0
    idle.join()


def test_a_terminal_that_its_owner_holds_goes_on(make):
    service = make(profiles=(FAKE, FAKE_TUI))
    session, turn = started(service, profile="fake-tui")
    wait_turn_end(service, session.id, turn)
    wait_state(service, session.id, "idle")
    service.take_over(session.id)

    assert service.stop(session.id).state == SessionState.TAKEN_OVER
    assert service.get(session.id).state == SessionState.TAKEN_OVER
    assert service.runner.live_count() == 1
    service.give_back(session.id)


# -- the place of a start ---------------------------------------------------------------


def test_a_start_with_no_place_writes_no_session(make):
    service = make(settings=ONE)
    session, _ = started(service, "wait")
    with pytest.raises(CapacityError):
        service.start(workspace_id="ws-1", profile_id="fake")
    assert [s.id for s in service.list().items] == [session.id]


def test_two_starts_for_one_place_leave_one_session(make):
    """The second start comes while the first one writes its session."""

    class Slow(FlakyStore):
        def create_session(self, session):
            if other:
                call = other.pop()
                with pytest.raises(CapacityError):
                    call()
            return super().create_session(session)

    other = [lambda: service.start(workspace_id="ws-1", profile_id="fake")]
    service = make(settings=ONE, store=Slow())
    session, turn = started(service)
    wait_turn_end(service, session.id, turn)
    assert [s.id for s in service.list().items] == [session.id]


def test_a_start_that_fails_before_its_agent_gives_its_place_back(make):
    class Down(FlakyStore):
        def create_session(self, session):
            if self.down:
                raise RuntimeError("the store is down")
            return super().create_session(session)

    store = Down()
    service = make(settings=ONE, store=store)
    store.down = True
    with pytest.raises(RuntimeError):
        service.start(workspace_id="ws-1", profile_id="fake")
    store.down = False
    assert service.runner.live_count() == 0
    session, turn = started(service)
    wait_turn_end(service, session.id, turn)
