"""The node (``node/v1``) against a real nats-server, with a fake engine and the
fake OpenShell gateway: open, output and input as frames, kill, resize,
status, the 60 s rule (a fake clock), close_session, the heartbeat, direct
mode, a restart of the node, and no credential value anywhere.

An open broker: the grant of a machine's account (its subtree, the Always
set) is the engine's auth callout, which core's integration test runs end to
end with key rotation and revocation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("openshell")
grpc = pytest.importorskip("grpc")

import nats
from naas_abi_proto.app.v1 import app_pb2
from naas_abi_proto.node import contract
from naas_abi_proto.node.v1 import node_pb2 as pb
from nats_broker import running_broker

from naas_abi_sdk.app_frames import FrameReader
from naas_abi_sdk.node.direct import DirectSessions
from naas_abi_sdk.node.jailed import JailedSessions
from naas_abi_sdk.node.policy import parse_policy
from naas_abi_sdk.node.server import NodeServer
from naas_abi_sdk.node.state import NodePaths, NodeRecord, NodeState
from naas_abi_sdk.openshell.client import OpenShellClient
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway
from naas_abi_sdk.transport import Transport

pytestmark = pytest.mark.skipif(
    shutil.which("nats-server") is None, reason="nats-server not installed"
)

TOKEN = "01NODETEST"
OWNER = "usr_owner"
IMAGE = "ghcr.io/example/agent@sha256:" + "a" * 64
CALL = 20.0


@pytest.fixture
def broker(tmp_path: Path):
    with running_broker(tmp_path) as url:
        yield url


@pytest.fixture
def gateway():
    with fake_gateway() as running:
        yield running


@pytest.fixture
def paths(tmp_path: Path) -> NodePaths:
    return NodePaths(tmp_path / "config", tmp_path / "state")


def node_record() -> NodeRecord:
    return NodeRecord(
        api_url="https://api.example.test",
        nats_url="nats://unused",
        machine_id="mch_test",
        name="laptop",
        account_id="sa_" + TOKEN,
        account_name="machine/laptop-abc123",
        subject_prefix=f"abi.node.{TOKEN}",
        key_id="k1",
        owner=OWNER,
    )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Engine:
    """The engine's side: requests on the node's subtree, frames pulled."""

    def __init__(self, nc: Any) -> None:
        self.nc = nc

    async def call(self, operation: str, request: Any, response_type: Any) -> Any:
        msg = await self.nc.request(
            contract.subject(TOKEN, operation),
            request.SerializeToString(),
            timeout=CALL,
        )
        return response_type.FromString(msg.data)

    async def open(self, command: str, *args: str, **fields: Any) -> pb.OpenResponse:
        fields.setdefault("session_id", "ses_1")
        fields.setdefault("owner", OWNER)
        fields.setdefault("image", IMAGE)
        return await self.call(
            "open",
            pb.OpenRequest(command=command, args=list(args), **fields),
            pb.OpenResponse,
        )

    async def output(self, inbox: str, until: bytes | None = None) -> tuple[bytes, Any]:
        """Every message until ``until`` shows (or the end); the reader and
        the bytes."""
        reader = FrameReader(self.nc, inbox)
        data = b""
        while True:
            message = await asyncio.wait_for(reader.receive(), CALL)
            if message.closed:
                return data, message
            data += message.data
            if until is not None and until in data:
                return data, reader

    async def all_output(self, inbox: str) -> tuple[bytes, Any]:
        reader = FrameReader(self.nc, inbox)
        data = b""
        while True:
            message = await asyncio.wait_for(reader.receive(), CALL)
            if message.closed:
                await reader.stop()
                return data, message
            data += message.data


class Node:
    def __init__(
        self,
        broker: str,
        gateway: tuple[str, FakeState],
        paths: NodePaths,
        **options: Any,
    ) -> None:
        address, self.fake = gateway
        self.client = OpenShellClient(
            gateway=address,
            channel_factory=lambda: grpc.insecure_channel(address),
            aio_channel_factory=lambda: grpc.aio.insecure_channel(address),
            timeout_seconds=10,
            ready_timeout_seconds=10,
        )
        self.state = NodeState(paths)
        self.jailed = JailedSessions(self.client, self.state, machine_id="mch_test")
        self.jailed.prepare()
        self.clock = Clock()
        options.setdefault("allow_direct", False)
        self.server = NodeServer(
            node_record(),
            "test-key",
            transport_factory=lambda key, **o: Transport(broker, key, **o),
            jailed=self.jailed,
            direct=DirectSessions(paths.sessions_dir),
            facts=("linux", "amd64", "0.0.0-test"),
            clock=self.clock,
            tick_seconds=0.05,
            rotation_check_seconds=3600,
            **options,
        )
        self.server.check_key = _no_key_check  # type: ignore[method-assign]


async def _no_key_check() -> bool:
    return False  # no IAM on this broker: core's test rotates for real


def with_engine(broker: str, scenario: Any, *args: Any) -> None:
    async def main() -> None:
        nc = await nats.connect(broker)
        try:
            await asyncio.wait_for(scenario(Engine(nc), *args), 90)
        finally:
            await nc.close()

    asyncio.run(main())


def run(broker: str, gateway: Any, paths: NodePaths, body: Any, **options: Any) -> None:
    """``body(node, engine)`` with a started node and an engine connection."""

    async def main() -> None:
        made = Node(broker, gateway, paths, **options)
        await made.server.start()
        nc = await nats.connect(broker)
        try:
            await asyncio.wait_for(body(made, Engine(nc)), 90)
        finally:
            await made.server.shutdown()
            made.client.close()
            await nc.close()

    asyncio.run(main())


def test_ping_gives_the_node_facts(broker, gateway, paths):
    async def body(node, engine):
        answer = await engine.call("ping", pb.PingRequest(), pb.PingResponse)
        assert not answer.error.code
        facts = answer.facts
        assert (facts.os, facts.arch, facts.node_version) == (
            "linux",
            "amd64",
            "0.0.0-test",
        )
        assert facts.gateway_ready and not facts.direct_allowed

    run(broker, gateway, paths, body)


def test_heartbeat(broker, gateway, paths):
    with_engine(broker, _heartbeat, broker, gateway, paths)


async def _heartbeat(engine, broker, gateway, paths):
    beats: asyncio.Queue[bytes] = asyncio.Queue()

    async def got(msg: Any) -> None:
        await beats.put(msg.data)

    await engine.nc.subscribe(contract.subject(TOKEN, contract.HEARTBEAT), cb=got)
    await engine.nc.flush()
    made = Node(broker, gateway, paths, heartbeat_seconds=0.2)
    await made.server.start()
    try:
        first = pb.Heartbeat.FromString(await asyncio.wait_for(beats.get(), 5))
        second = pb.Heartbeat.FromString(await asyncio.wait_for(beats.get(), 5))
        assert first.facts.gateway_ready and first.at.seconds > 0
        assert second.at.ToDatetime() >= first.at.ToDatetime()
    finally:
        await made.server.shutdown()
        made.client.close()


class _Connecting:
    """A client that connects again: its buffer is full."""

    is_reconnecting = True

    async def publish(self, *args: Any, **kwargs: Any) -> None:
        raise nats.errors.OutboundBufferLimitError


class _Broken:
    is_reconnecting = False

    async def publish(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("not a connection gap")


@pytest.mark.parametrize(
    "client, traceback", [(_Connecting(), False), (_Broken(), True)]
)
def test_a_heartbeat_lost_while_connecting_again_logs_no_traceback(
    paths, caplog, client, traceback
):
    server = NodeServer(
        node_record(),
        "test-key",
        transport_factory=lambda key, **o: None,  # type: ignore[arg-type,return-value]
        jailed=None,
        direct=DirectSessions(paths.sessions_dir),
        allow_direct=False,
        facts=("linux", "amd64", "0.0.0-test"),
    )
    server.nc = client
    with caplog.at_level(logging.WARNING, logger="abi-node"):
        asyncio.run(server._heartbeat())
    (record,) = [r for r in caplog.records if r.getMessage().startswith("Heartbeat")]
    assert (record.exc_info is not None) is traceback


def test_output_and_input_go_as_frames_in_a_sandbox(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open("cat")
        assert not opened.error.code, opened.error
        assert opened.process_id and opened.output_inbox.startswith(
            f"abi.node.{TOKEN}.out."
        )
        assert contract.output_subject_ok(TOKEN, opened.output_inbox, opened.process_id)
        assert not opened.direct and opened.cwd == "/sandbox"
        reader = FrameReader(engine.nc, opened.output_inbox)
        sent = await engine.call(
            "input",
            pb.InputRequest(process_id=opened.process_id, data=b"hello\n"),
            pb.InputResponse,
        )
        assert not sent.error.code
        message = await asyncio.wait_for(reader.receive(), CALL)
        assert message.data == b"hello\n"
        await engine.call(
            "input",
            pb.InputRequest(process_id=opened.process_id, eof=True),
            pb.InputResponse,
        )
        end = await asyncio.wait_for(reader.receive(), CALL)
        assert end.closed and end.code == 1000
        status = await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        assert not status.running and status.exit_status == 0
        # A sandbox for the session, from the call's image.
        sandboxes = list(node.fake.sandboxes.values())
        assert len(sandboxes) == 1
        assert sandboxes[0].metadata.annotations["abi.node.session"] == "ses_1"
        assert sandboxes[0].spec.template.image == IMAGE
        assert node.state.images() == [IMAGE]  # for abi-node remove

    run(broker, gateway, paths, body)


def test_the_process_gets_the_sandbox_settings(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open(
            "sh", "-c", "echo $TMPDIR $DISABLE_AUTOUPDATER $MINE", env={"MINE": "x"}
        )
        data, _end = await engine.all_output(opened.output_inbox)
        assert data.split() == [b"/tmp", b"1", b"x"]

    run(broker, gateway, paths, body)


def test_status_keeps_the_stderr_tail_and_the_exit_status(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open("sh", "-c", "echo oops >&2; exit 3")
        _, end = await engine.all_output(opened.output_inbox)
        assert end.closed
        status = await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        assert not status.running and status.exit_status == 3
        assert "oops" in status.stderr_tail

    run(broker, gateway, paths, body)


def test_kill_stops_the_process(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open("sleep", "600")
        reader = FrameReader(engine.nc, opened.output_inbox)
        reader.start()
        killed = await engine.call(
            "kill", pb.KillRequest(process_id=opened.process_id), pb.KillResponse
        )
        assert not killed.error.code
        end = await asyncio.wait_for(reader.receive(), CALL)
        assert end.closed
        status = await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        assert not status.running

    run(broker, gateway, paths, body)


def test_resize_a_terminal(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open(
            "sh", "-c", "read x; stty size", tty=True, cols=80, rows=24
        )
        reader = FrameReader(engine.nc, opened.output_inbox)
        resized = await engine.call(
            "resize",
            pb.ResizeRequest(process_id=opened.process_id, cols=100, rows=40),
            pb.ResizeResponse,
        )
        assert not resized.error.code
        await engine.call(
            "input",
            pb.InputRequest(process_id=opened.process_id, data=b"\n"),
            pb.InputResponse,
        )
        data = b""
        while True:
            message = await asyncio.wait_for(reader.receive(), CALL)
            if message.closed:
                break
            data += message.data
        assert b"40 100" in data
        bad = await engine.call(
            "resize",
            pb.ResizeRequest(process_id=opened.process_id, cols=0, rows=40),
            pb.ResizeResponse,
        )
        assert bad.error.code == "INVALID_ARGUMENT"

    run(broker, gateway, paths, body)


def test_an_unpulled_process_is_killed_after_60_s(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open("sleep", "600")
        await asyncio.sleep(0.3)
        status = await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        assert status.running  # no pull yet, but not 60 s
        node.clock.now += contract.UNPULLED_SECONDS + 1
        for _ in range(100):
            status = await engine.call(
                "status",
                pb.StatusRequest(process_id=opened.process_id),
                pb.StatusResponse,
            )
            if not status.running:
                break
            await asyncio.sleep(0.1)
        assert not status.running
        # A late reader learns why.
        _, end = await engine.all_output(opened.output_inbox)
        assert end.closed and end.error and "DEADLINE_EXCEEDED" in end.error

    run(broker, gateway, paths, body)


def test_a_pulled_process_lives_past_60_s(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open(
            "sh", "-c", "while true; do echo tick; sleep 0.1; done"
        )
        reader = FrameReader(engine.nc, opened.output_inbox)
        await asyncio.wait_for(reader.receive(), CALL)
        node.clock.now += contract.UNPULLED_SECONDS - 1
        await asyncio.wait_for(reader.receive(), CALL)  # a pull: the clock starts again
        node.clock.now += contract.UNPULLED_SECONDS - 1
        await asyncio.sleep(0.3)
        status = await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        assert status.running
        await engine.call(
            "kill", pb.KillRequest(process_id=opened.process_id), pb.KillResponse
        )
        await reader.stop()

    run(broker, gateway, paths, body)


def test_a_reader_that_leaves_kills_the_process(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open(
            "sh", "-c", "while true; do echo tick; sleep 0.1; done"
        )
        reader = FrameReader(engine.nc, opened.output_inbox)
        await asyncio.wait_for(reader.receive(), CALL)
        await reader.stop()  # a cancel
        for _ in range(100):
            status = await engine.call(
                "status",
                pb.StatusRequest(process_id=opened.process_id),
                pb.StatusResponse,
            )
            if not status.running:
                break
            await asyncio.sleep(0.1)
        assert not status.running

    run(broker, gateway, paths, body)


def test_close_session_deletes_the_sandbox(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open("sleep", "600")
        assert len(node.fake.sandboxes) == 1
        closed = await engine.call(
            "close_session",
            pb.CloseSessionRequest(session_id="ses_1"),
            pb.CloseSessionResponse,
        )
        assert not closed.error.code
        assert node.fake.sandboxes == {}
        status = await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        assert status.error.code == "NOT_FOUND"

    run(broker, gateway, paths, body)


def test_two_first_opens_of_a_session_make_one_sandbox(broker, gateway, paths):
    async def body(node, engine):
        create = node.client.create_sandbox
        creates: list[str] = []

        def slow_create(*args: Any, **kwargs: Any) -> Any:
            creates.append(args[1])
            time.sleep(0.5)  # the window in which a second open would make it too
            return create(*args, **kwargs)

        node.client.create_sandbox = slow_create
        first, second = await asyncio.gather(
            engine.open("sleep", "600"), engine.open("sleep", "600")
        )
        assert not first.error.code, first.error
        assert not second.error.code, second.error
        assert first.process_id != second.process_id
        assert len(creates) == 1 and len(node.fake.sandboxes) == 1
        assert node.server._session_locks == {}

    run(broker, gateway, paths, body)


def test_two_first_direct_opens_of_a_session_share_its_folder(broker, gateway, paths):
    async def body(node, engine):
        first, second = await asyncio.gather(
            *(
                engine.open("sleep", "600", direct=True, image="", cwd=cwd)
                for cwd in ("a", "b")
            )
        )
        assert not first.error.code, first.error
        assert not second.error.code, second.error
        folder = paths.sessions_dir / "ses_1"
        assert (folder / "a").is_dir() and (folder / "b").is_dir()
        assert (folder.stat().st_mode & 0o777) == 0o700

    run(broker, gateway, paths, body, allow_direct=True)


def test_an_ended_process_keeps_its_output_for_a_late_pull(broker, gateway, paths):
    async def body(node, engine):
        opened = await engine.open("echo", "done")
        data, end = await engine.all_output(opened.output_inbox)
        assert data == b"done\n" and end.closed
        running = node.server.processes[opened.process_id]
        # Many watchdog ticks after the close was taken: the source is still
        # there for a reader whose last pull was lost (it releases itself
        # LINGER_SECONDS after the close).
        await asyncio.sleep(20 * node.server.tick_seconds)
        assert not running.source.gone.is_set()
        assert running.source._subscription is not None

    run(broker, gateway, paths, body)


def test_a_sandbox_survives_a_restart_of_the_node(broker, gateway, paths):
    with_engine(
        broker, _a_sandbox_survives_a_restart_of_the_node, broker, gateway, paths
    )


async def _a_sandbox_survives_a_restart_of_the_node(engine, broker, gateway, paths):
    first = Node(broker, gateway, paths)
    await first.server.start()
    opened = await engine.open("sleep", "600")
    assert not opened.error.code
    await first.server.shutdown()  # its processes stop, the sandbox stays
    first.client.close()
    _, fake = gateway
    assert len(fake.sandboxes) == 1
    second = Node(broker, gateway, paths)
    await second.server.start()
    try:
        facts = (await engine.call("ping", pb.PingRequest(), pb.PingResponse)).facts
        assert list(facts.open_sessions) == ["ses_1"]
        again = await engine.open("echo", "back")
        data, _ = await engine.all_output(again.output_inbox)
        assert data == b"back\n"
        assert len(fake.sandboxes) == 1
        assert (
            fake.calls.count("CreateSandbox") <= 1 or "CreateSandbox" not in fake.calls
        )
    finally:
        await second.server.shutdown()
        second.client.close()


def test_a_sandbox_in_error_after_the_gateway_stopped_starts_again(
    broker, gateway, paths
):
    with_engine(
        broker,
        _a_sandbox_in_error_after_the_gateway_stopped_starts_again,
        broker,
        gateway,
        paths,
    )


async def _a_sandbox_in_error_after_the_gateway_stopped_starts_again(
    engine, broker, gateway, paths
):
    """abi-node down, then up: the gateway shows the sandbox in Error, and
    StartSandbox refuses that phase. The next open stops it and starts it
    again, with the agent's files."""
    first = Node(broker, gateway, paths)
    await first.server.start()
    opened = await engine.open("sh", "-c", "echo kept > note.txt")
    assert not opened.error.code
    await engine.all_output(opened.output_inbox)
    await first.server.shutdown()
    first.client.close()
    _, fake = gateway
    ((workspace, name),) = fake.sandboxes
    fake.stop_with_gateway(workspace, name)
    second = Node(broker, gateway, paths)
    await second.server.start()
    try:
        again = await engine.open("cat", "note.txt")
        assert not again.error.code, again.error
        data, _ = await engine.all_output(again.output_inbox)
        assert data == b"kept\n"
        assert [c for c in fake.calls if c in ("StopSandbox", "StartSandbox")] == [
            "StopSandbox",
            "StartSandbox",
        ]
        assert fake.calls.count("CreateSandbox") <= 1
    finally:
        await second.server.shutdown()
        second.client.close()


