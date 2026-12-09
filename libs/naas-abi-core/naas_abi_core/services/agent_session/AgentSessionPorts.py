"""The ``agent_session`` domain: sessions, their events, errors and ports.

A *session* is one Agent Client Protocol (ACP) session of one agent profile,
owned by one person. A *turn* is one prompt and the agent's work until its stop
reason. An *event* is one stored item of a session, numbered by ``seq`` (from 1,
no gap). This module imports no adapter and no ACP code.
"""

from __future__ import annotations

import builtins
import hmac
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)

if TYPE_CHECKING:
    from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
        AccessRequest,
        AccessRequestPage,
    )
    from naas_abi_core.services.agent_session.MachinePorts import Machines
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

SCHEMA = 1  # ``_schema`` of the stored session and event documents

# ---------------------------------------------------------------------------
# States, kinds, reasons
# ---------------------------------------------------------------------------


class SessionState(StrEnum):
    STARTING = "starting"  # the agent process starts, or loads the session again
    IDLE = "idle"  # agent live, no turn
    RUNNING = "running"  # a turn runs
    WAITING = "waiting"  # a turn waits for a permission or a question
    STOPPED = "stopped"  # no live agent: idle stop, restart or crash
    CLOSED = "closed"  # read only
    FAILED = "failed"  # the start failed; read only


LIVE_STATES = frozenset(
    {
        SessionState.STARTING,
        SessionState.IDLE,
        SessionState.RUNNING,
        SessionState.WAITING,
    }
)
FINAL_STATES = frozenset({SessionState.CLOSED, SessionState.FAILED})


class EventKind(StrEnum):
    STATUS = "status"
    USER_MESSAGE = "user_message"
    TEXT = "text"
    TOOL_CALL = "tool_call"
    DIFF = "diff"
    PLAN = "plan"
    PERMISSION = "permission"
    PERMISSION_ANSWER = "permission_answer"
    QUESTION = "question"
    QUESTION_ANSWER = "question_answer"
    USAGE = "usage"
    MODE = "mode"
    TURN_START = "turn_start"
    TURN_END = "turn_end"
    ERROR = "error"
    # A connection the session's sandbox denied, and its answer (not ACP's:
    # the service writes them, see "Access requests" in AGENTS.md).
    ACCESS_REQUEST = "access_request"
    ACCESS_ANSWER = "access_answer"


class StopReason(StrEnum):
    # ACP's stop reasons
    END_TURN = "end_turn"
    MAX_TOKENS = "max_tokens"
    MAX_TURN_REQUESTS = "max_turn_requests"
    REFUSAL = "refusal"
    CANCELLED = "cancelled"
    # The service's own
    INTERRUPTED = "interrupted"
    ERROR = "error"


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AgentInfo:
    """What the agent said in its ``initialize`` answer."""

    name: str = ""
    version: str = ""
    protocol_version: int = 0
    load_session: bool = False


@dataclass(frozen=True)
class McpKeyRef:
    """The session's current MCP key, as the session records it: its IAM key
    id, the reference its ``resource`` binds (a new one at each mint), and its
    expiry. Never its value. ``previous``: the key it replaced by a rotation,
    still taken until its ``expires_at`` (a short grace: the agent may send
    the old key for some seconds), then revoked."""

    key_id: str
    ref: str
    expires_at: datetime
    previous: McpKeyRef | None = None

    def accepts(self, ref: str, now: datetime) -> McpKeyRef | None:
        """The key of ``ref`` when the session takes it at ``now``: the current
        key before its expiry, or the previous one during its grace."""
        for key in (self, self.previous):
            if (
                key is not None
                and hmac.compare_digest(key.ref, ref)
                and now < key.expires_at
            ):
                return key
        return None


