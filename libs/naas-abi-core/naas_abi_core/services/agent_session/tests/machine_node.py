"""A node of an enrolled machine in the test process (``node/v1``).

``MachineNode`` answers the engine on ``abi.node.<token>`` as ``abi-node`` does,
with what the engine's tests need: agents run as local processes (the fake ACP
agent), in one folder per session (its "sandbox", or its direct folder) that
stays until ``close_session``; stdout as app.v1 frames on a stream inbox
(``FrameSource``); ``input``, ``kill``, ``status``; a heartbeat. It records
every ``OpenRequest``. ``lose()`` stops it as a crash does (no heartbeat, no
answer, its processes gone, its folders kept); ``come_back()`` serves again.

It runs on its own event loop thread, with its own NATS connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import shutil
import sys
import threading
from collections.abc import Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import nats
from naas_abi_proto.common.v1 import common_pb2
from naas_abi_proto.node import contract
from naas_abi_proto.node.v1 import node_pb2 as pb
from naas_abi_sdk.app_frames import NORMAL, FrameSource, PeerGone
from naas_abi_sdk.messages import reply

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportLocalProcessAdapter import (
    AgentTransportLocalProcessAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec

T = TypeVar("T")

FAKE_AGENT_ARGS = (
    "-m",
    "naas_abi_core.services.agent_session.testing.fake_acp_agent",
    "--state-dir",
    "state",
)
FAKE_AGENT_COMMAND = sys.executable


class LoopThread:
    """An asyncio loop on a thread of its own (an engine's NATS loop, a node)."""

    def __init__(self, name: str) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self.loop.run_forever, name=name, daemon=True
        )
        self._thread.start()

    def run(self, coro: Coroutine[Any, Any, T], timeout: float = 30) -> T:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=10)
        self.loop.close()


@dataclass
class _Running:
    id: str
    session: str
    process: Any
    source: FrameSource
    pump: asyncio.Task | None = None
    exit_code: int | None = None
    ended: bool = False


