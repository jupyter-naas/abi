"""NATS primary adapter of ``agent_session``: the serving engine's service, over
request and reply, and a ``follow`` transfer stream.

Each call is authenticated (``nats_rpc.authenticate_request``) and runs as the
verified caller, with the container of its request envelope, on the domain's
worker pool. Identity is never read from a request field. The service checks
IAM itself, as for an in-process caller.

``start`` places the session in the call's container, so the container must be
the workspace that ``workspace_id`` names (``.../nexus:workspace/<id>``); an
empty ``workspace_id`` is read from it. Any other start is ``INVALID_REQUEST``:
the feature check and the profile offer read the session's workspace.

**Follow.** A ``transfer/v1`` session (operation ``follow``, metadata
``Follow``) that this engine owns (``nats_sessions.owned_by``), as transfers and
model streams are. Its ``open`` checks ``ReadEvents`` on the session; its
producer runs the service's ``stream`` (stored events after ``after_seq``, then
live ones, with no gap and no duplicate) on a thread of its own and sends
``FollowFrame`` batches. The last frame of a closed or failed session has
``end`` set. When the engine drains (``stop_accepting``), each follow ends
without ``end``: the client opens it again, from the last ``seq`` it got, on
the next serving engine.

**Add a file.** A ``transfer/v1`` upload on the same subject (operation
``add_file``, metadata ``AddFile``). Its ``open`` asks the service
(``authorize_add_file``) as the caller: the session, ``AddFile``, its state
and the declared ``size``, before any byte is spooled. The upload budget of one
session is ``max_file_bytes``. Its producer checks that the upload has
``size`` bytes, gives them to ``add_file`` in pieces, and sends one frame: the
``ContentBlock`` of the file's ``resource_link``.

**Machines.** The machine operations (``create_enrol_code``,
``enrol_machine``, ``list_machines``, ``list_all_machines``, ``get_machine``,
``remove_machine``) call the service's ``machines``. The primary also takes
every node's heartbeat (``abi.node.*.heartbeat``, ``node/v1``): the broker
lets only a node's own account publish on its subtree, so the token of the
subject names the machine.

**Profiles.** ``list_profiles``, ``get_profile``, ``create_profile``,
``update_profile`` and ``delete_profile`` read the workspace of the call's
container (``workspace_of``), never a request field: a call outside a
workspace, or a ``workspace_id`` that names another one, is
``INVALID_REQUEST``. A spec's fields are checked as a Nexus request's are
(``spec_from_input``). ``direct_mode`` reads the same workspace: whether its
organisation allows direct mode on enrolled machines.

**Terminal takeover.** ``take_over`` and ``give_back`` call the service.
``attach_terminal`` attaches one tab (``AgentSessions.attach_terminal``, as
the caller: ``TakeOver`` on the session) and bridges it to app.v1 frames
(``TerminalBridge``): the engine holds the TUI's output on a stream inbox of
its own connection, which the caller pulls; it pulls the caller's input from
the caller's stream inbox (``frames_inbox``, checked with
``is_stream_inbox``). Bytes pass through memory only: never a log line, an
error text or a span attribute.

**Logins.** ``list_logins``, ``get_login``, ``rename_login``, ``remove_login``,
``set_login_order`` and ``refresh_login_usage`` call the service's ``logins``:
the caller's own logins, metadata only. No subject adds a login or replaces
its token: no message carries a token.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import threading
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Any

import nats
from google.protobuf.message import DecodeError, Message
from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb
from naas_abi_proto.node import contract as node_contract
from naas_abi_proto.node.v1 import node_pb2
from naas_abi_sdk.app_frames import NORMAL, FrameReader, FrameSource, PeerGone
from naas_abi_sdk.messages import is_stream_inbox
from nats.micro.request import Request

from naas_abi_core import logger
from naas_abi_core.engine.call_context import current_call_context
from naas_abi_core.engine.nats_auth import TokenVerifier
from naas_abi_core.engine.nats_dispatch import DomainRPCDispatcher
from naas_abi_core.engine.nats_rpc import (
    RequestPayloadError,
    authenticate_request,
    request_payload,
    respond_protobuf,
)
from naas_abi_core.engine.nats_tracing import TracedService, add_traced_service
from naas_abi_core.engine.nats_transfer import (
    ServiceWithTransfers,
    TransferHost,
)
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.agent_session.adapters.agent_session_codec import (
    FRAME_BYTES,
    FRAME_EVENTS,
    access_request_to_pb,
    agents_stop_to_pb,
    content_to_pb,
    effective_to_pb,
    event_to_pb,
    login_to_pb,
    machine_to_pb,
    order_to_pb,
    pb_to_answer,
    pb_to_content,
    pb_to_sandbox_policy,
    pb_to_spec_input,
    pb_to_started_for,
    profile_to_pb,
    sandbox_policy_to_pb,
    session_to_pb,
    view_to_pb,
)
from naas_abi_core.services.agent_session.adapters.agent_session_nats_contract import (
    ADD_FILE,
    AUTH_HEADER,
    FOLLOW,
    OPERATIONS,
    RETRYABLE,
    SERVICE_NAME,
    SERVICE_VERSION,
    SUBJECT_PREFIX,
    TERMINAL_ENDED,
    TERMINAL_GIVE_BACK,
    TERMINAL_RESIZE,
    TERMINAL_STATUS,
    TERMINAL_TAKE_KEYBOARD,
    TRANSFER_PREFIX,
    read_terminal_control,
    terminal_control,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    AgentSessionError,
    AgentSessions,
    InvalidContentError,
    ServiceNotRunningError,
    SessionEventStream,
    SessionState,
    TerminalStatus,
    TerminalStream,
)
from naas_abi_core.services.agent_session.MachinePorts import NodeFacts
from naas_abi_core.services.agent_session.paste_files import (
    FILE_CHUNK_BYTES,
    max_file_bytes_of,
)
from naas_abi_core.services.agent_session.ProfilePorts import spec_from_input
from naas_abi_core.services.agent_session.ProfileService import workspace_of
from naas_abi_core.services.iam.guard import authorization_error_code
from naas_abi_core.services.iam.names import parse_container

__all__ = [
    "AUTH_HEADER",
    "SERVICE_NAME",
    "SERVICE_VERSION",
    "SUBJECT_PREFIX",
    "AgentSessionPrimaryAdapterNATS",
    "follow_frames",
]


# The most items one call returns: a caller pages for more.
MAX_EVENTS = 1000
MAX_SESSIONS = 500
# Follows are long: more of them than the transfer defaults, and a share for
# each caller (an actor acting for one user).
FOLLOW_MAX_SESSIONS = 256
FOLLOW_MAX_CALLER_SESSIONS = 32
# How long a follow's producer waits for an event before it looks again whether
# its reader left or the engine drains.
FOLLOW_POLL_SECONDS = 0.25
# Frames a follow's producer hands over before its reader takes them.
FOLLOW_QUEUED = 2
# How long it waits for more events to join a frame.
FOLLOW_BATCH_SECONDS = 0.01
# How long an attach waits for its frames to be set up on the NATS loop.
TERMINAL_SETUP_SECONDS = 10.0
# How long the end of a tab's output waits for the caller to take it.
TERMINAL_LINGER_SECONDS = 5.0


def _error(exc: BaseException) -> tuple[str, str, bool, int | None] | None:
    """``(code, message, retryable, status)`` of a refusal, None for a fault."""
    if isinstance(exc, AgentSessionError):
        return exc.code, str(exc), exc.code in RETRYABLE, exc.status
    code = authorization_error_code(exc)
    if code is not None:
        return code, str(exc), False, None
    return None


def _transfer_error(exc: Exception) -> tuple[str, str] | None:
    """A follow refused as a one-shot call is."""
    refused = _error(exc)
    return (refused[0], refused[1]) if refused is not None else None


def call_workspace(workspace_id: str) -> str:
    """The workspace of the call's container, which ``workspace_id`` (if set)
    must name: a session is placed in the container of its start call."""
    container = current_call_context().container
    try:
        steps = parse_container(container) if container else ()
    except ValueError:
        steps = ()
    last = steps[-1] if steps else None
    if last is None or (last.service, last.type) != ("nexus", "workspace"):
        raise InvalidContentError(
            "A session starts in a workspace: make the call in that workspace's container"
        )
    if workspace_id and workspace_id != last.value:
        raise InvalidContentError(
            "workspace_id is not the workspace of the call's container"
        )
    return last.value


def profile_workspace(workspace_id: str) -> str:
    """The workspace of the call's container (a project's is the workspace it
    sits in), which ``workspace_id`` (if set) must name."""
    workspace = workspace_of(current_call_context().container)
    if workspace is None:
        raise InvalidContentError(
            "Profiles belong to a workspace: make the call in that workspace's container"
        )
    if workspace_id and workspace_id != workspace:
        raise InvalidContentError(
            "workspace_id is not the workspace of the call's container"
        )
    return workspace


async def follow_frames(
    open_events: Callable[[], SessionEventStream],
    draining: threading.Event,
    name: str = "agent-session-follow",
) -> AsyncIterator[bytes]:
    """The ``FollowFrame`` frames of one follow of ``open_events()``: events in
    ``seq`` order, the last frame with ``end`` once the stream ended. A follow
    ends without ``end`` when the reader leaves or ``draining`` is set (the
    client opens it again, after the last ``seq`` it got, on the next engine).

    Its producer runs on a thread of its own (named ``name``), as the opener
    (its CallContext, its trace), and hands each frame to this loop
    (``call_soon_threadsafe``): the loop waits on an ``asyncio.Queue``, so an
    idle follow holds no worker of the default pool. At most ``FOLLOW_QUEUED``
    frames wait unread."""
    loop = asyncio.get_running_loop()
    frames: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    room = threading.Semaphore(FOLLOW_QUEUED)
    left = threading.Event()  # the reader closed the transfer

    def hand(kind: str, value: Any) -> None:
        try:
            loop.call_soon_threadsafe(frames.put_nowait, (kind, value))
        except RuntimeError:  # the loop is closed: nobody reads
            left.set()

    def emit(frame: bytes) -> bool:
        # Also on a drain or a stop: a loop that stopped without closing
        # this generator never sets ``left``.
        while not (left.is_set() or draining.is_set()):
            if room.acquire(timeout=FOLLOW_POLL_SECONDS):
                hand("frame", frame)
                return True
        return False

    def run() -> None:
        try:
            _produce_follow(open_events, left, draining, emit)
        except BaseException as exc:  # noqa: BLE001 - delivered to the reader
            hand("error", exc)
            return
        hand("end", None)

    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(run,), name=name, daemon=True).start()
    try:
        while True:
            kind, value = await frames.get()
            if kind == "frame":
                room.release()
                yield value
            elif kind == "error":
                raise value
            else:
                return
    finally:
        left.set()


def _produce_follow(
    open_events: Callable[[], SessionEventStream],
    left: threading.Event,
    draining: threading.Event,
    emit: Callable[[bytes], bool],
) -> None:
    """On the follow's own thread, as its opener: frames until the stream ends
    (the last one with ``end``), the reader leaves or the engine drains."""
    with open_events() as events:
        while not (left.is_set() or draining.is_set()):
            event = events.read(timeout=FOLLOW_POLL_SECONDS)
            if event is None:
                if events.ended:
                    emit(pb.FollowFrame(end=True).SerializeToString())
                    return
                continue
            frame = pb.FollowFrame(events=[event_to_pb(event)])
            size = frame.ByteSize()
            while len(frame.events) < FRAME_EVENTS and size < FRAME_BYTES:
                more = events.read(timeout=FOLLOW_BATCH_SECONDS)
                if more is None:
                    break
                frame.events.append(event_to_pb(more))
                size += frame.events[-1].ByteSize()
            frame.end = events.ended
            if not emit(frame.SerializeToString()) or frame.end:
                return


def _size(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class TerminalBridge:
    """One terminal tab over NATS, on the NATS loop: the tab's output goes to
    ``source`` (the caller pulls it), the caller's frames (``reader``) go to
    the tab. Binary frames are terminal bytes; text frames are control
    messages (``agent_session_nats_contract``). It ends when the tab ends
    (after its ``ended`` message and the close), when the caller closes its
    direction or is gone, or at ``stop``; then it detaches the tab."""

    def __init__(
        self, tab: TerminalStream, source: FrameSource, reader: FrameReader
    ) -> None:
        self._tab = tab
        self._source = source
        self._reader = reader

    async def run(self) -> None:
        output = asyncio.create_task(self._output())
        incoming = asyncio.create_task(self._input())
        gone = asyncio.create_task(self._source.gone.wait())
        tasks = {output, incoming, gone}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            ended = (
                output.done()
                and not output.cancelled()
                and output.exception() is None
                and output.result()
            )
            if ended:
                # The tab ended: let the caller take the end and the close.
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(
                        self._source.settled(), TERMINAL_LINGER_SECONDS
                    )
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._tab.close()
            await self._reader.stop()
            await self._source.stop()

    async def _output(self) -> bool:
        """The tab's messages to the caller. True once the end is sent."""
        try:
            while True:
                message = await self._tab.areceive()
                if isinstance(message, bytes):
                    await self._source.send(message)
                elif isinstance(message, TerminalStatus):
                    await self._source.send(
                        terminal_control(
                            TERMINAL_STATUS,
                            state=message.state,
                            writer=message.writer,
                            holder=message.holder,
                        ),
                        text=True,
                    )
                elif message is not None:  # TerminalEnded: the last one
                    await self._source.send(
                        terminal_control(TERMINAL_ENDED, reason=message.reason),
                        text=True,
                    )
                    self._source.send_close(NORMAL, message.reason)
                    return True
        except PeerGone:
            return False

    async def _input(self) -> None:
        """The caller's frames to the tab, until it closes its direction."""
        while True:
            received = await self._reader.receive()
            if received.closed:
                return
            if not received.text:
                # Dropped when this tab is not the writer, or the input is full.
                with contextlib.suppress(InvalidContentError):
                    self._tab.send(received.data)
                continue
            control = read_terminal_control(received.data)
            if control is None:
                continue  # not a control message: ignored
            kind = control["type"]
            if kind == TERMINAL_RESIZE:
                cols, rows = _size(control.get("cols")), _size(control.get("rows"))
                if cols is not None and rows is not None:
                    with contextlib.suppress(InvalidContentError):
                        self._tab.resize(cols, rows)
            elif kind == TERMINAL_TAKE_KEYBOARD:
                self._tab.take_keyboard()
            elif kind == TERMINAL_GIVE_BACK:
                try:
                    # The caller's give_back (checked again): it waits.
                    await asyncio.to_thread(self._tab.give_back)
                except Exception as exc:  # noqa: BLE001 - the tab gets the end
                    logger.debug(
                        f"AgentSessionPrimaryAdapterNATS: give back refused: "
                        f"{type(exc).__name__}"
                    )


