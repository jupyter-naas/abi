"""The ``agent_session`` domain: sessions, their events, errors and ports.

A *session* is one Agent Client Protocol (ACP) session of one agent profile,
owned by one person. A *turn* is one prompt and the agent's work until its stop
reason. An *event* is one stored item of a session, numbered by ``seq`` (from 1,
no gap). This module imports no adapter and no ACP code.
"""

from __future__ import annotations

import asyncio
import builtins
import hmac
import re
import uuid
from abc import ABC, abstractmethod
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Sequence,
)
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)

if TYPE_CHECKING:
    from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
        AccessRequest,
        AccessRequestPage,
    )
    from naas_abi_core.services.agent_session.git_identity import GitIdentity
    from naas_abi_core.services.agent_session.LoginPorts import Logins
    from naas_abi_core.services.agent_session.MachinePorts import Machines
    from naas_abi_core.services.agent_session.ProfilePorts import (
        AgentProfile,
        ProfileSpec,
        ProfileView,
    )
    from naas_abi_core.services.agent_session.sandbox_files import SessionFile
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        EffectiveSandboxPolicy,
        SandboxPolicyDocument,
        SandboxPolicyUpdate,
    )

SCHEMA = 1  # ``_schema`` of the stored event, machine and login documents
# ``_schema`` of a stored session: 2 adds ``credential`` (1 is upcast: a session
# on ABI ran on the organisation's key, one on a machine on its node's).
SESSION_SCHEMA = 2
# A session's credential when it is not a login: the organisation's key, the
# secret its profile names (``LoginPorts.ORGANISATION`` is the same word).
ORGANISATION_CREDENTIAL = "organisation"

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
    # The owner holds the agent in its own terminal screen (TUI), on a PTY in
    # the same sandbox and on the same ACP session; no ACP process runs.
    TAKEN_OVER = "taken_over"


LIVE_STATES = frozenset(
    {
        SessionState.STARTING,
        SessionState.IDLE,
        SessionState.RUNNING,
        SessionState.WAITING,
        SessionState.TAKEN_OVER,
    }
)
FINAL_STATES = frozenset({SessionState.CLOSED, SessionState.FAILED})

# The ``detail`` of a ``status`` event ``stopped`` for a stop that no error
# caused: an ``error`` event before it (a prompt that the offer refused while
# the agent stayed up) is not why the agent stopped.
IDLE_STOP = "idle"
ENGINE_RESTART = "engine restart"
ENGINE_SHUTDOWN = "engine shutdown"
TAKEN_OVER_STOP = "taken over"
MACHINE_LOST = "machine offline"
ASKED_STOP = "stopped"  # ``AgentSessions.stop``
# Past the end of every usage wait: a read of all of them.
EVERY_WAIT_DAYS = 3650
ALL_STOPPED = "all agents stopped"  # ``AgentSessions.stop_all_agents``
NOT_ALLOWED_NOW = "not allowed any more"  # the periodic check said no
# The detail of the ``status`` event of an agent that did not come up, after its
# ``error`` event (not a clean stop).
START_FAILED = "start failed"
CLEAN_STOPS = frozenset(
    {
        IDLE_STOP,
        ENGINE_RESTART,
        ENGINE_SHUTDOWN,
        TAKEN_OVER_STOP,
        MACHINE_LOST,
        ASKED_STOP,
    }
)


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
    # What the agent works with changed: its program, its model, its effort
    # (``AgentSettings.told``: all the values, each time).
    AGENT_SETTINGS = "agent_settings"
    TURN_START = "turn_start"
    TURN_END = "turn_end"
    ERROR = "error"
    # A connection the session's sandbox denied, and its answer (not ACP's:
    # the service writes them, see "Access requests" in AGENTS.md).
    ACCESS_REQUEST = "access_request"
    ACCESS_ANSWER = "access_answer"
    # The owner took the agent over in its TUI, and gave it back.
    TAKEOVER = "takeover"
    GIVE_BACK = "give_back"


class GiveBackReason(StrEnum):
    """Why a terminal lease ended (the ``give_back`` event's ``reason``)."""

    BUTTON = "button"  # the owner gave it back
    TUI_EXIT = "tui_exit"  # the TUI exited by itself
    NO_BROWSER = "no_browser"  # no tab attached for ``no_browser_seconds``
    ENGINE_STOP = "engine_stop"  # an engine stop, or a crash of the engine
    CLOSE = "close"  # the session closed
    ERROR = "error"  # the TUI could not go on


