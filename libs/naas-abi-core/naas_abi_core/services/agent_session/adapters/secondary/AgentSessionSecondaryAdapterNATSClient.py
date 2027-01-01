"""NATS client of ``agent_session``: ``AgentSessions`` on a remote serving
engine (``AgentSessionPrimaryAdapterNATS``).

A client engine's ``services.agent_session``. Each operation is one request
and reply (on a private ``nats_rpc.NatsRPCClient``), made for the current
call's user; the service's refusals come back as the same exceptions
(``raise_for_error``). Calls are never replayed: a timeout can hide a
completed operation. ``close(session_id)`` closes a session;
``close_connection()`` closes the client's NATS connection (the engine does it
at shutdown). ``machines`` calls the machine operations on the same connection,
and ``logins`` the caller's own logins (metadata only: no call adds a login or
replaces its token).

``stream`` follows a session over a ``follow`` transfer stream: stored events
after ``after_seq``, then live ones (``FollowStream``). The first ``open`` is
made in the call, so a refusal (``SessionNotFoundError``...) is raised there.
A thread of the stream then reads the frames into a bounded buffer: when the
reader is slow, the thread waits, and so does the server. When the stream ends
without its last frame (the serving engine drained, a transfer expired, the
connection dropped), it opens the follow again from the last ``seq`` it got,
and drops what it got already: no gap and no duplicate.

- A transfer that the engine ends (a drain) after an event, or after
  ``HEALTHY_SECONDS`` (5), is opened again at once.
- Failures make an outage (``_Outage``): an open that fails, a transfer that
  fails, or one that ends short with no event. Each is followed by a backoff
  (0.05 s, doubled, at most 2 s). After ``reconnect_seconds`` of one outage:
  ``ServiceNotRunningError``. A transfer that gives an event, or stays up
  ``HEALTHY_SECONDS``, ends the outage: a later failure starts a new one.
- A refusal at an open, a frame or an event this client cannot read (an event
  kind it does not know), or a gap in the ``seq``: raised to the reader at
  once, after the readable events before it.
- ``next_seq`` is the seq after the last one ``read`` returned: a resume
  point that loses no buffered event.
- Close the stream after use (a context manager); ``close`` from another
  thread makes a blocked ``read`` return None. A stream that is dropped
  without ``close`` stops its thread when it is garbage collected.

``take_over`` and ``give_back`` are calls; ``attach_terminal`` returns a
``NatsTerminalStream`` (``terminal_nats_stream.py``): the tab's frames on this
client's own connection.
"""

from __future__ import annotations

import builtins
import contextvars
import queue
import threading
import time
import weakref
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager
from datetime import UTC
from typing import Any, Self

from google.protobuf.message import DecodeError
from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb
from nats.errors import NoRespondersError

from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import NatsRPCClient, NatsRPCPayloadTooLargeError
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    AccessRequest,
    AccessRequestPage,
)
from naas_abi_core.services.agent_session.adapters.agent_session_codec import (
    answer_to_pb,
    block_to_content,
    content_to_pb,
    pb_to_access_request,
    pb_to_agents_stop,
    pb_to_effective,
    pb_to_event,
    pb_to_login,
    pb_to_machine,
    pb_to_order,
    pb_to_profile,
    pb_to_sandbox_policy,
    pb_to_session,
    pb_to_view,
    sandbox_policy_to_pb,
    spec_to_pb,
    started_for_to_pb,
)
from naas_abi_core.services.agent_session.adapters.agent_session_nats_contract import (
    ADD_FILE,
    AUTH_HEADER,
    FOLLOW,
    RETRYABLE,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
    credential_errors,
    raise_for_access_error,
    raise_for_error,
    raise_for_login_error,
    raise_for_machine_error,
    raise_for_start_on_machine,
)
from naas_abi_core.services.agent_session.adapters.secondary.terminal_nats_stream import (
    NatsTerminalStream,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_CALL_SECONDS,
    AgentSessionError,
    AgentSessions,
    AgentsStop,
    Answer,
    FileTooBigError,
    FileWriteError,
    InvalidContentError,
    ServiceNotRunningError,
    Session,
    SessionEvent,
    SessionEventStream,
    SessionPage,
    SessionState,
    StartedFor,
    TerminalSize,
    TerminalStream,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    Login,
    LoginList,
    LoginOrder,
    Logins,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    EnrolCode,
    Enrolment,
    Machine,
    MachinePage,
    Machines,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    AgentProfile,
    ProfileSpec,
    ProfileView,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    EffectiveSandboxPolicy,
    SandboxPolicyDocument,
    SandboxPolicyUpdate,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)