@dataclass(frozen=True)
class Session:
    id: str
    owner: str  # principal id
    workspace_id: str
    profile_id: str
    state: SessionState
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime
    container: str | None = None  # IAM container of the start call
    title: str = ""
    acp_session_id: str | None = None
    agent: AgentInfo | None = None
    mode: str | None = None
    current_turn_id: str | None = None
    # (request id, kind): the open permissions and questions of the turn
    open_requests: tuple[tuple[str, str], ...] = ()
    last_seq: int = 0
    runner: str | None = None  # the engine instance that runs its agent
    version: int = 0  # the store's compare-and-set version (0: not stored)
    # The enrolled machine whose node runs its agent (None: ABI, hosted), and
    # its real mode there: direct (as the user) or not (in a sandbox). Both
    # are set at the start and never change.
    machine_id: str | None = None
    direct: bool = False
    # The profile resolved at the start: the session keeps this copy, so a
    # change of the profile never changes a live session (None: a session
    # stored before profiles were copied, resolved again at each start).
    profile: Profile | None = None
    # The MCP key of its live agent (None: no live agent, or no ABI tools).
    # The MCP route takes only this key: a key revoked or replaced fails at
    # once, also while a token bought with it is still valid.
    mcp_key: McpKeyRef | None = None
    # The sandbox of the session (``SessionSandboxes``): its environment id,
    # set at the first start. The sandbox stays while the session is
    # ``stopped`` and goes at its close or its failed start; the id stays as a
    # record. ``repository`` (``<owner>/<name>``) and ``branch`` are cloned
    # into it; both are set at the start and never change.
    environment_id: str | None = None
    repository: str | None = None
    branch: str | None = None

    def but(self, **changes: Any) -> Session:
        return replace(self, **changes)

    @property
    def open_request_ids(self) -> tuple[str, ...]:
        return tuple(request_id for request_id, _kind in self.open_requests)


@dataclass(frozen=True)
class SessionEvent:
    session_id: str
    seq: int
    at: datetime
    kind: EventKind
    data: dict[str, Any] = field(default_factory=dict)
    turn_id: str | None = None


@dataclass(frozen=True)
class SessionPage:
    items: list[Session]
    cursor: str | None = None


@dataclass(frozen=True)
class Answer:
    """The answer to an open request.

    A permission takes ``option_id`` (one of the options offered). A question
    takes ``action`` (``accept``, ``decline``, ``cancel``) and, on accept,
    ``content`` (the form's values).
    """

    option_id: str | None = None
    action: Literal["accept", "decline", "cancel"] | None = None
    content: dict[str, Any] | None = None


@dataclass(frozen=True)
class Profile:
    """How to start one agent: a profile resolved with its program
    (``ProfilePorts.resolve``). Secrets are not in a profile: ``secrets`` names
    them (environment name, provider type, secret key name), and
    ``CredentialDelivery`` gives them at the launch."""

    id: str
    command: str
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)  # non-secret values only
    cwd: str | None = None  # relative to the session's working folder
    mode: str | None = None  # session/set_mode after session/new
    placement: dict[str, str] = field(default_factory=dict)  # opaque, for the transport
    name: str = ""
    program: str = ""
    model: str | None = None  # canonical id; None: no model to check
    tools: tuple[str, ...] = ()
    prompt: str = ""
    # ``acp_meta``, ``config`` (in ``env`` already) or ``first_prompt``.
    prompt_method: str = "first_prompt"
    runs: str = "sandbox"
    # (environment name, provider type, secret key name) of each filled slot.
    secrets: tuple[tuple[str, str, str], ...] = ()
    builtin: bool = True
    version: int = 0  # the workspace profile's version at the start


@dataclass(frozen=True)
class LaunchSpec:
    """What ``AgentTransport.open`` starts: one agent process. It never holds
    a secret: no key, no token, no credential value."""

    command: str
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)  # non-secret values only
    cwd: str | None = None
    placement: dict[str, str] = field(default_factory=dict)
    owner: str = ""
    session_id: str = ""
    # The session's workspace and IAM container (a sandbox policy reads them).
    workspace_id: str = ""
    container: str | None = None
    # Run on this enrolled machine (its node), directly as the user or not.
    machine_id: str | None = None
    direct: bool = False
    # The profile's secrets as env values, from ``CredentialDelivery``: real
    # values only from the local adapter (development), placeholders from a
    # sandbox's. Only the local-process transport reads it; the machine
    # transport refuses a launch spec that holds any.
    secret_env: dict[str, str] = field(default_factory=dict, repr=False)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class NotOwnerError(PermissionDeniedError):
    """A write on a session by someone other than its owner (``PERMISSION_DENIED``:
    over NATS, a ``PermissionDeniedError``)."""


