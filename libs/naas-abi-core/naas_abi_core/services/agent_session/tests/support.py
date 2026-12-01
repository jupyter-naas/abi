"""Builders and waits for the agent_session tests."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    ProfileResolverStaticAdapter,
    WaitNotifierRecordingAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Profile,
    SessionEvent,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)

T = TypeVar("T")

FAKE = Profile(id="fake", command="fake-acp-agent", mode="default", name="Fake")
FAKE_NO_MODE = Profile(id="fake-auto", command="fake-acp-agent", name="Fake (auto)")


def wait_for(check: Callable[[], T], timeout: float = 15.0, what: str = "") -> T:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


def build(
    tmp_path: Path,
    *,
    store: Any = None,
    transport: Any = None,
    publisher: Any = None,
    waits: Any = None,
    clock: Any = None,
    ids: Any = None,
    settings: RunnerSettings | None = None,
    profiles: tuple[Profile, ...] = (FAKE, FAKE_NO_MODE),
    stream_poll_seconds: float = 15.0,
) -> AgentSessionService:
    return AgentSessionService(
        store=store or SessionStoreInMemoryAdapter(),
        transport=transport
        or AgentTransportInMemoryAdapter(state_root=str(tmp_path / "agents")),
        publisher=publisher or LivePublisherInMemoryAdapter(),
        waits=waits or WaitNotifierRecordingAdapter(),
        profiles=ProfileResolverStaticAdapter(profiles),
        clock=clock,
        ids=ids,
        settings=settings or RunnerSettings(idle_check_seconds=0),
        stream_poll_seconds=stream_poll_seconds,
    )


def events(service: AgentSessionService, session_id: str) -> list[SessionEvent]:
    return service.store.read_events(session_id, limit=1000)


def kinds(service: AgentSessionService, session_id: str) -> list[str]:
    return [e.kind.value for e in events(service, session_id)]


def of_kind(
    service: AgentSessionService, session_id: str, kind: EventKind
) -> list[SessionEvent]:
    return [e for e in events(service, session_id) if e.kind == kind]


def turn_ended(
    service: AgentSessionService, session_id: str, turn_id: str
) -> SessionEvent | None:
    for event in of_kind(service, session_id, EventKind.TURN_END):
        if event.data.get("turn_id") == turn_id:
            return event
    return None


def wait_turn_end(
    service: AgentSessionService, session_id: str, turn_id: str, timeout: float = 15.0
) -> SessionEvent:
    return wait_for(  # type: ignore[return-value]
        lambda: turn_ended(service, session_id, turn_id),
        timeout,
        f"the end of turn {turn_id}",
    )


def wait_state(
    service: AgentSessionService, session_id: str, state: str, timeout: float = 15.0
) -> None:
    wait_for(
        lambda: service.store.get_session(session_id).state.value == state,
        timeout,
        f"state {state}",
    )


def wait_request(
    service: AgentSessionService,
    session_id: str,
    kind: EventKind,
    timeout: float = 15.0,
) -> SessionEvent:
    return wait_for(
        lambda: (of_kind(service, session_id, kind) or [None])[-1],  # type: ignore[list-item]
        timeout,
        kind.value,
    )


def assert_numbered(service: AgentSessionService, session_id: str) -> None:
    """Events 1..n with no gap, and the session at n (once the writes settle)."""

    def settled() -> bool:
        seqs = [e.seq for e in events(service, session_id)]
        assert seqs == list(range(1, len(seqs) + 1)), seqs
        return service.store.get_session(session_id).last_seq == len(seqs)

    wait_for(settled, what="the session's last_seq")