class AgentSessionPrimaryAdapterNATS(ServiceWithTransfers):
    """Serves ``AgentSessions`` (the serving engine's ``AgentSessionService``)."""

    def __init__(self, sessions: AgentSessions, verifier: TokenVerifier) -> None:
        self._sessions = sessions
        self._verifier = verifier
        self._dispatch = DomainRPCDispatcher(SERVICE_NAME)
        self._service: TracedService | None = None
        # Set when the engine drains or stops: every follow ends.
        self._draining = threading.Event()
        self._transfer = TransferHost(
            TRANSFER_PREFIX,
            verifier,
            self._transfer_frames,
            operations=(FOLLOW, ADD_FILE),
            uploads=(ADD_FILE,),
            checked=(FOLLOW,),
            authorize=self._authorize_transfer,
            chunk_bytes=1024 * 1024,
            max_sessions=FOLLOW_MAX_SESSIONS,
            max_caller_sessions=FOLLOW_MAX_CALLER_SESSIONS,
            max_upload_bytes=max_file_bytes_of(sessions),
            error_mapper=_transfer_error,
        )
        self._calls: dict[str, tuple[Any, Any, Callable[[Any], Any]]] = {
            "start": (pb.StartRequest, pb.StartResponse, self._start),
            "prompt": (pb.PromptRequest, pb.PromptResponse, self._prompt),
            "answer": (pb.AnswerRequest, pb.AnswerResponse, self._answer),
            "cancel": (pb.CancelRequest, pb.CancelResponse, self._cancel),
            "stop": (pb.StopRequest, pb.StopResponse, self._stop),
            "resume": (pb.ResumeRequest, pb.ResumeResponse, self._resume),
            "close": (pb.CloseRequest, pb.CloseResponse, self._close),
            "list": (pb.ListRequest, pb.ListResponse, self._list),
            "list_all": (pb.ListAllRequest, pb.ListAllResponse, self._list_all),
            "list_live": (pb.ListLiveRequest, pb.ListLiveResponse, self._list_live),
            "stop_all_agents": (
                pb.StopAllAgentsRequest,
                pb.StopAllAgentsResponse,
                self._stop_all_agents,
            ),
            "allow_agents_again": (
                pb.AllowAgentsAgainRequest,
                pb.AllowAgentsAgainResponse,
                self._allow_agents_again,
            ),
            "agents_stop": (
                pb.AgentsStopRequest,
                pb.AgentsStopResponse,
                self._agents_stop,
            ),
            "get": (pb.GetRequest, pb.GetResponse, self._get),
            "events": (pb.EventsRequest, pb.EventsResponse, self._events),
            "create_enrol_code": (
                pb.CreateEnrolCodeRequest,
                pb.CreateEnrolCodeResponse,
                self._create_enrol_code,
            ),
            "enrol_machine": (
                pb.EnrolMachineRequest,
                pb.EnrolMachineResponse,
                self._enrol_machine,
            ),
            "list_machines": (
                pb.ListMachinesRequest,
                pb.ListMachinesResponse,
                self._list_machines,
            ),
            "list_all_machines": (
                pb.ListAllMachinesRequest,
                pb.ListAllMachinesResponse,
                self._list_all_machines,
            ),
            "get_machine": (
                pb.GetMachineRequest,
                pb.GetMachineResponse,
                self._get_machine,
            ),
            "remove_machine": (
                pb.RemoveMachineRequest,
                pb.RemoveMachineResponse,
                self._remove_machine,
            ),
            "list_profiles": (
                pb.ListProfilesRequest,
                pb.ListProfilesResponse,
                self._list_profiles,
            ),
            "direct_mode": (
                pb.DirectModeRequest,
                pb.DirectModeResponse,
                self._direct_mode,
            ),
            "get_profile": (
                pb.GetProfileRequest,
                pb.GetProfileResponse,
                self._get_profile,
            ),
            "create_profile": (
                pb.CreateProfileRequest,
                pb.CreateProfileResponse,
                self._create_profile,
            ),
            "update_profile": (
                pb.UpdateProfileRequest,
                pb.UpdateProfileResponse,
                self._update_profile,
            ),
            "delete_profile": (
                pb.DeleteProfileRequest,
                pb.DeleteProfileResponse,
                self._delete_profile,
            ),
            "take_over": (pb.TakeOverRequest, pb.TakeOverResponse, self._take_over),
            "give_back": (pb.GiveBackRequest, pb.GiveBackResponse, self._give_back),
            "attach_terminal": (
                pb.AttachTerminalRequest,
                pb.AttachTerminalResponse,
                self._attach_terminal,
            ),
            "get_sandbox_policy": (
                pb.GetSandboxPolicyRequest,
                pb.GetSandboxPolicyResponse,
                self._get_sandbox_policy,
            ),
            "update_sandbox_policy": (
                pb.UpdateSandboxPolicyRequest,
                pb.UpdateSandboxPolicyResponse,
                self._update_sandbox_policy,
            ),
            "effective_sandbox_policy": (
                pb.EffectiveSandboxPolicyRequest,
                pb.EffectiveSandboxPolicyResponse,
                self._effective_sandbox_policy,
            ),
            "answer_access": (
                pb.AnswerAccessRequest,
                pb.AnswerAccessResponse,
                self._answer_access,
            ),
            "list_access_requests": (
                pb.ListAccessRequestsRequest,
                pb.ListAccessRequestsResponse,
                self._list_access_requests,
            ),
            "list_logins": (
                pb.ListLoginsRequest,
                pb.ListLoginsResponse,
                self._list_logins,
            ),
            "get_login": (pb.GetLoginRequest, pb.GetLoginResponse, self._get_login),
            "rename_login": (
                pb.RenameLoginRequest,
                pb.RenameLoginResponse,
                self._rename_login,
            ),
            "remove_login": (
                pb.RemoveLoginRequest,
                pb.RemoveLoginResponse,
                self._remove_login,
            ),
            "set_login_order": (
                pb.SetLoginOrderRequest,
                pb.SetLoginOrderResponse,
                self._set_login_order,
            ),
            "refresh_login_usage": (
                pb.RefreshLoginUsageRequest,
                pb.RefreshLoginUsageResponse,
                self._refresh_login_usage,
            ),
        }
        self._heartbeats: Any = None
        self._nc: Any = None
        # The terminal tabs' frames go on the service's own connection.
        self._frames_nc: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._bridges: set[asyncio.Task] = set()
        assert set(self._calls) == set(OPERATIONS)

    async def start(self, nc: nats.NATS) -> None:
        """Register the service on ``nc`` (connected). Again: nothing."""
        if self._service is not None:
            return
        service = await add_traced_service(
            nc,
            name=SERVICE_NAME,
            version=SERVICE_VERSION,
            description="ABI kernel agent_session service, exposed over NATS RPC (v1).",
        )
        for operation in OPERATIONS:
            await service.add_endpoint(
                name=operation,
                subject=f"{SUBJECT_PREFIX}.{operation}",
                handler=partial(self._handle, operation),
            )
        self._service = service
        self._frames_nc = nc
        self._loop = asyncio.get_running_loop()
        await self._transfer.start(nc)
        machines = getattr(self._sessions, "machines", None)
        if callable(getattr(machines, "heartbeat", None)):
            self._heartbeats = await nc.subscribe(
                node_contract.HEARTBEATS, cb=self._on_heartbeat
            )
        # The machines' nodes are reached through this connection.
        attach = getattr(self._sessions, "attach_nodes", None)
        if callable(attach):
            self._nc = nc
            attach(nc, asyncio.get_running_loop())

    async def stop_accepting(self) -> None:
        """New calls and follows go to the next engine; the open follows end
        (their clients open them again there), the calls received are answered."""
        await super().stop_accepting()
        self._draining.set()

    async def stop(self) -> None:
        self._draining.set()
        self._frames_nc = None
        bridges = list(self._bridges)
        for task in bridges:
            task.cancel()
        await asyncio.gather(*bridges, return_exceptions=True)
        nc, self._nc = self._nc, None
        detach = getattr(self._sessions, "detach_nodes", None)
        if nc is not None and callable(detach):
            detach(nc)
        subscription, self._heartbeats = self._heartbeats, None
        if subscription is not None:
            try:
                await subscription.unsubscribe()
            except Exception as exc:  # noqa: BLE001 - the connection may be gone
                logger.debug(f"AgentSessionPrimaryAdapterNATS: heartbeats: {exc!r}")
        await super().stop()

    # -- node heartbeats ---------------------------------------------------------------

    async def _on_heartbeat(self, msg: Any) -> None:
        token = node_contract.token_of(msg.subject)
        if token is None:
            return
        heartbeat = node_pb2.Heartbeat()
        try:
            heartbeat.ParseFromString(msg.data)
        except DecodeError:
            logger.debug(
                f"AgentSessionPrimaryAdapterNATS: unreadable heartbeat {token}"
            )
            return
        facts = NodeFacts(
            os=heartbeat.facts.os,
            arch=heartbeat.facts.arch,
            node_version=heartbeat.facts.node_version,
            direct_allowed=heartbeat.facts.direct_allowed,
            gateway_ready=heartbeat.facts.gateway_ready,
            open_sessions=tuple(heartbeat.facts.open_sessions),
        )
        try:
            await asyncio.to_thread(self._sessions.machines.heartbeat, token, facts)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - a heartbeat never stops the service
            logger.opt(exception=True).warning(
                "AgentSessionPrimaryAdapterNATS: a heartbeat could not be recorded"
            )

    # -- request and reply -------------------------------------------------------------

    async def _handle(self, operation: str, request: Request) -> None:
        request_cls, response_cls, call = self._calls[operation]
        caller = await authenticate_request(request, self._verifier, response_cls)
        if caller is None:
            return
        parsed = request_cls()
        try:
            parsed.ParseFromString(await request_payload(request))
        except RequestPayloadError as exc:
            await self._refuse(request, response_cls, exc.code, exc.message)
            return
        except DecodeError:
            await self._refuse(
                request, response_cls, "INVALID_ARGUMENT", "invalid protobuf request"
            )
            return
        try:
            # Sync service calls on the domain's workers, as the verified caller.
            response = await self._dispatch.call(call, parsed, caller)
        except Exception as exc:  # noqa: BLE001 - a handler never crashes the service
            refused = _error(exc)
            if refused is None:
                logger.opt(exception=True).error(
                    f"AgentSessionPrimaryAdapterNATS: unexpected error on {request.subject!r}"
                )
                refused = ("INTERNAL", "internal error", True, None)
            code, message, retryable, status = refused
            await self._refuse(
                request, response_cls, code, message, retryable=retryable, status=status
            )
            return
        await respond_protobuf(request, response, response_cls)

    @staticmethod
    async def _refuse(
        request: Request,
        response_cls: Callable[..., Message],
        code: str,
        message: str,
        *,
        retryable: bool = False,
        status: int | None = None,
    ) -> None:
        error = common_pb2.CallError(code=code, message=message, retryable=retryable)
        if status is not None:
            error.status = status
        await respond_protobuf(request, response_cls(error=error), response_cls)

    # -- the operations (worker threads, the caller's CallContext) ---------------------

    def _start(self, req: pb.StartRequest) -> pb.StartResponse:
        workspace_id = call_workspace(req.workspace_id)
        session = self._sessions.start(
            workspace_id=workspace_id,
            profile_id=req.profile_id,
            title=req.title if req.HasField("title") else None,
            prompt=pb_to_content(req.prompt) or None,
            machine_id=req.machine_id if req.HasField("machine_id") else None,
            direct=req.direct,
            repository=req.repository if req.HasField("repository") else None,
            branch=req.branch if req.HasField("branch") else None,
            credential=req.credential if req.HasField("credential") else None,
            cut_from=tuple(req.cut_from),
            effort=req.effort if req.HasField("effort") else None,
            started_for=pb_to_started_for(req.started_for)
            if req.HasField("started_for")
            else None,
        )
        return pb.StartResponse(session=session_to_pb(session))

    def _prompt(self, req: pb.PromptRequest) -> pb.PromptResponse:
        turn_id = self._sessions.prompt(req.session_id, pb_to_content(req.content))
        return pb.PromptResponse(turn_id=turn_id)

    def _answer(self, req: pb.AnswerRequest) -> pb.AnswerResponse:
        try:
            answer = pb_to_answer(req)
        except ValueError as exc:  # content that is not a JSON object
            raise InvalidContentError(f"Invalid answer content: {exc}") from None
        self._sessions.answer(req.session_id, req.request_id, answer)
        return pb.AnswerResponse()

    def _cancel(self, req: pb.CancelRequest) -> pb.CancelResponse:
        return pb.CancelResponse(cancelled=self._sessions.cancel(req.session_id))

    def _stop(self, req: pb.StopRequest) -> pb.StopResponse:
        return pb.StopResponse(
            session=session_to_pb(self._sessions.stop(req.session_id))
        )

    def _resume(self, req: pb.ResumeRequest) -> pb.ResumeResponse:
        credential = req.credential if req.HasField("credential") else None
        state = self._sessions.resume(
            req.session_id,
            credential=credential,
            effort=req.effort if req.HasField("effort") else None,
        )
        return pb.ResumeResponse(state=state.value)

    def _close(self, req: pb.CloseRequest) -> pb.CloseResponse:
        return pb.CloseResponse(
            session=session_to_pb(self._sessions.close(req.session_id))
        )

    @staticmethod
    def _filter(message: pb.SessionFilter) -> dict[str, Any]:
        try:
            state = SessionState(message.state) if message.HasField("state") else None
        except ValueError:
            raise InvalidContentError(f"Unknown state {message.state!r}") from None
        return {
            "workspace_id": message.workspace_id
            if message.HasField("workspace_id")
            else None,
            "state": state,
            "repository": message.repository
            if message.HasField("repository")
            else None,
            "branch": message.branch if message.HasField("branch") else None,
            "cursor": message.cursor if message.HasField("cursor") else None,
            "limit": max(1, min(message.limit or 50, MAX_SESSIONS)),
        }

    def _list(self, req: pb.ListRequest) -> pb.ListResponse:
        page = self._sessions.list(**self._filter(req.filter))
        return pb.ListResponse(
            items=[session_to_pb(s) for s in page.items], cursor=page.cursor
        )

    def _list_all(self, req: pb.ListAllRequest) -> pb.ListAllResponse:
        page = self._sessions.list_all(**self._filter(req.filter))
        return pb.ListAllResponse(
            items=[session_to_pb(s) for s in page.items], cursor=page.cursor
        )

    def _list_live(self, req: pb.ListLiveRequest) -> pb.ListLiveResponse:
        live = self._sessions.list_live(workspace_id=req.workspace_id)
        return pb.ListLiveResponse(items=[session_to_pb(s) for s in live])

    def _stop_all_agents(
        self, req: pb.StopAllAgentsRequest
    ) -> pb.StopAllAgentsResponse:
        stop = self._sessions.stop_all_agents(req.reason)
        return pb.StopAllAgentsResponse(stop=agents_stop_to_pb(stop))

    def _allow_agents_again(
        self, req: pb.AllowAgentsAgainRequest
    ) -> pb.AllowAgentsAgainResponse:
        stop = self._sessions.allow_agents_again(req.reason)
        return pb.AllowAgentsAgainResponse(stop=agents_stop_to_pb(stop))

    def _agents_stop(self, req: pb.AgentsStopRequest) -> pb.AgentsStopResponse:
        return pb.AgentsStopResponse(
            stop=agents_stop_to_pb(self._sessions.agents_stop())
        )

    def _get(self, req: pb.GetRequest) -> pb.GetResponse:
        return pb.GetResponse(session=session_to_pb(self._sessions.get(req.session_id)))

    def _events(self, req: pb.EventsRequest) -> pb.EventsResponse:
        events = self._sessions.events(
            req.session_id,
            after_seq=max(0, req.after_seq),
            limit=max(1, min(req.limit or 100, MAX_EVENTS)),
        )
        return pb.EventsResponse(events=[event_to_pb(e) for e in events])

    # -- follow ------------------------------------------------------------------------

    def _authorize_transfer(self, operation: str, metadata: bytes) -> None:
        """At ``open``, as the caller: ``ReadEvents`` on the session for a
        follow; for an upload, all that ``add_file`` checks before a byte."""
        if operation == ADD_FILE:
            upload = pb.AddFile.FromString(metadata)
            self._sessions.authorize_add_file(upload.session_id, upload.size)
            return
        request = pb.Follow.FromString(metadata)
        self._sessions.events(request.session_id, after_seq=0, limit=1)

    def _transfer_frames(
        self, operation: str, metadata: bytes, source: Any
    ) -> AsyncIterator[bytes]:
        if operation == ADD_FILE:
            return self._add_file(pb.AddFile.FromString(metadata), source)
        return self._follow(pb.Follow.FromString(metadata))

    async def _add_file(self, request: pb.AddFile, source: Any) -> AsyncIterator[bytes]:
        """Give the spooled upload to ``add_file`` in pieces; one frame back:
        the ``resource_link`` block."""
        size = os.fstat(source.fileno()).st_size if source is not None else 0
        if size != request.size:
            raise InvalidContentError(
                f"The upload has {size} bytes, not the {request.size} its open named"
            )
        pieces = (
            iter(partial(source.read, FILE_CHUNK_BYTES), b"")
            if source is not None
            else iter(())
        )
        # As the transfer's opener: asyncio.to_thread copies its CallContext.
        link = await asyncio.to_thread(
            partial(
                self._sessions.add_file,
                request.session_id,
                name=request.name,
                content_type=request.content_type or None,
                data=pieces,
                size=request.size,
            )
        )
        yield content_to_pb([link])[0].SerializeToString()

    def _follow(self, request: pb.Follow) -> AsyncIterator[bytes]:
        """The frames of one follow (``follow_frames``), as its opener."""
        return follow_frames(
            lambda: self._sessions.stream(
                request.session_id, after_seq=max(0, request.after_seq)
            ),
            self._draining,
        )

    # -- own logins (metadata only: no message carries a token) ---------------------

    def _list_logins(self, req: pb.ListLoginsRequest) -> pb.ListLoginsResponse:
        found = self._sessions.logins.list_logins(
            kind=req.kind if req.HasField("kind") else None
        )
        return pb.ListLoginsResponse(
            logins=[login_to_pb(x) for x in found.logins],
            orders=[order_to_pb(k, e) for k, e in found.orders.items()],
        )

    def _get_login(self, req: pb.GetLoginRequest) -> pb.GetLoginResponse:
        return pb.GetLoginResponse(
            login=login_to_pb(self._sessions.logins.get_login(req.login_id))
        )

    def _rename_login(self, req: pb.RenameLoginRequest) -> pb.RenameLoginResponse:
        login = self._sessions.logins.rename_login(req.login_id, req.name)
        return pb.RenameLoginResponse(login=login_to_pb(login))

    def _remove_login(self, req: pb.RemoveLoginRequest) -> pb.RemoveLoginResponse:
        self._sessions.logins.remove_login(req.login_id)
        return pb.RemoveLoginResponse()

    def _set_login_order(
        self, req: pb.SetLoginOrderRequest
    ) -> pb.SetLoginOrderResponse:
        order = self._sessions.logins.set_order(req.kind, list(req.entries))
        return pb.SetLoginOrderResponse(order=order_to_pb(order.kind, order.entries))

    def _refresh_login_usage(
        self, req: pb.RefreshLoginUsageRequest
    ) -> pb.RefreshLoginUsageResponse:
        login = self._sessions.logins.refresh_usage(req.login_id)
        return pb.RefreshLoginUsageResponse(login=login_to_pb(login))

    # -- machines ------------------------------------------------------------------

    def _create_enrol_code(
        self, req: pb.CreateEnrolCodeRequest
    ) -> pb.CreateEnrolCodeResponse:
        code = self._sessions.machines.create_enrol_code()
        response = pb.CreateEnrolCodeResponse(code=code.code)
        response.expires_at.FromDatetime(code.expires_at)
        return response

    def _enrol_machine(self, req: pb.EnrolMachineRequest) -> pb.EnrolMachineResponse:
        enrolment = self._sessions.machines.enrol(
            req.code,
            name=req.name,
            os=req.os,
            arch=req.arch,
            node_version=req.node_version,
        )
        return pb.EnrolMachineResponse(
            key=enrolment.key,
            key_id=enrolment.key_id,
            machine=machine_to_pb(enrolment.machine),
        )

    @staticmethod
    def _machine_page(message: Any) -> dict[str, Any]:
        return {
            "cursor": message.cursor if message.HasField("cursor") else None,
            "limit": max(1, min(message.limit or 50, MAX_SESSIONS)),
            "include_removed": message.include_removed,
        }

    def _list_machines(self, req: pb.ListMachinesRequest) -> pb.ListMachinesResponse:
        page = self._sessions.machines.list(**self._machine_page(req))
        return pb.ListMachinesResponse(
            items=[machine_to_pb(m) for m in page.items], cursor=page.cursor
        )

    def _list_all_machines(
        self, req: pb.ListAllMachinesRequest
    ) -> pb.ListAllMachinesResponse:
        page = self._sessions.machines.list_all(**self._machine_page(req))
        return pb.ListAllMachinesResponse(
            items=[machine_to_pb(m) for m in page.items], cursor=page.cursor
        )

    def _get_machine(self, req: pb.GetMachineRequest) -> pb.GetMachineResponse:
        machine = self._sessions.machines.get(req.machine_id)
        return pb.GetMachineResponse(machine=machine_to_pb(machine))

    def _remove_machine(self, req: pb.RemoveMachineRequest) -> pb.RemoveMachineResponse:
        machine = self._sessions.machines.remove(req.machine_id)
        return pb.RemoveMachineResponse(machine=machine_to_pb(machine))

    # -- profiles ------------------------------------------------------------------

    def _list_profiles(self, req: pb.ListProfilesRequest) -> pb.ListProfilesResponse:
        views = self._sessions.list_profiles(
            workspace_id=profile_workspace(req.workspace_id)
        )
        return pb.ListProfilesResponse(items=[view_to_pb(v) for v in views])

    def _direct_mode(self, req: pb.DirectModeRequest) -> pb.DirectModeResponse:
        allowed = self._sessions.direct_mode(
            workspace_id=profile_workspace(req.workspace_id)
        )
        return pb.DirectModeResponse(organisation_allows=allowed)

    def _get_profile(self, req: pb.GetProfileRequest) -> pb.GetProfileResponse:
        view = self._sessions.get_profile(
            req.profile_id,
            workspace_id=profile_workspace(req.workspace_id),
            stored=req.stored,
        )
        return pb.GetProfileResponse(profile=view_to_pb(view))

    def _create_profile(self, req: pb.CreateProfileRequest) -> pb.CreateProfileResponse:
        workspace = profile_workspace(req.workspace_id)
        profile = self._sessions.create_profile(
            req.profile_id,
            spec_from_input(pb_to_spec_input(req.spec)),
            workspace_id=workspace,
        )
        return pb.CreateProfileResponse(profile=profile_to_pb(profile))

    def _update_profile(self, req: pb.UpdateProfileRequest) -> pb.UpdateProfileResponse:
        workspace = profile_workspace(req.workspace_id)
        profile = self._sessions.update_profile(
            req.profile_id,
            spec_from_input(pb_to_spec_input(req.spec)),
            workspace_id=workspace,
            version=req.version if req.HasField("version") else None,
        )
        return pb.UpdateProfileResponse(profile=profile_to_pb(profile))

    def _delete_profile(self, req: pb.DeleteProfileRequest) -> pb.DeleteProfileResponse:
        self._sessions.delete_profile(
            req.profile_id,
            workspace_id=profile_workspace(req.workspace_id),
            version=req.version if req.HasField("version") else None,
        )
        return pb.DeleteProfileResponse()

    # -- terminal takeover ---------------------------------------------------------

    def _take_over(self, req: pb.TakeOverRequest) -> pb.TakeOverResponse:
        session = self._sessions.take_over(req.session_id, cancel_turn=req.cancel_turn)
        return pb.TakeOverResponse(session=session_to_pb(session))

    def _give_back(self, req: pb.GiveBackRequest) -> pb.GiveBackResponse:
        return pb.GiveBackResponse(
            session=session_to_pb(self._sessions.give_back(req.session_id))
        )

    def _attach_terminal(
        self, req: pb.AttachTerminalRequest
    ) -> pb.AttachTerminalResponse:
        """As the caller: attach a tab, then bridge it on the NATS loop."""
        if not is_stream_inbox(req.frames_inbox):
            raise InvalidContentError("frames_inbox must be a stream inbox")
        loop, nc = self._loop, self._frames_nc
        if loop is None or nc is None:
            raise ServiceNotRunningError("This engine does not serve terminals")
        tab = self._sessions.attach_terminal(
            req.session_id, cols=req.cols, rows=req.rows
        )
        try:
            inbox = asyncio.run_coroutine_threadsafe(
                self._bridge(nc, tab, req.frames_inbox), loop
            ).result(TERMINAL_SETUP_SECONDS)
        except BaseException:
            tab.close()
            raise
        return pb.AttachTerminalResponse(frames_inbox=inbox, tab_id=tab.id)

    async def _bridge(self, nc: Any, tab: TerminalStream, inbox: str) -> str:
        source = FrameSource(nc)
        await source.start()
        reader = FrameReader(nc, inbox, max_message_bytes=TERMINAL_MESSAGE_BYTES)
        reader.start()
        task = asyncio.create_task(TerminalBridge(tab, source, reader).run())
        self._bridges.add(task)
        task.add_done_callback(self._bridges.discard)
        return source.inbox

    # -- sandbox policies -------------------------------------------------------------
    # The container is the call's (context.container): the service refuses a
    # ``container`` that names another one.

    def _get_sandbox_policy(
        self, req: pb.GetSandboxPolicyRequest
    ) -> pb.GetSandboxPolicyResponse:
        document = self._sessions.get_sandbox_policy(container=req.container or None)
        return pb.GetSandboxPolicyResponse(policy=sandbox_policy_to_pb(document))

    def _update_sandbox_policy(
        self, req: pb.UpdateSandboxPolicyRequest
    ) -> pb.UpdateSandboxPolicyResponse:
        update = self._sessions.update_sandbox_policy(
            pb_to_sandbox_policy(req.policy),
            container=req.container or None,
            if_version=req.if_version if req.HasField("if_version") else None,
        )
        return pb.UpdateSandboxPolicyResponse(
            policy=sandbox_policy_to_pb(update.document),
            sandboxes_updated=update.updated,
            sandboxes_failed=update.failed,
            sandboxes_pending=update.pending,
        )

    def _effective_sandbox_policy(
        self, req: pb.EffectiveSandboxPolicyRequest
    ) -> pb.EffectiveSandboxPolicyResponse:
        effective = self._sessions.effective_sandbox_policy(
            container=req.container or None
        )
        return pb.EffectiveSandboxPolicyResponse(effective=effective_to_pb(effective))

    # -- access requests -------------------------------------------------------------

    def _answer_access(self, req: pb.AnswerAccessRequest) -> pb.AnswerAccessResponse:
        request = self._sessions.answer_access(
            req.session_id,
            req.request_id,
            approve=req.approve,
            scope=req.scope or "sandbox",
        )
        return pb.AnswerAccessResponse(request=access_request_to_pb(request))

    def _list_access_requests(
        self, req: pb.ListAccessRequestsRequest
    ) -> pb.ListAccessRequestsResponse:
        page = self._sessions.list_access_requests(
            container=req.container or None,
            state=req.state if req.HasField("state") else None,
            cursor=req.cursor if req.HasField("cursor") else None,
            limit=req.limit or 50,
        )
        response = pb.ListAccessRequestsResponse(
            items=[access_request_to_pb(r) for r in page.items]
        )
        if page.cursor:
            response.cursor = page.cursor
        return response