class _HeldPulls:
    """The engine's connection for one reader: once a pull brought frames,
    the next pulls wait until ``release`` is set."""

    def __init__(self, nc: Any) -> None:
        self._nc = nc
        self.holding = False
        self.held = asyncio.Event()  # a pull waits
        self.release = asyncio.Event()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._nc, name)

    async def request(self, subject: str, payload: bytes, **options: Any) -> Any:
        if self.holding:
            self.held.set()
            await self.release.wait()
        msg = await self._nc.request(subject, payload, **options)
        if pb_frames(msg.data):
            self.holding = True
        return msg


def pb_frames(data: bytes) -> bool:
    return bool(app_pb2.FrameBatch.FromString(data).frames)


def test_a_node_that_stops_closes_the_output_with_1001_at_once(broker, gateway, paths):
    with_engine(
        broker,
        _a_node_that_stops_closes_the_output_with_1001_at_once,
        broker,
        gateway,
        paths,
    )


async def _a_node_that_stops_closes_the_output_with_1001_at_once(
    engine, broker, gateway, paths
):
    """``abi-node down`` during a turn: the engine's reader gets the close
    1001 ("The node stopped") within seconds, not a broken stream 20 s later.
    The reader's next pull comes only once the node stops the output (its
    ``settled`` wait, or the release of its source): the node must still
    answer it then, whatever the order of the loop's steps."""
    made = Node(broker, gateway, paths)
    serving = asyncio.create_task(made.server.run())  # as abi-node up does
    held = _HeldPulls(engine.nc)
    released: asyncio.Future | None = None
    try:
        await _serving(made)
        opened = await engine.open("sh", "-c", "echo ready; exec sleep 600")
        assert not opened.error.code, opened.error
        source = made.server.processes[opened.process_id].source
        settled = source.settled

        async def settled_then_release() -> None:
            held.release.set()
            await settled()

        source.settled = settled_then_release  # type: ignore[method-assign]
        released = asyncio.ensure_future(source.gone.wait())
        released.add_done_callback(lambda _: held.release.set())
        reader = FrameReader(held, opened.output_inbox)
        first = await asyncio.wait_for(reader.receive(), CALL)
        assert first.data == b"ready\n"
        await asyncio.wait_for(held.held.wait(), CALL)  # the next pull waits

        stop_at = time.monotonic()
        made.server.request_stop()
        end = await asyncio.wait_for(reader.receive(), 5)
        assert end.closed and not end.error, end
        assert (end.code, end.reason) == (1001, "The node stopped")
        assert await asyncio.wait_for(serving, 10) == 0
        assert time.monotonic() - stop_at < 5
    finally:
        if released is not None:
            released.cancel()
        held.release.set()
        made.server.request_stop()
        await asyncio.gather(serving, return_exceptions=True)
        made.client.close()


