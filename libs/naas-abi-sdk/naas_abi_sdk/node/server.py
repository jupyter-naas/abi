"""The node's side of ``node/v1``: it answers the engine on its own subtree.

* Requests come on ``<prefix>.<operation>`` (``naas_abi_proto.node.contract``),
  in the queue group ``abi-node``, each handled in a task of its own (an
  ``open`` may wait for a sandbox while another call is answered). Every
  answer goes to the request's reply inbox.
* A process's stdout is held as app.v1 frames (``FrameSource``) on
  ``<prefix>.out.<process id>.<secret>``: the node's own subtree, so the
  output outlives a key rotation; the engine pulls it (``FrameReader``). Its
  stderr is kept as a short tail for ``status``. A process that the engine
  does not pull for ``UNPULLED_SECONDS`` (60 s), or whose reader left, is
  killed.
* A heartbeat goes to ``<prefix>.heartbeat`` every ``HEARTBEAT_SECONDS``.
* Key rotation: when the key has less than 15 days left, the node makes a new
  key for its own account, connects with it, moves its subscriptions and the
  output of every process to the new connection, writes the new key, closes
  the old connection and revokes the old key. A failed step is tried again
  later; the node goes on with the key it has.
* Revocation: when the broker refuses the key at reconnects
  (``REFUSALS_TO_STOP`` in a row), the node stops every process, keeps the
  sandboxes and ends with ``EXIT_REVOKED``.

No message, log line or error holds a key or a credential's value.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from google.protobuf.message import Message
from naas_abi_proto.common.v1 import common_pb2
from naas_abi_proto.iam.v1 import iam_pb2
from naas_abi_proto.node import contract
from naas_abi_proto.node.v1 import node_pb2 as pb

from naas_abi_sdk.app_frames import NORMAL, FrameSource, PeerGone
from naas_abi_sdk.iam import IamClient
from naas_abi_sdk.messages import reply
from naas_abi_sdk.node.direct import DirectSessions, ProcessClosedError, relative_folder
from naas_abi_sdk.node.jailed import JailedSessions, OpenRefused
from naas_abi_sdk.node.policy import PolicyError, parse_policy
from naas_abi_sdk.node.state import NodeRecord
from naas_abi_sdk.openshell.client import OpenShellError, env_name_ok
from naas_abi_sdk.transport import Transport

logger = logging.getLogger("abi-node")

QUEUE = "abi-node"
STDERR_TAIL_BYTES = 4096
# An ended process stays for ``status`` this long (or until close_session).
KEEP_ENDED_SECONDS = 600.0
ROTATE_BEFORE = timedelta(days=15)
ROTATION_CHECK_SECONDS = 3600.0
ROTATION_RETRY_SECONDS = 600.0
# Refused reconnects in a row that mean the key is revoked.
REFUSALS_TO_STOP = 3
EXIT_REVOKED = 3
EXIT_LOST = 4
REVOKED_MESSAGE = (
    "ABI refused this machine's key: it was revoked, or the machine was removed. "
    "The node stopped its processes; its sandboxes stay (abi-node remove deletes "
    "them). To use this machine again, remove it and enrol it again."
)
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_REQUESTS: dict[str, type[Message]] = {
    "ping": pb.PingRequest,
    "open": pb.OpenRequest,
    "input": pb.InputRequest,
    "kill": pb.KillRequest,
    "resize": pb.ResizeRequest,
    "status": pb.StatusRequest,
    "close_session": pb.CloseSessionRequest,
}
_RESPONSES: dict[str, type[Message]] = {
    "ping": pb.PingResponse,
    "open": pb.OpenResponse,
    "input": pb.InputResponse,
    "kill": pb.KillResponse,
    "resize": pb.ResizeResponse,
    "status": pb.StatusResponse,
    "close_session": pb.CloseSessionResponse,
}


class CallFailed(Exception):
    """A refused call: its ``CallError`` code and message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def refused_login(error: object) -> bool:
    """Whether a broker error is a refused login (the key)."""
    return "authorization violation" in str(error).lower()


class _Source(FrameSource):
    """A frame holder that knows when it was last pulled, on the node's clock."""

    def __init__(self, nc: Any, *, clock: Callable[[], float], **options: Any) -> None:
        self._clock = clock
        self.last_pull_at = clock()
        super().__init__(nc, **options)

    def touch(self) -> None:
        super().touch()
        self.last_pull_at = self._clock()