class ImportResult(StrEnum):
    """What the replay import gave (the ``give_back`` event's ``import``)."""

    DONE = "done"  # the TUI's updates are events with ``source: terminal``
    SKIPPED = "skipped"  # the replay did not match the import mark
    NONE = "none"  # nothing was loaded (a close)


# What an imported event's ``source`` says.
SOURCE_TERMINAL = "terminal"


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


class ValueSource(StrEnum):
    """How sure a value of ``AgentSettings`` is, the surest first."""

    USED = "used"  # the program says that it works with it (the provider's answer)
    OPTION = "option"  # the program's own setting says it
    ASKED = "asked"  # only asked for: the program reports nothing


@dataclass(frozen=True)
class AgentValue:
    """The model, or the effort, that an agent works with: the value that was
    ``asked`` for (the profile's, or the start's), and what the program
    reports: the value that it ``used``, and the value of its ``option``.
    ``refused``: the program did not take the value asked for."""

    asked: str | None = None
    used: str | None = None
    option: str | None = None
    refused: bool = False

    @property
    def value(self) -> str | None:
        """The value that the program reports; None: it reports none."""
        return self.used or self.option

    @property
    def source(self) -> ValueSource | None:
        if self.used:
            return ValueSource.USED
        if self.option:
            return ValueSource.OPTION
        return ValueSource.ASKED if self.asked else None

    def told(self) -> dict[str, Any]:
        source = self.source
        return {
            "asked": self.asked,
            "value": self.value,
            "source": None if source is None else source.value,
            "refused": self.refused and self.value != self.asked,
        }


@dataclass(frozen=True)
class AgentSettings:
    """What a session's agent works with: its program (its name), its model
    and its effort."""

    program: str = ""
    model: AgentValue = AgentValue()
    effort: AgentValue = AgentValue()

    def told(self) -> dict[str, Any]:
        """The ``agent_settings`` event's data, which the routes give too."""
        return {
            "program": self.program,
            "model": self.model.told(),
            "effort": self.effort.told(),
        }

    def reads_as(self, other: AgentSettings | None) -> bool:
        """Whether a reader sees the same values: how sure they are may differ."""

        def shown(settings: AgentSettings) -> tuple[Any, ...]:
            values = (settings.model.told(), settings.effort.told())
            return (
                settings.program,
                *((v["asked"], v["value"], v["refused"]) for v in values),
            )

        return other is not None and shown(self) == shown(other)


@dataclass(frozen=True)
class SessionUsage:
    """What a session's agent used, as its program last said it (the ``usage``
    events): how full its context is, in tokens, and what the session cost. A
    value that the program did not give is None."""

    context_used: int | None = None
    context_size: int | None = None
    cost: float | None = None
    currency: str | None = None

    def after(self, data: dict[str, Any]) -> SessionUsage:
        """The usage after a ``usage`` event: what the event does not give stays."""
        context, cost = data.get("context"), data.get("cost")
        usage = self
        if context:
            usage = replace(
                usage,
                context_used=context.get("used"),
                context_size=context.get("size"),
            )
        if cost:
            usage = replace(
                usage, cost=cost.get("amount"), currency=cost.get("currency")
            )
        return usage


@dataclass(frozen=True)
class StartedFor:
    """The task that a session was started for, in the words of the service that
    started it: the task's number, its stage at the start and the agent of that
    stage, as people read them. A label, not checked: it grants nothing, and the
    task may be in another stage since."""

    task_id: int
    stage: str = ""
    agent: str = ""

    MAX_NAME: ClassVar[int] = 200

    def __post_init__(self) -> None:
        if self.task_id < 1 or any(
            len(name) > self.MAX_NAME for name in (self.stage, self.agent)
        ):
            raise InvalidContentError(
                "A session is started for a task's number, with a stage and an "
                f"agent of at most {self.MAX_NAME} characters"
            )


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
class TerminalLease:
    """Who holds a session's agent in its TUI (state ``taken_over``): the
    owner (``holder``), since when, the tab that has the keyboard
    (``writer``, a tab id, or None), and the last time a tab was attached
    (``browser_at``: the 10 minutes of the "no browser" rule count from it)."""

    holder: str
    since: datetime
    writer: str | None = None
    browser_at: datetime | None = None


@dataclass(frozen=True)
class ImportMark:
    """The history before a takeover, as ``session/load`` replayed it: the
    number of updates (``count``, N0) and the sha256 of the canonical JSON of
    the last one (``digest``; None when there were none). The next
    ``session/load`` imports the updates after it when update N0 has the same
    hash. ``reason`` and ``by``: how the lease ended, once it did; the
    ``give_back`` event goes with the import."""

    count: int
    digest: str | None = None
    reason: str | None = None
    by: str | None = None


