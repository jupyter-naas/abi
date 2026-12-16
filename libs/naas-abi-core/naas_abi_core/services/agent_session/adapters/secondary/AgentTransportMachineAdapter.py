"""Agents on enrolled machines: the engine's side of ``node/v1``.

``AgentTransportMachineAdapter`` opens an agent process on the node of a
session's machine (``LaunchSpec.machine_id``) and gives it as an
``AgentConnection``:

* ``open`` sends ``OpenRequest`` to ``abi.node.<token>.open``: the profile's
  command, arguments and non-secret environment, the working folder, the
  sandbox image (``placement["image"]``, by digest), the sandbox's network
  policy (``MachineNetworkPolicy``), the names of the machine-local
  credentials the profile needs (``placement["credentials"]``, comma
  separated), and ``direct``. No key, no token and no secret goes to a
  machine: a launch spec whose environment looks like one is refused.
* stdout: the node holds it as app.v1 frames on the answer's
  ``output_inbox``; ``read`` pulls them (``FrameReader``). Its end comes
  once the exit status is known (or the node is lost). stdin: ``write``
  sends ``input`` requests, each answered once written (the flow control).
* ``close`` sends ``kill`` (the node stops the process tree) and stops the
  pulls. ``stderr_tail`` and the exit status come from ``status``.
* **A lost node.** The engine watches the machine's heartbeat
  (``online``: the heartbeat times in memory, no store read), never the
  stream's quiet time: a turn has no time limit. With no heartbeat for 30 s
  (``OFFLINE_SECONDS``), ``read`` ends, ``lost`` is true and the exit status
  is ``LOST_STATUS``. So is a process that its node no longer knows (the node
  started again) before its output ended, and so is any failure of the
  watch itself: a connection never stays open with nobody watching it. The
  sandbox stays on the machine until ``close_session``: the next open of the
  session loads it.

The NATS work runs on the serving engine's connection and loop
(``attach``, by the NATS primary); a caller on another loop (the runner's)
waits for it there. ``AgentTransportRoutingAdapter`` sends a launch spec with
a machine here and any other to the configured transport.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AbstractAsyncContextManager
from typing import Any, TypeVar

from google.protobuf.message import DecodeError, Message
from naas_abi_proto.common.v1 import common_pb2
from naas_abi_proto.node import contract
from naas_abi_proto.node.v1 import node_pb2 as pb
from naas_abi_sdk.app_frames import GOING_AWAY, FrameReader, Received
from nats.errors import Error as NATSError
from nats.errors import NoRespondersError
from nats.errors import TimeoutError as NATSTimeoutError

from naas_abi_core import logger
from naas_abi_core.engine.call_context import current_call_context
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentConnection,
    AgentTransport,
    FileTarget,
    InvalidContentError,
    LaunchSpec,
    SandboxFile,
    TerminalSize,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    Machine,
    MachineNetworkPolicy,
    MachineState,
    StoredMachineNotFound,
)
from naas_abi_core.services.agent_session.paste_files import NO_FILES_ON_MACHINES
from naas_abi_core.services.agent_session.ProfilePorts import (
    SECRET_NAME,
    SECRET_VALUE,
)

T = TypeVar("T")

# The exit status of an agent whose node was lost (``AgentConnection.lost``).
LOST_STATUS = -1
# An ``open`` may wait for a first image pull on the machine.
OPEN_TIMEOUT_SECONDS = 900.0
CALL_TIMEOUT_SECONDS = 30.0
# How often a connection looks at its machine's heartbeat, and asks its
# node for the process's status (its stderr tail).
CHECK_SECONDS = 2.0
STATUS_SECONDS = 10.0
# The largest ``input`` request: far below the broker's message limit.
INPUT_BYTES = 256 * 1024
STDERR_TAIL_BYTES = 4096
# How long ``close`` waits for the node to report the end of a killed process.
CLOSE_WAIT_SECONDS = 10.0
# A call on the link's loop that gets no result in this time more than its own
# timeout fails: a stopped loop never answers.
LINK_GRACE_SECONDS = 5.0

# Environment names and values that hold a secret: never sent to a machine.
# The rules are the profiles' (``ProfilePorts``): wide on purpose, a refused
# name is the safe side.
_SECRET_NAME = SECRET_NAME
_SECRET_VALUE = SECRET_VALUE
_CREDENTIAL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_EXIT = re.compile(r"^exit (-?\d+)$")


class NodeCallError(ConnectionError):
    """The node refused a call (its ``CallError``), or did not answer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def check_no_secret(spec: LaunchSpec) -> None:
    """Refuse a launch spec that would carry a secret to a machine: an
    environment variable named like a key, a token or a password, or a value
    or an argument that holds one (``_SECRET_VALUE``). A machine uses its own
    local credentials. The message names the variable, never the value."""
    if spec.secret_env:
        raise ValueError(
            "The profile's secrets are not sent to an enrolled machine: it uses its "
            "own local credentials"
        )
    for name, value in spec.env.items():
        if _SECRET_NAME.search(name) or _SECRET_VALUE.search(value or ""):
            raise ValueError(
                f"The environment variable {name} looks like a secret: no secret "
                "goes to an enrolled machine (it uses its own local credentials)"
            )
    for value in (spec.command, *spec.args, spec.cwd or ""):
        if _SECRET_VALUE.search(value):
            raise ValueError(
                "The command or an argument holds a secret: no secret goes to an "
                "enrolled machine"
            )