class AgentSessionError(Exception):
    """A refusal of the service, with a wire code and an HTTP status."""

    code = "AGENT_SESSION_ERROR"
    status = 500

    @classmethod
    def from_wire(cls, message: str) -> AgentSessionError:
        """The refusal as a client reads it back: its code and its message."""
        return cls(message)


class SessionNotFoundError(ResourceNotFoundError):
    """The session does not exist, or the caller cannot see it (404)."""

    code = "NOT_FOUND"
    status = 404

    def __init__(self, session_id: str = "") -> None:
        super().__init__(
            f"agent_session:session/{session_id}",
            message=f"Session {session_id} not found",
        )
        self.session_id = session_id


class TurnRunningError(AgentSessionError):
    code = "TURN_RUNNING"
    status = 409


class RequestNotOpenError(AgentSessionError):
    code = "REQUEST_NOT_OPEN"
    status = 409


class InvalidAnswerError(AgentSessionError):
    code = "INVALID_ANSWER"
    status = 422


class ResumeUnsupportedError(AgentSessionError):
    code = "RESUME_UNSUPPORTED"
    status = 409


class SessionClosedError(AgentSessionError):
    """A write to a ``closed`` or ``failed`` session."""

    code = "SESSION_CLOSED"
    status = 409


class CapacityError(AgentSessionError):
    code = "CAPACITY"
    status = 503


class ProfileNotFoundError(AgentSessionError):
    """A profile that does not exist, or that the caller cannot see (404)."""

    code = "PROFILE_NOT_FOUND"
    status = 404


class InvalidProfileError(AgentSessionError):
    """A profile field its program does not allow (a model it does not run,
    an environment key it does not let a profile set, a command, an image,
    an endpoint, a provider type)."""

    code = "INVALID_PROFILE"
    status = 422


class ProfileExistsError(AgentSessionError):
    """A workspace profile id that is taken, or that is a built-in id."""

    code = "PROFILE_EXISTS"
    status = 409


class ProfileReadOnlyError(AgentSessionError):
    """A change of a built-in profile: the engine configuration holds it."""

    code = "PROFILE_READ_ONLY"
    status = 409


class ProfileConflictError(AgentSessionError):
    """A change of a profile at another version than the caller read."""

    code = "PROFILE_CONFLICT"
    status = 409


class SandboxPolicyConflictError(AgentSessionError):
    """A change of a sandbox policy at another version than the caller read."""

    code = "SANDBOX_POLICY_CONFLICT"
    status = 409


class AccessRequestNotOpenError(AgentSessionError):
    """An answer to an access request that is answered, refused or closed
    already (its sandbox or its session ended)."""

    code = "ACCESS_REQUEST_NOT_OPEN"
    status = 409


class AccessRequestNotFoundError(ResourceNotFoundError):
    """No such access request in that session (404)."""

    code = "NOT_FOUND"
    status = 404

    def __init__(self, request_id: str = "") -> None:
        super().__init__(
            f"agent_session:access_request/{request_id}",
            message=f"Access request {request_id} not found",
        )


class ModelNotOfferedError(AgentSessionError):
    """A start with a profile whose model the workspace does not offer."""

    code = "MODEL_NOT_OFFERED"
    status = 403

    def __init__(self, model: str | None = None) -> None:
        self.model = model
        super().__init__(
            f"The model {model or '(none)'} is not offered in this workspace: "
            "ask the workspace's administrators to add it to the workspace's models"
        )

    @classmethod
    def from_wire(cls, message: str) -> AgentSessionError:
        error = cls(None)
        error.args = (message,)
        return error