@dataclass(frozen=True)
class UsageWait:
    """A session that waits for a usage limit to reset: no login of its owner
    had room. At ``until`` the runner starts it again on the first login of
    the owner's order with room, and sends ``continue_turn`` (the short prompt
    that continues the turn the limit stopped) or the user's own prompt of
    turn ``resend_turn`` (a prompt that never reached the agent); neither:
    no prompt. Never a value. ``groups``: the ids of IAM's groups that the
    owner's sign-in carried in the call whose agent met the limit. At ``until``
    nobody is signed in, and the owner's right may come from one of them. None:
    not known (a wait stored before they were kept)."""

    until: datetime
    continue_turn: bool = False
    resend_turn: str | None = None
    groups: tuple[str, ...] | None = None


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
    # The open requests whose wait another service took to its owner's inbox
    # as they opened (the work service's, ``WaitNotifier.taken``): no item of
    # this service's is open for them. Stored with the request
    # (``RequestRef.taken``): the one record of whose item the wait is.
    taken_requests: tuple[str, ...] = ()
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
    # record. ``repository`` (a ``source_control`` id: ``<owner>/<name>``, or
    # ``<forge>:<owner>/<name>`` on a named forge) and ``branch`` are cloned
    # into it, a new branch cut from the first of ``cut_from`` that the remote
    # has; all are set at the start and never change.
    environment_id: str | None = None
    repository: str | None = None
    branch: str | None = None
    cut_from: tuple[str, ...] = ()
    # The terminal lease while ``taken_over``, and the import mark from the
    # takeover until the replay import (it outlives an engine stop).
    lease: TerminalLease | None = None
    import_mark: ImportMark | None = None
    # What its agent runs on, chosen at each start of the agent: the
    # organisation's key (``organisation``) or one of its owner's own logins
    # (its id). Never a value. None: not chosen yet, or a session on an
    # enrolled machine (its node gives its credentials).
    credential: str | None = None
    # A usage limit: the session waits, then continues by itself (None: it
    # does not wait). See ``UsageWait``.
    usage_wait: UsageWait | None = None
    # The service account that started it on behalf of its owner (a work
    # agent's account: a coordinator, a thread's agent, a Master), by id; None
    # when its owner started it, or a first-party service for them.
    started_by: str | None = None
    # That account's name, as the start read it (a delegation carries it, or
    # IAM's record): a resume or a recovery decides the rule for a work
    # agent's session on it, also where IAM cannot name an id (an IAM in
    # another process, an account since deleted). None: not named at the start.
    started_by_name: str | None = None
    # The key names of the secrets its agent's launches got, each launch's
    # added (names, never a value): on a person's own login, the key of the
    # slot the login replaces is not among them. None: not recorded (a session
    # stored before, whose first launch since records every filled slot, as an
    # earlier launch may have got any of them; or launched on an enrolled
    # machine, which gets its node's). A new session starts with ().
    keys_given: tuple[str, ...] | None = None
    # When its sandbox was made, as its backend says it (``SessionSandbox.
    # created_at``), each time its agent or its terminal is up; a bring-up that
    # fails does not change it. A conversation that is lost compares it with
    # the sandbox of that bring-up: another time says that the sandbox was
    # replaced, and its files with it. None: not recorded (a session stored
    # before, one on an enrolled machine, a backend that gives no time).
    sandbox_created_at: str | None = None
    # What its agent works with, as its program last reported it (None: no
    # report yet, or a session stored before they were recorded). Read
    # ``agent_settings``, which then says what was asked for.
    settings: AgentSettings | None = None
    # The context and the cost that its program last reported (None: no report
    # yet, or a session stored before they were recorded).
    usage: SessionUsage | None = None
    # How its last turn ended (None: no turn ended yet, or a session stored
    # before it was recorded): after a turn that failed the session is ``idle``
    # or ``stopped``, as after one that worked. Kept while the next turn runs.
    last_stop_reason: StopReason | None = None
    # The task it was started for (None: started for no task, or stored before).
    started_for: StartedFor | None = None

    @property
    def agent_settings(self) -> AgentSettings | None:
        """What its agent works with: as reported, else as its profile asks.
        None: neither is known (a session stored before profiles were copied)."""
        if self.settings is not None or self.profile is None:
            return self.settings
        return asked_settings(self.profile)

    def but(self, **changes: Any) -> Session:
        return replace(self, **changes)

    def seen_by_an_administrator(self) -> Session:
        """What one who may end the session, and not read it, sees of it: whose
        it is, where, on which profile, its state and its times, and the number
        of its task (never the task's stage nor its agent)."""
        task = self.started_for
        return Session(
            id=self.id,
            owner=self.owner,
            workspace_id=self.workspace_id,
            profile_id=self.profile_id,
            state=self.state,
            created_at=self.created_at,
            updated_at=self.updated_at,
            last_activity_at=self.last_activity_at,
            container=self.container,
            machine_id=self.machine_id,
            started_for=StartedFor(task.task_id) if task is not None else None,
        )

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
    # The people's own logins the profile's program takes in place of a
    # slot's secret: (login kind, environment name, provider type, the
    # environment name of the slot it replaces). Empty: no login is used.
    logins: tuple[tuple[str, str, str, str], ...] = ()
    builtin: bool = True
    version: int = 0  # the workspace profile's version at the start
    # The command of the program's own TUI for one session, with the
    # placeholder ``{session_id}`` (the ACP session id), and what it adds to
    # the environment (its first-run settings). Empty: no takeover.
    terminal: tuple[str, ...] = ()
    terminal_env: dict[str, str] = field(default_factory=dict)
    # The ACP ``_meta`` its program takes in ``session/new`` and
    # ``session/load`` besides the prompt's: the program's ``session_meta``, with
    # its ``tools_meta`` for a profile that names a work tool group (no
    # permission request for ABI's own tools). No secret: checked at load.
    meta: dict[str, Any] = field(default_factory=dict)
    # The same, in place of ``meta``, for a session with the Work tools of its
    # own task (a work's run): ``session_meta`` with ``task_tools_meta``.
    task_meta: dict[str, Any] = field(default_factory=dict)
    # The effort to set at each start of the agent (the start's, else the
    # profile's); None: the program keeps its own default.
    effort: str | None = None
    # The profile's own effort, whatever the start chose: a resume that takes
    # the choice back returns to it.
    own_effort: str | None = None
    program_name: str = ""  # the program's name, as people read it
    # The program's own id of ``model``: a report of it is ``model``.
    model_id: str | None = None