def credential_names(placement: dict[str, str]) -> list[str]:
    """The machine-local credentials a profile names (``credentials``, comma
    separated): names only, the machine holds the values."""
    names = [n.strip() for n in placement.get("credentials", "").split(",")]
    names = [n for n in names if n]
    for name in names:
        if not _CREDENTIAL_NAME.fullmatch(name):
            raise ValueError(f"Invalid credential name {name!r}")
    return names


class _Link:
    """The serving engine's NATS connection and the loop it runs on."""

    def __init__(self, nc: Any, loop: asyncio.AbstractEventLoop) -> None:
        self.nc, self.loop = nc, loop

    async def run(
        self, coro: Coroutine[Any, Any, T], timeout: float | None = None
    ) -> T:
        """``coro`` on the link's loop; the caller may be on another loop.
        ``timeout``: the caller stops waiting (``TimeoutError``) and the call
        is cancelled; a loop that stopped raises ``RuntimeError``."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover - always called from a loop
            running = None
        if running is self.loop:
            return await asyncio.wait_for(coro, timeout)
        if self.loop.is_closed():
            coro.close()
            raise RuntimeError("The engine's NATS loop is closed")
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout)
        finally:
            if not future.done():
                future.cancel()


class _OutputReader(FrameReader):
    """The process's stdout frames; ``end`` keeps the last item (the close)."""

    end: Received | None = None

    def _deliver(self, message: Received) -> None:
        if message.closed:
            self.end = message
        super()._deliver(message)


