"""What a session keeps of its events, for a reader that does not read them (a
list): its last context and cost, how its last turn ended, and the task it was
started for."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_from_data,
    session_to_data,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    InvalidContentError,
    SessionState,
    SessionUsage,
    StartedFor,
    StopReason,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    of_kind,
    wait_state,
    wait_turn_end,
)

TASK = StartedFor(7, stage="In progress", agent="Build")


@pytest.fixture
def service(tmp_path: Path) -> Any:
    service = build(tmp_path)
    service.start_runner("engine-1")
    yield service
    service.stop_runner()


def begin(service: Any, **options: Any) -> str:
    session = service.start(workspace_id="ws", profile_id="fake", **options)
    wait_state(service, session.id, "idle")
    return session.id


def say(service: Any, session_id: str, text: str) -> None:
    wait_turn_end(service, session_id, service.prompt(session_id, text))
    wait_state(service, session_id, "idle")


def test_a_failed_turn_stays_known_after_the_session_is_idle(service: Any) -> None:
    session_id = begin(service)
    assert service.get(session_id).last_stop_reason is None
    say(service, session_id, "error")
    failed = service.get(session_id)
    assert failed.state == SessionState.IDLE  # as after a turn that worked
    assert failed.last_stop_reason == StopReason.ERROR
    # The list says it too, with no read of the events.
    (listed,) = service.list(workspace_id="ws").items
    assert listed.last_stop_reason == StopReason.ERROR
    say(service, session_id, "hello")
    assert service.get(session_id).last_stop_reason == StopReason.END_TURN


def test_the_last_context_and_cost_are_kept(service: Any) -> None:
    session_id = begin(service)
    assert service.get(session_id).usage is None
    say(service, session_id, "usage")
    # The program's answer has its tokens too: they change neither.
    assert "tokens" in of_kind(service, session_id, EventKind.USAGE)[-1].data
    assert service.get(session_id).usage == SessionUsage(1200, 200000, 0.01, "USD")
    say(service, session_id, "hello")
    assert service.get(session_id).usage == SessionUsage(1200, 200000, 0.01, "USD")


def test_a_usage_event_changes_only_what_it_gives() -> None:
    usage = SessionUsage().after({"context": {"used": 10, "size": 100}})
    assert usage == SessionUsage(context_used=10, context_size=100)
    usage = usage.after({"cost": {"amount": 0.5, "currency": "USD"}})
    assert usage == SessionUsage(10, 100, 0.5, "USD")
    assert usage.after({"tokens": {"input": 3}}) == usage


def test_a_session_keeps_the_task_it_was_started_for(service: Any) -> None:
    session_id = begin(service, started_for=TASK)
    assert service.get(session_id).started_for == TASK
    assert service.get(begin(service)).started_for is None


@pytest.mark.parametrize("fields", [{"task_id": 0}, {"task_id": 1, "stage": "x" * 201}])
def test_a_task_that_is_no_label_is_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(InvalidContentError):
        StartedFor(**fields)


def test_a_session_stored_before_has_none_of_them(service: Any) -> None:
    session_id = begin(service, started_for=TASK)
    say(service, session_id, "usage")
    stored = session_to_data(service.get(session_id))
    for name in ("usage", "last_stop_reason", "started_for"):
        assert stored.pop(name) is not None
    old = session_from_data(stored, version=1)
    assert (old.usage, old.last_stop_reason, old.started_for) == (None, None, None)