@dataclass
class Running:
    id: str
    session: str
    process: Any  # an OpenShellProcess or a DirectProcess
    source: _Source
    direct: bool
    cwd: str
    tail: bytearray = field(default_factory=bytearray)
    exit_code: int | None = None
    ended_at: float | None = None
    stopping: bool = False
    pump: asyncio.Task | None = None


@dataclass
class _Box:
    transport: Transport | None = None


TransportFactory = Callable[..., Transport]


class NodeServer:
    """The node's ``node/v1`` server (see the module docstring)."""

    def __init__(
        self,
        record: NodeRecord,
        key: str,
        *,
        transport_factory: TransportFactory,
        jailed: JailedSessions | None,
        direct: DirectSessions,
        allow_direct: bool,
        facts: tuple[str, str, str],
        credential_env: Callable[[Sequence[str]], Mapping[str, str]] | None = None,
        save_key: Callable[[str], None] | None = None,
        save_record: Callable[[NodeRecord], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        heartbeat_seconds: float = contract.HEARTBEAT_SECONDS,
        unpulled_seconds: float = contract.UNPULLED_SECONDS,
        tick_seconds: float = 1.0,
        rotation_check_seconds: float = ROTATION_CHECK_SECONDS,
        rotation_retry_seconds: float = ROTATION_RETRY_SECONDS,
        rotate_before: timedelta = ROTATE_BEFORE,
        refusals_to_stop: int = REFUSALS_TO_STOP,
    ) -> None:
        self.record = record
        self._key = key
        self._factory = transport_factory
        self.jailed = jailed
        self.direct = direct
        self.allow_direct = allow_direct
        self.os, self.arch, self.version = facts
        self._credential_env = credential_env or _no_credentials
        self._save_key = save_key or (lambda key: None)
        self._save_record = save_record or (lambda record: None)
        self.clock = clock
        self.now = now
        self.heartbeat_seconds = heartbeat_seconds
        self.unpulled_seconds = unpulled_seconds
        self.tick_seconds = tick_seconds
        self.rotation_check_seconds = rotation_check_seconds
        self.rotation_retry_seconds = rotation_retry_seconds
        self.rotate_before = rotate_before
        self.refusals_to_stop = refusals_to_stop
        self.token = contract.check_token(record.subject_token)
        self.prefix = contract.prefix(self.token)
        self.processes: dict[str, Running] = {}
        self.transport: Transport | None = None
        self.nc: Any = None
        self.revoked = asyncio.Event()
        self.lost = asyncio.Event()
        self.stopped = asyncio.Event()
        self.rotations = 0
        self._refusals = 0
        self._subscriptions: list[Any] = []
        self._tasks: set[asyncio.Task] = set()
        self._loops: list[asyncio.Task] = []
        self._gateway_ready = jailed is not None
        self._sessions_seen: list[str] = []
        self._rotation_lock = asyncio.Lock()

    # -- the connection ------------------------------------------------------------

    def _transport(self, key: str) -> Transport:
        box = _Box()

        async def on_error(error: Exception) -> None:
            if box.transport is not self.transport or not refused_login(error):
                return
            self._refusals += 1
            logger.warning(
                "ABI refused the machine's key (%d of %d)",
                self._refusals,
                self.refusals_to_stop,
            )
            if self._refusals >= self.refusals_to_stop:
                self.revoked.set()

        async def on_reconnected() -> None:
            if box.transport is self.transport:
                self._refusals = 0
                logger.info("Connected to ABI again")

        transport = self._factory(key, error_cb=on_error, reconnected_cb=on_reconnected)
        box.transport = transport
        return transport

    async def start(self) -> None:
        """Connect with the key, serve ``node/v1`` and start the heartbeat,
        the watchdog and the key check. A refused key is ``CallFailed``
        (``REVOKED``)."""
        transport = self._transport(self._key)
        try:
            nc = await transport.connect()
        except Exception as exc:
            await transport.close()
            if refused_login(exc):
                raise CallFailed("REVOKED", REVOKED_MESSAGE) from None
            raise
        self.transport, self.nc = transport, nc
        await self._serve(nc)
        await self._refresh_facts()
        await self._heartbeat()
        self._loops = [
            asyncio.create_task(self._heartbeats()),
            asyncio.create_task(self._watchdog()),
            asyncio.create_task(self._key_checks()),
        ]
        logger.info("Serving %s", self.prefix)

    async def _serve(self, nc: Any) -> list[Any]:
        subscriptions = [
            await nc.subscribe(
                contract.subject(self.token, op), queue=QUEUE, cb=self._on_request
            )
            for op in contract.OPERATIONS
        ]
        await nc.flush()
        self._subscriptions = subscriptions
        return subscriptions

    async def run(self) -> int:
        """Serve until ``request_stop`` or a revoked key; the exit status."""
        await self.start()
        waits = [
            asyncio.ensure_future(event.wait())
            for event in (self.stopped, self.revoked, self.lost)
        ]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
        was_revoked, was_lost = self.revoked.is_set(), self.lost.is_set()
        await self.shutdown()
        if was_revoked:
            logger.error(REVOKED_MESSAGE)
            return EXIT_REVOKED
        if was_lost:
            logger.error("The connection to ABI closed and did not come back")
            return EXIT_LOST
        return 0

    def request_stop(self) -> None:
        self.stopped.set()

    async def shutdown(self) -> None:
        """Stop every process (the sandboxes stay) and close the connection."""
        self.stopped.set()
        for task in self._loops:
            task.cancel()
        await asyncio.gather(*self._loops, return_exceptions=True)
        await asyncio.gather(
            *(self._kill(r) for r in list(self.processes.values())),
            return_exceptions=True,
        )
        for running in list(self.processes.values()):
            await running.source.stop()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.transport is not None:
            with contextlib.suppress(Exception):
                await self.transport.close()

    # -- requests -----------------------------------------------------------------

    async def _on_request(self, msg: Any) -> None:
        task = asyncio.create_task(self._handle(msg))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, msg: Any) -> None:
        operation = msg.subject.rsplit(".", 1)[-1]
        response_type = _RESPONSES.get(operation)
        if response_type is None or not msg.reply:
            return
        try:
            request = _REQUESTS[operation].FromString(msg.data)
            response = await getattr(self, f"_op_{operation}")(request)
        except CallFailed as exc:
            response = _error(response_type, exc.code, str(exc))
        except Exception as exc:
            logger.exception("node/v1 %s failed", operation)
            response = _error(response_type, "INTERNAL", type(exc).__name__)
        try:
            await reply(msg, response.SerializeToString(), client=self.nc)
        except Exception:
            logger.warning("Could not answer node/v1 %s", operation, exc_info=True)

    def _running(self, process_id: str) -> Running:
        running = self.processes.get(process_id)
        if running is None:
            raise CallFailed("NOT_FOUND", f"No process {process_id} on this node")
        return running

    async def _op_ping(self, request: pb.PingRequest) -> pb.PingResponse:
        return pb.PingResponse(facts=self._facts())

    async def _op_open(self, request: pb.OpenRequest) -> pb.OpenResponse:
        if self.stopped.is_set() or self.revoked.is_set():
            raise CallFailed("UNAVAILABLE", "The node is stopping")
        session = request.session_id
        if not _SESSION.fullmatch(session):
            raise CallFailed("INVALID_ARGUMENT", "Bad session id")
        if self.record.owner and request.owner != self.record.owner:
            raise CallFailed(
                "PERMISSION_DENIED", "Only the machine's owner runs sessions on it"
            )
        if not request.command or "\0" in request.command:
            raise CallFailed("INVALID_ARGUMENT", "A process needs a command")
        argv = [request.command, *request.args]
        if any("\0" in a for a in argv):
            raise CallFailed("INVALID_ARGUMENT", "An argument holds a NUL byte")
        env = dict(request.env)
        for name, value in env.items():
            if not env_name_ok(name) or "\0" in value:
                raise CallFailed(
                    "INVALID_ARGUMENT", f"Bad environment variable {name!r}"
                )
        cwd = request.cwd if request.HasField("cwd") else ""
        try:
            relative_folder(cwd)
        except ValueError as exc:
            raise CallFailed("INVALID_ARGUMENT", str(exc)) from None
        if request.cols >= 10000 or request.rows >= 10000:
            raise CallFailed("INVALID_ARGUMENT", "Bad terminal size")
        credentials = list(request.credentials)
        try:
            if request.direct:
                process, folder = await self._open_direct(
                    request, argv, env, cwd, credentials
                )
            else:
                process, folder = await self._open_jailed(
                    request, argv, env, cwd, credentials
                )
        except OpenRefused as exc:
            raise CallFailed(exc.code, str(exc)) from None
        except OpenShellError as exc:
            raise CallFailed(f"SANDBOX_{exc.code}", str(exc)) from None
        process_id = secrets.token_hex(12)
        inbox = f"{self.prefix}.out.{process_id}.{secrets.token_urlsafe(24)}"
        source = _Source(
            self.nc, clock=self.clock, inbox=inbox, idle_seconds=math.inf, queue=QUEUE
        )
        await source.start()
        running = Running(
            id=process_id,
            session=session,
            process=process,
            source=source,
            direct=request.direct,
            cwd=folder,
        )
        self.processes[process_id] = running
        running.pump = asyncio.create_task(self._pump(running))
        logger.info(
            "Process %s of session %s started (%s)",
            process_id,
            session,
            "direct" if request.direct else "sandbox",
        )
        return pb.OpenResponse(
            process_id=process_id,
            output_inbox=inbox,
            direct=request.direct,
            cwd=folder,
        )

    async def _open_direct(
        self,
        request: pb.OpenRequest,
        argv: list[str],
        env: dict[str, str],
        cwd: str,
        credentials: list[str],
    ) -> tuple[Any, str]:
        if not self.allow_direct:
            raise CallFailed(
                "DIRECT_NOT_ALLOWED",
                "This node runs agents in a sandbox only: it was started without "
                "--allow-direct",
            )
        try:
            values = self._credential_env(credentials)
        except LookupError as exc:
            raise CallFailed(
                "CREDENTIAL_MISSING",
                f"This machine has no credential {exc.args[0] if exc.args else ''}: "
                "add it with abi-node credential add <name>",
            ) from None
        environment = {**env, **values}
        logger.warning("Session %s runs directly as the user", request.session_id)
        return await self.direct.open(
            request.session_id,
            argv,
            env=environment,
            cwd=cwd,
            tty=request.tty,
            cols=request.cols,
            rows=request.rows,
        )

    async def _open_jailed(
        self,
        request: pb.OpenRequest,
        argv: list[str],
        env: dict[str, str],
        cwd: str,
        credentials: list[str],
    ) -> tuple[Any, str]:
        if self.jailed is None:
            raise CallFailed("UNAVAILABLE", "This node's sandbox gateway is not ready")
        try:
            policy = parse_policy(bytes(request.network_policy))
        except PolicyError as exc:
            raise CallFailed("INVALID_ARGUMENT", str(exc)) from None
        sandbox = await asyncio.to_thread(
            self.jailed.ensure_sandbox,
            request.session_id,
            owner=request.owner,
            image=request.image,
            policy=policy,
            credentials=credentials,
        )
        return await self.jailed.open(
            sandbox,
            argv,
            env=env,
            cwd=cwd,
            tty=request.tty,
            cols=request.cols,
            rows=request.rows,
        )

    async def _pump(self, running: Running) -> None:
        """The process's output into its frames, until its end."""
        relaying = True
        try:
            while (item := await running.process.read()) is not None:
                if item.stream == "exit":
                    running.exit_code = item.exit_code
                elif item.stream == "stderr":
                    running.tail += item.data
                    del running.tail[:-STDERR_TAIL_BYTES]
                elif relaying:
                    try:
                        await running.source.send(item.data)
                    except PeerGone:
                        relaying = False  # the reader left: stop the process
                        self._spawn(self._kill(running))
        finally:
            running.ended_at = self.clock()
            if running.exit_code is None:
                running.source.send_close(1011, "The process's stream was lost")
            else:
                running.source.send_close(NORMAL, f"exit {running.exit_code}")
            logger.info("Process %s ended (%s)", running.id, running.exit_code)

    def _spawn(self, coroutine: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _kill(self, running: Running) -> None:
        if running.ended_at is not None or running.stopping:
            return
        running.stopping = True
        try:
            await running.process.kill()
        except Exception:
            logger.warning("Could not kill process %s", running.id, exc_info=True)

    async def _op_input(self, request: pb.InputRequest) -> pb.InputResponse:
        running = self._running(request.process_id)
        if running.ended_at is not None:
            raise CallFailed("PROCESS_ENDED", "The process has ended")
        try:
            if request.data:
                await running.process.write(bytes(request.data))
            if request.eof:
                await running.process.close_stdin()
        except (ProcessClosedError, OpenShellError) as exc:
            raise CallFailed("PROCESS_CLOSED", str(exc)) from None
        return pb.InputResponse()

    async def _op_kill(self, request: pb.KillRequest) -> pb.KillResponse:
        await self._kill(self._running(request.process_id))
        return pb.KillResponse()

    async def _op_resize(self, request: pb.ResizeRequest) -> pb.ResizeResponse:
        running = self._running(request.process_id)
        if not 0 < request.cols < 10000 or not 0 < request.rows < 10000:
            raise CallFailed("INVALID_ARGUMENT", "Bad terminal size")
        try:
            await running.process.resize(request.cols, request.rows)
        except (ProcessClosedError, OpenShellError) as exc:
            raise CallFailed("PROCESS_CLOSED", str(exc)) from None
        return pb.ResizeResponse()

    async def _op_status(self, request: pb.StatusRequest) -> pb.StatusResponse:
        running = self._running(request.process_id)
        response = pb.StatusResponse(
            running=running.ended_at is None,
            stderr_tail=running.tail.decode(errors="replace"),
        )
        if running.exit_code is not None:
            response.exit_status = running.exit_code
        return response

    async def _op_close_session(
        self, request: pb.CloseSessionRequest
    ) -> pb.CloseSessionResponse:
        session = request.session_id
        if not _SESSION.fullmatch(session):
            raise CallFailed("INVALID_ARGUMENT", "Bad session id")
        mine = [r for r in self.processes.values() if r.session == session]
        await asyncio.gather(*(self._kill(r) for r in mine), return_exceptions=True)
        for running in mine:
            if running.pump is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(asyncio.shield(running.pump), 10)
            await running.source.stop()
            self.processes.pop(running.id, None)
        if self.jailed is not None:
            try:
                await asyncio.to_thread(self.jailed.close_session, session)
            except OpenShellError as exc:
                raise CallFailed(f"SANDBOX_{exc.code}", str(exc)) from None
        await asyncio.to_thread(self.direct.close_session, session)
        logger.info("Session %s closed", session)
        return pb.CloseSessionResponse()

    # -- the watchdog, the heartbeat and the facts ------------------------------------

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(self.tick_seconds)
            try:
                await self._check_processes()
            except Exception:
                logger.warning("Process check failed", exc_info=True)

    async def _check_processes(self) -> None:
        if self.nc is not None and self.nc.is_closed and not self.stopped.is_set():
            # nats-py gave up: after refused logins the key is revoked.
            if self._refusals:
                self.revoked.set()
            else:
                self.lost.set()
            return
        now = self.clock()
        for running in list(self.processes.values()):
            source = running.source
            if running.ended_at is None:
                if running.stopping:
                    continue
                if source.gone.is_set():
                    logger.info("Process %s: its reader left; killed", running.id)
                    self._spawn(self._kill(running))
                elif now - source.last_pull_at > self.unpulled_seconds:
                    logger.warning(
                        "Process %s: not pulled for %.0f s; killed",
                        running.id,
                        self.unpulled_seconds,
                    )
                    source.abort(
                        "DEADLINE_EXCEEDED",
                        f"Not pulled for {self.unpulled_seconds:.0f} s: the node "
                        "killed the process",
                    )
                    self._spawn(self._kill(running))
            elif now - running.ended_at > KEEP_ENDED_SECONDS:
                await source.stop()
                self.processes.pop(running.id, None)
            elif (
                source.done.is_set() or source.gone.is_set()
            ) and source._subscription is not None:
                await source.stop()

    def _facts(self) -> pb.NodeFacts:
        sessions = set(self._sessions_seen)
        sessions.update(r.session for r in self.processes.values())
        return pb.NodeFacts(
            os=self.os,
            arch=self.arch,
            node_version=self.version,
            direct_allowed=self.allow_direct,
            gateway_ready=self._gateway_ready,
            open_sessions=sorted(sessions),
        )

    async def _refresh_facts(self) -> None:
        def read() -> tuple[bool, list[str]]:
            found = list(self.direct.sessions())
            if self.jailed is None:
                return False, found
            try:
                found.extend(self.jailed.sessions())
                return True, found
            except OpenShellError:
                return False, found

        try:
            self._gateway_ready, self._sessions_seen = await asyncio.to_thread(read)
        except Exception:
            logger.warning("Could not read the node's sessions", exc_info=True)

    async def _heartbeat(self) -> None:
        heartbeat = pb.Heartbeat(facts=self._facts())
        heartbeat.at.FromDatetime(self.now())
        try:
            await self.nc.publish(
                contract.subject(self.token, contract.HEARTBEAT),
                heartbeat.SerializeToString(),
            )
        except Exception:
            logger.warning("Heartbeat not sent", exc_info=True)

    async def _heartbeats(self) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            await self._refresh_facts()
            await self._heartbeat()

    # -- the key ------------------------------------------------------------------------

    async def _key_checks(self) -> None:
        while True:
            try:
                await self.check_key()
                wait = self.rotation_check_seconds
            except Exception as exc:  # noqa: BLE001 - tried again later
                logger.warning(
                    "Key check or rotation failed (%s); trying again later",
                    type(exc).__name__,
                )
                wait = self.rotation_retry_seconds
            await asyncio.sleep(wait)

    async def key_expiry(self) -> datetime | None:
        """When the node's key expires (IAM's record of it)."""
        assert self.transport is not None
        answer = await IamClient(self.transport).list_keys(
            iam_pb2.ListKeysRequest(principal_id=self.record.account_id)
        )
        for key in answer.keys:
            if key.key_id == self.record.key_id and key.HasField("expires_at"):
                return key.expires_at.ToDatetime(tzinfo=UTC)
        return None

    async def check_key(self) -> bool:
        """Revoke a key left from a rotation; rotate when the key has less than
        ``rotate_before`` left. True when it rotated."""
        if self.record.retired_key_id:
            await self._revoke(self.record.retired_key_id)
        expiry = await self.key_expiry()
        if expiry is not None:
            self.record.key_expires_at = expiry.isoformat()
            self._save_record(self.record)
        if expiry is not None and expiry - self.now() < self.rotate_before:
            await self.rotate()
            return True
        return False

    async def _revoke(self, key_id: str) -> None:
        assert self.transport is not None
        try:
            await IamClient(self.transport).revoke_key(
                iam_pb2.RevokeKeyRequest(
                    principal_id=self.record.account_id, key_id=key_id
                )
            )
        except Exception as exc:
            if "NOT_FOUND" not in str(getattr(exc, "code", "")):
                raise
        if self.record.retired_key_id == key_id:
            self.record.retired_key_id = ""
            self._save_record(self.record)

    async def rotate(self) -> None:
        """A new key: made, connected, served and kept; then the old
        connection closes and the old key is revoked (see the module)."""
        async with self._rotation_lock:
            await self._rotate()

    async def _rotate(self) -> None:
        old = self.transport
        assert old is not None
        made = await IamClient(old).create_key(
            iam_pb2.CreateKeyRequest(
                principal_id=self.record.account_id,
                description="abi-node: key rotation",
            )
        )
        new_key, new_id = made.value, made.key.key_id
        transport = self._transport(new_key)
        try:
            nc = await transport.connect()
            previous = self._subscriptions
            await self._serve(nc)
            for running in list(self.processes.values()):
                await running.source.rebind(nc)
        except BaseException:
            with contextlib.suppress(Exception):
                await transport.close()
            with contextlib.suppress(Exception):
                await IamClient(old).revoke_key(
                    iam_pb2.RevokeKeyRequest(
                        principal_id=self.record.account_id, key_id=new_id
                    )
                )
            raise
        old_id = self.record.key_id
        self._save_key(new_key)
        self._key = new_key
        self.record.key_id = new_id
        if made.key.HasField("expires_at"):
            self.record.key_expires_at = made.key.expires_at.ToDatetime(
                tzinfo=UTC
            ).isoformat()
        self.record.retired_key_id = old_id
        self._save_record(self.record)
        self.transport, self.nc = transport, nc
        self._refusals = 0
        for subscription in previous:
            with contextlib.suppress(Exception):
                await subscription.unsubscribe()
        with contextlib.suppress(Exception):
            await old.close()
        self.rotations += 1
        logger.info("The machine's key was rotated")
        try:
            await self._revoke(old_id)
        except Exception as exc:  # noqa: BLE001 - revoked at the next check
            logger.warning(
                "The old key is not revoked yet (%s): next check", type(exc).__name__
            )


def _no_credentials(names: Sequence[str]) -> Mapping[str, str]:
    if names:
        raise LookupError(", ".join(sorted(names)))
    return {}


def _error(response_type: type[Message], code: str, message: str) -> Message:
    response = response_type()
    error = response.error  # type: ignore[attr-defined]
    error.CopyFrom(common_pb2.CallError(code=code, message=message[:500]))
    return response
