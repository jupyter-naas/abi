"""The node of an enrolled machine in the test process: the real ``abi-node``
server (``naas_abi_sdk.node.server.NodeServer``) with the fake OpenShell
gateway (``naas_abi_sdk.openshell.fake_gateway``), as the SDK's
``tests/test_node_server.py`` runs it.

A jailed process runs in the gateway's folder of its sandbox (a local
process of the test), a direct one in the node's folder of its session. Both
stay until ``close_session``. ``lose()`` stops the node as ``abi-node down``
does: no heartbeat, no answer, its processes stopped (their outputs close
with ``1001``), its sandboxes and folders kept. ``crash()`` is a killed node:
its connection drops with no close frame. ``come_back()`` starts a new
``NodeServer`` on the same gateway and folders (a node restarted). It records
every ``OpenRequest`` and every ``close_session``.

The node runs on its own event loop thread, with its own NATS connection
(``Transport``, as ``abi-node up``). Needs the ``openshell`` package (core's
``openshell`` extra): import this module after ``pytest.importorskip``.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import threading
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, TypeVar

import grpc
from naas_abi_proto.node.v1 import node_pb2 as pb
from naas_abi_sdk.node.direct import DirectSessions
from naas_abi_sdk.node.jailed import JailedSessions, sandbox_name
from naas_abi_sdk.node.server import NodeServer
from naas_abi_sdk.node.state import NodePaths, NodeRecord, NodeState
from naas_abi_sdk.openshell.client import OpenShellClient
from naas_abi_sdk.openshell.fake_gateway import fake_gateway
from naas_abi_sdk.transport import Transport

T = TypeVar("T")

FAKE_AGENT_ARGS = (
    "-m",
    "naas_abi_core.services.agent_session.testing.fake_acp_agent",
    "--state-dir",
    "state",
)
FAKE_AGENT_COMMAND = sys.executable
# A jailed open needs an image pinned by digest (IMAGE_NOT_PINNED otherwise).
IMAGE = "ghcr.io/example/agent@sha256:" + "a" * 64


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


async def _no_key_check() -> bool:
    return False  # an open broker, no IAM: core's WebSocket test rotates keys


class AbiNode:
    def __init__(
        self,
        nats_url: str,
        token: str,
        owner: str,
        root: Path,
        *,
        allow_direct: bool = False,
        heartbeat_seconds: float = 0.1,
    ) -> None:
        self.nats_url = nats_url
        self.token = token
        self.owner = owner
        self._allow_direct = allow_direct
        self.heartbeat_seconds = heartbeat_seconds
        self.opens: list[pb.OpenRequest] = []
        self.closed_sessions: list[str] = []
        self._gateway = contextlib.ExitStack()
        address, self.fake = self._gateway.enter_context(fake_gateway())
        self.client = OpenShellClient(
            gateway=address,
            channel_factory=lambda: grpc.insecure_channel(address),
            aio_channel_factory=lambda: grpc.aio.insecure_channel(address),
            timeout_seconds=10,
            ready_timeout_seconds=10,
        )
        self.paths = NodePaths(root / "config", root / "state")
        self.jailed = JailedSessions(
            self.client, NodeState(self.paths), machine_id="m-" + token
        )
        self.jailed.prepare()
        self.direct = DirectSessions(self.paths.sessions_dir)
        self._loop = LoopThread(f"test-node-{token}")
        self.server: NodeServer | None = None

    # -- life ---------------------------------------------------------------------

    def start(self) -> AbiNode:
        self.server = self._server()
        self._loop.run(self.server.start())
        return self

    def lose(self) -> None:
        """The node stops: no heartbeat, no answer, its processes stopped; its
        sandboxes and folders stay."""
        server, self.server = self.server, None
        if server is not None:
            self._loop.run(server.shutdown(), timeout=60)

    def crash(self) -> None:
        """The node's process is killed (``kill -9``): its connection drops
        with no close frame and no answer, and its heartbeat stops; its
        processes end with it, its sandboxes and folders stay. The engine
        sees the output stream break, and the machine offline only when the
        heartbeat is stale."""
        server, self.server = self.server, None
        if server is None:
            return

        async def drop() -> None:
            for task in server._loops:
                task.cancel()
            await asyncio.gather(*server._loops, return_exceptions=True)
            if server.transport is not None:
                with contextlib.suppress(Exception):
                    await server.transport.close()
            # The output is pulled: with the connection gone, no frame of
            # the processes' end reaches the engine.
            await asyncio.gather(
                *(server._kill(r) for r in list(server.processes.values())),
                return_exceptions=True,
            )
            for task in list(server._tasks):
                task.cancel()
            await asyncio.gather(*server._tasks, return_exceptions=True)

        self._loop.run(drop(), timeout=60)

    def come_back(self) -> None:
        """A new node process on the same gateway and folders."""
        self.start()

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.lose()
        self._loop.stop()
        self.client.close()
        self._gateway.close()

    def _server(self) -> NodeServer:
        server = NodeServer(
            NodeRecord(
                api_url="https://api.example.test",
                nats_url=self.nats_url,
                machine_id="m-" + self.token,
                name="laptop",
                account_id="sa_" + self.token,
                account_name="machine/laptop-abc123",
                subject_prefix=f"abi.node.{self.token}",
                key_id="k1",
                owner=self.owner,
            ),
            "test-key",
            transport_factory=lambda key, **options: Transport(
                self.nats_url, key, **options
            ),
            jailed=self.jailed,
            direct=self.direct,
            allow_direct=self._allow_direct,
            facts=("linux", "x86_64", "test"),
            heartbeat_seconds=self.heartbeat_seconds,
            tick_seconds=0.05,
            rotation_check_seconds=3600,
        )
        server.check_key = _no_key_check  # type: ignore[method-assign]
        opened, closed = server._op_open, server._op_close_session

        async def op_open(request: pb.OpenRequest) -> pb.OpenResponse:
            self.opens.append(request)
            return await opened(request)

        async def op_close_session(
            request: pb.CloseSessionRequest,
        ) -> pb.CloseSessionResponse:
            answer = await closed(request)
            self.closed_sessions.append(request.session_id)
            return answer

        server._op_open = op_open  # type: ignore[method-assign]
        server._op_close_session = op_close_session  # type: ignore[method-assign]
        return server

    # -- what a test reads ------------------------------------------------------------

    @property
    def allow_direct(self) -> bool:
        return self._allow_direct

    @allow_direct.setter
    def allow_direct(self, allowed: bool) -> None:
        """As ``abi-node up --allow-direct`` (the next heartbeat says it)."""
        self._allow_direct = allowed
        if self.server is not None:
            self.server.allow_direct = allowed

    def add_credential(self, name: str, profile: str) -> None:
        """As ``abi-node credential add NAME``: a machine-local value (never
        the engine's), registered with the gateway."""
        NodeState(self.paths).save_credential(name, "machine-local", profile, name)
        self.jailed.sync_credentials()

    def has_sandbox(self, session_id: str) -> bool:
        return (self.jailed.workspace, sandbox_name(session_id)) in self.fake.sandboxes

    def folder(self, session_id: str, *, direct: bool = False) -> Path:
        """Where the session's agent runs: its direct folder, or the gateway's
        folder of its sandbox (kept by the fake gateway after a delete: see
        ``has_sandbox``)."""
        if direct:
            return self.direct.folder(session_id)
        return Path(self.fake.roots[(self.jailed.workspace, sandbox_name(session_id))])

    def open_sessions(self) -> list[str]:
        return sorted({*self.jailed.sessions(), *self.direct.sessions()})
