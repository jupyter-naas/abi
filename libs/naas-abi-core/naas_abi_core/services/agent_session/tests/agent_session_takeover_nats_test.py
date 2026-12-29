"""Terminal takeover over NATS, on a local nats-server, with the fake TUI.

The operations through the NATS client (``take_over``, ``give_back``), and a
tab through ``attach_terminal``: app.v1 frames both ways, its status, one
writer, the TUI's exit, a tab that leaves, the refusals, and the bytes rule
(no terminal byte in a document, an event, an audit record, a log line, an
error text or a span). Needs ``nats-server`` on ``PATH`` (no Docker).
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb

from naas_abi_core import logger
from naas_abi_core.engine.call_context import ANONYMOUS_PRINCIPAL
from naas_abi_core.engine.nats_test_server import native_nats_server, nats_server_binary
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    event_to_data,
    session_to_data,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    EventKind,
    InvalidContentError,
    NotTakenOverError,
    SessionState,
    TakenOverError,
    TakeoverUnsupportedError,
    TerminalTimeoutError,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.tests.agent_session_takeover_test import (  # noqa: F401 - the fixture
    Reader,
    engine,
    shared,
    with_a_turn,
)
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import (
    of_kind,
    wait_for,
    wait_state,
    wait_turn_end,
)


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    with (
        tempfile.TemporaryDirectory() as workdir,
        native_nats_server(Path(workdir)) as url,
    ):
        yield url


@pytest.fixture
def served(shared, nats_url):  # noqa: F811 - the imported fixture
    service = engine(shared)
    service.start_runner("engine-1")
    served = Served(service, nats_url)
    yield served
    served.stop()
    service.stop_runner()


@pytest.fixture
def remote(served):
    # The client's token names the in-process caller's id (the owner).
    return served.client(ANONYMOUS_PRINCIPAL.id)


def tab_count(service, session_id: str) -> int:
    live = service.runner._lives.get(session_id)
    return live.tui.tab_count if live is not None and live.tui else 0


def test_a_takeover_runs_the_tui_and_the_tab_gives_it_back(served, remote):
    service = served.service
    session = with_a_turn(service)
    taken = remote.take_over(session.id)
    assert taken.state == SessionState.TAKEN_OVER
    assert taken.lease is not None and taken.lease.holder == session.owner
    assert remote.get(session.id).lease == service.get(session.id).lease

    with remote.attach_terminal(session.id, cols=100, rows=30) as tab:
        screen = Reader(tab)
        status = screen.until_status(writer=True)
        assert (status.state, status.holder) == ("taken_over", session.owner)
        screen.until("> ")
        assert tab.send(b"/size\r")
        screen.until("30 100")  # the writer's size is the PTY's
        tab.resize(120, 40)
        screen.until("[redraw 40 120]")
        assert tab.send(b"text tool\r")
        screen.until("Hello from the fake agent.")
        tab.give_back()  # the caller's give_back, over NATS
        assert screen.until_end().reason == "button"
        assert tab.ended and not tab.send(b"x")

    wait_state(service, session.id, "idle")
    give_back = of_kind(service, session.id, EventKind.GIVE_BACK)[-1]
    assert give_back.data["import"] == "done"
    assert give_back.data["reason"] == "button"
    assert remote.get(session.id).lease is None
    imported = [
        e
        for e in of_kind(service, session.id, EventKind.USER_MESSAGE)
        if e.data.get("source")
    ]
    assert [e.data["source"] for e in imported] == ["terminal"]

    # The agent goes on over NATS, on the same ACP session.
    turn = remote.prompt(session.id, "again")
    wait_turn_end(service, session.id, turn)
    assert remote.get(session.id).acp_session_id == session.acp_session_id


def test_one_writer_over_nats(served, remote):
    service = served.service
    session = with_a_turn(service)
    remote.take_over(session.id)
    with (
        remote.attach_terminal(session.id, cols=80, rows=24) as first,
        remote.attach_terminal(session.id, cols=90, rows=20) as second,
    ):
        one, two = Reader(first), Reader(second)
        one.until_status(writer=True)
        two.until_status(writer=False)
        assert second.send(b"/echo from the reader\r") is False
        second.take_keyboard()
        two.until_status(writer=True)
        one.until_status(writer=False)
        assert second.send(b"/size\r")
        two.until("20 90")  # the new writer's size
        one.until("20 90")  # every tab gets the output
    wait_for(lambda: tab_count(service, session.id) == 0)
    remote.give_back(session.id)
    wait_state(service, session.id, "idle")


def test_the_tui_s_exit_ends_each_tab(served, remote):
    service = served.service
    session = with_a_turn(service)
    remote.take_over(session.id)
    with remote.attach_terminal(session.id, cols=80, rows=24) as tab:
        screen = Reader(tab).until("> ")
        tab.send(b"/exit\r")
        assert screen.until_end().reason == "tui_exit"
    wait_state(service, session.id, "idle")


def test_a_tab_that_leaves_is_detached_and_the_tui_stays(served, remote):
    service = served.service
    session = with_a_turn(service)
    remote.take_over(session.id)
    tab = remote.attach_terminal(session.id, cols=80, rows=24)
    Reader(tab).until("> ")
    assert tab_count(service, session.id) == 1
    tab.close()
    wait_for(lambda: tab_count(service, session.id) == 0)
    assert service.get(session.id).state == SessionState.TAKEN_OVER
    with remote.attach_terminal(session.id, cols=80, rows=24) as again:
        Reader(again).until("> ")  # the current screen
    remote.give_back(session.id)


def test_the_refusals_over_nats(served, remote):
    service = served.service
    plain = with_a_turn(service, profile="fake")
    with pytest.raises(TakeoverUnsupportedError):
        remote.take_over(plain.id)
    with pytest.raises(NotTakenOverError):
        remote.give_back(plain.id)
    with pytest.raises(NotTakenOverError):
        remote.attach_terminal(plain.id, cols=80, rows=24)

    session = with_a_turn(service)
    turn = remote.prompt(session.id, "wait")
    wait_state(service, session.id, "running")
    with pytest.raises(TurnRunningError):
        remote.take_over(session.id)
    assert remote.take_over(session.id, cancel_turn=True).state == (
        SessionState.TAKEN_OVER
    )
    wait_turn_end(service, session.id, turn)
    with pytest.raises(TakenOverError):
        remote.prompt(session.id, "text")
    with pytest.raises(InvalidContentError):
        remote.attach_terminal(session.id, cols=0, rows=24)
    # The caller's inbox must be a stream inbox: no other subject is pulled.
    with pytest.raises(InvalidContentError):
        remote._rpc.call(
            "attach_terminal",
            pb.AttachTerminalRequest(
                session_id=session.id, cols=80, rows=24, frames_inbox="$JS.API.INFO"
            ),
            pb.AttachTerminalResponse,
            session.id,
        )
    assert tab_count(service, session.id) == 0
    remote.give_back(session.id)


@pytest.fixture
def spans(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from naas_abi_sdk import telemetry
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_tracer", lambda: provider.get_tracer("test"))
    return exporter


def test_no_terminal_byte_is_kept_anywhere_over_nats(served, remote, spans):
    service = served.service
    marker = "tz" + "MARK" + "ER4419"  # built at run time
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        session = with_a_turn(service)
        remote.take_over(session.id)
        published_before = len(service.publisher.published)
        with remote.attach_terminal(session.id, cols=80, rows=24) as tab:
            screen = Reader(tab).until("> ")
            tab.send(f"/echo {marker}\r".encode())  # in, then out
            screen.until(f"{marker}\r\n")
            tab.send(marker.encode())  # typed, never sent
            with pytest.raises(InvalidContentError) as refused:
                tab.send(
                    (marker * (TERMINAL_MESSAGE_BYTES // len(marker) + 1)).encode()
                )
            assert marker not in str(refused.value)
            tab.send(b"\x15")  # erase the line
            tab.give_back()
            screen.until_end()
        assert marker.encode() in screen.screen  # it went both ways
        wait_state(service, session.id, "idle")
        stored = json.dumps(
            [event_to_data(e) for e in service.events(session.id, limit=1000)],
            default=str,
        ) + json.dumps(session_to_data(service.get(session.id)), default=str)
        assert marker not in stored
        live = json.dumps(
            [event_to_data(e) for e in service.publisher.published[published_before:]],
            default=str,
        )
        assert marker not in live
        assert all(marker not in repr(a) for a in service.audit)
        assert all(marker not in line for line in lines)
        recorded = spans.get_finished_spans()
        assert recorded  # the calls were traced
        for span in recorded:
            text = json.dumps(
                {
                    "name": span.name,
                    "attributes": dict(span.attributes or {}),
                    "events": [
                        {"name": e.name, "attributes": dict(e.attributes or {})}
                        for e in span.events
                    ],
                    "status": str(span.status.description),
                },
                default=str,
            )
            assert marker not in text
    finally:
        logger.remove(sink)


def _slowed(runner, name: str, seconds: float) -> None:
    import asyncio

    real = getattr(runner, name)

    async def slow(*args, **kwargs):
        await asyncio.sleep(seconds)
        return await real(*args, **kwargs)

    setattr(runner, name, slow)


def test_take_over_and_give_back_wait_more_than_the_client_s_deadline(served):
    """They stop an agent and start a process in its sandbox: longer than a
    client's deadline for one call (here 1 s)."""
    service = served.service
    client = served.client(ANONYMOUS_PRINCIPAL.id, timeout_seconds=1.0)
    session = with_a_turn(service)
    _slowed(service.runner, "_replay", 1.5)
    assert client.take_over(session.id).state == SessionState.TAKEN_OVER
    _slowed(service.runner, "_bring_up", 1.5)
    assert client.give_back(session.id).state == SessionState.IDLE


def test_a_stop_waits_more_than_the_client_s_deadline(served):
    """The engine gives the turn its time to end first."""
    service = served.service
    client = served.client(ANONYMOUS_PRINCIPAL.id, timeout_seconds=1.0)
    session = with_a_turn(service)
    _slowed(service.runner, "_cancel_and_halt", 1.5)
    assert client.stop(session.id).state == SessionState.STOPPED


def test_the_engine_s_bound_answers_terminal_timeout_over_nats(
    served, remote, monkeypatch
):
    from naas_abi_core.services.agent_session import AgentSessionRunner as runner

    service = served.service
    session = with_a_turn(service)
    monkeypatch.setattr(runner, "TERMINAL_ENGINE_SECONDS", 0.3)
    _slowed(service.runner, "_replay", 1.0)
    with pytest.raises(TerminalTimeoutError, match="goes on"):
        remote.take_over(session.id)
    wait_state(service, session.id, "taken_over")  # it went on
    monkeypatch.setattr(runner, "TERMINAL_ENGINE_SECONDS", 30.0)
    remote.give_back(session.id)
    wait_state(service, session.id, "idle")