# An effort that may be asked for: a program's own level (``high``). Its word
# for its own default is not one.
EFFORT = re.compile(r"[a-z][a-z0-9_-]{0,31}")
NO_EFFORT = "default"


def effort_ok(effort: str) -> bool:
    return bool(EFFORT.fullmatch(effort)) and effort != NO_EFFORT


def asked_settings(profile: Profile) -> AgentSettings:
    """What ``profile`` asks for, with no report of its program."""
    return AgentSettings(
        program=profile.program_name or profile.program or profile.name,
        model=AgentValue(asked=profile.model),
        effort=AgentValue(asked=profile.effort),
    )


# The placeholder of the ACP session id in a profile's ``terminal``.
TERMINAL_SESSION_ID = "{session_id}"


@dataclass(frozen=True)
class TerminalSize:
    """The size of a terminal: columns and rows."""

    cols: int
    rows: int

    MAX: ClassVar[int] = 1000

    def __post_init__(self) -> None:
        for value in (self.cols, self.rows):
            if not isinstance(value, int) or not 1 <= value <= self.MAX:
                raise InvalidContentError(
                    f"A terminal size is 1 to {self.MAX} columns and rows"
                )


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


AGENTS_STOPPED = (
    "All agents are stopped by a platform administrator: no agent starts until a "
    "platform administrator allows them again"
)
AGENTS_STOP_NOT_READ = (
    "Whether all agents are stopped could not be read: no agent starts now, try "
    "again later"
)


class ServiceNotRunningError(AgentSessionError):
    """This engine does not serve sessions now: its runner is not started, or no
    offer check is registered (yet). Nothing was done, and nobody said no: the
    same call may work later."""

    code = "UNAVAILABLE"
    status = 503


class AgentsStoppedError(ServiceNotRunningError):
    """A platform administrator stopped all agents: no agent starts, and no turn,
    until a platform administrator allows them again."""

    code = "AGENTS_STOPPED"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or AGENTS_STOPPED)


class AgentsStopNotReadError(ServiceNotRunningError):
    """Whether all agents are stopped could not be read. As ``UNAVAILABLE``,
    nobody said no; nothing starts until it is read."""

    code = "AGENTS_STOP_NOT_READ"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or AGENTS_STOP_NOT_READ)


class OfferNotReadError(ServiceNotRunningError):
    """The offer of this one workspace, or whether the caller may use the feature
    there, could not be read. As ``UNAVAILABLE``, nobody said no; a call in
    another workspace may work now."""

    code = "OFFER_NOT_READ"