class MachineProcess(AgentConnection):
    """One agent process on a machine's node."""

    def __init__(
        self,
        adapter: AgentTransportMachineAdapter,
        link: _Link,
        machine: Machine,
        opened: pb.OpenResponse,
        reader: _OutputReader,
    ) -> None:
        self._adapter, self._link, self.machine = adapter, link, machine
        self.process_id = opened.process_id
        self.output_inbox = opened.output_inbox
        self.direct = opened.direct
        self._cwd = opened.cwd
        self._reader = reader
        self._exit: int | None = None
        self._lost = False
        self._tail = ""
        self._eof = False
        self._closed = False
        self._ended = asyncio.Event()  # the exit status is known
        self._gone = asyncio.Event()  # the node is lost: reads end now
        self._tasks: set[asyncio.Future[Any]] = set()
        self._watcher = asyncio.ensure_future(self._watch())

    # -- AgentConnection ------------------------------------------------------------

    @property
    def cwd(self) -> str:
        return self._cwd

    @property
    def lost(self) -> bool:
        return self._lost

    @property
    def exit_status(self) -> int | None:
        return self._exit

    def stderr_tail(self) -> str:
        return self._tail

    async def read(self) -> bytes:
        if self._eof:
            return b""
        receive = asyncio.ensure_future(self._link.run(self._reader.receive()))
        gone = asyncio.ensure_future(self._gone.wait())
        try:
            await asyncio.wait({receive, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            gone.cancel()
            if not receive.done():
                receive.cancel()
                await asyncio.gather(receive, return_exceptions=True)
        if not receive.done() or receive.cancelled():
            self._eof = True  # lost: what was not read is gone with the node
            return b""
        try:
            received = receive.result()
        except Exception:  # noqa: BLE001 - the link's loop stopped
            self._eof = True
            return b""
        if received.closed:
            self._eof = True
            # The output ended. The end of the output is given only once the
            # watch knows how the process ended: its exit status and stderr
            # tail from the node's ``status`` (a start that failed shows what
            # the agent wrote), or a lost node. A node that stopped (``abi-node
            # down``, a killed node) ends the output before its heartbeat is
            # stale: the caller must see ``lost`` then, not an agent exit.
            try:
                await asyncio.wait_for(self._ended.wait(), self._end_wait_seconds())
            except TimeoutError:
                self._mark_lost("its exit status did not come")
            return b""
        return received.data

    def _end_wait_seconds(self) -> float:
        """The longest wait for the exit status at the end of the output: the
        watch gives it, or a lost node once the heartbeat is stale."""
        adapter = self._adapter
        return (
            contract.OFFLINE_SECONDS
            + adapter.status_seconds
            + 2 * (adapter.call_timeout + LINK_GRACE_SECONDS)
        )

    async def write(self, data: bytes) -> None:
        if self._closed or self._exit is not None:
            raise ConnectionError("The agent process has stopped")
        for start in range(0, max(len(data), 1), INPUT_BYTES):
            try:
                await self._call(
                    "input",
                    pb.InputRequest(
                        process_id=self.process_id,
                        data=data[start : start + INPUT_BYTES],
                    ),
                    pb.InputResponse,
                )
            except NodeCallError as exc:
                raise ConnectionError(f"The agent process has stopped ({exc})") from exc

    async def wait(self) -> int:
        await self._ended.wait()
        assert self._exit is not None
        return self._exit

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._exit is None and not self._lost:
            try:
                await self._call(
                    "kill",
                    pb.KillRequest(process_id=self.process_id),
                    pb.KillResponse,
                    timeout=self._adapter.call_timeout,
                )
            except Exception as exc:  # noqa: BLE001 - its node kills what is not pulled
                logger.debug(f"Process {self.process_id}: no kill answer ({exc})")
            else:
                # The node stops the process tree: wait for its exit status.
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._ended.wait(), CLOSE_WAIT_SECONDS)
        self._watcher.cancel()
        await asyncio.gather(self._watcher, return_exceptions=True)
        self._finish(LOST_STATUS if self._lost else None)
        self._gone.set()
        await self._stop_reader()

    # -- the node ---------------------------------------------------------------------

    async def _call(
        self,
        operation: str,
        request: Message,
        response_cls: type[Message],
        *,
        timeout: float | None = None,
    ) -> Any:
        timeout = timeout or self._adapter.call_timeout
        try:
            return await self._link.run(
                self._adapter._request(
                    self._link,
                    self.machine,
                    operation,
                    request,
                    response_cls,
                    timeout,
                ),
                timeout + LINK_GRACE_SECONDS,
            )
        except TimeoutError:
            raise NodeCallError(
                "DEADLINE_EXCEEDED", "The engine's NATS loop did not answer"
            ) from None
        except RuntimeError as exc:  # the link's loop is closed
            raise NodeCallError("UNAVAILABLE", str(exc)) from None

    def _finish(self, status: int | None) -> None:
        """The exit status is known (``status``), or never will be (None after
        a close: ``LOST_STATUS``)."""
        if self._exit is None:
            self._exit = LOST_STATUS if status is None else status
        self._ended.set()

    def _mark_lost(self, why: str) -> None:
        if self._exit is not None:
            return
        self._lost = True
        note = (
            f"The node of machine {self.machine.name or self.machine.id} is lost: {why}"
        )
        self._tail = f"{self._tail}\n{note}".strip()[-STDERR_TAIL_BYTES:]
        logger.warning(f"agent_session: process {self.process_id}: {note}")
        self._finish(LOST_STATUS)
        self._gone.set()
        # The node, if it comes back, kills a process nobody pulls (60 s).
        task = asyncio.ensure_future(self._stop_reader())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _stop_reader(self) -> None:
        with contextlib.suppress(Exception):
            await self._link.run(self._reader.stop(), self._adapter.call_timeout)

    async def _status(self) -> pb.StatusResponse | None:
        """The process's status, its stderr tail kept; None when the node does
        not answer. A node that no longer knows the process: its exit from the
        output's close frame (``exit <n>``, after ``close_session`` or the
        node's 10 minutes), else lost (the node started again)."""
        try:
            response = await self._call(
                "status",
                pb.StatusRequest(process_id=self.process_id),
                pb.StatusResponse,
            )
        except NodeCallError as exc:
            if exc.code == "NOT_FOUND":
                ended = _exit_of(self._reader.end)
                if ended is not None:
                    self._finish(ended)
                else:
                    self._mark_lost("it no longer knows the process (it started again)")
            return None
        self._tail = response.stderr_tail[-STDERR_TAIL_BYTES:]
        return response

    async def _watch(self) -> None:
        """Until the exit is known. Any failure here (a store, a link that
        stopped) ends the process as lost: a connection is never left with no
        watch, its ``read`` and ``wait`` waiting for ever."""
        try:
            await self._watch_node()
        except Exception as exc:  # noqa: BLE001 - the process ends as lost
            logger.opt(exception=True).warning(
                f"agent_session: process {self.process_id}: its watch failed"
            )
            self._mark_lost(f"its watch failed ({type(exc).__name__})")

    async def _watch_node(self) -> None:
        """The machine's heartbeat, the output's end, and the status (the
        stderr tail) now and then."""
        adapter = self._adapter
        loop = asyncio.get_running_loop()
        ended = asyncio.ensure_future(self._link.run(self._reader.ended.wait()))
        next_status = loop.time() + adapter.status_seconds
        try:
            while self._exit is None:
                done, _ = await asyncio.wait({ended}, timeout=adapter.check_seconds)
                if self._exit is not None:
                    return
                if ended in done:
                    await self._output_ended()
                    return
                if not adapter.online(self.machine.id):
                    self._mark_lost(
                        f"no heartbeat for {contract.OFFLINE_SECONDS:.0f} s"
                    )
                    return
                if loop.time() >= next_status:
                    next_status = loop.time() + adapter.status_seconds
                    await self._status()
        finally:
            if not ended.done():
                ended.cancel()
                await asyncio.gather(ended, return_exceptions=True)

    async def _output_ended(self) -> None:
        """The output ended: the process's exit status from its node (or its
        close frame). A stream that ended while the process runs (its frames
        were lost) is a lost process too: the engine cannot read it any more,
        and so is a process that its node stopped (``1001``: the node stops)."""
        end = self._reader.end
        if end is not None and end.code == GOING_AWAY:
            # The node stopped its process (abi-node down, a revoked key).
            self._mark_lost("it stopped")
            return
        while self._exit is None:
            status = await self._status()
            if self._exit is not None:
                return
            if status is not None and not status.running:
                if status.HasField("exit_status"):
                    self._finish(status.exit_status)
                else:
                    self._finish(_exit_of(end))
                return
            if status is not None and status.running:
                with contextlib.suppress(Exception):
                    await self._call(
                        "kill",
                        pb.KillRequest(process_id=self.process_id),
                        pb.KillResponse,
                    )
                self._mark_lost("the process's output stream was lost")
                return
            if not self._adapter.online(self.machine.id):
                self._mark_lost(f"no heartbeat for {contract.OFFLINE_SECONDS:.0f} s")
                return
            await asyncio.sleep(self._adapter.check_seconds)


def _exit_of(end: Received | None) -> int | None:
    """The exit status of a close frame ``exit <n>``."""
    if end is None:
        return None
    match = _EXIT.match(end.reason or "")
    return int(match.group(1)) if match else None


class AgentTransportMachineAdapter(AgentTransport):
    """Agent processes on enrolled machines (see the module docstring)."""

    def __init__(
        self,
        *,
        network_policy: MachineNetworkPolicy | None = None,
        open_timeout: float = OPEN_TIMEOUT_SECONDS,
        call_timeout: float = CALL_TIMEOUT_SECONDS,
        check_seconds: float = CHECK_SECONDS,
        status_seconds: float = STATUS_SECONDS,
    ) -> None:
        # None until the service binds the organisations' policies
        # (``bind_network_policy``); an unbound transport sends no egress.
        self.network_policy: MachineNetworkPolicy | None = network_policy
        self.open_timeout = open_timeout
        self.call_timeout = call_timeout
        self.check_seconds = check_seconds
        self.status_seconds = status_seconds
        self._link: _Link | None = None
        self._lock = threading.Lock()
        self._machine: Callable[[str], Machine] | None = None
        self._online: Callable[[str], bool] | None = None
        self._releases: set[Any] = set()

    # -- wiring -----------------------------------------------------------------------

    def bind_machines(
        self, machine: Callable[[str], Machine], online: Callable[[str], bool]
    ) -> None:
        """How the transport reads a machine (``StoredMachineNotFound``; run
        in a thread) and whether it is online (``MachineService.heard_from``:
        memory only, it runs on the caller's loop)."""
        self._machine, self._online = machine, online

    def bind_network_policy(self, network_policy: MachineNetworkPolicy) -> None:
        """The sandbox policies' composer (``AgentSessionService``), unless the
        transport was made with a network policy of its own."""
        if self.network_policy is None:
            self.network_policy = network_policy

    def attach(self, nc: Any, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._link = _Link(nc, loop)

    def detach(self, nc: Any) -> None:
        with self._lock:
            if self._link is not None and self._link.nc is nc:
                self._link = None

    def online(self, machine_id: str) -> bool:
        """Whether a heartbeat of the machine came in the last 30 s. It runs
        on the runner's loop: the bound check reads memory, not the store."""
        return self._online is not None and self._online(machine_id)

    def _require_link(self) -> _Link:
        with self._lock:
            link = self._link
        if link is None:
            raise ConnectionError(
                "This engine has no NATS connection to the machines' nodes"
            )
        return link

    # -- AgentTransport ---------------------------------------------------------------

    async def open(
        self, spec: LaunchSpec, *, terminal: TerminalSize | None = None
    ) -> AgentConnection:
        if terminal is not None:
            # A node runs ACP processes only: no PTY (no takeover on a machine).
            raise ValueError("The machine transport opens no terminal")
        if not spec.machine_id:
            raise ValueError("A launch spec on a machine names its machine")
        if self._machine is None:
            raise ConnectionError("The machine transport is not bound to the machines")
        check_no_secret(spec)
        credentials = credential_names(spec.placement)
        try:
            # A store read: off the caller's loop (the runner's, every session's).
            machine = await asyncio.to_thread(self._machine, spec.machine_id)
        except StoredMachineNotFound:
            raise ConnectionError(f"Machine {spec.machine_id} is removed") from None
        if machine.state != MachineState.ACTIVE:
            raise ConnectionError(f"Machine {spec.machine_id} is removed")
        if machine.owner != spec.owner:
            raise PermissionError("Only the owner of a machine runs sessions on it")
        if not self.online(machine.id):
            raise ConnectionError(
                f"Machine {machine.name or machine.id} is offline: start abi-node up on it"
            )
        policy = b""
        if not spec.direct and self.network_policy is not None:
            policy = await asyncio.to_thread(self.network_policy.for_session, spec)
        request = pb.OpenRequest(
            session_id=spec.session_id,
            owner=spec.owner,
            command=spec.command,
            args=list(spec.args),
            env=dict(spec.env),
            image=spec.placement.get("image", ""),
            network_policy=policy,
            credentials=credentials,
            direct=spec.direct,
        )
        if spec.cwd:
            request.cwd = spec.cwd
        link = self._require_link()
        opened, reader = await link.run(self._open_on_link(link, machine, request))
        return MachineProcess(self, link, machine, opened, reader)

    async def _open_on_link(
        self, link: _Link, machine: Machine, request: pb.OpenRequest
    ) -> tuple[pb.OpenResponse, _OutputReader]:
        opened = await self._request(
            link, machine, "open", request, pb.OpenResponse, self.open_timeout
        )
        refused: NodeCallError | None = None
        if opened.direct != request.direct:
            # The mode of a session never changes: a node that answers with
            # another one is refused, and its process stopped.
            refused = NodeCallError(
                "MODE_MISMATCH", "The node did not open the process in the mode asked"
            )
        elif not contract.output_subject_ok(
            machine.subject_token, opened.output_inbox, opened.process_id
        ):
            # The engine pulls the output with its own NATS rights: only on
            # the node's own subtree, never on a subject the node chose
            # elsewhere (a JetStream API subject, a KV key, another node).
            refused = NodeCallError(
                "BAD_OUTPUT_SUBJECT",
                "The node gave an output subject outside "
                f"{contract.prefix(machine.subject_token)}.{contract.OUTPUT}.<process>.<secret>",
            )
        if refused is not None:
            await self._kill_refused(link, machine, opened.process_id)
            raise refused
        reader = _OutputReader(link.nc, opened.output_inbox)
        reader.start()
        return opened, reader

    async def _kill_refused(
        self, link: _Link, machine: Machine, process_id: str
    ) -> None:
        """Stop a process the engine refused at open (on the node's own
        ``kill`` subject: never on a subject from the node's answer)."""
        if not process_id:
            return
        with contextlib.suppress(Exception):
            await self._request(
                link,
                machine,
                "kill",
                pb.KillRequest(process_id=process_id),
                pb.KillResponse,
                self.call_timeout,
            )

    # -- a person's files ---------------------------------------------------------------

    # ``node/v1`` has no operation that writes or reads a file: a session on a
    # machine takes none and gives none. Its node removes the session's folder
    # at ``close_session``.

    def paste_folder(self, target: FileTarget) -> str | None:
        return None

    async def put_file(
        self, target: FileTarget, *, name: str, chunks: AsyncIterator[bytes]
    ) -> str:
        raise InvalidContentError(NO_FILES_ON_MACHINES)

    async def remove_files(self, target: FileTarget) -> None:
        return None

    @contextlib.asynccontextmanager
    async def get_file(
        self, target: FileTarget, path: str, *, max_bytes: int
    ) -> AsyncIterator[SandboxFile]:
        raise InvalidContentError(NO_FILES_ON_MACHINES)
        yield  # an async generator: never reached

    # -- sessions on a node -------------------------------------------------------------

    async def close_session(self, machine: Machine, session_id: str) -> None:
        """Remove the session's sandbox (or folder) and its processes on the
        node. Raises ``NodeCallError`` when the node refuses or is away."""
        link = self._require_link()
        await link.run(
            self._request(
                link,
                machine,
                "close_session",
                pb.CloseSessionRequest(session_id=session_id),
                pb.CloseSessionResponse,
                self.call_timeout,
            )
        )

    def release(self, machine: Machine, session_id: str) -> bool:
        """``close_session`` in the background (any thread). False when there
        is no link: the node's next heartbeat names the session again."""
        with self._lock:
            link = self._link
        if link is None:
            return False

        async def run() -> None:
            try:
                await self.close_session(machine, session_id)
            except Exception as exc:  # noqa: BLE001 - tried again at a heartbeat
                logger.info(
                    f"agent_session: close_session {session_id} on machine "
                    f"{machine.id} failed ({exc}); tried again when its node is back"
                )

        future = asyncio.run_coroutine_threadsafe(run(), link.loop)
        self._releases.add(future)
        future.add_done_callback(self._releases.discard)
        return True

    # -- node/v1 requests (on the link's loop) ------------------------------------------

    async def _request(
        self,
        link: _Link,
        machine: Machine,
        operation: str,
        request: Any,
        response_cls: Any,
        timeout: float,
    ) -> Any:
        current = current_call_context()
        request.context.CopyFrom(
            common_pb2.CallContext(
                trace_id=current.trace_id or str(uuid.uuid4()),
                timeout_ms=int(timeout * 1000),
            )
        )
        subject = contract.subject(machine.subject_token, operation)
        try:
            msg = await link.nc.request(
                subject, request.SerializeToString(), timeout=timeout
            )
        except NoRespondersError:
            raise NodeCallError(
                "UNAVAILABLE", "The machine's node is not connected"
            ) from None
        except (TimeoutError, NATSTimeoutError):
            raise NodeCallError(
                "DEADLINE_EXCEEDED", "The machine's node did not answer"
            ) from None
        except NATSError as exc:
            raise NodeCallError("UNAVAILABLE", str(exc)) from None
        try:
            response = response_cls.FromString(msg.data)
        except DecodeError:
            raise NodeCallError("INVALID_ARGUMENT", "An unreadable answer") from None
        if response.HasField("error") and response.error.code:
            raise NodeCallError(response.error.code, response.error.message)
        return response


class AgentTransportRoutingAdapter(AgentTransport):
    """A launch spec with a machine goes to the machines' transport, any other
    to the configured one (``services.agent_session.machines: true``)."""

    def __init__(
        self, default: AgentTransport, machines: AgentTransportMachineAdapter
    ) -> None:
        self.default, self.on_machines = default, machines

    async def open(
        self, spec: LaunchSpec, *, terminal: TerminalSize | None = None
    ) -> AgentConnection:
        if spec.machine_id:
            return await self.on_machines.open(spec, terminal=terminal)
        return await self.default.open(spec, terminal=terminal)

    def _for(self, target: FileTarget) -> AgentTransport:
        return self.on_machines if target.machine_id else self.default

    def paste_folder(self, target: FileTarget) -> str | None:
        return self._for(target).paste_folder(target)

    async def put_file(
        self, target: FileTarget, *, name: str, chunks: AsyncIterator[bytes]
    ) -> str:
        return await self._for(target).put_file(target, name=name, chunks=chunks)

    async def remove_files(self, target: FileTarget) -> None:
        await self._for(target).remove_files(target)

    def get_file(
        self, target: FileTarget, path: str, *, max_bytes: int
    ) -> AbstractAsyncContextManager[SandboxFile]:
        return self._for(target).get_file(target, path, max_bytes=max_bytes)

    def wire_services(self, services: Any) -> None:
        wire = getattr(self.default, "wire_services", None)
        if callable(wire):
            wire(services)