class FeatureNotOfferedError(AgentSessionError):
    """A start in a workspace that does not offer agent sessions."""

    code = "FEATURE_NOT_OFFERED"
    status = 403

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or "Agent sessions are not offered in this workspace: ask the "
            "workspace's administrators"
        )


class ServiceNotRunningError(AgentSessionError):
    """The runner is not started on this engine (it does not serve)."""

    code = "UNAVAILABLE"
    status = 503


class McpKeyRefusedError(AgentSessionError):
    """A session key that does not name a live session's current key: the
    session ended, the key was replaced or revoked, or it is not the caller's.
    One message for each case."""

    code = "MCP_KEY_REFUSED"
    status = 401

    def __init__(self, message: str = "This session key is not valid") -> None:
        super().__init__(message)


class NoTurnError(AgentSessionError):
    """A question of the agent (the MCP tool ``ask``) while no turn runs."""

    code = "NO_TURN"
    status = 409


class InvalidContentError(AgentSessionError):
    """A prompt whose blocks are not text blocks and links to the session's
    own files, or a request field the service cannot take (a start whose
    workspace is not the call's)."""

    code = "INVALID_REQUEST"
    status = 422


class FileTooBigError(AgentSessionError):
    """A file over the engine's ``max_file_bytes``."""

    code = "FILE_TOO_BIG"
    status = 413


class FileWriteError(AgentSessionError):
    """The sandbox did not take a file. Its message holds no file data."""

    code = "FILE_WRITE_FAILED"
    status = 502


# The service's refusals by wire code, for the clients that read them back.
ERRORS_BY_CODE: dict[str, type[AgentSessionError]] = {
    cls.code: cls
    for cls in (
        TurnRunningError,
        RequestNotOpenError,
        InvalidAnswerError,
        ResumeUnsupportedError,
        SessionClosedError,
        CapacityError,
        ProfileNotFoundError,
        ServiceNotRunningError,
        InvalidContentError,
        InvalidProfileError,
        ProfileExistsError,
        ProfileReadOnlyError,
        ProfileConflictError,
        SandboxPolicyConflictError,
        AccessRequestNotOpenError,
        ModelNotOfferedError,
        FeatureNotOfferedError,
        McpKeyRefusedError,
        NoTurnError,
        FileTooBigError,
        FileWriteError,
    )
}


class EventWriteUnknown(TimeoutError):
    """An event write that started on the runner's loop and did not end in
    time: it may still end (the caller does not write it again)."""


class StoreConflict(Exception):
    """A compare-and-set write lost: a session at another version, or an event
    ``seq`` that is stored already or does not follow the newest one."""


class StoredSessionNotFound(KeyError):
    pass


# ---------------------------------------------------------------------------
# The primary port: what callers use, in process or over NATS
# ---------------------------------------------------------------------------