class PersonNotAllowedError(AgentSessionError):
    """The session's person may not use it any more (suspended, or without the
    right): the periodic check ends its agent. ``barred``: suspended or gone, so
    no group of a sign-in could give them the right."""

    code = "PERSON_NOT_ALLOWED"
    status = 403

    def __init__(self, message: str = "", barred: bool = False) -> None:
        self.barred = barred
        super().__init__(
            message
            or "The person of this session may not use agent sessions here any "
            "more, so its agent was stopped"
        )


class NoGitIdentityError(AgentSessionError):
    """The person has no email in IAM, or no account any more: no commit can
    name them (``git_identity``)."""

    code = "NO_GIT_IDENTITY"
    status = 422


class GitIdentityNotReadError(ServiceNotRunningError):
    """IAM did not give the person's name and email, which the commits of their
    agent carry. As ``UNAVAILABLE``, nobody said no."""

    code = "GIT_IDENTITY_NOT_READ"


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


class TakenOverError(AgentSessionError):
    """A prompt to a session whose owner holds its agent in the TUI."""

    code = "TAKEN_OVER"
    status = 409


class TakeoverUnsupportedError(AgentSessionError):
    """A takeover of a session whose profile has no ``terminal``, whose agent
    cannot load its session again, or that runs on an enrolled machine."""

    code = "TAKEOVER_UNSUPPORTED"
    status = 409


class NotTakenOverError(AgentSessionError):
    """A give-back or a terminal of a session that is not ``taken_over``."""

    code = "NOT_TAKEN_OVER"
    status = 409


class TerminalTimeoutError(AgentSessionError):
    """A takeover or a give-back that the engine did not end in
    ``TERMINAL_ENGINE_SECONDS``. It goes on: read the session's state, or
    follow its events."""

    code = "TERMINAL_TIMEOUT"
    status = 504


class FileTooBigError(AgentSessionError):
    """A file over the engine's ``max_file_bytes``."""

    code = "FILE_TOO_BIG"
    status = 413


class FileWriteError(AgentSessionError):
    """The sandbox did not take a file. Its message holds no file data."""

    code = "FILE_WRITE_FAILED"
    status = 502


class FileReadError(AgentSessionError):
    """The sandbox did not give a file. Its message holds no file data."""

    code = "FILE_READ_FAILED"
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
        AgentsStoppedError,
        AgentsStopNotReadError,
        OfferNotReadError,
        PersonNotAllowedError,
        NoGitIdentityError,
        GitIdentityNotReadError,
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
        TakenOverError,
        TakeoverUnsupportedError,
        NotTakenOverError,
        TerminalTimeoutError,
        FileTooBigError,
        FileWriteError,
        FileReadError,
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


@dataclass(frozen=True)
class TerminalStatus:
    """A status message of a terminal stream: the session's state, whether
    this tab has the keyboard (``writer``), and who holds the lease."""

    state: str
    writer: bool
    holder: str


@dataclass(frozen=True)
class TerminalEnded:
    """The last message of a terminal stream: why it ended (a give-back
    reason, ``detached``, ``slow``, ``closed``)."""

    reason: str


# A terminal stream's messages: the TUI's output (bytes), a status, the end.
TerminalMessage = bytes | TerminalStatus | TerminalEnded

# The largest message of a terminal stream, both ways.
TERMINAL_MESSAGE_BYTES = 1024 * 1024
# How long the engine works on a ``take_over`` or a ``give_back`` call before
# ``TERMINAL_TIMEOUT`` (the work goes on), and how long a client waits for
# one: more, so that the engine's answer comes first. Both stop an agent and
# start a process in its sandbox (the history's replay, the TUI, the agent).
# A client waits as long for a ``stop``, which gives the turn its time to end.
TERMINAL_ENGINE_SECONDS = 90.0
TERMINAL_CALL_SECONDS = 120.0