async def _serving(made: Node) -> None:
    """Until the node of ``run()`` serves."""
    for _ in range(200):
        if made.server._loops:
            return
        await asyncio.sleep(0.05)
    pytest.fail("the node did not start")


def test_an_open_that_ends_during_the_stop_is_refused_and_killed(
    broker, gateway, paths
):
    with_engine(
        broker,
        _an_open_that_ends_during_the_stop_is_refused_and_killed,
        broker,
        gateway,
        paths,
    )


async def _an_open_that_ends_during_the_stop_is_refused_and_killed(
    engine, broker, gateway, paths
):
    """An open waits for its sandbox when the node begins to stop, and ends
    while the stop waits for a reader to take its close: the kills are done,
    so the open is refused and its process killed (it does not outlive
    ``abi-node down``)."""
    made = Node(broker, gateway, paths)
    jailed = made.jailed
    entered, go_on = threading.Event(), threading.Event()
    ensure_sandbox = jailed.ensure_sandbox

    def held_sandbox(session: str, **options: Any) -> Any:
        if session == "ses_2":
            entered.set()
            go_on.wait(CALL)
        return ensure_sandbox(session, **options)

    jailed.ensure_sandbox = held_sandbox  # type: ignore[method-assign]
    started: list[Any] = []
    open_process = jailed.open

    async def recorded(*args: Any, **options: Any) -> Any:
        process, folder = await open_process(*args, **options)
        started.append(process)
        return process, folder

    jailed.open = recorded  # type: ignore[method-assign]
    serving = asyncio.create_task(made.server.run())
    held = _HeldPulls(engine.nc)
    late = None
    try:
        await _serving(made)
        # A turn's process, read: the stop waits until its reader takes the
        # close, and the reader's next pull is held.
        first = await engine.open("sh", "-c", "echo ready; exec sleep 600")
        running = made.server.processes[first.process_id]
        reader = FrameReader(held, first.output_inbox)
        assert (await asyncio.wait_for(reader.receive(), CALL)).data == b"ready\n"
        await asyncio.wait_for(held.held.wait(), CALL)

        late = asyncio.ensure_future(engine.open("sleep", "600", session_id="ses_2"))
        assert await asyncio.to_thread(entered.wait, CALL)
        made.server.request_stop()
        for _ in range(200):  # the kills are done: the stop waits
            if running.ended_at is not None:
                break
            await asyncio.sleep(0.05)
        assert running.ended_at is not None
        go_on.set()
        answer = await asyncio.wait_for(late, CALL)
        assert answer.error.code == "UNAVAILABLE", answer
        assert len(started) == 2 and started[1] is not running.process
        assert started[1].done  # killed before the answer
        assert answer.process_id not in made.server.processes
        held.release.set()
        assert await asyncio.wait_for(serving, 10) == 0
    finally:
        go_on.set()
        held.release.set()
        made.server.request_stop()
        await asyncio.gather(serving, return_exceptions=True)
        if late is not None:
            await asyncio.gather(late, return_exceptions=True)
        for process in started:
            with contextlib.suppress(Exception):
                await process.kill()
        made.client.close()