@dataclass
class MachineNode:
    nats_url: str
    token: str
    owner: str
    root: Path
    allow_direct: bool = False
    heartbeat_seconds: float = 0.1
    opens: list[pb.OpenRequest] = field(default_factory=list)
    closed_sessions: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.prefix = contract.prefix(self.token)
        self._jailed = AgentTransportLocalProcessAdapter(
            root=str(self.root / "sandboxes"), single_user_development=True
        )
        self._direct = AgentTransportLocalProcessAdapter(
            root=str(self.root / "direct"), single_user_development=True
        )
        self._loop = LoopThread(f"test-node-{self.token}")
        self._nc: Any = None
        self._subscription: Any = None
        self._beat: asyncio.Task | None = None
        self.processes: dict[str, _Running] = {}
        self.beating = True
        self.serving = False

    # -- life ---------------------------------------------------------------------

    def start(self) -> MachineNode:
        self._loop.run(self._serve())
        return self

    def lose(self) -> None:
        """As a crash: no heartbeat, no answer, its processes stopped; its
        session folders stay."""
        self._loop.run(self._stop(), timeout=60)

    def come_back(self) -> None:
        self._loop.run(self._serve())

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._loop.run(self._stop(), timeout=60)
        self._loop.stop()

    async def _serve(self) -> None:
        self._nc = await nats.connect(self.nats_url)
        self._subscription = await self._nc.subscribe(
            f"{self.prefix}.*", cb=self._on_request
        )
        await self._nc.flush()
        self.serving = True
        await self._send_heartbeat()
        self._beat = asyncio.ensure_future(self._heartbeats())

    async def _stop(self) -> None:
        self.serving = False
        if self._beat is not None:
            self._beat.cancel()
            await asyncio.gather(self._beat, return_exceptions=True)
            self._beat = None
        for running in list(self.processes.values()):
            await running.process.close()
            if running.pump is not None:
                running.pump.cancel()
                await asyncio.gather(running.pump, return_exceptions=True)
            await running.source.stop()
        self.processes.clear()
        if self._nc is not None:
            with contextlib.suppress(Exception):
                await self._nc.close()
            self._nc = None

    # -- the heartbeat --------------------------------------------------------------

    def facts(self) -> pb.NodeFacts:
        return pb.NodeFacts(
            os="linux",
            arch="x86_64",
            node_version="test",
            direct_allowed=self.allow_direct,
            gateway_ready=True,
            open_sessions=self.open_sessions(),
        )

    def open_sessions(self) -> list[str]:
        found: set[str] = set()
        for base in (self.root / "sandboxes", self.root / "direct"):
            if base.is_dir():
                for owner in base.iterdir():
                    found.update(p.name for p in owner.iterdir() if p.is_dir())
        return sorted(found)

    async def _send_heartbeat(self) -> None:
        if self.beating and self._nc is not None:
            await self._nc.publish(
                contract.subject(self.token, contract.HEARTBEAT),
                pb.Heartbeat(facts=self.facts()).SerializeToString(),
            )

    async def _heartbeats(self) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            with contextlib.suppress(Exception):
                await self._send_heartbeat()

    # -- requests ---------------------------------------------------------------------

    def folder(self, owner: str, session_id: str, *, direct: bool = False) -> Path:
        transport = self._direct if direct else self._jailed
        return transport.folder(owner, session_id)

    async def _on_request(self, msg: Any) -> None:
        operation = msg.subject.rsplit(".", 1)[-1]
        if operation not in contract.OPERATIONS or not msg.reply:
            return
        asyncio.ensure_future(self._handle(operation, msg))

    async def _handle(self, operation: str, msg: Any) -> None:
        requests: dict[str, tuple[Any, Any]] = {
            "ping": (pb.PingRequest, pb.PingResponse),
            "open": (pb.OpenRequest, pb.OpenResponse),
            "input": (pb.InputRequest, pb.InputResponse),
            "kill": (pb.KillRequest, pb.KillResponse),
            "resize": (pb.ResizeRequest, pb.ResizeResponse),
            "status": (pb.StatusRequest, pb.StatusResponse),
            "close_session": (pb.CloseSessionRequest, pb.CloseSessionResponse),
        }
        request_cls, response_cls = requests[operation]
        request = request_cls.FromString(msg.data)
        try:
            response = await getattr(self, f"_op_{operation}")(request)
        except _Refused as exc:
            response = response_cls(
                error=common_pb2.CallError(code=exc.code, message=str(exc))
            )
        with contextlib.suppress(Exception):
            await reply(msg, response.SerializeToString())

    async def _op_ping(self, request: pb.PingRequest) -> pb.PingResponse:
        return pb.PingResponse(facts=self.facts())

    async def _op_open(self, request: pb.OpenRequest) -> pb.OpenResponse:
        self.opens.append(request)
        if request.owner != self.owner:
            raise _Refused(
                "PERMISSION_DENIED", "Only the machine's owner runs sessions"
            )
        if request.direct and not self.allow_direct:
            raise _Refused("DIRECT_NOT_ALLOWED", "Started without --allow-direct")
        transport = self._direct if request.direct else self._jailed
        process = await transport.open(
            LaunchSpec(
                command=request.command,
                args=tuple(request.args),
                env=dict(request.env),
                cwd=request.cwd if request.HasField("cwd") else None,
                owner=request.owner,
                session_id=request.session_id,
            )
        )
        source = FrameSource(self._nc)
        await source.start()
        running = _Running(
            id=secrets.token_hex(8),
            session=request.session_id,
            process=process,
            source=source,
        )
        running.pump = asyncio.ensure_future(self._pump(running))
        self.processes[running.id] = running
        return pb.OpenResponse(
            process_id=running.id,
            output_inbox=source.inbox,
            direct=request.direct,
            cwd=process.cwd,
        )

    async def _pump(self, running: _Running) -> None:
        relaying = True
        try:
            while chunk := await running.process.read():
                if relaying:
                    try:
                        await running.source.send(chunk)
                    except PeerGone:
                        relaying = False
                        await running.process.close()
            running.exit_code = await running.process.wait()
        finally:
            running.ended = True
            if running.exit_code is None:
                running.source.send_close(1011, "The process's stream was lost")
            else:
                running.source.send_close(NORMAL, f"exit {running.exit_code}")

    def _running(self, process_id: str) -> _Running:
        running = self.processes.get(process_id)
        if running is None:
            raise _Refused("NOT_FOUND", f"No process {process_id}")
        return running

    async def _op_input(self, request: pb.InputRequest) -> pb.InputResponse:
        running = self._running(request.process_id)
        if running.ended:
            raise _Refused("PROCESS_ENDED", "The process has ended")
        try:
            await running.process.write(bytes(request.data))
        except ConnectionError as exc:
            raise _Refused("PROCESS_CLOSED", str(exc)) from None
        return pb.InputResponse()

    async def _op_kill(self, request: pb.KillRequest) -> pb.KillResponse:
        await self._running(request.process_id).process.close()
        return pb.KillResponse()

    async def _op_resize(self, request: pb.ResizeRequest) -> pb.ResizeResponse:
        self._running(request.process_id)
        return pb.ResizeResponse()

    async def _op_status(self, request: pb.StatusRequest) -> pb.StatusResponse:
        running = self._running(request.process_id)
        response = pb.StatusResponse(
            running=not running.ended,
            stderr_tail=running.process.stderr_tail(),
        )
        if running.exit_code is not None:
            response.exit_status = running.exit_code
        return response

    async def _op_close_session(
        self, request: pb.CloseSessionRequest
    ) -> pb.CloseSessionResponse:
        session = request.session_id
        for running in [r for r in self.processes.values() if r.session == session]:
            await running.process.close()
            if running.pump is not None:
                await asyncio.gather(running.pump, return_exceptions=True)
            await running.source.stop()
            self.processes.pop(running.id, None)
        for base in (self.root / "sandboxes", self.root / "direct"):
            for folder in base.glob(f"*/{session}"):
                shutil.rmtree(folder, ignore_errors=True)
        self.closed_sessions.append(session)
        return pb.CloseSessionResponse()


class _Refused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