class SessionEventStream(ABC):
    """A session's events after a ``seq``: stored, then live, with no gap and
    no duplicate. It ends after the ``status`` event of ``closed`` or
    ``failed``. Close it after use (a context manager)."""

    ended: bool

    @abstractmethod
    def read(self, timeout: float | None = None) -> SessionEvent | None:
        """The next event; None after ``timeout`` seconds, or at the end."""

    @abstractmethod
    def close(self) -> None: ...

    def __iter__(self) -> Iterator[SessionEvent]:
        while not self.ended:
            event = self.read()
            if event is not None:
                yield event

    def __enter__(self):
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class AgentSessions(ABC):
    """The operations of ``AgentSessionService``. The NATS client of a client
    engine implements them too, with the same errors."""

    # Enrolled machines: their codes, enrolment, list and removal.
    machines: Machines

    @abstractmethod
    def start(
        self,
        *,
        workspace_id: str,
        profile_id: str,
        title: str | None = None,
        prompt: str | list[dict[str, Any]] | None = None,
        machine_id: str | None = None,
        direct: bool = False,
        repository: str | None = None,
        branch: str | None = None,
    ) -> Session:
        """``machine_id``: on that enrolled machine of the caller; ``direct``:
        ask to run there as the user (see ``AGENTS.md``, "Sessions on
        machines"). ``repository`` (``<owner>/<name>`` of the platform's
        forge) is cloned into the session's sandbox, on ``branch`` when given
        (checked out, or made): see ``AGENTS.md``, "Sandboxes"."""

    @abstractmethod
    def prompt(self, session_id: str, content: str | list[dict[str, Any]]) -> str: ...

    @abstractmethod
    def add_file(
        self,
        session_id: str,
        *,
        name: str,
        content_type: str | None,
        data: bytes | Iterable[bytes],
        size: int | None = None,
    ) -> dict[str, Any]:
        """Write a file into the session's sandbox, in its paste folder (see
        ``AGENTS.md``, "Files"), and give the ACP ``resource_link`` block of
        it, for a next prompt. ``data``: the bytes, or pieces of them;
        ``size``: the size the caller declares, checked before any byte is
        read (a NATS client needs it, or bytes)."""

    def authorize_add_file(self, session_id: str, size: int | None) -> None:
        """Refuse as ``add_file`` does, before any byte is read (an upload's
        open). Only the service that writes the file can say: another
        implementation refuses."""
        raise NotImplementedError("Only the serving engine checks an upload of a file")

    @abstractmethod
    def answer(self, session_id: str, request_id: str, answer: Answer) -> None: ...

    @abstractmethod
    def cancel(self, session_id: str) -> bool: ...

    @abstractmethod
    def resume(self, session_id: str) -> SessionState: ...

    @abstractmethod
    def close(self, session_id: str) -> Session: ...

    @abstractmethod
    def list(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage: ...

    @abstractmethod
    def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage: ...

    @abstractmethod
    def get(self, session_id: str) -> Session: ...

    @abstractmethod
    def events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> builtins.list[SessionEvent]: ...

    @abstractmethod
    def stream(self, session_id: str, *, after_seq: int = 0) -> SessionEventStream: ...

    # -- profiles (``ProfilePorts.py``), in the workspace of the call's container

    @abstractmethod
    def list_profiles(self, *, workspace_id: str) -> builtins.list[ProfileView]:
        """The built-in and workspace profiles the caller may list, each with
        ``usable`` and ``model_offered``."""

    @abstractmethod
    def direct_mode(self, *, workspace_id: str) -> bool:
        """Whether the organisation of the workspace allows direct mode on
        its people's enrolled machines (its sandbox policy's
        ``direct_on_machines``): what a start form shows. A start checks it
        again, with the machine's node and the start's ``direct``."""

    @abstractmethod
    def get_profile(
        self, profile_id: str, *, workspace_id: str, stored: bool = False
    ) -> ProfileView:
        """The profile a start with ``profile_id`` uses (a built-in profile
        first). ``stored``: the workspace's stored profile, also one that a
        built-in profile added later hides (what ``update_profile`` changes);
        ``PROFILE_READ_ONLY`` for a built-in profile alone."""

    @abstractmethod
    def create_profile(
        self, profile_id: str, spec: ProfileSpec, *, workspace_id: str
    ) -> AgentProfile: ...

    @abstractmethod
    def update_profile(
        self,
        profile_id: str,
        spec: ProfileSpec,
        *,
        workspace_id: str,
        version: int | None = None,
    ) -> AgentProfile:
        """Replace what the profile sets; at ``version`` (compare-and-set), or
        at the version read when None."""

    @abstractmethod
    def delete_profile(
        self, profile_id: str, *, workspace_id: str, version: int | None = None
    ) -> None: ...

    # Sandbox policies (``sandbox_policy`` package): the call's container's.

    @abstractmethod
    def get_sandbox_policy(
        self, *, container: str | None = None
    ) -> SandboxPolicyDocument:
        """The document of the call's container (version 0: none stored)."""

    @abstractmethod
    def update_sandbox_policy(
        self,
        document: SandboxPolicyDocument,
        *,
        container: str | None = None,
        if_version: int | None = None,
    ) -> SandboxPolicyUpdate:
        """Replace it: the document stored, the sandboxes updated and failed."""

    @abstractmethod
    def effective_sandbox_policy(
        self, *, container: str | None = None
    ) -> EffectiveSandboxPolicy:
        """What the sandboxes of the call's container get."""

    # Access requests (``access_requests`` package): the connections the
    # sandboxes deny.

    @abstractmethod
    def answer_access(
        self,
        session_id: str,
        request_id: str,
        *,
        approve: bool,
        scope: str = "sandbox",
    ) -> AccessRequest:
        """Approve (for the sandbox, its workspace or its project) or reject
        one access request of a session."""

    @abstractmethod
    def list_access_requests(
        self,
        *,
        container: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        """The access requests of the sandboxes of the call's container."""


# ---------------------------------------------------------------------------
# Secondary ports
# ---------------------------------------------------------------------------


class SessionStore(ABC):
    """Sessions and their events.

    * ``create_session`` is create-only; ``put_session`` replaces the session at
      ``session.version`` (compare-and-set) and returns it at its new version.
    * ``append_event`` is create-only, and its ``seq`` must be the next one:
      1 for the first, else ``n + 1`` where event ``n`` is stored. Anything else
      raises ``StoreConflict``. So a session's events are 1..n with no gap.
    * Lists are newest first (``created_at``), paged by an opaque cursor.
    """

    @abstractmethod
    def create_session(self, session: Session) -> Session: ...

    @abstractmethod
    def put_session(self, session: Session) -> Session: ...

    @abstractmethod
    def get_session(self, session_id: str) -> Session: ...

    @abstractmethod
    def list_sessions(
        self,
        *,
        owner: str | None = None,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage: ...

    @abstractmethod
    def sessions_in_states(self, states: frozenset[SessionState]) -> Iterator[Session]:
        """Every session in one of ``states`` (the runner's cleanup)."""

    @abstractmethod
    def append_event(self, event: SessionEvent) -> None: ...

    @abstractmethod
    def read_events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> list[SessionEvent]:
        """At most ``limit`` events with ``seq > after_seq``, in ``seq`` order."""

    @abstractmethod
    def event_exists(self, session_id: str, seq: int) -> bool: ...

    def newest_seq(self, session: Session) -> int:
        """The newest stored ``seq``: the session's ``last_seq``, then by key past
        it (an event stored by a writer that stopped before it moved the session)."""
        seq = session.last_seq
        while self.event_exists(session.id, seq + 1):
            seq += 1
        return seq


class AgentConnection(ABC):
    """One agent process: a duplex byte stream to its stdin and stdout (ACP
    frames are newline-delimited JSON), a short tail of its stderr, and its exit
    status."""

    @property
    @abstractmethod
    def cwd(self) -> str:
        """The working folder, as the agent sees it (``session/new``'s ``cwd``)."""

    @abstractmethod
    async def read(self) -> bytes:
        """The next bytes of stdout; ``b""`` at end of stream."""

    @abstractmethod
    async def write(self, data: bytes) -> None:
        """Bytes to stdin. Raises ``ConnectionError`` once the agent stopped."""

    @abstractmethod
    def stderr_tail(self) -> str:
        """The last few KiB of stderr, for errors."""

    @property
    @abstractmethod
    def exit_status(self) -> int | None:
        """None while the agent runs."""

    @abstractmethod
    async def wait(self) -> int:
        """Wait for the agent to stop; its exit status."""

    @abstractmethod
    async def close(self) -> None:
        """Stop the agent process and every process that it started. Can be
        done again."""

    @property
    def lost(self) -> bool:
        """True when the host of the agent was lost (an enrolled machine's
        node stopped its heartbeat): the agent did not exit by itself, and a
        turn that runs ends ``interrupted``."""
        return False


@dataclass(frozen=True)
class FileTarget:
    """The session whose paste folder a file goes to: its owner, its id, the
    launch placement of its agent (its sandbox, for a transport that starts
    agents in one), the container of its start, and the machine it runs on
    (none: ABI)."""

    owner: str
    session_id: str
    placement: dict[str, str] = field(default_factory=dict)
    container: str | None = None
    machine_id: str | None = None


class AgentTransport(ABC):
    """Starts agent processes, and puts a person's files where its agents
    read them (see ``AGENTS.md``, "The AgentTransport contract")."""

    @abstractmethod
    async def open(self, spec: LaunchSpec) -> AgentConnection: ...

    @abstractmethod
    def paste_folder(self, target: FileTarget) -> str | None:
        """The session's paste folder, as its agent sees it (an absolute
        path), or None when this transport takes no file. No I/O."""

    @abstractmethod
    async def put_file(
        self, target: FileTarget, *, name: str, chunks: AsyncIterator[bytes]
    ) -> str:
        """Write ``chunks`` to ``<paste folder>/<new file id>/<name>`` and give
        that path, as the agent sees it. ``name`` is clean already
        (``paste_files.clean_name``). The bytes go to a hidden ``.part-``
        file first, renamed at the end: a stream that stops before its end
        leaves nothing. An error that ``chunks`` raises is raised again as
        is; a write that fails is ``FileWriteError``. No live agent is
        needed."""

    @abstractmethod
    async def remove_files(self, target: FileTarget) -> None:
        """Remove the session's paste folder and every file in it. Can be
        done again."""


# The launch spec's placement keys of a session's sandbox (the runner sets
# them for a transport that starts agents in it).
PLACEMENT_ENVIRONMENT = "environment_id"
PLACEMENT_WORKDIR = "workdir"


@dataclass(frozen=True)
class SessionSandbox:
    """The sandbox of one session: its environment id and the working folder
    of its agent (the clone of the repository, else the sandbox's home)."""

    environment_id: str
    workdir: str


class SessionSandboxes(ABC):
    """One sandbox for each session (see ``AGENTS.md``, "Sandboxes").

    Each call acts for the session's owner: one that lost the right fails.

    * ``ensure``: find or make the session's sandbox, with the clone of its
      repository on its branch. Safe to repeat.
    * ``delete``: delete it (close, a failed start): by the session's
      ``environment_id``, or, when none is recorded (``ensure`` failed or was
      cancelled), the sandbox that ``ensure`` makes for it. Safe to repeat.
    * ``sweep``: delete the sandboxes that ``ensure`` made (never another
      environment) whose session ``keep`` refuses (a session that is closed,
      failed or gone). The engine that takes the lease calls it. Returns the
      session ids whose sandbox it deleted.
    """

    @abstractmethod
    def ensure(self, session: Session) -> SessionSandbox: ...

    @abstractmethod
    def delete(self, session: Session) -> None: ...

    @abstractmethod
    def sweep(self, keep: Callable[[str], bool]) -> list[str]: ...


class Subscription(ABC):
    @abstractmethod
    def close(self) -> None: ...


class LivePublisher(ABC):
    """Live fan-out of stored events, best effort: the store is the truth."""

    @abstractmethod
    def publish(self, event: SessionEvent) -> None: ...

    @abstractmethod
    def subscribe(
        self, session_id: str, callback: Callable[[SessionEvent], None]
    ) -> Subscription: ...


class WaitNotifier(ABC):
    """A permission request or a question waits for the owner ("Needs you")."""

    @abstractmethod
    def open(
        self, session: Session, request_id: str, kind: EventKind, title: str
    ) -> None: ...

    @abstractmethod
    def close(self, session: Session, request_id: str) -> None: ...


class ProfileResolver(ABC):
    """The profile seam: which agent a profile id starts in a workspace (the
    workspace of the call's container; None: the built-in profiles only)."""

    @abstractmethod
    def resolve(self, profile_id: str, workspace_id: str | None) -> Profile:
        """Raises ``ProfileNotFoundError``."""


class Clock(ABC):
    @abstractmethod
    def now(self) -> datetime: ...


IdKind = Literal["session", "turn", "request", "machine", "mcp_key"]


class Ids(ABC):
    @abstractmethod
    def new(self, kind: IdKind) -> str: ...


class SystemClock(Clock):
    def now(self) -> datetime:
        return utc_now()


class RandomIds(Ids):
    def new(self, kind: IdKind) -> str:
        return uuid.uuid4().hex