@pytest.mark.parametrize("case", ["nobody pulls", "revoked", "closed", "reader gone"])
def test_a_stop_adds_no_wait_when_no_pull_can_come(broker, gateway, paths, case):
    with_engine(
        broker, _a_stop_adds_no_wait_when_no_pull_can_come, broker, gateway, paths, case
    )


async def _a_stop_adds_no_wait_when_no_pull_can_come(
    engine, broker, gateway, paths, case
):
    """No reader pulled the process's output, the key is revoked, the
    connection is closed, or the reader went away with no cancel (an engine
    that restarted; the process was killed after 60 s with no pull and
    ended): the stop does not wait for a reader. The reader of the other
    cases pulled once, and its next pull is held: a wait would last
    ``STOP_GRACE_SECONDS``."""
    made = Node(broker, gateway, paths)
    await made.server.start()
    held = _HeldPulls(engine.nc)
    reader = None
    try:
        opened = await engine.open("sh", "-c", "echo ready; exec sleep 600")
        assert not opened.error.code
        if case != "nobody pulls":
            reader = FrameReader(held, opened.output_inbox)
            assert (await asyncio.wait_for(reader.receive(), CALL)).data == b"ready\n"
            await asyncio.wait_for(held.held.wait(), CALL)
        if case == "revoked":
            made.server.revoked.set()
        elif case == "closed":
            await made.server.transport.close()
        elif case == "reader gone":
            running = made.server.processes[opened.process_id]
            made.clock.now += contract.UNPULLED_SECONDS + 1
            for _ in range(200):
                if running.ended_at is not None:
                    break
                await asyncio.sleep(0.05)
            assert running.ended_at is not None  # aborted and killed
        started = time.monotonic()
        await made.server.shutdown()
        assert time.monotonic() - started < 2
    finally:
        held.release.set()
        await made.server.shutdown()
        if reader is not None:
            await reader.stop()
        made.client.close()