# Events a follow holds for its reader; past it, the reading thread waits.
FOLLOW_BUFFER = 1000
FIRST_DELAY_SECONDS = 0.05
MAX_DELAY_SECONDS = 2.0
# A transfer up this long, or one that gave an event, ends an outage.
HEALTHY_SECONDS = 5.0

_END = object()

Opened = tuple[AbstractContextManager, Iterator[bytes], float]


def _final(exc: BaseException) -> bool:
    """A refusal that opening the follow again would only repeat."""
    if isinstance(exc, (ResourceNotFoundError, PermissionDeniedError)):
        return True
    return isinstance(exc, AgentSessionError) and exc.code not in RETRYABLE


class FollowUnreadableError(RuntimeError):
    """A follow frame or event this client cannot take (an event kind it does
    not know), or a gap in the ``seq``: raised to the reader, never retried."""


class _Left(Exception):
    """The reader closed the follow."""


class _AgentSessionRPC(NatsRPCClient):
    """The wire: request and reply, ``follow`` transfers, and the frames of
    terminal tabs on the client's loop (``run``, ``connection``)."""

    def run(self, coro: Any, timeout: float | None = None) -> Any:
        """Run ``coro`` on the client's loop; its result."""
        return self._run_coro(coro, timeout)

    async def connection(self) -> Any:
        """The client's NATS connection (on its loop)."""
        return await self._ensure_connection_async()

    def call(
        self,
        operation: str,
        request: Any,
        response_cls: Any,
        session_id: str | None,
        *,
        raise_error: Callable[[str, str, str | None], None] = raise_for_error,
        timeout_seconds: float | None = None,
    ) -> Any:
        """``timeout_seconds``: this call's deadline (a long operation), or
        the client's."""
        request.context.CopyFrom(self._context(timeout_seconds))
        try:
            response = self._call(
                f"{SUBJECT_PREFIX}.{operation}",
                request,
                response_cls,
                timeout_seconds=timeout_seconds,
            )
        except NoRespondersError:
            raise ServiceNotRunningError("No engine serves agent sessions") from None
        if response.HasField("error"):
            raise_error(response.error.code, response.error.message, session_id)
        return response

    def open_follow(
        self, session_id: str, after_seq: int, stop: Callable[[], bool]
    ) -> Opened:
        """One ``follow`` transfer, opened and started: its context (leaving it
        closes the transfer), its frames, and when it opened. Refusals raise."""
        stream = self._transfer_stream(
            TRANSFER_PREFIX,
            FOLLOW,
            pb.Follow(session_id=session_id, after_seq=after_seq).SerializeToString(),
            lambda error: raise_for_error(error.code, error.message, session_id),
            stop=stop,
        )
        frames = stream.__enter__()
        if frames is None:
            stream.__exit__(None, None, None)
            raise ServiceNotRunningError("No engine serves agent sessions")
        return stream, frames, time.monotonic()

    def upload_file(
        self, session_id: str, metadata: pb.AddFile, upload: Iterable[bytes]
    ) -> bytes:
        """One ``add_file`` upload: its one frame back. The upload goes over
        the session's limit: ``FileTooBigError``."""

        def refused(error: Any) -> None:
            if error.code == "PAYLOAD_TOO_LARGE":
                raise FileTooBigError(error.message)
            raise_for_error(error.code, error.message, session_id)

        try:
            with self._transfer_stream(
                TRANSFER_PREFIX,
                ADD_FILE,
                metadata.SerializeToString(),
                refused,
                upload=upload,
            ) as frames:
                if frames is None:
                    raise ServiceNotRunningError("No engine serves agent sessions")
                first = next(frames, None)
        except NatsRPCPayloadTooLargeError as exc:
            raise FileTooBigError(str(exc)) from None
        if first is None:
            raise FileWriteError(
                "The engine gave no link back: the file may be written"
            )
        return first