class TerminalStream(ABC):
    """One browser tab's stream of a session's TUI (``attach_terminal``).

    It receives the TUI's output (``bytes``), ``TerminalStatus`` messages
    (at the attach, and when the writer moves) and, last, one
    ``TerminalEnded``. Only the tab that has the keyboard (the writer) sends
    input and sets the size; another tab's input is dropped. ``take_keyboard``
    makes this tab the writer. ``give_back`` gives the agent back (the
    owner's ``give_back``). ``close`` detaches this tab only. Each method is
    safe to call from any thread. Raw terminal bytes are never stored or
    logged: they live in memory only, while the TUI runs."""

    id: str
    ended: bool

    @abstractmethod
    def send(self, data: bytes) -> bool:
        """Input to the TUI. False when it was dropped: this tab is
        read-only, or the queued input is full. A message larger than
        ``TERMINAL_MESSAGE_BYTES`` is ``InvalidContentError``."""

    @abstractmethod
    def receive(self, timeout: float | None = None) -> TerminalMessage | None:
        """The next message; None after ``timeout`` seconds. After the end,
        each call gives the ``TerminalEnded`` again."""

    async def areceive(self, timeout: float | None = None) -> TerminalMessage | None:
        """``receive`` for an asyncio caller."""
        import asyncio

        return await asyncio.to_thread(self.receive, timeout)

    @abstractmethod
    def resize(self, cols: int, rows: int) -> None:
        """This tab's terminal size: the PTY's size when it is the writer."""

    @abstractmethod
    def take_keyboard(self) -> None: ...

    @abstractmethod
    def give_back(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    def __enter__(self):
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class AgentSessions(ABC):
    """The operations of ``AgentSessionService``. The NATS client of a client
    engine implements them too, with the same errors."""

    # Enrolled machines: their codes, enrolment, list and removal.
    machines: Machines
    # The caller's own logins (never a token).
    logins: Logins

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
        credential: str | None = None,
        cut_from: Sequence[str] = (),
        effort: str | None = None,
        started_for: StartedFor | None = None,
    ) -> Session:
        """``machine_id``: on that enrolled machine of the caller; ``direct``:
        ask to run there as the user (see ``AGENTS.md``, "Sessions on
        machines"). ``repository`` (a ``source_control`` id) is cloned into
        the session's sandbox, on ``branch`` when given (checked out, or made
        from the first of ``cut_from`` that the remote has): see
        ``AGENTS.md``, "Sandboxes".
        ``credential``: ``organisation`` or one of the caller's own login ids;
        None: the first entry of the caller's order that has room (see
        ``AGENTS.md``, "The credential of a session").
        ``effort``: set at each start of the agent, in place of the profile's;
        a program that refuses it starts all the same (see ``AGENTS.md``,
        "What the agent works with").
        ``started_for``: the task that the caller starts it for, a label that
        comes back with the session and grants nothing."""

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

    def read_file(self, session_id: str, path: str, *, max_bytes: int) -> SessionFile:
        """Read a file of the session's sandbox, at the absolute ``path`` its
        agent gives, of at most ``max_bytes`` (see ``AGENTS.md``, "Files that
        ABI reads"). In process only: another implementation refuses."""
        raise NotImplementedError("Only the serving engine reads a file of a sandbox")

    @abstractmethod
    def answer(self, session_id: str, request_id: str, answer: Answer) -> None: ...

    @abstractmethod
    def stop_all_agents(self, reason: str = "") -> AgentsStop:
        """Stop each live agent of the platform, and let no agent and no turn
        start until ``allow_agents_again`` (``StopAllAgents``, a platform
        administrator's). It is stored before it returns, so a restart of the
        engine starts nothing. Again while stopped: what runs still is
        stopped once more."""

    @abstractmethod
    def allow_agents_again(self, reason: str = "") -> AgentsStop:
        """End the stop of all agents (``StopAllAgents``; a person only). No
        stopped session starts by itself: a prompt or a resume does it."""

    @abstractmethod
    def agents_stop(self) -> AgentsStop:
        """Whether all agents are stopped, by whom, when and why
        (``GetAgentsStop``)."""

    @abstractmethod
    def list_live(self, *, workspace_id: str) -> builtins.list[Session]:
        """The sessions of every person in the workspace that have a live
        agent, or that start again by themselves (a usage limit), for a
        workspace administrator who may end them (``EndSessions``): who, which
        profile, the state and the times. Never a title, a content or an
        agent's detail (``Session.seen_by_an_administrator``)."""

    @abstractmethod
    def cancel(self, session_id: str) -> bool: ...

    @abstractmethod
    def stop(self, session_id: str) -> Session:
        """Stop the session's agent and free its place among the live agents
        before it returns: the turn is cancelled, the open requests close, the
        session is ``stopped`` with its sandbox and its files, and a prompt or
        a resume loads it again. An agent that the owner holds in a terminal
        goes on; an ended session does not change."""

    @abstractmethod
    def resume(
        self,
        session_id: str,
        *,
        credential: str | None = None,
        effort: str | None = None,
    ) -> SessionState:
        """Start a stopped session's agent again. ``credential``: as at a
        start; None: the session's own, else the owner's order. ``effort``:
        the session's effort from now on, set on a live agent too; empty: its
        profile's own, as at a start with none (a profile with none: the
        program's default, from the agent's next start); None: no change."""

    @abstractmethod
    def close(self, session_id: str) -> Session: ...

    @abstractmethod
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
        """The caller's own sessions, newest first: of one workspace, in one
        state, of one ``repository`` (the id its start named) and on one
        ``branch``, when given."""

    @abstractmethod
    def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        repository: str | None = None,
        branch: str | None = None,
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

    # -- terminal takeover (``AGENTS.md``, "Terminal takeover")

    @abstractmethod
    def take_over(self, session_id: str, *, cancel_turn: bool = False) -> Session:
        """The owner takes the agent over in its own TUI (state
        ``taken_over``). During a turn only with ``cancel_turn`` (else
        ``TURN_RUNNING``): the turn ends ``cancelled``."""

    @abstractmethod
    def give_back(self, session_id: str) -> Session:
        """End the TUI and start the agent again on the same ACP session; the
        TUI's turns become events (``source: terminal``)."""

    @abstractmethod
    def attach_terminal(
        self, session_id: str, *, cols: int, rows: int
    ) -> TerminalStream:
        """A terminal stream of the TUI for one browser tab."""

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