def _phase(fake: FakeState, key: tuple[str, str]) -> str:
    from openshell._proto import openshell_pb2

    return openshell_pb2.SandboxPhase.Name(fake.sandboxes[key].status.phase)


def _one_sandbox(gateway, paths) -> tuple[Node, FakeState, tuple[str, str]]:
    node = Node("nats://unused", gateway, paths)
    node.jailed.ensure_sandbox(
        "ses_1", owner=OWNER, image=IMAGE, policy=parse_policy(b""), credentials=[]
    )
    _, fake = gateway
    (key,) = fake.sandboxes
    return node, fake, key


def test_settle_stops_the_sandboxes_the_gateway_puts_in_error(gateway, paths):
    """At up, after a start of the gateway: the gateway shows a sandbox in its
    old phase, then puts it in Error. The node waits for that, stops it, and
    the next open starts it (StartSandbox only)."""
    node, fake, key = _one_sandbox(gateway, paths)
    try:
        sleeps: list[float] = []

        def gateway_moves(seconds: float) -> None:
            if not sleeps:
                fake.stop_with_gateway(*key)
            sleeps.append(seconds)

        assert node.jailed.settle(10, sleep=gateway_moves) == [key[1]]
        assert len(sleeps) == 1  # it ends when the gateway wrote the sandbox
        assert _phase(fake, key) == "SANDBOX_PHASE_STOPPED"
        fake.calls.clear()
        node.jailed.ensure_sandbox(
            "ses_1", owner=OWNER, image=IMAGE, policy=parse_policy(b""), credentials=[]
        )
        assert _phase(fake, key) == "SANDBOX_PHASE_READY"
        assert [c for c in fake.calls if c.endswith("Sandbox")] == ["StartSandbox"]
    finally:
        node.client.close()