class AgentSessionSecondaryAdapterNATSClient(AgentSessions):
    """Calls a remote ``AgentSessionPrimaryAdapterNATS`` over NATS."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
        *,
        reconnect_seconds: float = 60.0,
    ) -> None:
        self._rpc = _AgentSessionRPC(
            nats_url, credentials, timeout_seconds, auth_header=AUTH_HEADER
        )
        self.reconnect_seconds = reconnect_seconds
        self.machines = MachinesNATSClient(self._rpc)
        self.logins = LoginsNATSClient(self._rpc)

    def close_connection(self) -> None:
        """Close this client's NATS connection (never a session)."""
        self._rpc.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close_connection()

    # -- AgentSessions -------------------------------------------------------------------

    def start(
        self,
        *,
        workspace_id: str,
        profile_id: str,
        title: str | None = None,
        prompt: str | builtins.list[dict[str, Any]] | None = None,
        machine_id: str | None = None,
        direct: bool = False,
        repository: str | None = None,
        branch: str | None = None,
        credential: str | None = None,
        cut_from: Sequence[str] = (),
        effort: str | None = None,
        started_for: StartedFor | None = None,
    ) -> Session:
        request = pb.StartRequest(
            workspace_id=workspace_id,
            profile_id=profile_id,
            prompt=content_to_pb(prompt) if prompt else [],
            direct=direct,
            cut_from=list(cut_from),
        )
        if title is not None:
            request.title = title
        if repository is not None:
            request.repository = repository
        if branch is not None:
            request.branch = branch
        if credential is not None:
            request.credential = credential
        if effort is not None:
            request.effort = effort
        if started_for is not None:
            started_for_to_pb(started_for, request.started_for)
        if machine_id:
            request.machine_id = machine_id
        # A machine or a login the caller cannot see: MachineNotFoundError,
        # LoginNotFoundError (404).
        response = self._rpc.call(
            "start",
            request,
            pb.StartResponse,
            machine_id or None,
            raise_error=credential_errors(
                credential,
                raise_for_start_on_machine if machine_id else raise_for_error,
            ),
        )
        return pb_to_session(response.session)

    def prompt(
        self, session_id: str, content: str | builtins.list[dict[str, Any]]
    ) -> str:
        request = pb.PromptRequest(
            session_id=session_id, content=content_to_pb(content)
        )
        return self._rpc.call("prompt", request, pb.PromptResponse, session_id).turn_id

    def answer(self, session_id: str, request_id: str, answer: Answer) -> None:
        request = answer_to_pb(
            answer, pb.AnswerRequest(session_id=session_id, request_id=request_id)
        )
        self._rpc.call("answer", request, pb.AnswerResponse, session_id)

    def cancel(self, session_id: str) -> bool:
        request = pb.CancelRequest(session_id=session_id)
        response = self._rpc.call("cancel", request, pb.CancelResponse, session_id)
        return response.cancelled

    def stop(self, session_id: str) -> Session:
        # Longer than the time the engine gives the turn to end.
        request = pb.StopRequest(session_id=session_id)
        response = self._rpc.call(
            "stop",
            request,
            pb.StopResponse,
            session_id,
            timeout_seconds=TERMINAL_CALL_SECONDS,
        )
        return pb_to_session(response.session)

    def resume(
        self,
        session_id: str,
        *,
        credential: str | None = None,
        effort: str | None = None,
    ) -> SessionState:
        request = pb.ResumeRequest(session_id=session_id)
        if credential is not None:
            request.credential = credential
        if effort is not None:
            request.effort = effort
        response = self._rpc.call(
            "resume",
            request,
            pb.ResumeResponse,
            session_id,
            raise_error=credential_errors(credential, raise_for_error),
        )
        return SessionState(response.state)

    def close(self, session_id: str) -> Session:
        request = pb.CloseRequest(session_id=session_id)
        response = self._rpc.call("close", request, pb.CloseResponse, session_id)
        return pb_to_session(response.session)

    def add_file(
        self,
        session_id: str,
        *,
        name: str,
        content_type: str | None,
        data: bytes | Iterable[bytes],
        size: int | None = None,
    ) -> dict[str, Any]:
        """An ``add_file`` upload. ``data`` in pieces needs its ``size``: the
        open names it, and the engine refuses it before any byte is sent."""
        if isinstance(data, (bytes, bytearray, memoryview)):
            upload: Iterable[bytes] = [bytes(data)]
            size = len(data) if size is None else size
        else:
            upload = data
            if size is None:
                raise InvalidContentError("A file sent in pieces names its size")
        metadata = pb.AddFile(
            session_id=session_id,
            name=name,
            content_type=content_type or "",
            size=size,
        )
        first = self._rpc.upload_file(session_id, metadata, upload)
        return block_to_content(pb.ContentBlock.FromString(first))

    @staticmethod
    def _filter(
        workspace_id: str | None,
        state: SessionState | None,
        repository: str | None,
        branch: str | None,
        cursor: str | None,
        limit: int,
    ) -> pb.SessionFilter:
        message = pb.SessionFilter(limit=limit)
        if workspace_id is not None:
            message.workspace_id = workspace_id
        if state is not None:
            message.state = SessionState(state).value
        if repository is not None:
            message.repository = repository
        if branch is not None:
            message.branch = branch
        if cursor is not None:
            message.cursor = cursor
        return message

    @staticmethod
    def _page(response: Any) -> SessionPage:
        return SessionPage(
            items=[pb_to_session(s) for s in response.items],
            cursor=response.cursor if response.HasField("cursor") else None,
        )

    def list(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        repository: str | None = None,
        branch: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        request = pb.ListRequest(
            filter=self._filter(workspace_id, state, repository, branch, cursor, limit)
        )
        return self._page(self._rpc.call("list", request, pb.ListResponse, None))

    def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        repository: str | None = None,
        branch: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        request = pb.ListAllRequest(
            filter=self._filter(workspace_id, state, repository, branch, cursor, limit)
        )
        response = self._rpc.call("list_all", request, pb.ListAllResponse, None)
        return self._page(response)

    def list_live(self, *, workspace_id: str) -> builtins.list[Session]:
        request = pb.ListLiveRequest(workspace_id=workspace_id)
        response = self._rpc.call("list_live", request, pb.ListLiveResponse, None)
        return [pb_to_session(item) for item in response.items]

    # -- the stop of all agents ----------------------------------------------------

    def stop_all_agents(self, reason: str = "") -> AgentsStop:
        # Longer than each agent takes to stop, as ``stop``.
        response = self._rpc.call(
            "stop_all_agents",
            pb.StopAllAgentsRequest(reason=reason),
            pb.StopAllAgentsResponse,
            None,
            timeout_seconds=TERMINAL_CALL_SECONDS,
        )
        return pb_to_agents_stop(response.stop)

    def allow_agents_again(self, reason: str = "") -> AgentsStop:
        response = self._rpc.call(
            "allow_agents_again",
            pb.AllowAgentsAgainRequest(reason=reason),
            pb.AllowAgentsAgainResponse,
            None,
        )
        return pb_to_agents_stop(response.stop)

    def agents_stop(self) -> AgentsStop:
        response = self._rpc.call(
            "agents_stop", pb.AgentsStopRequest(), pb.AgentsStopResponse, None
        )
        return pb_to_agents_stop(response.stop)

    def get(self, session_id: str) -> Session:
        request = pb.GetRequest(session_id=session_id)
        response = self._rpc.call("get", request, pb.GetResponse, session_id)
        return pb_to_session(response.session)

    def events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> builtins.list[SessionEvent]:
        request = pb.EventsRequest(
            session_id=session_id, after_seq=after_seq, limit=limit
        )
        response = self._rpc.call("events", request, pb.EventsResponse, session_id)
        return [pb_to_event(e) for e in response.events]

    def stream(self, session_id: str, *, after_seq: int = 0) -> SessionEventStream:
        return FollowStream(
            self._rpc, session_id, max(0, after_seq), self.reconnect_seconds
        )

    # -- terminal takeover ---------------------------------------------------------

    def take_over(self, session_id: str, *, cancel_turn: bool = False) -> Session:
        # Longer than the engine's own bound (``TERMINAL_TIMEOUT``).
        request = pb.TakeOverRequest(session_id=session_id, cancel_turn=cancel_turn)
        response = self._rpc.call(
            "take_over",
            request,
            pb.TakeOverResponse,
            session_id,
            timeout_seconds=TERMINAL_CALL_SECONDS,
        )
        return pb_to_session(response.session)

    def give_back(self, session_id: str) -> Session:
        request = pb.GiveBackRequest(session_id=session_id)
        response = self._rpc.call(
            "give_back",
            request,
            pb.GiveBackResponse,
            session_id,
            timeout_seconds=TERMINAL_CALL_SECONDS,
        )
        return pb_to_session(response.session)

    def attach_terminal(
        self, session_id: str, *, cols: int, rows: int
    ) -> TerminalStream:
        size = TerminalSize(cols, rows)
        return NatsTerminalStream.open(
            self._rpc, session_id, size, lambda: self.give_back(session_id)
        )

    # -- profiles ------------------------------------------------------------------

    def list_profiles(self, *, workspace_id: str) -> builtins.list[ProfileView]:
        request = pb.ListProfilesRequest(workspace_id=workspace_id)
        response = self._rpc.call(
            "list_profiles", request, pb.ListProfilesResponse, None
        )
        return [pb_to_view(v) for v in response.items]

    def direct_mode(self, *, workspace_id: str) -> bool:
        request = pb.DirectModeRequest(workspace_id=workspace_id)
        response = self._rpc.call("direct_mode", request, pb.DirectModeResponse, None)
        return bool(response.organisation_allows)

    def get_profile(
        self, profile_id: str, *, workspace_id: str, stored: bool = False
    ) -> ProfileView:
        request = pb.GetProfileRequest(
            workspace_id=workspace_id, profile_id=profile_id, stored=stored
        )
        response = self._rpc.call("get_profile", request, pb.GetProfileResponse, None)
        return pb_to_view(response.profile)

    def create_profile(
        self, profile_id: str, spec: ProfileSpec, *, workspace_id: str
    ) -> AgentProfile:
        request = pb.CreateProfileRequest(
            workspace_id=workspace_id, profile_id=profile_id, spec=spec_to_pb(spec)
        )
        response = self._rpc.call(
            "create_profile", request, pb.CreateProfileResponse, None
        )
        return pb_to_profile(response.profile)

    def update_profile(
        self,
        profile_id: str,
        spec: ProfileSpec,
        *,
        workspace_id: str,
        version: int | None = None,
    ) -> AgentProfile:
        request = pb.UpdateProfileRequest(
            workspace_id=workspace_id, profile_id=profile_id, spec=spec_to_pb(spec)
        )
        if version is not None:
            request.version = version
        response = self._rpc.call(
            "update_profile", request, pb.UpdateProfileResponse, None
        )
        return pb_to_profile(response.profile)

    def delete_profile(
        self, profile_id: str, *, workspace_id: str, version: int | None = None
    ) -> None:
        request = pb.DeleteProfileRequest(
            workspace_id=workspace_id, profile_id=profile_id
        )
        if version is not None:
            request.version = version
        self._rpc.call("delete_profile", request, pb.DeleteProfileResponse, None)

    # -- sandbox policies -----------------------------------------------------------
    # The policy of the call's container (``call_context.inside(container)``).

    def get_sandbox_policy(
        self, *, container: str | None = None
    ) -> SandboxPolicyDocument:
        request = pb.GetSandboxPolicyRequest(container=container or "")
        response = self._rpc.call(
            "get_sandbox_policy", request, pb.GetSandboxPolicyResponse, None
        )
        return pb_to_sandbox_policy(response.policy)

    def update_sandbox_policy(
        self,
        document: SandboxPolicyDocument,
        *,
        container: str | None = None,
        if_version: int | None = None,
    ) -> SandboxPolicyUpdate:
        request = pb.UpdateSandboxPolicyRequest(
            container=container or "", policy=sandbox_policy_to_pb(document)
        )
        if if_version is not None:
            request.if_version = if_version
        response = self._rpc.call(
            "update_sandbox_policy", request, pb.UpdateSandboxPolicyResponse, None
        )
        return SandboxPolicyUpdate(
            document=pb_to_sandbox_policy(response.policy),
            updated=response.sandboxes_updated,
            failed=response.sandboxes_failed,
            pending=response.sandboxes_pending,
        )

    def effective_sandbox_policy(
        self, *, container: str | None = None
    ) -> EffectiveSandboxPolicy:
        request = pb.EffectiveSandboxPolicyRequest(container=container or "")
        response = self._rpc.call(
            "effective_sandbox_policy",
            request,
            pb.EffectiveSandboxPolicyResponse,
            None,
        )
        return pb_to_effective(response.effective)

    # -- access requests ------------------------------------------------------------

    def answer_access(
        self,
        session_id: str,
        request_id: str,
        *,
        approve: bool,
        scope: str = "sandbox",
    ) -> AccessRequest:
        request = pb.AnswerAccessRequest(
            session_id=session_id,
            request_id=request_id,
            approve=approve,
            scope=scope,
        )
        response = self._rpc.call(
            "answer_access",
            request,
            pb.AnswerAccessResponse,
            request_id,
            raise_error=raise_for_access_error,
        )
        return pb_to_access_request(response.request)

    def list_access_requests(
        self,
        *,
        container: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        request = pb.ListAccessRequestsRequest(container=container or "", limit=limit)
        if state is not None:
            request.state = state
        if cursor is not None:
            request.cursor = cursor
        response = self._rpc.call(
            "list_access_requests", request, pb.ListAccessRequestsResponse, None
        )
        return AccessRequestPage(
            items=[pb_to_access_request(r) for r in response.items],
            cursor=response.cursor if response.HasField("cursor") else None,
        )


class MachinesNATSClient(Machines):
    """The machine operations of a remote serving engine."""

    def __init__(self, rpc: _AgentSessionRPC) -> None:
        self._rpc = rpc

    def _call(
        self, operation: str, request: Any, response_cls: Any, machine_id: str | None
    ) -> Any:
        return self._rpc.call(
            operation,
            request,
            response_cls,
            machine_id,
            raise_error=raise_for_machine_error,
        )

    def create_enrol_code(self) -> EnrolCode:
        response = self._call(
            "create_enrol_code",
            pb.CreateEnrolCodeRequest(),
            pb.CreateEnrolCodeResponse,
            None,
        )
        return EnrolCode(
            code=response.code, expires_at=response.expires_at.ToDatetime(tzinfo=UTC)
        )

    def enrol(
        self, code: str, *, name: str, os: str, arch: str, node_version: str
    ) -> Enrolment:
        request = pb.EnrolMachineRequest(
            code=code, name=name, os=os, arch=arch, node_version=node_version
        )
        response = self._call("enrol_machine", request, pb.EnrolMachineResponse, None)
        return Enrolment(
            key=response.key,
            key_id=response.key_id,
            machine=pb_to_machine(response.machine),
        )

    @staticmethod
    def _page(response: Any) -> MachinePage:
        return MachinePage(
            items=[pb_to_machine(m) for m in response.items],
            cursor=response.cursor if response.HasField("cursor") else None,
        )

    def list(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        include_removed: bool = False,
    ) -> MachinePage:
        request = pb.ListMachinesRequest(limit=limit, include_removed=include_removed)
        if cursor is not None:
            request.cursor = cursor
        return self._page(
            self._call("list_machines", request, pb.ListMachinesResponse, None)
        )

    def list_all(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        include_removed: bool = False,
    ) -> MachinePage:
        request = pb.ListAllMachinesRequest(
            limit=limit, include_removed=include_removed
        )
        if cursor is not None:
            request.cursor = cursor
        return self._page(
            self._call("list_all_machines", request, pb.ListAllMachinesResponse, None)
        )

    def get(self, machine_id: str) -> Machine:
        request = pb.GetMachineRequest(machine_id=machine_id)
        response = self._call("get_machine", request, pb.GetMachineResponse, machine_id)
        return pb_to_machine(response.machine)

    def remove(self, machine_id: str) -> Machine:
        request = pb.RemoveMachineRequest(machine_id=machine_id)
        response = self._call(
            "remove_machine", request, pb.RemoveMachineResponse, machine_id
        )
        return pb_to_machine(response.machine)


class LoginsNATSClient(Logins):
    """The caller's own logins on a remote serving engine: metadata only.
    Adding a login and replacing its token are in process only."""

    def __init__(self, rpc: _AgentSessionRPC) -> None:
        self._rpc = rpc

    def _call(
        self, operation: str, request: Any, response_cls: Any, login_id: str | None
    ) -> Any:
        return self._rpc.call(
            operation,
            request,
            response_cls,
            login_id,
            raise_error=raise_for_login_error,
        )

    def list_logins(self, *, kind: str | None = None) -> LoginList:
        request = pb.ListLoginsRequest()
        if kind is not None:
            request.kind = kind
        response = self._call("list_logins", request, pb.ListLoginsResponse, None)
        return LoginList(
            logins=[pb_to_login(x) for x in response.logins],
            orders={o.kind: tuple(o.entries) for o in response.orders},
        )

    def get_login(self, login_id: str) -> Login:
        request = pb.GetLoginRequest(login_id=login_id)
        response = self._call("get_login", request, pb.GetLoginResponse, login_id)
        return pb_to_login(response.login)

    def rename_login(self, login_id: str, name: str) -> Login:
        request = pb.RenameLoginRequest(login_id=login_id, name=name)
        response = self._call("rename_login", request, pb.RenameLoginResponse, login_id)
        return pb_to_login(response.login)

    def remove_login(self, login_id: str) -> None:
        request = pb.RemoveLoginRequest(login_id=login_id)
        self._call("remove_login", request, pb.RemoveLoginResponse, login_id)

    def set_order(self, kind: str, entries: builtins.list[str]) -> LoginOrder:
        request = pb.SetLoginOrderRequest(kind=kind, entries=list(entries))
        response = self._call(
            "set_login_order", request, pb.SetLoginOrderResponse, None
        )
        return pb_to_order("", response.order)

    def refresh_usage(self, login_id: str) -> Login:
        request = pb.RefreshLoginUsageRequest(login_id=login_id)
        response = self._call(
            "refresh_login_usage", request, pb.RefreshLoginUsageResponse, login_id
        )
        return pb_to_login(response.login)


class _GiveUp(Exception):
    """An outage lasted ``reconnect_seconds``."""


class _Outage:
    """The failures of one outage of a follow: the backoff, and the give-up
    timer. An outage ends when a transfer gives an event or stays up for
    ``HEALTHY_SECONDS``: a later failure starts a new one."""

    def __init__(
        self, give_up_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.give_up_seconds, self.clock = give_up_seconds, clock
        self.since: float | None = None
        self.delay = FIRST_DELAY_SECONDS

    def over(self) -> None:
        self.since, self.delay = None, FIRST_DELAY_SECONDS

    def failed(self) -> float:
        """The wait before the next try; ``_GiveUp`` after ``give_up_seconds``."""
        now = self.clock()
        if self.since is None:
            self.since = now
        if now - self.since >= self.give_up_seconds:
            raise _GiveUp()
        delay, self.delay = self.delay, min(self.delay * 2, MAX_DELAY_SECONDS)
        return delay

    def transfer_ended(self, *, got: int, up_seconds: float, failed: bool) -> float:
        """The wait before the follow opens again (0: at once). A transfer that
        failed, or ended short with no event, is a failure of the outage."""
        healthy = got > 0 or up_seconds >= HEALTHY_SECONDS
        if healthy:
            self.over()
        if failed or not healthy:
            return self.failed()
        return 0.0


def _no_engine() -> BaseException:
    return ServiceNotRunningError("No engine serves agent sessions")


class _Follower:
    """The reading thread of a ``FollowStream``. It holds no reference to its
    stream, so a stream dropped without ``close`` can be collected (its
    finalizer sets ``left``).

    By default it follows the session ``session_id`` (``follow``). Another
    stream of ``FollowFrame`` (a work run's events) gives ``opener(after_seq,
    stop)``; ``gaps``: its ``seq`` can skip; ``final(exc)``: a refusal that
    opening it again would only repeat; ``gone()``: the error raised after an
    outage of ``reconnect_seconds``."""

    def __init__(
        self,
        rpc: _AgentSessionRPC | None,
        session_id: str,
        after_seq: int,
        reconnect_seconds: float,
        *,
        opener: Callable[[int, Callable[[], bool]], Opened] | None = None,
        gaps: bool = False,
        final: Callable[[BaseException], bool] = _final,
        gone: Callable[[], BaseException] = _no_engine,
    ) -> None:
        self.rpc, self.session_id = rpc, session_id
        self.last = after_seq  # the newest seq put in the buffer
        self.items: queue.Queue[Any] = queue.Queue(maxsize=FOLLOW_BUFFER)
        self.left = threading.Event()
        self.outage = _Outage(reconnect_seconds)
        self.opener = opener
        self.gaps, self.final, self.gone = gaps, final, gone

    def open(self) -> Opened:
        if self.opener is not None:
            return self.opener(self.last, self.left.is_set)
        assert self.rpc is not None
        return self.rpc.open_follow(self.session_id, self.last, self.left.is_set)

    def put(self, item: Any) -> None:
        """Wait for room in the buffer; ``_Left`` once the reader is gone."""
        while not self.left.is_set():
            try:
                self.items.put(item, timeout=0.2)
                return
            except queue.Full:
                continue
        raise _Left()

    def run(self, opened: Opened) -> None:
        try:
            while True:
                got, failure = self.read(opened)
                if failure is None and got is None:
                    self.put(_END)  # the session's end
                    return
                wait = self.outage.transfer_ended(
                    got=got or 0,
                    up_seconds=time.monotonic() - opened[2],
                    failed=failure is not None,
                )
                if wait and self.left.wait(wait):
                    raise _Left()
                opened = self.reopen()
        except _Left:
            return
        except _GiveUp as exc:
            self.give(self.gone(), exc)
        except BaseException as exc:  # noqa: BLE001 - the reader raises it
            self.give(exc)

    def give(self, exc: BaseException, cause: BaseException | None = None) -> None:
        """Hand ``exc`` to the reader (unless it left)."""
        if cause is not None:
            exc.__cause__ = cause
        try:
            self.put(exc)
        except _Left:
            return

    def read(self, opened: Opened) -> tuple[int | None, BaseException | None]:
        """Put the transfer's new events. ``(None, None)`` at the session's
        end; ``(n, None)`` when the transfer ended first (a drain) after ``n``
        events; ``(n, error)`` when it failed. An event that cannot be read is
        raised after the events before it."""
        stream, frames, _ = opened
        got = 0
        error: BaseException | None = None
        try:
            for frame in frames:
                try:
                    message = pb.FollowFrame.FromString(frame)
                except DecodeError as exc:
                    raise FollowUnreadableError(
                        f"An unreadable follow frame: {exc}"
                    ) from exc
                for raw in message.events:
                    if raw.seq <= self.last:
                        continue  # got already, before a reopen
                    if raw.seq != self.last + 1 and not self.gaps:
                        raise FollowUnreadableError(
                            f"The follow skipped to seq {raw.seq}"
                        )
                    try:
                        event = pb_to_event(raw)
                    except ValueError as exc:
                        raise FollowUnreadableError(
                            f"An unreadable event (seq {raw.seq}): {exc}"
                        ) from exc
                    self.put(event)
                    self.last = event.seq
                    got += 1
                if message.end:
                    return None, None
            if self.left.is_set():
                raise _Left()
            return got, None
        except _Left:
            raise
        except FollowUnreadableError as exc:
            error = exc
            raise
        except Exception as exc:  # noqa: BLE001 - open it again from the last seq
            error = exc
            logger.debug(
                f"The follow of {self.session_id} failed "
                f"({type(exc).__name__}); opening it again"
            )
            return got, exc
        finally:
            try:  # the failure, if any, ends the transfer's span
                if error is None:
                    stream.__exit__(None, None, None)
                else:
                    stream.__exit__(type(error), error, error.__traceback__)
            except Exception as exc:  # noqa: BLE001 - idle expiry releases it
                logger.debug(f"Closing a follow failed: {type(exc).__name__}")

    def reopen(self) -> Opened:
        """Open the follow again after the last seq."""
        while True:
            if self.left.is_set():
                raise _Left()
            try:
                return self.open()
            except Exception as exc:
                if self.final(exc):
                    raise
                try:
                    wait = self.outage.failed()
                except _GiveUp as give_up:
                    raise give_up from exc
                if self.left.wait(wait):
                    raise _Left() from None


class FollowStream(SessionEventStream):
    """``SessionEventStream`` over ``follow`` transfers (see the module)."""

    def __init__(
        self,
        rpc: _AgentSessionRPC | None,
        session_id: str,
        after_seq: int,
        reconnect_seconds: float,
        **options: Any,
    ) -> None:
        """``options``: those of ``_Follower`` (another stream of frames)."""
        follower = _Follower(rpc, session_id, after_seq, reconnect_seconds, **options)
        opened = follower.open()  # in the call: its refusal is the caller's
        self._follower = follower
        self._read_last = after_seq  # the newest seq ``read`` returned
        self.ended = False
        # The thread runs as the caller (its user, container and trace).
        context = contextvars.copy_context()
        try:
            threading.Thread(
                target=context.run,
                args=(follower.run, opened),
                name="agent-session-follow",
                daemon=True,
            ).start()
        except BaseException:
            follower.left.set()
            opened[0].__exit__(None, None, None)  # frees the caller's slot now
            raise
        weakref.finalize(self, follower.left.set)

    @property
    def next_seq(self) -> int:
        """The next seq ``read`` returns: a resume point that loses nothing."""
        return self._read_last + 1

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        if self.ended:
            return None
        try:
            item = self._follower.items.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is _END or self.ended:
            self.close()
            return None
        if isinstance(item, BaseException):
            self.close()
            raise item
        self._read_last = item.seq
        return item

    def close(self) -> None:
        """End the stream. A ``read`` blocked in another thread returns None."""
        if self.ended:
            return
        self.ended = True
        self._follower.left.set()
        try:
            self._follower.items.put_nowait(_END)  # wakes a blocked reader
        except queue.Full:
            pass  # the buffer has items: no reader waits