@dataclass(frozen=True)
class AgentsStop:
    """The stop of all agents of the platform, as stored. While ``stopped``, no
    agent starts and no turn starts, also after a restart of the engine; only a
    person who may ``StopAllAgents`` ends it (``allow_agents_again``).

    ``by``, ``at`` and ``reason`` are those of the last change (None: it was
    never used). ``ended``: how many live agents that stop ended."""

    stopped: bool = False
    by: str | None = None  # principal id
    at: datetime | None = None
    reason: str = ""
    ended: int = 0
    version: int = 0  # the store's compare-and-set version (0: not stored)


class SessionStore(ABC):
    """Sessions and their events, and the stop of all agents.

    * ``create_session`` is create-only; ``put_session`` replaces the session at
      ``session.version`` (compare-and-set) and returns it at its new version.
    * ``append_event`` is create-only, and its ``seq`` must be the next one:
      1 for the first, else ``n + 1`` where event ``n`` is stored. Anything else
      raises ``StoreConflict``. So a session's events are 1..n with no gap.
    * Lists are newest first (``created_at``), paged by an opaque cursor.
      ``repository`` and ``branch`` are the session's own, letter for letter. The
      list of one owner's sessions of one repository in one workspace reads an
      index of its own.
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
        repository: str | None = None,
        branch: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage: ...

    @abstractmethod
    def sessions_in_states(self, states: frozenset[SessionState]) -> Iterator[Session]:
        """Every session in one of ``states`` (the runner's cleanup)."""

    @abstractmethod
    def sessions_waiting(self, until: datetime) -> Iterator[Session]:
        """Every session whose usage wait ends at ``until`` or before (the
        runner's wait check). A session leaves the list when its wait is
        cleared (it continues, closes or fails)."""

    @abstractmethod
    def get_agents_stop(self) -> AgentsStop:
        """The stop of all agents as stored now (never a cached one); the
        default when it was never used. Raises when it can't be read."""

    @abstractmethod
    def put_agents_stop(self, stop: AgentsStop) -> AgentsStop:
        """Write it at ``stop.version`` (compare-and-set, 0: the first one), and
        give it at its new version; else ``StoreConflict``."""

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

    async def resize(self, cols: int, rows: int) -> None:
        """Resize the process's terminal (a process opened with a terminal
        size: ``AgentTransport.open(spec, terminal=...)``)."""
        raise NotImplementedError("This agent process has no terminal")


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


@dataclass(frozen=True)
class SandboxFile:
    """A file that ``get_file`` opened: its name (the last part of the path
    given), its size, and its bytes, which ``chunks`` give exactly once."""

    name: str
    size: int
    chunks: AsyncIterator[bytes]


class AgentTransport(ABC):
    """Starts agent processes, and puts a person's files where its agents
    read them (see ``AGENTS.md``, "The AgentTransport contract").

    ``terminal``: run the process on a PTY of that size (its stdout and
    stderr are the terminal's output, its stdin the terminal's input, and the
    connection takes ``resize``). An adapter with no PTY refuses it."""

    @abstractmethod
    async def open(
        self, spec: LaunchSpec, *, terminal: TerminalSize | None = None
    ) -> AgentConnection: ...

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

    @abstractmethod
    def get_file(
        self, target: FileTarget, path: str, *, max_bytes: int
    ) -> AbstractAsyncContextManager[SandboxFile]:
        """Open the regular file at ``path``, an absolute path as the agent
        sees it, for the time of an ``async with``. Refused
        (``InvalidContentError``, with no path in its text): a path that is
        not absolute or has ``..``, one outside the folders the transport
        reads (also once its symlinks are resolved), a folder, a missing file;
        over ``max_bytes``: ``FileTooBigError``. A read that fails is
        ``FileReadError``. No live agent is needed."""


# The launch spec's placement keys of a session's sandbox (the runner sets
# them for a transport that starts agents in it).
PLACEMENT_ENVIRONMENT = "environment_id"
PLACEMENT_WORKDIR = "workdir"


@dataclass(frozen=True)
class SessionSandbox:
    """The sandbox of one session: its environment id and the working folder
    of its agent (the clone of the repository, else the sandbox's home).
    ``created_at``: when its backend made it (ISO 8601; None: not known)."""

    environment_id: str
    workdir: str
    created_at: str | None = None


class SessionSandboxes(ABC):
    """One sandbox for each session (see ``AGENTS.md``, "Sandboxes").

    Each call acts for the session's owner: one that lost the right fails.

    * ``ensure``: find or make the session's sandbox, with the clone of its
      repository on its branch. Safe to repeat.
    * ``set_git_identity``: name the session's owner in the git configuration
      of its sandbox. The runner calls it at each start of the agent, once
      ``ensure`` returned.
    * ``delete``: delete it (close, a failed start): by the session's
      ``environment_id``, or, when none is recorded (``ensure`` failed or was
      cancelled), the sandbox that ``ensure`` makes for it. Safe to repeat.
    * ``sweep``: delete the sandboxes that ``ensure`` made (never another
      environment) whose session ``keep`` refuses (a session that is closed,
      failed or gone). The engine that takes the lease calls it, and again
      after a delete that failed. Returns the session ids whose sandbox it
      deleted; raises when one that should go stays.
    * ``renew_credentials``: renew the git credentials of the sandboxes that
      end soon (a repository token of a named forge); the runner calls it at
      each of its checks. Never raises.
    """

    @abstractmethod
    def ensure(self, session: Session) -> SessionSandbox: ...

    def set_git_identity(self, session: Session, identity: GitIdentity) -> None:
        """Nothing for a backend with no git configuration of its own: the
        launch's environment names the owner already."""

    @abstractmethod
    def delete(self, session: Session) -> None: ...

    @abstractmethod
    def sweep(self, keep: Callable[[str], bool]) -> list[str]: ...

    def renew_credentials(self) -> list[str]:
        """The environment ids whose git credential was renewed (none: a
        backend with no credential that ends)."""
        return []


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


WaitTaker = Callable[[Session], Awaitable[bool]]
"""Whether another service takes a session's wait to its owner's inbox now (the
work service, when a coordinator of the owner holds it): asked for a session
under a ``work:project`` only, when one of its requests opens."""

TAKE_SECONDS = 2.0
"""How long the runner waits for a ``WaitTaker``'s answer (its loop is free
meanwhile): past it, the request's wait is this service's item."""

WORK_PROJECT_STEP = "/work:project/"


def under_work_project(container: str | None) -> bool:
    """Whether a session is placed under a ``work:project`` (a run's, a
    coordinator's, a Master's)."""
    return container is not None and WORK_PROJECT_STEP in container


class WaitNotifier(ABC):
    """A permission request or a question waits for the owner ("Needs you").

    ``take_with`` binds a ``WaitTaker``. As a request of a session under a
    ``work:project`` opens, the runner awaits ``taken(session)`` and records the
    answer with the request (``Session.taken_requests``), before its event and
    ``open``: a request recorded there opens no item. A taker that is not bound,
    fails, or does not answer in ``TAKE_SECONDS`` takes nothing: the owner gets
    the session's own item."""

    _taker: WaitTaker | None = None

    def take_with(self, taker: WaitTaker | None) -> None:
        self._taker = taker

    async def taken(self, session: Session) -> bool:
        """Whether the taker takes the wait of a request that opens now on
        ``session``. Awaited on the runner's loop, which stays free."""
        taker = self._taker
        if taker is None or not under_work_project(session.container):
            return False
        try:
            return bool(await asyncio.wait_for(taker(session), TAKE_SECONDS))
        except Exception:  # noqa: BLE001 - the owner gets the session's own item
            return False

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


IdKind = Literal["session", "turn", "request", "machine", "mcp_key", "tab", "login"]


class Ids(ABC):
    @abstractmethod
    def new(self, kind: IdKind) -> str: ...


class SystemClock(Clock):
    def now(self) -> datetime:
        return utc_now()


class RandomIds(Ids):
    def new(self, kind: IdKind) -> str:
        return uuid.uuid4().hex