def test_settle_leaves_a_ready_sandbox_and_ends_after_its_time(gateway, paths):
    node, fake, key = _one_sandbox(gateway, paths)
    try:
        now = [0.0]

        def later(seconds: float) -> None:
            now[0] += seconds

        assert node.jailed.settle(3, clock=lambda: now[0], sleep=later) == []
        assert now[0] >= 3
        assert _phase(fake, key) == "SANDBOX_PHASE_READY"
        assert "StopSandbox" not in fake.calls
    finally:
        node.client.close()


# -- refusals ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"image": "ghcr.io/example/agent:latest"}, "IMAGE_NOT_PINNED"),
        ({"owner": "usr_other"}, "PERMISSION_DENIED"),
        ({"session_id": "bad session"}, "INVALID_ARGUMENT"),
        ({"cwd": "../etc"}, "INVALID_ARGUMENT"),
        ({"credentials": ["NOT_HERE"]}, "CREDENTIAL_MISSING"),
        ({"network_policy": b'{"nope": 1}'}, "INVALID_ARGUMENT"),
        ({"direct": True}, "DIRECT_NOT_ALLOWED"),
    ],
)
def test_refused_opens(broker, gateway, paths, changes, code):
    async def body(node, engine):
        opened = await engine.open("echo", "x", **changes)
        assert opened.error.code == code, opened.error
        assert not opened.process_id
        assert node.fake.sandboxes == {} or code not in (
            "IMAGE_NOT_PINNED",
            "DIRECT_NOT_ALLOWED",
        )

    run(broker, gateway, paths, body)


def test_a_credential_the_policy_blocks_is_refused(broker, gateway, paths):
    async def body(node, engine):
        node.state.save_credential(
            "ANTHROPIC_API_KEY", "v", "abi-claude-code", "ANTHROPIC_API_KEY"
        )
        node.jailed.sync_credentials()
        blocked = json.dumps({"blocked": ["api.anthropic.com"]}).encode()
        opened = await engine.open(
            "echo", credentials=["ANTHROPIC_API_KEY"], network_policy=blocked
        )
        assert opened.error.code == "CREDENTIAL_BLOCKED"

    run(broker, gateway, paths, body)


def test_egress_is_the_policy_and_the_credentials_endpoints(broker, gateway, paths):
    async def body(node, engine):
        node.state.save_credential(
            "ANTHROPIC_API_KEY", "v", "abi-claude-code", "ANTHROPIC_API_KEY"
        )
        node.jailed.sync_credentials()
        allowed = json.dumps(
            {"allowed": [{"host": "pypi.org", "binaries": ["/usr/bin/python3"]}]}
        ).encode()
        opened = await engine.open(
            "echo", credentials=["ANTHROPIC_API_KEY"], network_policy=allowed
        )
        assert not opened.error.code, opened.error
        sandbox = next(iter(node.fake.sandboxes.values()))
        hosts = {
            endpoint.host
            for rule in sandbox.spec.policy.network_policies.values()
            for endpoint in rule.endpoints
        }
        assert "pypi.org" in hosts
        assert list(sandbox.spec.providers)  # the credential's provider: its endpoints
        none = await engine.open("echo", session_id="ses_2")
        other = node.fake.sandboxes[
            next(k for k in node.fake.sandboxes if k[1] != sandbox.metadata.name)
        ]
        assert not none.error.code
        assert not any(r.endpoints for r in other.spec.policy.network_policies.values())

    run(broker, gateway, paths, body)


# -- direct mode -------------------------------------------------------------------


def test_direct_mode(broker, gateway, paths, monkeypatch):
    with_engine(broker, _direct_mode, broker, gateway, paths, monkeypatch)


async def _direct_mode(engine, broker, gateway, paths, monkeypatch):
    value = "dv-" + secrets.token_urlsafe(16)
    monkeypatch.setenv("ABI_NODE_TEST_FROM_USER", "user-env")
    made = Node(broker, gateway, paths, allow_direct=True)
    made.server._credential_env = lambda names: (
        {"OPENROUTER_API_KEY": value} if names else {}
    )
    await made.server.start()
    try:
        facts = (await engine.call("ping", pb.PingRequest(), pb.PingResponse)).facts
        assert facts.direct_allowed
        opened = await engine.open(
            "sh",
            "-c",
            'pwd; echo "$HOME" "$ABI_NODE_TEST_FROM_USER"; test "$OPENROUTER_API_KEY" = "$EXPECT" && echo has-credential; sleep 600 & echo child $!; wait',
            direct=True,
            image="",
            credentials=["work"],
            env={"EXPECT": value},
            cwd="repo",
        )
        assert not opened.error.code, opened.error
        assert opened.direct
        folder = paths.sessions_dir / "ses_1" / "repo"
        assert opened.cwd == str(folder) and folder.is_dir()
        assert (paths.sessions_dir.stat().st_mode & 0o777) == 0o700
        data, reader = await engine.output(opened.output_inbox, until=b"child ")
        while not data.rstrip().split(b"child ")[-1].isdigit():
            more = await asyncio.wait_for(reader.receive(), CALL)
            data += more.data
        lines = data.decode().splitlines()
        assert lines[0] == str(folder)
        assert lines[1] == f"{Path.home()} user-env"
        assert lines[2] == "has-credential"
        child = int(lines[3].split()[1])
        assert made.fake.sandboxes == {}
        await engine.call(
            "kill", pb.KillRequest(process_id=opened.process_id), pb.KillResponse
        )
        end = await asyncio.wait_for(reader.receive(), CALL)
        assert end.closed
        # The group went: the child too.
        await asyncio.sleep(0.2)
        assert (
            not Path(f"/proc/{child}").exists()
            or "zombie" in Path(f"/proc/{child}/status").read_text().lower()
        )
        closed = await engine.call(
            "close_session",
            pb.CloseSessionRequest(session_id="ses_1"),
            pb.CloseSessionResponse,
        )
        assert not closed.error.code
        assert not (paths.sessions_dir / "ses_1").exists()
    finally:
        await made.server.shutdown()
        made.client.close()


# -- no value anywhere ---------------------------------------------------------------


def test_no_credential_value_in_logs_events_or_messages(broker, gateway, paths, caplog):
    with_engine(
        broker,
        _no_credential_value_in_logs_events_or_messages,
        broker,
        gateway,
        paths,
        caplog,
    )


async def _no_credential_value_in_logs_events_or_messages(
    engine, broker, gateway, paths, caplog
):
    caplog.set_level(logging.DEBUG)
    value = "cv-" + secrets.token_urlsafe(24)
    seen: list[bytes] = []

    async def record(msg: Any) -> None:
        seen.append(
            msg.subject.encode() + b" " + (msg.reply or "").encode() + b" " + msg.data
        )

    monitor = await nats.connect(broker)
    await monitor.subscribe(">", cb=record)
    await monitor.flush()
    made = Node(broker, gateway, paths, heartbeat_seconds=0.2)
    made.state.save_credential(
        "ANTHROPIC_API_KEY", value, "abi-claude-code", "ANTHROPIC_API_KEY"
    )
    made.jailed.sync_credentials()
    await made.server.start()
    try:
        opened = await engine.open(
            "sh",
            "-c",
            "echo key=$ANTHROPIC_API_KEY; echo err >&2",
            credentials=["ANTHROPIC_API_KEY"],
        )
        assert not opened.error.code, opened.error
        data, _ = await engine.all_output(opened.output_inbox)
        assert data.startswith(b"key=openshell:resolve:env:")  # a placeholder
        await engine.call(
            "status", pb.StatusRequest(process_id=opened.process_id), pb.StatusResponse
        )
        await asyncio.sleep(0.5)  # a heartbeat or two
        await engine.call(
            "close_session",
            pb.CloseSessionRequest(session_id="ses_1"),
            pb.CloseSessionResponse,
        )
    finally:
        await made.server.shutdown()
        made.client.close()
        await monitor.close()
    assert any(b".heartbeat" in m for m in seen) and any(b".open" in m for m in seen)
    for message in seen:
        assert value.encode() not in message
    for entry in caplog.records:
        assert value not in entry.getMessage()
        assert value not in str(entry.exc_info or "")
    for path in paths.state_dir.rglob("*"):
        if path.is_file():
            assert value.encode() not in path.read_bytes(), path
    for provider in made.fake.providers.values():
        # The gateway has it (CreateProvider), and nothing else does.
        assert dict(provider.credentials) == {"ANTHROPIC_API_KEY": value}
