"""The ACP runner: it holds each live agent of this engine.

It runs on its own asyncio loop thread in the serving engine and is the only
writer of a session's events while the session names it (``runner``). Each
event is written create-only (``seq`` = the session's ``last_seq`` + 1), then
the session moves to it by compare-and-set, then the event goes out live. A
write that loses (another engine took the session) stops the live session at
once, with no more writes.

ACP: stable methods only to the agent (``initialize``, ``session/new``,
``session/load``, ``session/set_mode``, ``session/set_config_option`` (the
effort), ``session/prompt``, ``session/cancel``).
From the agent: ``session/update``, ``session/request_permission``, and
``elicitation/create`` when it sends it (the client declares form elicitation;
the library refuses that method unless ``use_unstable_protocol`` is on).

No turn deadline and no "no event" limit. An idle agent (no turn, no open
request) stops after ``idle_stop_seconds``.

Terminal takeover: the owner takes the agent over in the program's own TUI,
on a PTY in the same sandbox and on the same ACP session (``take_over``), and
gives it back (``give_back``); the updates of the TUI's turns that the next
``session/load`` replays become events with ``source: terminal``.

ABI tools: an agent whose profile has tools, or whose session is in a
``work:project`` (the Work tools, ``McpKeyPorts.session_tools``), gets ABI's
MCP server in ``session/new`` and ``session/load``, with a session key minted at each start
of the agent (``McpSessionKey``), renewed at half its life and revoked when
the agent stops.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import contextvars
import hashlib
import json
import math
import re
import threading
import time
import weakref
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, cast

from acp import PROTOCOL_VERSION, RequestError
from acp.client.connection import ClientSideConnection
from acp.schema import (
    AcceptElicitationResponse,
    AgentMessageChunk,
    AgentPlanUpdate,
    AgentThoughtChunk,
    AllowedOutcome,
    CancelElicitationResponse,
    ClientCapabilities,
    CurrentModeUpdate,
    DeclineElicitationResponse,
    DeniedOutcome,
    ElicitationCapabilities,
    ElicitationFormCapabilities,
    FileSystemCapabilities,
    HttpHeader,
    HttpMcpServer,
    Implementation,
    RequestPermissionResponse,
    ResourceContentBlock,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    UsageUpdate,
    UserMessageChunk,
)

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
from naas_abi_core.services.agent_session.agent_reports import (
    ProgramReports,
    effort_option_id,
    reports_of,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    ALL_STOPPED,
    ASKED_STOP,
    ENGINE_RESTART,
    ENGINE_SHUTDOWN,
    EVERY_WAIT_DAYS,
    FINAL_STATES,
    IDLE_STOP,
    LIVE_STATES,
    MACHINE_LOST,
    NOT_ALLOWED_NOW,
    ORGANISATION_CREDENTIAL,
    PLACEMENT_ENVIRONMENT,
    PLACEMENT_WORKDIR,
    SOURCE_TERMINAL,
    START_FAILED,
    TAKEN_OVER_STOP,
    TERMINAL_ENGINE_SECONDS,
    TERMINAL_SESSION_ID,
    AgentConnection,
    AgentInfo,
    AgentSessionError,
    AgentSettings,
    AgentsStopNotReadError,
    AgentsStoppedError,
    AgentTransport,
    Answer,
    CapacityError,
    Clock,
    EventKind,
    EventWriteUnknown,
    FileReadError,
    FileTarget,
    FileTooBigError,
    FileWriteError,
    GitIdentityNotReadError,
    GiveBackReason,
    Ids,
    ImportMark,
    ImportResult,
    InvalidAnswerError,
    LaunchSpec,
    LivePublisher,
    McpKeyRef,
    NotTakenOverError,
    NoTurnError,
    PersonNotAllowedError,
    Profile,
    ProfileResolver,
    RequestNotOpenError,
    ResumeUnsupportedError,
    ServiceNotRunningError,
    Session,
    SessionClosedError,
    SessionEvent,
    SessionSandbox,
    SessionSandboxes,
    SessionState,
    SessionStore,
    SessionUsage,
    StopReason,
    StoreConflict,
    StoredSessionNotFound,
    TakenOverError,
    TakeoverUnsupportedError,
    TerminalLease,
    TerminalSize,
    TerminalTimeoutError,
    TurnRunningError,
    UsageWait,
    WaitNotifier,
    asked_settings,
)
from naas_abi_core.services.agent_session.git_identity import (
    NOT_READ,
    NOT_READ_WAITS,
    READ_WAITS,
    SHORT_READ,
    GitIdentity,
    GitIdentityReader,
    read_git_identity,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    OUT_UNKNOWN_SECONDS,
    USAGE_WATCH_SECONDS,
    CredentialRefused,
    LimitSignal,
    Login,
    limit_signal,
)
from naas_abi_core.services.agent_session.McpKeyPorts import (
    MCP_SERVER_NAME,
    WORK_TOOLS,
    McpKey,
    McpSessionKey,
    session_tools,
)
from naas_abi_core.services.agent_session.paste_files import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_PROMPT_FILES,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    CredentialDelivery,
    SecretNotAvailableError,
)
from naas_abi_core.services.agent_session.sandbox_files import SessionFile, spool
from naas_abi_core.services.agent_session.SessionCredentials import (
    AskedBy,
    Credential,
    SessionCredentials,
    current_asked,
)
from naas_abi_core.services.agent_session.terminal import (
    TerminalHub,
    TerminalLimits,
    TerminalTab,
)
from naas_abi_core.services.iam.roles import owner_principal

# ``(container, model) -> the refusal, or None``: the session's workspace offer.
OfferRefusal = Callable[[str | None, str | None], AgentSessionError | None]

# ``(session, context of its live agent) -> the refusal, or None``: whether its
# agent may go on, by the workspace's offer and by its person's rights now.
Standing = Callable[[Session, CallContext], AgentSessionError | None]

CLIENT_NAME = "naas-abi"
STDERR_IN_ERRORS = 2048
CLOSE_TIMEOUT = 30.0
# An operation that may wait for a predecessor (CLOSE_TIMEOUT) and stop an
# agent: the caller waits longer than both.
CALL_TIMEOUT = 3 * CLOSE_TIMEOUT
# A failed key renewal is tried again after this, then twice as late each
# time, up to the maximum.
RENEW_RETRY_SECONDS = 60.0
RENEW_RETRY_MAX_SECONDS = 1800.0
SERVICE_ACTOR = "service"  # ``by`` of what the service closes itself
# A TUI starts at this size; the first tab with the keyboard sets its own.
TERMINAL_SIZE = TerminalSize(80, 24)
# An ACP session id that goes into the TUI's command line.
_ACP_SESSION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
# A file into a session's sandbox: the sandbox may have to be made ready first.
FILE_CALL_TIMEOUT = 900.0
# A close removes the session's pasted files for at most this long: then a
# warning, and the sandbox delete goes on.
REMOVE_FILES_TIMEOUT = 10.0
# The usage limit. The prompt that continues a turn that a limit stopped,
# once the session runs again (on another login, or after the reset): a
# user message of the service (``source: service``).
CONTINUE_PROMPT = (
    "Your last turn stopped because the subscription it ran on reached its "
    "cap. Continue that work from where it stopped."
)
SERVICE_SOURCE = "service"
# A wait is never shorter than this: a reset the vendor gave in the past (or
# none) does not start the session again at once.
MIN_WAIT_SECONDS = 60.0
# How long a program may take to set the effort: past it, the effort counts as
# refused and the start goes on.
EFFORT_SECONDS = 10.0


# How many live agents one check asks IAM and the offers about at a time.
STANDING_CHECKS = 8
# The seconds before each new try of a read of the stop of all agents that failed,
# for an agent that comes up.
STOP_READ_WAITS = (0.2, 1.0, 3.0)


@dataclass(frozen=True)
class RunnerSettings:
    max_live_agents: int = 8
    idle_stop_seconds: float = 1800.0
    idle_check_seconds: float = 30.0
    # How often each live agent is checked again: no stop of all agents, the
    # workspace still offers it, and its person may still use it. No timer here
    # with ``idle_check_seconds`` 0: the host runs the checks itself.
    standing_check_seconds: float = 30.0
    text_merge_seconds: float = 0.25
    text_merge_bytes: int = 4096
    max_event_bytes: int = 256 * 1024
    # A session key's life (IAM allows a day at most): renewed at half of it.
    mcp_key_seconds: float = 8 * 3600.0
    # After a rotation, the old key is still taken this long, then revoked.
    mcp_key_grace_seconds: float = 60.0
    # Terminal takeover: a TUI with no tab attached for this long is given
    # back (``no_browser``); the output kept for a tab that attaches (memory
    # only); the terminal streams (tabs) of this engine; how long a takeover
    # waits for a cancelled turn to end before it stops the agent.
    no_browser_seconds: float = 600.0
    terminal_buffer_bytes: int = 256 * 1024
    max_terminal_streams: int = 64
    takeover_cancel_seconds: float = 10.0
    # A person's files: the size of one, and the links of one prompt.
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_prompt_files: int = DEFAULT_MAX_PROMPT_FILES
    # The seconds between the tries of a read of the owner's git name that failed.
    git_identity_waits: tuple[float, ...] = READ_WAITS


# The code of ACP's "Resource not found": an agent's answer to a
# ``session/load`` of a conversation that it does not have.
CONVERSATION_NOT_FOUND = RequestError.resource_not_found().code
INTERNAL_ERROR = RequestError.internal_error().code
# Codex's words for it (``codex-acp`` 2.12.1), in an internal error's details.
CODEX_NOT_FOUND = "no rollout found for thread id"
LIST_SECONDS = 15.0  # the wait for the answer to ``session/list``


class _ConversationLost(Exception):
    """``session/load`` itself said that the agent does not have the
    conversation. ``sandbox``: ``replaced`` when the sandbox is not the one
    that held it (both creation times known, and they differ), else ``kept``
    (its files may still be there, so nothing may delete it)."""

    def __init__(self, message: str, sandbox: str) -> None:
        super().__init__(message)
        self.sandbox = sandbox


class _Fenced(Exception):
    """Another engine runs this session now: write nothing more."""


@dataclass
class _Request:
    id: str
    kind: EventKind  # PERMISSION or QUESTION
    future: asyncio.Future[tuple[Answer | None, str]]
    option_ids: tuple[str, ...] = ()
    asked: bool = False  # a question of ABI's MCP tool ``ask``


@dataclass
class _Live:
    """One live agent of a session, held by this runner.

    A live session is usable while it is in ``_lives`` and not ``stopping``. A
    prompt, a resume or an answer never reuses one that is stopping: a new live
    session takes its place, and its bring-up waits for the old one to be
    ``down``.
    """

    session: Session
    context: CallContext
    # Who asked for this start before, when it waited.
    asked: AskedBy | None = None
    connection: AgentConnection | None = None
    client: ClientSideConnection | None = None
    ready: bool = False
    # The bring-up: ``up`` is set when it ends, ``up_ok`` says how.
    up: asyncio.Event = field(default_factory=asyncio.Event)
    up_ok: bool = False
    # Set once this live session is stopped and forgotten.
    down: asyncio.Event = field(default_factory=asyncio.Event)
    predecessor: _Live | None = None  # a live session of the same session, stopping
    turn_id: str | None = None  # reserved by prompt (TURN_RUNNING from then)
    turn_content: list[dict[str, Any]] | None = None
    active_turn: str | None = None  # started: sent to the agent
    turn_task: asyncio.Task[None] | None = None
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    requests: dict[str, _Request] = field(default_factory=dict)
    # How many times its open requests were closed (a cancel, a turn's end):
    # a request asked across one never opens (``_open_request``).
    requests_closed: int = 0
    replaying: bool = False
    text: tuple[str, str] | None = None  # (role, text) not yet written
    text_timer: asyncio.TimerHandle | None = None
    stopping: bool = False  # the runner stops it: its exit is expected
    # A stop or a takeover was asked for and waits for its turn to end: a usage
    # limit that the turn ends on starts no other agent, and sets no wait.
    ending: bool = False
    fenced: bool = False
    recovering: bool = False  # one recovery only, whatever failed first
    # A new session on a machine: what its first ``status`` event says of
    # where and how the agent runs (``direct``, ``detail``, ``direct_refused``).
    placement: dict[str, Any] | None = None
    # The turn whose offer is checked already (at the start, or at the
    # bring-up that came with it): ``_turn`` does not ask again.
    offer_checked_turn: str | None = None
    # The prompt or the resume that asked for this read the offer when it was
    # accepted, and it said yes: when the runner's own read fails, that answer
    # counts, once.
    offered: bool = False
    # The profile's prompt goes in the next prompt sent to the agent (a
    # program whose prompt method is ``first_prompt``, after ``session/new``).
    prompt_pending: bool = False
    # ``CredentialDelivery.launch`` gave this agent its credentials: they are
    # revoked when it stops.
    credentials_given: bool = False
    # The session key of this agent's ABI tools (None: no tools), when it was
    # minted, when to renew it (half its life, or the next try after a
    # failure; None: never), the failures in a row, and a renewal in progress.
    mcp_key: McpKey | None = None
    mcp_key_minted_at: datetime | None = None
    mcp_renew_at: datetime | None = None
    mcp_failures: int = 0
    renewing: bool = False
    # The detail of the ``starting`` status of a bring-up that loads the
    # session (None: ``resume``).
    bring_up_detail: str | None = None
    # A give-back's end of lease wrote ``starting`` already: the bring-up
    # does not write it again.
    starting_written: bool = False
    # A takeover's live session (``terminal``, from its reservation: a prompt
    # gets ``TAKEN_OVER``), who holds it, and its TUI's hub once it runs.
    terminal: bool = False
    holder: str | None = None
    tui: TerminalHub | None = None
    # The updates that ``session/load`` replays, kept for the import of a
    # TUI's turns (None: dropped).
    capture: list[Any] | None = None
    # The launch placement of this agent (its sandbox), once known: a file
    # goes there with no other ``ensure``.
    launch_placement: dict[str, str] | None = None
    # When that sandbox was made (None: no sandbox, or not known): recorded on
    # the session once its agent or its terminal is up.
    sandbox_created_at: str | None = None
    # The credential a start or a resume named (``organisation`` or a login
    # id; None: the session's own, else the owner's order), and the one this
    # agent runs on, once chosen (``SessionCredentials``).
    credential_choice: str | None = None
    credential: Credential | None = None
    # The runner moves the session itself (its login is out, or its wait is
    # over): only its owner's own logins, never the organisation's key
    # (``SessionCredentials.choose(moving=True)``).
    moving: bool = False
    # The login it moves from and until when that one is out: the ``status``
    # event of the move names both, with the new login.
    moved_from: tuple[str | None, datetime | None] | None = None
    # A start of the agent with ``session/new`` that is not the session's
    # first (a start that waited for a usage limit): the offer is read again.
    recheck_offer: bool = False
    # Who wrote the reserved turn's prompt: None (a person), or ``service``
    # (the prompt that continues a turn a usage limit stopped).
    turn_source: str | None = None
    # The usage wait the session had when this agent was asked to start (its
    # store copy loses it at the ``starting`` write): a start that waits again
    # with no prompt of its own keeps that wait's prompt.
    prior_wait: UsageWait | None = None
    # The turn that the runner reserved for that wait's prompt, if any.
    waited_turn: str | None = None
    # Whom the commits of this agent name (``_identity_for``). An agent that the
    # service starts in place of another one (a move to another login, a key
    # renewal, the end of a TUI) gets that one's here first.
    identity: GitIdentity | None = None
    # The next 5-minute reading of its login's usage (a login only).
    usage_watch_at: datetime | None = None
    # What the agent works with, as its program (read by ``reports``) says it.
    # ``settings_held``: the bring-up, or a change of the effort, reads several
    # reports: they are written once, at its end.
    settings: AgentSettings | None = None
    settings_held: bool = True
    reports: ProgramReports | None = None
    # The id of the program's option that sets the effort (None: none).
    effort_option: str | None = None
    # The effort that a resume named ("": the profile's own; None: no change).
    effort_choice: str | None = None
    # The bring-up read the session from the store: a write follows its newest.
    fresh: bool = False


def _core_version() -> str:
    try:
        from importlib.metadata import version

        return version("naas-abi-core")
    except Exception:  # noqa: BLE001
        return "0"


# -- event data ---------------------------------------------------------------------


def _portable(value: Any) -> Any:
    """A JSON value the document store takes: no NUL, integers within 64 bits."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value if -(2**63) <= value < 2**63 else str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): _portable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_portable(v) for v in value]
    return str(value)


def _size(data: Any) -> int:
    return len(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode())


def _longest_string(
    value: Any, path: tuple[Any, ...] = ()
) -> tuple[int, tuple[Any, ...]]:
    best: tuple[int, tuple[Any, ...]] = (-1, ())
    if isinstance(value, str):
        return (len(value), path)
    items = (
        value.items()
        if isinstance(value, dict)
        else enumerate(value)
        if isinstance(value, list)
        else ()
    )
    for key, child in items:
        found = _longest_string(child, (*path, key))
        if found[0] > best[0]:
            best = found
    return best


def fit_event_data(data: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    """``data`` within ``max_bytes`` of JSON: the longest strings are cut, and
    the event gets ``truncated: true``."""
    data = _portable(data)
    if _size(data) <= max_bytes:
        return data
    for _ in range(64):
        size = _size(data)
        if size <= max_bytes:
            break
        length, path = _longest_string(data)
        if length <= 0 or not path:
            break
        parent = data
        for key in path[:-1]:
            parent = parent[key]
        keep = max(0, length - (size - max_bytes) - 64)
        parent[path[-1]] = parent[path[-1]][:keep]
    if _size(data) > max_bytes:
        # Not strings: keep what names the event.
        data = {
            key: data[key]
            for key in ("tool_call_id", "request_id", "turn_id", "path", "role", "code")
            if key in data
        }
    data["truncated"] = True
    return data


def _recorded(
    session: Session, kind: EventKind, data: dict[str, Any]
) -> dict[str, Any]:
    """What the session keeps of an event, for a reader that does not read its
    events (a list): the last usage, and how the last turn ended."""
    if kind == EventKind.USAGE:
        usage = (session.usage or SessionUsage()).after(data)
        return {} if usage == SessionUsage() else {"usage": usage}
    if kind == EventKind.TURN_END:
        return {"last_stop_reason": StopReason(data["stop_reason"])}
    return {}


def _text_of(block: Any) -> str | None:
    return block.text if isinstance(block, TextContentBlock) else None


def _content_items(content: list[Any] | None) -> tuple[list[dict[str, Any]], list[Any]]:
    """A tool call's content as event items, and its diffs apart."""
    items: list[dict[str, Any]] = []
    diffs: list[Any] = []
    for entry in content or []:
        kind = getattr(entry, "type", None)
        if kind == "diff":
            diffs.append(entry)
            items.append({"type": "diff", "path": entry.path})
        elif kind == "terminal":
            items.append({"type": "terminal", "terminal_id": entry.terminal_id})
        elif kind == "content":
            text = _text_of(entry.content)
            items.append(
                {"type": "text", "text": text}
                if text is not None
                else {"type": getattr(entry.content, "type", "other")}
            )
    return items, diffs


def _tool_call_data(
    update: ToolCallStart | ToolCallProgress,
) -> tuple[dict[str, Any], list[Any]]:
    is_update = isinstance(update, ToolCallProgress)
    data: dict[str, Any] = {"tool_call_id": update.tool_call_id}
    if is_update:
        data["update"] = True
    fields = {
        "title": update.title,
        "kind": update.kind,
        "status": update.status,
        "input": update.raw_input,
        "output": update.raw_output,
    }
    for key, value in fields.items():
        if value is not None or not is_update:
            data[key] = value
    if update.locations is not None or not is_update:
        data["locations"] = [
            {"path": loc.path, "line": loc.line} for loc in update.locations or []
        ]
    items, diffs = _content_items(update.content)
    if update.content is not None or not is_update:
        data["content"] = items
    return data, diffs


# -- the ACP client of one live session ---------------------------------------------------


class _Client:
    """What the agent calls: ``session/update``, ``session/request_permission``,
    ``elicitation/create``. ``fs/*`` and ``terminal/*`` are not declared."""

    def __init__(self, runner: AcpRunner, live: _Live) -> None:
        self._runner, self._live = runner, live

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        known = self._live.session.acp_session_id
        if known is not None and session_id != known:
            return  # another ACP session's (a helper agent's): not this one's
        self._take(lambda: self._runner._on_update(self._live, update))

    def _take(self, read: Callable[[], None]) -> None:
        try:
            read()
        except _Fenced:
            asyncio.ensure_future(self._runner._drop(self._live))
        except Exception as exc:  # noqa: BLE001 - not left to the ACP library
            self._runner._fail_soon(self._live, exc)

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **kwargs: Any
    ) -> RequestPermissionResponse:
        answer, _by = await self._runner._ask(
            self._live,
            EventKind.PERMISSION,
            {
                "tool_call_id": tool_call.tool_call_id,
                "title": tool_call.title or "",
                "options": [
                    {"id": o.option_id, "name": o.name, "kind": o.kind} for o in options
                ],
            },
            option_ids=tuple(o.option_id for o in options),
            title=tool_call.title or "Permission",
        )
        if answer is None or answer.option_id is None:
            return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))
        return RequestPermissionResponse(
            outcome=AllowedOutcome(outcome="selected", option_id=answer.option_id)
        )

    async def create_elicitation(self, message: str, mode: Any, **kwargs: Any) -> Any:
        data: dict[str, Any] = {"message": message}
        schema = getattr(mode, "requested_schema", None)
        if schema is not None:
            data["schema"] = schema.model_dump(
                mode="json", by_alias=True, exclude_none=True
            )
        url = getattr(mode, "url", None)
        if url is not None:
            data["url"] = str(url)
        tool_call_id = getattr(mode, "tool_call_id", None)
        if tool_call_id is not None:
            data["tool_call_id"] = tool_call_id
        answer, _by = await self._runner._ask(
            self._live, EventKind.QUESTION, data, title=message
        )
        if answer is None or answer.action in (None, "cancel"):
            return CancelElicitationResponse(action="cancel")
        if answer.action == "decline":
            return DeclineElicitationResponse(action="decline")
        return AcceptElicitationResponse(action="accept", content=answer.content or {})

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise RequestError.method_not_found(method)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        """A notification of the program's own: read for its reports, never an
        event of the timeline."""
        self._take(lambda: self._runner._on_notification(self._live, method, params))


CLIENT_CAPABILITIES = ClientCapabilities(
    fs=FileSystemCapabilities(read_text_file=False, write_text_file=False),
    terminal=False,
    elicitation=ElicitationCapabilities(form=ElicitationFormCapabilities()),
)


class _ReplayClient:
    """The client of a takeover's short ``session/load``: it keeps the
    replayed updates and asks nothing."""

    def __init__(self, updates: list[Any]) -> None:
        self._updates = updates

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        self._updates.append(update)

    async def request_permission(self, **kwargs: Any) -> RequestPermissionResponse:
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

    async def create_elicitation(self, **kwargs: Any) -> Any:
        return CancelElicitationResponse(action="cancel")

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise RequestError.method_not_found(method)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None


def update_digest(update: Any) -> str:
    """The sha256 of an ACP update's canonical JSON (by alias, no nulls,
    sorted keys, no spaces): the import mark's ``digest``."""
    data = (
        update.model_dump(mode="json", by_alias=True, exclude_none=True)
        if hasattr(update, "model_dump")
        else update
    )
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


# The ``count`` of an import mark whose history is not known (its write was
# lost): no replay matches it, the import is ``skipped``.
UNKNOWN_HISTORY = -1


# The updates of a replay that are history: the turns. An adapter adds state
# that is not (its commands, the session's title or usage, its mode) and that
# changes between two loads; the import mark counts the history only.
HISTORY_UPDATES = (
    UserMessageChunk,
    AgentMessageChunk,
    AgentThoughtChunk,
    ToolCallStart,
    ToolCallProgress,
    AgentPlanUpdate,
)


def history_of(updates: list[Any]) -> list[Any]:
    """The history updates of a replay, in order (``HISTORY_UPDATES``)."""
    return [u for u in updates if isinstance(u, HISTORY_UPDATES)]


def import_mark_of(updates: list[Any]) -> ImportMark:
    """The mark of a history as ``session/load`` replayed it (its history
    updates only)."""
    history = history_of(updates)
    return ImportMark(
        count=len(history), digest=update_digest(history[-1]) if history else None
    )


def replay_matches(updates: list[Any], mark: ImportMark) -> bool:
    """The replay starts with the history the mark counted: at least
    ``count`` updates, and update ``count`` has the mark's hash. A mark of an
    unknown history (``UNKNOWN_HISTORY``) matches none. History updates only
    (``history_of``)."""
    history = history_of(updates)
    if mark.count < 0 or len(history) < mark.count:
        return False
    return mark.count == 0 or update_digest(history[mark.count - 1]) == mark.digest


def _update_events(
    update: Any,
) -> list[tuple[EventKind, dict[str, Any], dict[str, Any]]]:
    """The events of an ACP update other than text: ``(kind, data, session
    changes)``. Updates that are not stored give none."""
    if isinstance(update, ToolCallStart | ToolCallProgress):
        data, diffs = _tool_call_data(update)
        events: list[tuple[EventKind, dict[str, Any], dict[str, Any]]] = [
            (EventKind.TOOL_CALL, data, {})
        ]
        for diff in diffs:
            events.append(
                (
                    EventKind.DIFF,
                    {
                        "tool_call_id": update.tool_call_id,
                        "path": diff.path,
                        "old_text": diff.old_text,
                        "new_text": diff.new_text,
                    },
                    {},
                )
            )
        return events
    if isinstance(update, AgentPlanUpdate):
        return [
            (
                EventKind.PLAN,
                {
                    "entries": [
                        {
                            "content": e.content,
                            "priority": e.priority,
                            "status": e.status,
                        }
                        for e in update.entries
                    ]
                },
                {},
            )
        ]
    if isinstance(update, UsageUpdate):
        usage: dict[str, Any] = {"context": {"used": update.used, "size": update.size}}
        if update.cost is not None:
            usage["cost"] = {
                "amount": update.cost.amount,
                "currency": update.cost.currency,
            }
        return [(EventKind.USAGE, usage, {})]
    if isinstance(update, CurrentModeUpdate):
        return [
            (
                EventKind.MODE,
                {"mode": update.current_mode_id},
                {"mode": update.current_mode_id},
            )
        ]
    return []  # available commands, ...


class AcpRunner:
    def __init__(
        self,
        *,
        store: SessionStore,
        transport: AgentTransport,
        publisher: LivePublisher,
        waits: WaitNotifier,
        profiles: ProfileResolver,
        clock: Clock,
        ids: Ids,
        settings: RunnerSettings | None = None,
        offer_refusal: OfferRefusal | None = None,
        credentials: CredentialDelivery | None = None,
        audit: Callable[[object], None] | None = None,
        sandboxes: SessionSandboxes | None = None,
        mcp_keys: McpSessionKey | None = None,
        mcp_url: str | None = None,
        git_identity: GitIdentityReader | None = None,
        standing: Standing | None = None,
    ) -> None:
        self.store, self.transport, self.publisher = store, transport, publisher
        self.waits, self.profiles, self.clock, self.ids = waits, profiles, clock, ids
        self.settings = settings or RunnerSettings()
        # ``(container, model) -> refusal or None``: the offer of the session's
        # workspace, asked before a resume and before each turn.
        self.offer_refusal = offer_refusal
        # ``(session, context) -> refusal or None``: whether its agent may go on
        # (the workspace's offer, and its person), asked for each live agent at
        # each check. ``ServiceNotRunningError``: not known, and nothing ends.
        self.standing = standing
        self.credentials = credentials
        self.audit = audit
        # One sandbox for each session that runs on ABI (not on a machine).
        self.sandboxes = sandboxes
        # ABI's MCP route, and the keys an agent calls it with.
        self.mcp_keys = mcp_keys
        self.mcp_url = mcp_url
        # The git name and email of a session's owner, read at each start of an
        # agent. None: no agent gets one.
        self.git_identity = git_identity
        # The choice of each agent's credential (the organisation's key or its
        # owner's own login); None: every agent runs on the organisation's key.
        self.session_credentials: SessionCredentials | None = None
        self.instance_id: str | None = None
        # Guards _lives, and each live session's stopping, turn and requests.
        self._lock = threading.RLock()
        self._lives: dict[str, _Live] = {}
        # The sessions of the starts that hold a place, before their live one.
        self._held: set[str] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._idle_task: Future[None] | None = None
        self._standing_task: Future[None] | None = None
        # Agents that still open (``_open``): stop() closes them too.
        self._opening: set[asyncio.Future[AgentConnection]] = set()
        # A sandbox that should be gone stays (a delete or a sweep failed): the
        # checks sweep again, after ``_sweep_after`` more of them.
        self._sweep_due = False
        self._sweep_after = 0
        self._sweep_wait = 1
        # The stopped sessions whose credentials were not all taken away.
        self._unrevoked: dict[str, Session] = {}
        # The deletes of sandboxes made after their start was cancelled: held
        # here until each ends (the loop keeps only a weak reference to a task).
        self._late_deletes: set[asyncio.Task[None]] = set()
        # ``SessionSandboxes.ensure`` waits up to its ready timeout: on threads
        # of its own, so the loop's default pool stays free for short calls.
        self._sandbox_pool: ThreadPoolExecutor | None = None
        # One ``ensure`` at a time for a session (a start and a file).
        self._sandbox_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

    # -- life of the runner ------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._loop is not None and self.instance_id is not None

    def start(self, instance_id: str) -> None:
        """Start the loop thread, then clean the sessions a crashed runner left."""
        if self.running:
            return
        ready = threading.Event()
        loop = asyncio.new_event_loop()

        def run() -> None:
            asyncio.set_event_loop(loop)
            loop.call_soon(ready.set)
            loop.run_forever()
            loop.close()

        self._thread = threading.Thread(
            target=run, name="agent-session-runner", daemon=True
        )
        self._thread.start()
        ready.wait(10)
        self._loop = loop
        self.instance_id = instance_id
        if self.sandboxes is not None:
            self._sandbox_pool = ThreadPoolExecutor(
                max_workers=max(1, self.settings.max_live_agents),
                thread_name_prefix="agent-session-sandbox",
            )
        with as_service_account("engine"):
            self._call(self._adopt_leftovers(), timeout=None)
        if self.settings.idle_check_seconds > 0:
            self._idle_task = asyncio.run_coroutine_threadsafe(self._idle_loop(), loop)
        if (
            min(self.settings.idle_check_seconds, self.settings.standing_check_seconds)
            > 0
        ):
            self._standing_task = asyncio.run_coroutine_threadsafe(
                self._standing_loop(), loop
            )

    def stop(self) -> None:
        """End each running turn with ``interrupted``, close the waits, stop the
        agents and clear ``runner``; then stop the loop. Before the lease goes."""
        loop = self._loop
        if loop is None:
            return
        if self._idle_task is not None:
            self._idle_task.cancel()
        if self._standing_task is not None:
            self._standing_task.cancel()
        try:
            with as_service_account("engine"):
                self._call(self._interrupt_all(ENGINE_SHUTDOWN), timeout=CALL_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - shutdown goes on
            logger.warning(
                f"agent_session: interrupting the live sessions failed: {exc}"
            )
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=10)
        if self._sandbox_pool is not None:
            # A sandbox still being made stays; the next sweep finds it.
            self._sandbox_pool.shutdown(wait=False, cancel_futures=True)
            self._sandbox_pool = None
        with self._lock:
            self._lives.clear()  # a runner started again holds none of them
        self._loop = None
        self._thread = None
        self.instance_id = None

    def _call(
        self, coro: Coroutine[Any, Any, Any], timeout: float | None = CALL_TIMEOUT
    ) -> Any:
        loop = self._require_loop()
        context = _current_context()

        async def run() -> Any:
            with use_call_context(context):
                return await coro

        return asyncio.run_coroutine_threadsafe(run(), loop).result(timeout)

    def _submit(self, live: _Live, coro: Callable[[], Awaitable[Any]]) -> None:
        loop = self._require_loop()

        async def run() -> None:
            task = asyncio.current_task()
            assert task is not None
            live.tasks.add(task)
            try:
                with use_call_context(live.context):
                    await coro()
            except asyncio.CancelledError:
                pass
            except _Fenced:
                await self._drop(live)
            except Exception as exc:  # noqa: BLE001 - written, never left running
                logger.exception(f"agent_session {live.session.id}: {exc}")
                with use_call_context(live.context):
                    await self._recover(live, exc)
            finally:
                live.tasks.discard(task)

        asyncio.run_coroutine_threadsafe(run(), loop)

    def _require_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None or self.instance_id is None:
            raise ServiceNotRunningError(
                "Agent sessions run on the serving engine, which has not started them"
            )
        return self._loop

    # -- what the service asks (any thread) -----------------------------------------------

    def live_count(self) -> int:
        """The places in use: the live agents, and the places held for starts."""
        with self._lock:
            return self._places_used()

    def _places_used(self) -> int:
        """The caller holds the lock."""
        return len(self._lives) + len(self._held)

    def _check_room(self) -> None:
        """Refuse when every place is in use (the caller holds the lock)."""
        if self._places_used() >= self.settings.max_live_agents:
            raise CapacityError(
                f"This engine runs {self.settings.max_live_agents} live agents already"
            )

    @contextlib.contextmanager
    def place_for(self, session_id: str) -> Iterator[None]:
        """Hold a place for a session that is not stored yet: a start that
        finds no place (``CapacityError``) writes nothing. ``start_session``
        takes the place; one that it did not take is free after the block."""
        self._require_loop()
        with self._lock:
            self._check_room()
            self._held.add(session_id)
        try:
            yield
        finally:
            with self._lock:
                self._held.discard(session_id)

    def is_live(self, session_id: str) -> bool:
        with self._lock:
            return self._usable(session_id) is not None

    def _usable(self, session_id: str) -> _Live | None:
        """The live session that operations use (the caller holds the lock):
        none while the one held is stopping."""
        live = self._lives.get(session_id)
        return None if live is None or live.stopping else live

    def _reserve(self, session: Session, context: CallContext) -> _Live:
        """A slot for a live agent (the caller holds the lock). A live session
        of the same session that is stopping becomes its predecessor."""
        held = self._lives.get(session.id)
        if session.id in self._held:
            self._held.discard(session.id)  # its start held this place
        elif held is None:
            self._check_room()
        live = _Live(
            session=session, context=context, asked=current_asked(), predecessor=held
        )
        self._lives[session.id] = live
        return live

    def start_session(
        self,
        session: Session,
        prompt: list[dict[str, Any]] | None,
        *,
        placement: dict[str, Any] | None = None,
        credential: str | None = None,
    ) -> str | None:
        """Run a new session's agent; the first prompt's turn id, if any.
        ``placement``: for a session on a machine, what its first ``status``
        event says of its mode. ``credential``: the start's explicit choice."""
        self._require_loop()
        with self._lock:
            live = self._reserve(session, _current_context())
            live.placement = placement
            live.credential_choice = credential
            turn_id = self.ids.new("turn") if prompt else None
            live.turn_id, live.turn_content = turn_id, prompt
            live.offer_checked_turn = turn_id  # the start checked the offer
        self._submit(live, lambda: self._run_bring_up(live, load=False))
        if turn_id is not None:
            self._submit(live, lambda: self._turn(live, turn_id))
        return turn_id

    def check_can_run(self, session: Session) -> None:
        """Refuse what cannot start or resume the agent of a stored session."""
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session.id} is {session.state.value}")
        if session.state == SessionState.STOPPED and not (
            (session.agent and session.agent.load_session and session.acp_session_id)
            or _waited_first_start(session)
        ):
            raise ResumeUnsupportedError(
                f"The agent of session {session.id} cannot load a session again"
            )

    def prompt(
        self,
        session: Session,
        content: list[dict[str, Any]],
        *,
        offered: bool = False,
    ) -> str:
        """``offered``: the caller just read that the workspace offers it."""
        self._require_loop()
        with self._lock:
            live = self._usable(session.id)
            if (live is not None and live.terminal) or (
                live is None and session.state == SessionState.TAKEN_OVER
            ):
                raise TakenOverError(
                    f"The owner of session {session.id} holds its agent in a terminal"
                )
            if live is not None and live.turn_id is not None:
                raise TurnRunningError(f"A turn runs in session {session.id}")
            bring_up = live is None
            if live is None:
                self.check_can_run(session)
                live = self._reserve(session, _current_context())
            turn_id = live.turn_id = self.ids.new("turn")
            live.turn_content = content
            live.turn_source = None  # a person's prompt
            live.offered = offered
            load = _loads(live.session)
            live.recheck_offer = bring_up and not load
        if bring_up:
            self._submit(live, lambda: self._run_bring_up(live, load=load))
        self._submit(live, lambda: self._turn(live, turn_id))
        return turn_id

    def resume(
        self,
        session: Session,
        credential: str | None = None,
        effort: str | None = None,
        *,
        offered: bool = False,
    ) -> SessionState:
        """Start a stopped session's agent again. ``credential``: the resume's
        explicit choice (an agent that is live keeps its own). ``effort``: the
        session's from now on, for a live agent too. ``offered``: as
        ``prompt``'s."""
        self._require_loop()
        with self._lock:
            held = self._usable(session.id)
            if held is not None and not held.terminal:
                live = held
                if effort is not None:
                    self._submit(live, lambda: self._change_effort(live, effort))
                return held.session.state
            # A TUI here (or a takeover that starts), or one elsewhere.
            if held is not None or session.state == SessionState.TAKEN_OVER:
                raise TakenOverError(
                    f"The owner of session {session.id} holds its agent in a terminal"
                )
            self.check_can_run(session)
            live = self._reserve(session, _current_context())
            live.credential_choice = credential
            live.effort_choice = effort
            live.offered = offered
            load = _loads(session)
            live.recheck_offer = not load
        self._submit(live, lambda: self._run_bring_up(live, load=load))
        return SessionState.STARTING

    def answer(
        self, session_id: str, request_id: str, answer: Answer, by: str
    ) -> EventKind:
        with self._lock:
            live = self._usable(session_id)
            request = live.requests.get(request_id) if live is not None else None
            if live is None or request is None or request.future.done():
                raise RequestNotOpenError(f"Request {request_id} is not open")
            if request.kind == EventKind.PERMISSION:
                if answer.option_id not in request.option_ids:
                    raise InvalidAnswerError(
                        f"Option {answer.option_id!r} is not offered: {list(request.option_ids)}"
                    )
                answer = Answer(option_id=answer.option_id)
            else:
                if answer.action not in ("accept", "decline", "cancel"):
                    raise InvalidAnswerError(
                        "A question's answer is accept, decline or cancel"
                    )
                if answer.content is not None and not isinstance(answer.content, dict):
                    raise InvalidAnswerError("A question's content is an object")
            del live.requests[request_id]
            kind = request.kind
        self._require_loop().call_soon_threadsafe(
            _resolve, request.future, (answer, by)
        )
        return kind

    def cancel(self, session_id: str, by: str) -> bool:
        """Cancel the running turn; False when there is none."""
        with self._lock:
            live = self._usable(session_id)
            if live is None or live.turn_id is None:
                return False
        return bool(self._call(self._cancel(live, by)))

    def stop_agent(
        self, session: Session, by: str, *, terminal: bool = False
    ) -> tuple[Session, bool]:
        """Stop the session's agent and free its place before it returns; the
        session, and whether a turn was cancelled. ``terminal``: also one that
        its owner holds in a terminal (an administrator's stop)."""
        return self._call(self._stop_agent(session, by, terminal))

    # -- the stop of all agents, and the check of the live ones ------------------

    def require_agents(self) -> None:
        """Refuse while all agents are stopped (``AGENTS_STOPPED``), or while
        that is not known (``AGENTS_STOP_NOT_READ``): nothing starts. Read from
        the store each time, never from memory."""
        try:
            stop = self.store.get_agents_stop()
        except Exception as exc:
            logger.warning(
                "agent_session: the stop of all agents could not be read "
                f"({type(exc).__name__})"
            )
            raise AgentsStopNotReadError() from exc
        if stop.stopped:
            raise AgentsStoppedError()

    def stop_all(self, by: str, ended: list[str] | None = None) -> list[str]:
        """End every live agent here, the terminals too, and each wait of a
        session that would start again by itself: the ids of the sessions ended.
        ``ended`` takes them at once, as their agents are told to end: the caller
        knows them also when this call fails or takes too long.
        The stop is stored first (the caller's), so that an agent that comes up
        after this read of the live ones finds it. Nothing when no runner runs
        here: the engine that runs one finds the stop at its next check."""
        if not self.running:
            return []
        return cast(list[str], self._call(self._stop_all(by, ended)))

    def check_standing(self) -> list[str]:
        """The check of the live agents, now (a host may run it on its own
        timer): the ids of the sessions whose agent it ended."""
        with as_service_account("engine"):
            return cast(list[str], self._call(self._check_standing()))

    def close(self, session: Session, by: str) -> Session:
        return self._call(self._close(session, by))

    def put_file(
        self, session: Session, name: str, chunks: Iterable[bytes]
    ) -> tuple[str, int]:
        """Write a person's file into the session's paste folder (its sandbox
        made ready first, as a start does, with no agent started): its path
        as the agent sees it, and its size. Over ``max_file_bytes``:
        ``FileTooBigError``, and nothing stays."""
        loop = self._require_loop()
        context = _current_context()

        async def run() -> tuple[str, int]:
            with use_call_context(context):
                return await self._put_file(session, name, chunks)

        future = asyncio.run_coroutine_threadsafe(run(), loop)
        try:
            return future.result(FILE_CALL_TIMEOUT)
        except TimeoutError:
            future.cancel()
            raise FileWriteError("The sandbox did not take the file in time") from None

    def read_file(self, session: Session, path: str, max_bytes: int) -> SessionFile:
        """Read a file of the session's sandbox at ``path`` (its sandbox made
        ready first, as ``put_file`` does), to its end, on the engine."""
        loop = self._require_loop()
        context = _current_context()

        async def run() -> SessionFile:
            with use_call_context(context):
                try:
                    target = await self._file_target(session)
                except FileWriteError as exc:
                    raise FileReadError(str(exc)) from None
                return await spool(
                    lambda: self.transport.get_file(target, path, max_bytes=max_bytes)
                )

        future = asyncio.run_coroutine_threadsafe(run(), loop)
        try:
            return future.result(FILE_CALL_TIMEOUT)
        except TimeoutError:
            future.cancel()
            raise FileReadError("The sandbox did not give the file in time") from None

    def file_target(self, session: Session) -> FileTarget:
        """The session as its transport finds its files, with no sandbox
        call: for the paste folder of a prompt's links."""
        return self._stored_target(session)

    def check_idle(self) -> list[str]:
        """Stop the idle agents now, and give back each TUI with no tab for
        ``no_browser_seconds`` (the periodic check does it too); their ids."""
        return self._call(self._stop_idle())

    def check_usage(self) -> list[str]:
        """Read the usage of each login that a live agent runs on, when its
        5-minute reading is due (the periodic check does it too); the ids of
        the logins read."""
        with as_service_account("engine"):
            return cast(list[str], self._call(self._watch_logins()))

    def continue_waits(self) -> list[str]:
        """Start again each session whose usage wait is over (the periodic
        check does it too); the ids of the sessions started. Safe to run
        twice: a wait is taken with a compare-and-set, once."""
        with as_service_account("engine"):
            return cast(list[str], self._call(self._continue_waits()))

    # -- terminal takeover (any thread) ---------------------------------------------

    def take_over(
        self, session: Session, by: str, *, cancel_turn: bool = False
    ) -> Session:
        """Stop the ACP agent and run the program's TUI on a PTY, on the same
        ACP session (state ``taken_over``). During a turn only with
        ``cancel_turn``: the turn ends ``cancelled``. The checks are the
        caller's (the service: IAM, the owner).

        Whom the commits name is read first, with nothing changed: a read that
        fails, or a person with no email, refuses the takeover, and the agent and
        its turn go on."""
        self._require_loop()
        profile = session.profile
        if session.machine_id or profile is None or not profile.terminal:
            raise TakeoverUnsupportedError(
                f"The agent of session {session.id} has no terminal to take over"
            )
        with self._lock:
            self._check_takeover(session, cancel_turn)
        try:
            identity = self._call(self._git_identity_of(session, short=True))
        except concurrent.futures.TimeoutError:
            raise GitIdentityNotReadError(NOT_READ) from None
        session = self._fresh(session.id)  # what changed during the read
        with self._lock:
            self._check_takeover(session, cancel_turn)
            live = self._reserve(session, _current_context())
            live.terminal, live.holder, live.identity = True, by, identity
        try:
            return cast(
                Session,
                self._call(
                    self._take_over(live, by, cancel_turn),
                    timeout=TERMINAL_ENGINE_SECONDS,
                ),
            )
        except concurrent.futures.CancelledError:
            raise SessionClosedError(
                f"Session {session.id} closed, or its engine stopped, during the takeover"
            ) from None
        except concurrent.futures.TimeoutError:
            raise TerminalTimeoutError(
                f"The takeover of session {session.id} did not end in "
                f"{TERMINAL_ENGINE_SECONDS:g} s: it goes on, read the session"
            ) from None

    def _check_takeover(self, session: Session, cancel_turn: bool) -> None:
        """Refuse a takeover of the session as it is now (the caller holds the
        lock)."""
        held = self._lives.get(session.id)
        usable = None if held is None or held.stopping else held
        if usable is not None and usable.terminal:
            raise TakenOverError(
                f"The owner of session {session.id} holds its agent in a terminal"
            )
        if usable is not None:
            if not usable.ready:
                raise TurnRunningError(f"The agent of session {session.id} starts")
            if usable.turn_id is not None and not cancel_turn:
                raise TurnRunningError(f"A turn runs in session {session.id}")
            current = usable.session
        else:
            current = held.session if held is not None else session
            if session.state in FINAL_STATES:
                raise SessionClosedError(
                    f"Session {session.id} is {session.state.value}"
                )
            if session.state == SessionState.TAKEN_OVER:
                raise TakenOverError(
                    f"The owner of session {session.id} holds its agent in a terminal"
                )
            if held is None and session.state != SessionState.STOPPED:
                raise TurnRunningError(
                    f"The agent of session {session.id} starts, or runs elsewhere"
                )
        agent = current.agent
        if not (agent and agent.load_session and current.acp_session_id):
            raise TakeoverUnsupportedError(
                f"The agent of session {session.id} cannot load its session again"
            )

    def give_back(self, session: Session, by: str) -> Session:
        """End the TUI and start the ACP agent again with ``session/load``:
        the TUI's turns are imported. Returns once the agent is up (or its
        start failed), or ``starting`` when it is not up in
        ``TERMINAL_ENGINE_SECONDS`` (the events follow). A TUI that did not
        end in that time: ``TERMINAL_TIMEOUT``."""
        self._require_loop()
        with self._lock:
            live = self._lives.get(session.id)
            if live is None or live.tui is None or live.stopping:
                raise NotTakenOverError(f"Session {session.id} is not taken over")
        deadline = time.monotonic() + TERMINAL_ENGINE_SECONDS
        try:
            fresh = self._call(
                self._end_tui(live, GiveBackReason.BUTTON, by),
                timeout=TERMINAL_ENGINE_SECONDS,
            )
        except concurrent.futures.TimeoutError:
            raise TerminalTimeoutError(
                f"The terminal of session {session.id} did not end in "
                f"{TERMINAL_ENGINE_SECONDS:g} s: it goes on, read the session"
            ) from None
        if fresh is None:
            raise NotTakenOverError(f"Session {session.id} is not taken over")
        left = max(0.0, deadline - time.monotonic())

        async def up() -> None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(fresh.up.wait(), left)

        self._call(up(), timeout=left + CLOSE_TIMEOUT)
        return self._fresh(session.id)

    def attach_terminal(self, session_id: str, size: TerminalSize) -> TerminalTab:
        """A tab of the session's TUI: its status, the current screen, then
        the output. The first tab, or one when no tab has the keyboard, gets
        it. At most ``max_terminal_streams`` tabs on this engine."""
        with self._lock:
            live = self._lives.get(session_id)
            hub = live.tui if live is not None and not live.stopping else None
            if hub is None or hub.ended is not None:
                raise NotTakenOverError(f"Session {session_id} is not taken over")
            streams = sum(
                held.tui.tab_count for held in self._lives.values() if held.tui
            )
            if streams >= self.settings.max_terminal_streams:
                raise CapacityError(
                    f"This engine has {self.settings.max_terminal_streams} terminal "
                    "streams already"
                )
            try:
                return hub.attach(size)
            except RuntimeError:  # it ended meanwhile
                raise NotTakenOverError(
                    f"Session {session_id} is not taken over"
                ) from None

    def renew_keys(self) -> list[str]:
        """Renew the session keys past half their life now (the periodic check
        does it too); the ids of the sessions whose key was renewed."""
        return self._call(self._renew_keys())

    def renew_git_credentials(self) -> list[str]:
        """Renew the git credentials of the sandboxes that end soon now (the
        periodic check does it too); the environment ids renewed."""
        return self._call(self._renew_git_credentials())

    async def _renew_git_credentials(self) -> list[str]:
        """The repository tokens of the sandboxes (a GitHub App's lives an
        hour), each renewed as the owner who minted it."""
        if self.sandboxes is None:
            return []
        return await asyncio.to_thread(self.sandboxes.renew_credentials)

    def open_question(self, session_id: str, data: dict[str, Any]) -> str:
        """A question of the agent through ABI's MCP tool ``ask``: the
        ``question`` event and its wait, as ``elicitation/create`` writes them;
        its request id at once. The answer (``answer``) writes
        ``question_answer``; the MCP route follows the events until it."""
        with self._lock:
            live = self._usable(session_id)
            if live is None or not live.ready or live.turn_id is None:
                raise NoTurnError(f"No turn runs in session {session_id}")
        return str(self._call(self._question(live, data)))

    def withdraw_question(self, session_id: str, request_id: str) -> bool:
        """The MCP call of ``ask`` ended with no answer (the agent's tool
        timeout, a dropped request, a cancel of the client): its question
        answers ``cancel`` (by the service), so no question stays open that
        nothing waits for. False when it is not open any more (answered, or
        closed with the turn), or is not a question of ``ask``."""
        with self._lock:
            live = self._usable(session_id)
            request = live.requests.get(request_id) if live is not None else None
            if (
                live is None
                or request is None
                or not request.asked
                or request.future.done()
            ):
                return False
            del live.requests[request_id]
        self._require_loop().call_soon_threadsafe(
            _resolve, request.future, (Answer(action="cancel"), SERVICE_ACTOR)
        )
        return True

    def note_event(
        self,
        session_id: str,
        kind: EventKind,
        data: dict[str, Any],
        timeout: float | None = CALL_TIMEOUT,
    ) -> bool:
        """Write an event that is not the agent's (an access request, its
        answer) in a session that is not final, on the loop thread as every
        other write: through its live session here, else directly when no
        runner holds it (a ``stopped`` session). It changes no state and
        opens no request. False when it is not written: the session is final,
        or another engine holds it. ``UNAVAILABLE`` when this process runs no
        runner. After ``timeout`` seconds, a write that has not started does
        not happen later (``TimeoutError``); one that started is waited for
        ``timeout`` again (so ``2 * timeout`` at most), then
        ``EventWriteUnknown``: it may still end."""
        loop = self._require_loop()
        context = _current_context()
        gate = threading.Lock()
        state = {"given_up": False, "started": False}

        async def run() -> bool:
            with gate:
                if state["given_up"]:
                    return False
                state["started"] = True
            with use_call_context(context):
                return await self._note(session_id, kind, data)

        future = asyncio.run_coroutine_threadsafe(run(), loop)
        try:
            return bool(future.result(timeout))
        except FutureTimeoutError:
            with gate:
                state["given_up"] = True
                started = state["started"]
            if started:
                try:
                    return bool(future.result(timeout))
                except FutureTimeoutError:
                    raise EventWriteUnknown(
                        f"agent_session {session_id}: the event write started "
                        "and did not end in time"
                    ) from None
            raise TimeoutError(
                f"agent_session {session_id}: the event was not written in time"
            ) from None

    async def _note(
        self, session_id: str, kind: EventKind, data: dict[str, Any]
    ) -> bool:
        with self._lock:
            live = self._lives.get(session_id)
        if live is not None and not live.fenced:
            if live.session.state in FINAL_STATES:
                return False
            try:
                self._emit(live, kind, data, turn_id=live.active_turn)
            except _Fenced:
                asyncio.ensure_future(self._drop(live))
                return False
            return True
        current = self._fresh(session_id)
        if current.state in FINAL_STATES or current.runner not in (
            None,
            self.instance_id,
        ):
            return False
        try:
            self._emit(_Live(session=current, context=_current_context()), kind, data)
        except _Fenced:
            return False
        return True

    # -- writes (loop thread) -------------------------------------------------------

    def _emit(
        self,
        live: _Live,
        kind: EventKind,
        data: dict[str, Any],
        *,
        turn_id: str | None = None,
        on_stored: Callable[[], None] | None = None,
        **changes: Any,
    ) -> SessionEvent:
        """Store an event, move the session to it, publish it. ``on_stored``
        runs once the event is stored, before the session write (which can
        fail on its own)."""
        if live.fenced or live.session.state in FINAL_STATES:
            # After a final status, nothing more is written for the session.
            live.fenced = True
            raise _Fenced()
        if kind != EventKind.TEXT:
            self._flush_text(live)
        now = self.clock.now()
        fitted = fit_event_data(data, self.settings.max_event_bytes)
        for attempt in (1, 2, 3):
            event = SessionEvent(
                session_id=live.session.id,
                seq=live.session.last_seq + 1,
                at=now,
                turn_id=turn_id,
                kind=kind,
                data=fitted,
            )
            try:
                self.store.append_event(event)
                break
            except StoreConflict as exc:
                # The seq is taken. Still this runner's session (an append of
                # its own that was stored, but whose reply was lost)? Then
                # this event, if it is the one stored, is written already;
                # else it goes after the newest. Another runner's, or none:
                # fenced.
                if attempt == 3 or not self._caught_up(live):
                    live.fenced = True
                    raise _Fenced() from exc
                if self._is_stored(event):
                    break
        if on_stored is not None:
            on_stored()
        changes = {**_recorded(live.session, kind, data), **changes}
        self._save(
            live, last_seq=event.seq, updated_at=now, last_activity_at=now, **changes
        )
        self.publisher.publish(event)
        return event

    def _caught_up(self, live: _Live) -> bool:
        """After a refused event: True when the stored session still names this
        runner (and is not final), with ``live.session`` moved to its newest
        stored event; False when another runner holds it, or none."""
        current = self.store.get_session(live.session.id)
        if current.runner != self.instance_id or current.state in FINAL_STATES:
            return False
        newest = self.store.newest_seq(
            current.but(last_seq=max(current.last_seq, live.session.last_seq))
        )
        live.session = live.session.but(last_seq=newest, version=current.version)
        return True

    def _is_stored(self, event: SessionEvent) -> bool:
        """Whether the store holds this very event at its seq."""
        stored = self.store.read_events(
            event.session_id, after_seq=event.seq - 1, limit=1
        )
        return bool(stored) and stored[0] == event

    def _save(self, live: _Live, **changes: Any) -> None:
        state = changes.get("state")
        if state is not None and state not in LIVE_STATES:
            # No live agent: no key the MCP route takes (it is revoked too).
            changes.setdefault("mcp_key", None)
        if state is not None and state != SessionState.STOPPED:
            # A usage wait ends when the session is anything but stopped: its
            # agent starts (on whatever credential), it closes or it fails.
            changes.setdefault("usage_wait", None)
        session = live.session.but(**changes)
        try:
            live.session = self.store.put_session(session)
            return
        except StoreConflict:
            pass
        except Exception:
            # Unknown outcome: keep the change here (the next write carries it,
            # and the next event follows the one just stored).
            live.session = session
            raise
        current = self.store.get_session(session.id)
        # Still what this writer holds? Another runner that took it, or cleaned
        # it (``runner`` cleared), fences this one.
        if current.runner != live.session.runner or current.state in FINAL_STATES:
            live.fenced = True
            raise _Fenced()
        try:
            live.session = self.store.put_session(
                current.but(
                    **{**changes, "last_seq": max(current.last_seq, session.last_seq)}
                )
            )
        except StoreConflict as exc:
            live.fenced = True
            raise _Fenced() from exc

    def _status(
        self,
        live: _Live,
        state: SessionState,
        detail: str | None = None,
        *,
        extra: dict[str, Any] | None = None,
        **changes: Any,
    ) -> None:
        self._emit(
            live,
            EventKind.STATUS,
            {"state": state.value, "detail": detail, **(extra or {})},
            turn_id=live.active_turn
            if state in (SessionState.RUNNING, SessionState.WAITING)
            else None,
            state=state,
            **changes,
        )

    def _fresh(self, session_id: str) -> Session:
        """The stored session, at its newest stored event."""
        session = self.store.get_session(session_id)
        newest = self.store.newest_seq(session)
        return session if newest == session.last_seq else session.but(last_seq=newest)

    # -- text ------------------------------------------------------------------------

    def _add_text(self, live: _Live, role: str, text: str) -> None:
        if live.text is not None and live.text[0] != role:
            self._flush_text(live)
        live.text = (role, (live.text[1] if live.text else "") + text)
        if len(live.text[1].encode()) >= self.settings.text_merge_bytes:
            self._flush_text(live)
        elif live.text_timer is None:
            loop = asyncio.get_running_loop()
            live.text_timer = loop.call_later(
                self.settings.text_merge_seconds, self._flush_text_safely, live
            )

    def _flush_text_safely(self, live: _Live) -> None:
        """The merge timer's flush: outside any task, so its errors go where a
        task's go."""
        try:
            self._flush_text(live)
        except _Fenced:
            asyncio.ensure_future(self._drop(live))
        except Exception as exc:  # noqa: BLE001 - ends the turn, stops the agent
            self._fail_soon(live, exc)

    def _fail_soon(self, live: _Live, exc: BaseException) -> None:
        """An unexpected error outside the live session's tasks (the merge
        timer, a callback of the agent): recover in a task of the live session,
        which a close or an interruption cancels. One recovery only."""
        logger.exception(f"agent_session {live.session.id}: {exc}")
        if live.stopping or live.recovering:
            return

        async def recover() -> None:
            with use_call_context(live.context):
                await self._recover(live, exc)

        self._spawn(live, recover())

    def _spawn(self, live: _Live, coro: Coroutine[Any, Any, Any]) -> None:
        """A background task of the live session: ``_halt`` cancels it."""
        task = asyncio.ensure_future(coro)
        live.tasks.add(task)
        task.add_done_callback(live.tasks.discard)

    def _flush_text(self, live: _Live) -> None:
        if live.text_timer is not None:
            live.text_timer.cancel()
            live.text_timer = None
        pending, live.text = live.text, None
        if pending is not None and pending[1]:
            self._emit(
                live,
                EventKind.TEXT,
                {"role": pending[0], "text": pending[1]},
                turn_id=live.active_turn,
            )

    # -- what the agent sends ----------------------------------------------------------

    def _on_update(self, live: _Live, update: Any) -> None:
        if live.replaying or live.fenced:
            # session/load sends again what is stored already; kept only for
            # the import of a TUI's turns.
            if live.replaying and live.capture is not None and not live.fenced:
                live.capture.append(update)
            return
        turn = live.active_turn
        if live.reports is not None and live.settings is not None:
            self._report(live, live.reports.update(live.settings, update))
        if isinstance(update, AgentMessageChunk | AgentThoughtChunk):
            text = _text_of(update.content)
            if text:
                role = "agent" if isinstance(update, AgentMessageChunk) else "thought"
                self._add_text(live, role, text)
            return
        for kind, data, changes in _update_events(update):
            self._emit(live, kind, data, turn_id=turn, **changes)

    def _on_notification(
        self, live: _Live, method: str, params: dict[str, Any]
    ) -> None:
        if live.replaying or live.fenced:
            return
        if live.reports is not None and live.settings is not None:
            self._report(
                live,
                live.reports.notification(
                    live.settings, method, params, live.session.acp_session_id
                ),
            )

    # -- what the agent works with -----------------------------------------------------

    def _report(self, live: _Live, settings: AgentSettings) -> None:
        """What the program says now: written at once, unless it is held."""
        if settings == live.settings:
            return
        live.settings = settings
        if not live.settings_held:
            self._tell_settings(live)

    def _tell_settings(self, live: _Live) -> None:
        """Write the settings: an ``agent_settings`` event with all of them
        when a reader sees another value, and for the first model that the
        program used (a reader that follows the events then knows what the
        next one changes); else the session alone."""
        settings, known = live.settings, live.session.settings
        if settings is None or settings == known:
            return
        first_used = settings.model.used and not (known and known.model.used)
        if settings.reads_as(known) and not first_used:
            self._save(live, settings=settings)
            return
        self._emit(
            live,
            EventKind.AGENT_SETTINGS,
            settings.told(),
            turn_id=live.active_turn,
            settings=settings,
        )

    def _read_options(self, live: _Live, options: list[Any] | None) -> None:
        """The options of an answer of the program."""
        assert live.reports is not None and live.settings is not None
        if options is not None:
            live.effort_option = effort_option_id(options)
        self._report(live, live.reports.options(live.settings, options))

    async def _set_effort(self, live: _Live, effort: str) -> None:
        """Ask the program for ``effort``. A program that has no such option,
        refuses the level or does not answer in ``EFFORT_SECONDS`` goes on
        with its own: the settings say ``refused``. A lost agent raises."""
        client, acp_session_id = live.client, live.session.acp_session_id
        taken = False
        if live.effort_option is not None and client and acp_session_id:
            try:
                answer = await asyncio.wait_for(
                    client.set_config_option(
                        config_id=live.effort_option,
                        session_id=acp_session_id,
                        value=effort,
                    ),
                    EFFORT_SECONDS,
                )
            except (RequestError, TimeoutError, ValueError) as exc:
                logger.info(
                    f"agent_session {live.session.id}: the program did not take "
                    f"the effort {effort} ({type(exc).__name__})"
                )
            else:
                self._read_options(live, answer.config_options)
                assert live.settings is not None
                taken = live.settings.effort.option == effort
        settings = live.settings
        assert settings is not None
        now = replace(settings.effort, refused=not taken)
        if taken:  # newer than the level that it used before
            now = replace(now, used=None)
        self._report(live, replace(settings, effort=now))

    def _keep_effort(self, live: _Live) -> None:
        """The effort that a resume named, in the session's copy of its profile
        (a session stored before copies has none to keep it in)."""
        profile = live.session.profile
        if profile is None or live.effort_choice is None:
            return
        chosen = _with_effort(profile, live.effort_choice)
        if chosen != profile:
            self._save(live, profile=chosen)

    async def _change_effort(self, live: _Live, effort: str) -> None:
        """A resume of a live agent with another effort: kept at once (the next
        start sets it, if this agent ends before it is asked), then the program
        is asked for it. With none to ask for, the program keeps what it has
        until its next start."""
        live.effort_choice = effort
        if live.fresh:  # else its bring-up keeps it
            self._keep_effort(live)
        await live.up.wait()
        profile = live.session.profile
        if not live.up_ok or live.stopping or profile is None:
            return
        chosen = profile.effort
        if live.settings is None or live.settings.effort.asked == chosen:
            return
        live.settings_held = True
        try:
            asked = replace(live.settings.effort, asked=chosen, refused=False)
            live.settings = replace(live.settings, effort=asked)
            if chosen is not None:
                await self._set_effort(live, chosen)
        finally:
            live.settings_held = False
        self._tell_settings(live)

    async def _ask(
        self,
        live: _Live,
        kind: EventKind,
        data: dict[str, Any],
        *,
        option_ids: tuple[str, ...] = (),
        title: str,
    ) -> tuple[Answer | None, str]:
        """``_open_request``, its errors not left to the ACP library (which
        only answers the agent with an error)."""
        try:
            return await self._open_request(
                live, kind, data, option_ids=option_ids, title=title
            )
        except asyncio.CancelledError:
            raise
        except _Fenced:
            asyncio.ensure_future(self._drop(live))
            raise
        except Exception as exc:
            self._fail_soon(live, exc)
            raise

    async def _open_request(
        self,
        live: _Live,
        kind: EventKind,
        data: dict[str, Any],
        *,
        option_ids: tuple[str, ...] = (),
        title: str,
    ) -> tuple[Answer | None, str]:
        """Open a request, wait for its answer (no limit), write the answer.
        A cancel, a turn's end or a stop while the work service is asked
        (``WaitNotifier.taken``) closed the open requests: this one, not open
        yet, is closed with them. It never opens, and the agent hears it
        cancelled."""
        asked = (live.turn_id, live.requests_closed)
        taken = await self.waits.taken(live.session)
        if live.stopping or (live.turn_id, live.requests_closed) != asked:
            return None, SERVICE_ACTOR
        request_id, future = self._request_now(
            live, kind, data, option_ids=option_ids, title=title, taken=taken
        )
        answer, by = await future  # cancelled with the turn or the connection
        self._answered(live, request_id, kind, answer, by)
        return answer, by

    async def _question(self, live: _Live, data: dict[str, Any]) -> str:
        """The question of the MCP tool ``ask``: written and waiting now; its
        answer is written when it comes, by a task of the live session (a
        close or an interruption cancels it, and the requests close then)."""
        asked = (live.turn_id, live.requests_closed)
        taken = await self.waits.taken(live.session)
        if (
            live.stopping
            or live.turn_id is None
            or (live.turn_id, live.requests_closed) != asked
        ):
            raise NoTurnError(f"No turn runs in session {live.session.id}")
        try:
            request_id, future = self._request_now(
                live,
                EventKind.QUESTION,
                data,
                title=str(data.get("message") or "Question"),
                asked=True,
                taken=taken,
            )
        except _Fenced:
            asyncio.ensure_future(self._drop(live))
            raise SessionClosedError(
                f"Session {live.session.id} is closed, or held by another engine"
            ) from None

        async def answered() -> None:
            try:
                answer, by = await future
            except asyncio.CancelledError:
                return  # closed with the turn: ``_close_requests`` wrote it
            try:
                self._answered(live, request_id, EventKind.QUESTION, answer, by)
            except _Fenced:
                await self._drop(live)
            except Exception as exc:  # noqa: BLE001 - the turn ends, never stuck
                self._fail_soon(live, exc)

        self._spawn(live, answered())
        return request_id

    def _request_now(
        self,
        live: _Live,
        kind: EventKind,
        data: dict[str, Any],
        *,
        option_ids: tuple[str, ...] = (),
        title: str,
        asked: bool = False,
        taken: bool = False,
    ) -> tuple[str, asyncio.Future[tuple[Answer | None, str]]]:
        """Write a request's event, move the session to ``waiting`` and open
        its wait; the request id and the future of its answer. ``taken``:
        another service took its wait (``WaitNotifier.taken``), recorded with
        the request (``Session.taken_requests``)."""
        request_id = self.ids.new("request")
        future: asyncio.Future[tuple[Answer | None, str]] = (
            asyncio.get_running_loop().create_future()
        )
        request = _Request(request_id, kind, future, option_ids, asked)
        open_requests = (*live.session.open_requests, (request_id, kind.value))
        still_open = live.session.open_request_ids
        taken_requests = tuple(
            r for r in live.session.taken_requests if r in still_open
        ) + ((request_id,) if taken else ())
        with self._lock:
            live.requests[request_id] = request
        try:
            self._emit(
                live,
                kind,
                {"request_id": request_id, **data},
                turn_id=live.active_turn,
                open_requests=open_requests,
                taken_requests=taken_requests,
            )
            if live.session.state == SessionState.RUNNING:
                self._status(live, SessionState.WAITING)
        except BaseException:
            # Not opened: nothing waits for it (an idle stop, a renewal).
            with self._lock:
                live.requests.pop(request_id, None)
            raise
        self.waits.open(live.session, request_id, kind, title)
        return request_id, future

    def _answered(
        self,
        live: _Live,
        request_id: str,
        kind: EventKind,
        answer: Answer | None,
        by: str,
    ) -> None:
        if all(r[0] != request_id for r in live.session.open_requests):
            return  # closed already (a cancel, the turn's end)
        remaining = tuple(r for r in live.session.open_requests if r[0] != request_id)
        taken = tuple(r for r in live.session.taken_requests if r != request_id)
        if kind == EventKind.PERMISSION:
            data: dict[str, Any] = (
                {
                    "request_id": request_id,
                    "outcome": "selected",
                    "option_id": answer.option_id,
                    "by": by,
                }
                if answer is not None and answer.option_id is not None
                else {"request_id": request_id, "outcome": "cancelled", "by": by}
            )
            answer_kind = EventKind.PERMISSION_ANSWER
        else:
            action = answer.action if answer is not None and answer.action else "cancel"
            data = {"request_id": request_id, "action": action, "by": by}
            if answer is not None and action == "accept":
                data["content"] = answer.content or {}
            answer_kind = EventKind.QUESTION_ANSWER
        self._emit(
            live,
            answer_kind,
            data,
            turn_id=live.active_turn,
            open_requests=remaining,
            taken_requests=taken,
        )
        self.waits.close(live.session, request_id)
        if not remaining and live.session.state == SessionState.WAITING:
            self._status(live, SessionState.RUNNING)

    def _close_requests(self, live: _Live, by: str) -> None:
        """Every open request ends cancelled (cancel, turn end, interruption, close)."""
        with self._lock:
            requests, live.requests = live.requests, {}
            live.requests_closed += 1
        for request in requests.values():
            if not request.future.done():
                request.future.cancel()
        for request_id, kind in live.session.open_requests:
            self._answered(live, request_id, EventKind(kind), None, by)

    def _close_waits(self, session: Session) -> None:
        """Close the waits of the requests ``session`` lists, which a write
        cleared with no answer event. A wait closed before stays closed: a
        second close does nothing."""
        for request_id in session.open_request_ids:
            self.waits.close(session, request_id)

    @contextlib.contextmanager
    def _waits_closed_after(self, session: Session) -> Iterator[None]:
        """Close ``session``'s waits after the write in the block clears its
        requests, and also when the write's outcome is unknown (the store may
        have it). A lost write keeps them: another engine runs the session."""
        try:
            yield
        except (_Fenced, StoreConflict):
            raise
        except BaseException:
            self._close_waits(session)
            raise
        self._close_waits(session)

    # -- agent life ---------------------------------------------------------------

    async def _run_bring_up(self, live: _Live, *, load: bool) -> None:
        try:
            live.up_ok = await self._bring_up(live, load=load)
        finally:
            live.up.set()  # the turns that wait for it go on, or stop

    async def _bring_up(self, live: _Live, *, load: bool) -> bool:
        """Start the agent: ``session/new`` (and the profile's mode), or
        ``session/load``. False when it failed (the error is written)."""
        if live.predecessor is not None:
            await live.predecessor.down.wait()  # it writes its last events first
            live.predecessor = None
        # From the store: the newest event, and what an earlier write left.
        session = live.session = self._fresh(live.session.id)
        if session.state in FINAL_STATES:
            self._forget(live)  # closed meanwhile: nothing to start
            return False
        live.fresh = True
        self._keep_effort(live)  # first: it stays when this start fails
        session = live.session
        if session.usage_wait is not None:
            live.prior_wait = session.usage_wait
        # After the place was reserved: a stop of all agents either finds this
        # live session, or is read here.
        halted = await self._agents_refused(STOP_READ_WAITS)
        if halted is not None:
            await self._refuse_all_stopped(live, halted)
            return False
        if load or live.recheck_offer:
            # A resume, or a prompt on ``stopped``: the offer first. A refusal
            # starts no agent and no turn.
            refusal = await self._offer_refused(
                live, "prompt" if live.turn_id else "resume"
            )
            with self._lock:
                # A prompt may have reserved a turn while the offer was read:
                # the refusal (or the check) is that turn's. ``stopping`` in the
                # same hold: no prompt reserves one after it.
                turn = live.turn_id
                if refusal is not None:
                    live.stopping = True
            if refusal is not None:
                self._refuse_offer(live, refusal, turn)
                return False
            live.offer_checked_turn = turn
        try:
            # A turn or requests that an earlier failure left open end first.
            left = session.current_turn_id
            ended = None if left is None else self._stored_end(session, left)
            if ended is not None:
                with self._waits_closed_after(session):
                    self._save(
                        live,
                        current_turn_id=None,
                        open_requests=(),
                        taken_requests=(),
                        last_stop_reason=ended,
                    )
            elif left is not None:
                self._end_turn(
                    live,
                    left,
                    StopReason.INTERRUPTED,
                    state=SessionState.STOPPED,
                    detail="turn left open",
                    runner=None,
                )
            elif session.open_requests:
                self._close_requests(live, SERVICE_ACTOR)
            placement, live.placement = live.placement, None
            extra: dict[str, Any] = {}
            if placement is not None and not load:
                extra = {
                    "machine_id": session.machine_id,
                    "direct": bool(placement.get("direct")),
                }
                if placement.get("direct_refused"):
                    extra["direct_refused"] = list(placement["direct_refused"])
            if not live.starting_written:
                self._status(
                    live,
                    SessionState.STARTING,
                    (live.bring_up_detail or "resume")
                    if load
                    else (placement or {}).get("detail"),
                    extra=extra,
                    runner=self.instance_id,
                )
            live.starting_written = False
            # The session's copy of its profile, from its start: a change of
            # the profile does not change it. A session stored before copies
            # resolves it again.
            profile = live.session.profile or self.profiles.resolve(
                session.profile_id, session.workspace_id
            )
            if live.effort_choice is not None:
                profile = _with_effort(profile, live.effort_choice)
            # Whom its commits name, then its credential, before its sandbox: a
            # refusal makes none.
            identity = await self._identity_for(live)
            await self._choose_credential(live, profile)
            # The session's sandbox first: its credentials go to it.
            launch_placement = dict(profile.placement)
            launch_placement.update(await self._sandbox_for(live, identity))
            live.launch_placement = dict(launch_placement)
            secret_env = await self._credentials_for(live, profile)
            mcp_servers = await self._mcp_servers(live, profile)
            connection = await self._open(
                LaunchSpec(
                    command=profile.command,
                    args=profile.args,
                    env=_launch_env(profile.env, identity),
                    cwd=profile.cwd,
                    placement=launch_placement,
                    owner=session.owner,
                    session_id=session.id,
                    workspace_id=session.workspace_id,
                    container=session.container,
                    machine_id=session.machine_id,
                    direct=session.direct,
                    secret_env=secret_env,
                )
            )
            live.connection = connection
            if live.stopping:  # closed or interrupted while it opened
                await self._stop_connection(live)
                return False
            client = ClientSideConnection(
                cast(Any, _Client(self, live)),
                ByteStreamTransport(connection),
                use_unstable_protocol=True,
            )
            live.client = client
            init = await client.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=CLIENT_CAPABILITIES,
                client_info=Implementation(name=CLIENT_NAME, version=_core_version()),
            )
            info = init.agent_info
            capabilities = init.agent_capabilities
            agent = AgentInfo(
                name=info.name if info else "",
                version=info.version if info else "",
                protocol_version=init.protocol_version,
                load_session=bool(capabilities and capabilities.load_session),
            )
            # Nothing of an earlier agent stays: what was asked for, then what
            # this one says.
            reports = live.reports = reports_of(agent, profile)
            live.settings, live.settings_held = asked_settings(profile), True
            live.effort_option = None
            meta = reports.meta(_prompt_meta(profile, live.session))
            if mcp_servers and not _declares_http_mcp(capabilities):
                # ACP: a client sends an HTTP MCP server only to an agent that
                # declares it. No server, and its key goes.
                logger.warning(
                    f"agent_session {session.id}: the agent declares no HTTP MCP "
                    "servers: it gets no ABI tools"
                )
                mcp_servers = []
                await self._drop_key(live, "no HTTP MCP")
            if load:
                if not agent.load_session or not session.acp_session_id:
                    raise ResumeUnsupportedError(
                        "The agent cannot load its session again"
                    )
                # A give-back's import waits for this load (the TUI's turns).
                mark = live.session.import_mark
                live.capture = [] if mark is not None else None
                live.replaying = True
                try:
                    loaded = await client.load_session(
                        cwd=connection.cwd,
                        session_id=session.acp_session_id,
                        mcp_servers=mcp_servers,
                        **meta,
                    )
                except RequestError as exc:
                    if not await _conversation_gone(
                        client, exc, session.acp_session_id, connection.cwd
                    ):
                        raise
                    raise _ConversationLost(
                        _message(exc), _sandbox_after_loss(live)
                    ) from exc
                await _updates_handled(client, session.acp_session_id)
                live.replaying = False  # what comes now is new
                captured, live.capture = live.capture, None
                if mark is not None and captured is not None:
                    self._import(live, captured, mark)
                mode = (
                    loaded.modes.current_mode_id
                    if loaded and loaded.modes
                    else live.session.mode
                )
                acp_session_id = session.acp_session_id
                self._read_options(live, loaded.config_options if loaded else None)
            else:
                created = await client.new_session(
                    cwd=connection.cwd,
                    mcp_servers=mcp_servers,
                    **meta,
                )
                acp_session_id = created.session_id
                self._read_options(live, created.config_options)
                live.prompt_pending = bool(
                    profile.prompt and profile.prompt_method == "first_prompt"
                )
                mode = created.modes.current_mode_id if created.modes else None
                live.session = live.session.but(acp_session_id=acp_session_id)
                if profile.mode and profile.mode != mode:
                    await client.set_session_mode(
                        session_id=acp_session_id, mode_id=profile.mode
                    )
                    mode = profile.mode
            if profile.effort is not None:
                await self._set_effort(live, profile.effort)
            live.settings_held = False
            self._tell_settings(live)
            live.ready = True
            self._watch(live, connection)
            if live.credential is not None and live.credential.is_login:
                live.usage_watch_at = self.clock.now() + timedelta(
                    seconds=USAGE_WATCH_SECONDS
                )
            self._status(
                live,
                SessionState.IDLE,
                acp_session_id=acp_session_id,
                agent=agent,
                mode=mode,
                sandbox_created_at=live.sandbox_created_at,
            )
            return True
        except asyncio.CancelledError:
            raise
        except _Fenced:
            raise
        except Exception as exc:  # noqa: BLE001 - written as an error event
            await self._fail_bring_up(live, exc, load=load)
            live.replaying = False  # the agent is stopped: nothing more comes
            live.capture = None
            return False

    async def _open(
        self, spec: LaunchSpec, terminal: TerminalSize | None = None
    ) -> AgentConnection:
        """``transport.open``, safe to cancel: an agent that starts after a
        cancel (a close, an interruption) is stopped when it is there.
        ``terminal``: on a PTY of that size (a TUI)."""
        opening = asyncio.ensure_future(
            self.transport.open(spec, terminal=terminal)
            if terminal is not None
            else self.transport.open(spec)
        )
        self._opening.add(opening)
        opening.add_done_callback(self._opening.discard)
        try:
            return await asyncio.shield(opening)
        except asyncio.CancelledError:

            def stop_late(done: asyncio.Future[AgentConnection]) -> None:
                if not done.cancelled() and done.exception() is None:
                    asyncio.ensure_future(done.result().close())

            opening.add_done_callback(stop_late)
            raise

    async def _credentials_for(self, live: _Live, profile: Profile) -> dict[str, str]:
        """The profile's secrets for the launch, from ``CredentialDelivery``
        (placeholders in a sandbox, real values only from the local adapter).
        A profile with secrets on an engine that delivers none fails its start.

        On an enrolled machine nothing is delivered: its node gives the
        credentials its placement names (``placement["credentials"]``, set by
        ``resolve`` from the filled slots and the program's
        ``machine_credentials``), from its own store."""
        if live.session.machine_id:
            return {}
        if live.credential is None:
            await self._choose_credential(live, profile)
        credential = live.credential
        if self.credentials is None:
            if profile.secrets or (credential is not None and credential.is_login):
                raise RuntimeError(
                    "The profile needs secrets, and this engine delivers no credentials"
                )
            return {}
        # First what its owner may use (no value read), then the record, then the
        # delivery: a restart in the middle never loses a key that was sent. On a
        # login, nothing asks for the organisation's key that it replaces.
        usable = await asyncio.to_thread(
            self.credentials.usable, live.session, self._asked_of(live, profile)
        )
        if credential is None or not credential.is_login:
            # Before the call: a launch that fails after a grant is revoked too.
            live.credentials_given = True
            self._keys_given(live, profile, None, usable)
            try:
                return await asyncio.to_thread(
                    self.credentials.launch, live.session, profile
                )
            except SecretNotAvailableError as exc:
                refusal = self._no_key(live.session, profile, exc.key)
                raise (refusal or exc) from exc
        chooser = self.session_credentials
        assert chooser is not None
        session = live.session
        grant = await asyncio.to_thread(chooser.launch, credential, session, profile)
        live.credentials_given = True
        replaced = grant.replaces
        try:
            self._keys_given(live, profile, replaced, usable)
            env = await asyncio.to_thread(
                self.credentials.launch_login, session, profile, grant
            )
        finally:
            del grant  # the token: no reference stays in this frame
        await asyncio.to_thread(chooser.used, credential, session)
        return env

    @staticmethod
    def _asked_of(live: _Live, profile: Profile) -> Profile:
        """``profile`` with the slots whose keys this start may give: on a
        login, without the one the login replaces. A session stored before its
        keys were recorded may have got that key at an earlier start: all."""
        login = live.credential.login if live.credential is not None else None
        if login is None or live.session.keys_given is None:
            return profile
        replaced = {
            replaces
            for kind, _env, _provider, replaces in profile.logins
            if kind == login.kind
        }
        return replace(
            profile, secrets=tuple(s for s in profile.secrets if s[0] not in replaced)
        )

    def _no_key(
        self, session: Session, profile: Profile, key: str
    ) -> CredentialRefused | None:
        """When ``key`` is the organisation's key in a slot that a login can
        fill: the refusal that says what the person can do. None: another
        secret of the profile."""
        chooser = self.session_credentials
        replaced = {replaces for _k, _e, _p, replaces in profile.logins}
        if chooser is None or not any(
            env in replaced and key == name for env, _p, name in profile.secrets
        ):
            return None
        return chooser.no_key(session)

    def _keys_given(
        self,
        live: _Live,
        profile: Profile,
        replaced: str | None,
        usable: Sequence[str] | None,
    ) -> None:
        """Records on the session the key names this launch may give its agent,
        before it gives anything: each of the profile's filled slots that its
        owner may ``Use`` (``usable``, from ``CredentialDelivery.usable``; None:
        the adapter cannot tell, each slot), but the one a person's login
        replaces (``replaced``), added to those of its earlier launches. The
        secret scan of its work reads them (as the work service's own check):
        it never scans a key the owner may not use, which the delivery refuses
        before it sends anything. Recorded before the delivery, so a restart in
        the middle keeps a key that may have been sent. A session stored before
        they were recorded (None) may have got any usable one at a launch
        before: it starts from those, never from nothing."""
        may = None if usable is None else set(usable)
        slots = tuple(
            key for _env, _provider, key in profile.secrets if may is None or key in may
        )
        given = tuple(
            key
            for env, _provider, key in profile.secrets
            if env != replaced and (may is None or key in may)
        )
        before = live.session.keys_given
        if before is None:
            before = slots
        keys = tuple(dict.fromkeys((*before, *given)))
        if live.session.keys_given is None or keys != before:
            self._save(live, keys_given=keys)

    async def _choose_credential(self, live: _Live, profile: Profile) -> None:
        """The credential of this start of the agent (``SessionCredentials``),
        recorded on the session. A refusal (``CredentialRefused``) fails the
        bring-up with its own ``error`` event code."""
        chooser = self.session_credentials
        if chooser is None or live.session.machine_id:
            return
        credential = await asyncio.to_thread(
            lambda: chooser.choose(
                live.session,
                profile,
                live.credential_choice,
                live.context,
                moving=live.moving,
                asked=live.asked,
            )
        )
        live.credential = credential
        moved, live.moved_from = live.moved_from, None
        if moved is not None and credential is not None and credential.login:
            # ABI moved the session to a login of its owner: the ``status``
            # event names the new login and the reset of the one it left.
            out_login, out_until = moved
            self._status(
                live,
                SessionState.STARTING,
                "usage limit",
                extra={
                    "credential": credential.ref,
                    "login_name": credential.login.name,
                    "previous_credential": out_login,
                    "previous_resets_at": None
                    if out_until is None
                    else out_until.isoformat(),
                },
                credential=credential.ref,
            )
            if out_login != credential.ref:
                await asyncio.to_thread(
                    chooser.moved, live.session, credential, out_login
                )
        elif credential is not None and live.session.credential != credential.ref:
            self._save(live, credential=credential.ref)

    async def _identity_for(self, live: _Live) -> GitIdentity | None:
        """``_git_identity_of`` for a start of the agent. Where the service itself
        stopped the agent that ran, to start it again, a read that fails does not
        end the session: the name of that agent stays, which is its owner's too."""
        known = live.identity
        try:
            live.identity = await self._git_identity_of(
                live.session, short=known is not None
            )
        except GitIdentityNotReadError:
            if known is None:
                raise
            logger.warning(
                f"agent_session {live.session.id}: its owner's git name was not "
                "read: its agent keeps the one it had"
            )
        return live.identity

    async def _git_identity_of(
        self, session: Session, *, short: bool = False
    ) -> GitIdentity | None:
        """Whom the commits of the session's agent name: its owner, as IAM knows
        them now. A read that fails is tried again, then refuses the start
        (``git_identity``). None in direct mode: the agent runs as the person on
        their own machine, with their own git settings. ``short``: fewer tries."""
        if self.git_identity is None or session.direct:
            return None
        waits = self.settings.git_identity_waits
        return await read_git_identity(
            self.git_identity, session.owner, waits[:SHORT_READ] if short else waits
        )

    async def _sandbox_for(
        self, live: _Live, identity: GitIdentity | None
    ) -> dict[str, str]:
        """The session's sandbox (``SessionSandboxes.ensure``), found or made for
        its owner, and recorded on the session: the launch placement of its
        agent. Its git configuration names ``identity``, in a sandbox that was
        there already too. None for a session on an enrolled machine, or with no
        sandboxes."""
        session = live.session
        if self.sandboxes is None or session.machine_id:
            return {}
        sandbox = await self._ensure_sandbox(session)
        if live.session.environment_id != sandbox.environment_id:
            self._save(live, environment_id=sandbox.environment_id)
        live.sandbox_created_at = sandbox.created_at
        if identity is not None:
            try:
                await asyncio.to_thread(
                    self.sandboxes.set_git_identity, live.session, identity
                )
            except Exception as exc:  # noqa: BLE001 - the launch names the owner
                logger.warning(
                    f"agent_session {session.id}: its owner's name was not written "
                    f"in the sandbox's git configuration ({type(exc).__name__})"
                )
        return {
            PLACEMENT_ENVIRONMENT: sandbox.environment_id,
            PLACEMENT_WORKDIR: sandbox.workdir,
        }

    async def _ensure_sandbox(self, session: Session) -> SessionSandbox:
        """``SessionSandboxes.ensure`` in the sandbox pool, one call at a time
        for a session (a start's and a file's). Cancelled while it runs (a
        close, a stop): once made, the sandbox goes if its session is final by
        then (the close found none to delete), else it stays for the next start."""
        sandboxes = self.sandboxes
        if sandboxes is None:
            raise RuntimeError("This engine makes no sandboxes")
        context = contextvars.copy_context()
        lock = self._sandbox_lock(session.id)
        await lock.acquire()
        try:
            ensuring = asyncio.get_running_loop().run_in_executor(
                self._sandbox_pool, context.run, sandboxes.ensure, session
            )
        except BaseException:
            lock.release()  # no call: nothing else releases it
            raise
        ensuring.add_done_callback(lambda _: lock.release())
        try:
            return await asyncio.shield(ensuring)
        except asyncio.CancelledError:

            def made_late(done: asyncio.Future[SessionSandbox]) -> None:
                if not done.cancelled() and done.exception() is None:
                    late = session.but(environment_id=done.result().environment_id)
                    task = asyncio.ensure_future(self._delete_if_final(late))
                    self._late_deletes.add(task)
                    task.add_done_callback(self._late_deletes.discard)

            ensuring.add_done_callback(made_late)
            raise

    def _sandbox_lock(self, session_id: str) -> asyncio.Lock:
        lock = self._sandbox_locks.get(session_id)
        if lock is None:
            lock = self._sandbox_locks[session_id] = asyncio.Lock()
        return lock

    def _stored_target(self, session: Session) -> FileTarget:
        """The session's files as its record names them: its profile's
        placement and the sandbox recorded on it (none made)."""
        placement = dict(session.profile.placement) if session.profile else {}
        if session.environment_id and not session.machine_id:
            placement[PLACEMENT_ENVIRONMENT] = session.environment_id
        return FileTarget(
            owner=session.owner,
            session_id=session.id,
            placement=placement,
            container=session.container,
            machine_id=session.machine_id,
        )

    async def _file_target(self, session: Session) -> FileTarget:
        """Where a file goes: the live agent's launch placement, else the
        session's sandbox, found or made ready for its owner (``ensure``, as a
        start does: no agent starts)."""
        target = self._stored_target(session)
        if session.machine_id or self.sandboxes is None:
            return target
        with self._lock:
            live = self._usable(session.id)
            known = live.launch_placement if live is not None else None
        if known is not None:
            return replace(target, placement=dict(known))
        try:
            sandbox = await self._ensure_sandbox(session)
        except AgentSessionError:
            raise
        except Exception as exc:  # noqa: BLE001 - its type only: no backend text
            raise FileWriteError(
                f"The session's sandbox is not ready for a file ({type(exc).__name__})"
            ) from None
        made = session.but(environment_id=sandbox.environment_id)
        # Closed while the sandbox was made: it goes, and no file goes in.
        await self._refuse_if_final(made)
        await asyncio.to_thread(self._record_environment, made)
        placement = dict(target.placement)
        placement[PLACEMENT_ENVIRONMENT] = sandbox.environment_id
        placement[PLACEMENT_WORKDIR] = sandbox.workdir
        return replace(target, placement=placement)

    def _record_environment(self, session: Session) -> None:
        """Record a sandbox that a file made ready on its session, as a start
        records its own. Best effort: a session that changed meanwhile keeps
        its value, and the next start records the sandbox."""
        try:
            current = self.store.get_session(session.id)
            if (
                current.environment_id == session.environment_id
                or current.state in FINAL_STATES
            ):
                return
            self.store.put_session(current.but(environment_id=session.environment_id))
        except StoreConflict:
            pass
        except Exception as exc:  # noqa: BLE001 - logged by type only
            logger.warning(
                f"agent_session {session.id}: its sandbox was not recorded "
                f"({type(exc).__name__})"
            )

    async def _refuse_if_final(self, session: Session) -> None:
        """A session closed while its file went in: its files and the sandbox
        made for them go (the close ran before them), and ``SessionClosedError``."""
        try:
            final = (
                await asyncio.to_thread(self.store.get_session, session.id)
            ).state in FINAL_STATES
        except StoredSessionNotFound:
            final = True
        except Exception as exc:  # noqa: BLE001 - in doubt, the file stays
            logger.warning(
                f"agent_session {session.id}: its state was not read after a file "
                f"({type(exc).__name__})"
            )
            return
        if not final:
            return
        await self._remove_files(session)
        await self._delete_sandbox(session)
        raise SessionClosedError(f"Session {session.id} is closed")

    async def _put_file(
        self, session: Session, name: str, chunks: Iterable[bytes]
    ) -> tuple[str, int]:
        target = await self._file_target(session)
        limit = self.settings.max_file_bytes
        size = 0

        async def counted() -> AsyncIterator[bytes]:
            nonlocal size
            pieces = iter(chunks)
            while (piece := await asyncio.to_thread(next, pieces, None)) is not None:
                size += len(piece)
                if size > limit:
                    raise FileTooBigError(
                        f"A file has at most {limit} bytes in this session"
                    )
                if piece:
                    yield bytes(piece)

        try:
            path = await self.transport.put_file(target, name=name, chunks=counted())
        except AgentSessionError:
            raise
        except Exception as exc:  # noqa: BLE001 - its type only: no backend text
            raise FileWriteError(
                f"The sandbox did not take the file ({type(exc).__name__})"
            ) from None
        # Closed while the file went in: the close removed the folder before
        # it, so the file goes now.
        environment = target.placement.get(PLACEMENT_ENVIRONMENT)
        await self._refuse_if_final(
            session.but(environment_id=environment) if environment else session
        )
        return path, size

    async def _remove_files(self, session: Session) -> None:
        """Remove the session's paste folder (its close), for at most
        ``REMOVE_FILES_TIMEOUT``. Never raised: a failure or a time-out is a
        warning that names the session only, and the close goes on."""
        try:
            await asyncio.wait_for(
                self.transport.remove_files(self._stored_target(session)),
                REMOVE_FILES_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 - logged by type only
            logger.warning(
                f"agent_session {session.id}: its pasted files were not removed "
                f"({type(exc).__name__})"
            )

    async def _delete_if_final(self, session: Session) -> None:
        if not await asyncio.to_thread(self._sandbox_kept, session.id):
            await self._delete_sandbox(session)

    async def _delete_sandbox(self, session: Session) -> None:
        """Delete the session's sandbox (close, a failed start): by its
        recorded id, or by its name when ``ensure`` did not return. Never
        raised: a sandbox that stays goes at a next check (``_sweep_again``)."""
        if self.sandboxes is None or session.machine_id:
            return
        try:
            await asyncio.to_thread(self.sandboxes.delete, session)
        except Exception as exc:  # noqa: BLE001 - logged by type only
            self._sweep_soon()
            logger.warning(
                f"agent_session {session.id}: its sandbox was not deleted "
                f"({type(exc).__name__}): the next sweep deletes it"
            )

    def _sweep_soon(self) -> None:
        self._sweep_due, self._sweep_after, self._sweep_wait = True, 0, 1

    async def _sweep(self) -> bool:
        """Delete the sandboxes whose session is final or gone. Never raises:
        whether none stayed."""
        assert self.sandboxes is not None
        try:
            await asyncio.to_thread(self.sandboxes.sweep, self._sandbox_kept)
        except Exception as exc:  # noqa: BLE001 - tried again at a next check
            logger.warning(
                f"agent_session: the sandbox sweep failed ({type(exc).__name__}): "
                "it is tried again"
            )
            return False
        return True

    async def _sweep_again(self) -> None:
        """The checks' try again of a delete that failed: at the next check,
        then after 2, 4... more, 32 at most."""
        if not self._sweep_due or self.sandboxes is None:
            return
        if self._sweep_after > 0:
            self._sweep_after -= 1
            return
        self._sweep_due = False  # a delete that fails meanwhile sets it again
        if not await self._sweep():
            self._sweep_due = True
            self._sweep_after = self._sweep_wait
            self._sweep_wait = min(self._sweep_wait * 2, 32)

    async def _revoke_again(self) -> None:
        """The checks' try again of the credentials that a stopped agent's
        sandbox still holds. A session whose agent runs again holds new ones:
        the end of that agent takes them away. Under the sandbox's lock: an
        agent that starts meanwhile gets its sandbox, then its credentials,
        after the revoke."""
        for session_id, session in list(self._unrevoked.items()):
            lock = self._sandbox_lock(session_id)
            if lock.locked():
                continue  # it starts now: the next check sees what came of it
            async with lock:
                with self._lock:
                    live = self._lives.get(session_id)
                if live is not None and not live.stopping:
                    self._unrevoked.pop(session_id, None)
                    continue
                await asyncio.to_thread(self._revoke_credentials, session)

    def _sandbox_kept(self, session_id: str) -> bool:
        """For the sweep: a sandbox stays while its session is not final. One
        whose session cannot be read now stays too."""
        try:
            return self.store.get_session(session_id).state not in FINAL_STATES
        except StoredSessionNotFound:
            return False
        except Exception:  # noqa: BLE001 - in doubt, keep it
            return True

    async def _mcp_servers(self, live: _Live, profile: Profile) -> list[Any]:
        """ABI's MCP server for an agent with ABI tools (its profile's, and
        the Work tools of a session in a ``work:project``: ``session_tools``):
        a new session key (its id and reference on the session), in the
        header that ``CredentialDelivery`` gives (the real key from the local
        adapter, a placeholder from a sandbox's). Made before the launch: a
        sandbox's delivery needs the key before its process starts. None for
        an agent without tools, a session on an enrolled machine (no ABI tools
        there yet), or an engine with no MCP route, key adapter or credential
        delivery. ``_bring_up`` drops it for an agent that does not declare
        HTTP MCP servers."""
        tools = session_tools(live.session, profile)
        if not tools or live.session.machine_id:
            return []
        if self.mcp_url is None or self.mcp_keys is None or self.credentials is None:
            logger.warning(
                f"agent_session {live.session.id}: the session has ABI tools, and "
                "this engine gives no MCP server (mcp_url, credentials)"
            )
            return []
        key = await self._mint_key(live, tools)
        if key is None:
            return []
        # Before the call, as at the launch: a sandbox's delivery grants the
        # key to the sandbox, and a failed start revokes that grant too.
        live.credentials_given = True
        headers = await asyncio.to_thread(
            self.credentials.mcp_headers, live.session, key.value
        )
        if not headers:
            await self._drop_key(live, "no MCP headers")
            return []
        return [
            HttpMcpServer(
                type="http",
                name=MCP_SERVER_NAME,
                url=self.mcp_url,
                headers=[HttpHeader(name=k, value=v) for k, v in headers.items()],
            )
        ]

    async def _mint_key(
        self,
        live: _Live,
        tools: tuple[str, ...],
        *,
        previous: McpKeyRef | None = None,
    ) -> McpKey | None:
        """A new session key for ``live``'s agent. The session records it
        (with ``previous``, the key it replaces during its grace) before
        ``live`` names it: the MCP route takes only a recorded key. None when
        the agent stopped during the mint (the new key is revoked). A key
        that is not recorded is revoked, and a cancel during the mint revokes
        the key when the mint ends: no key stays active with no session that
        names it."""
        assert self.mcp_keys is not None
        session, now = live.session, self.clock.now()
        minting = asyncio.ensure_future(
            asyncio.to_thread(
                self.mcp_keys.mint,
                session,
                ref=self.ids.new("mcp_key"),
                tools=tools,
                expires_at=now + timedelta(seconds=self.settings.mcp_key_seconds),
            )
        )
        try:
            key = await asyncio.shield(minting)
        except asyncio.CancelledError:
            minting.add_done_callback(
                lambda done: self._revoke_minted(session, done, "agent stopped")
            )
            raise
        self._audit_key("minted", session, key.key_id, key.expires_at)
        if live.stopping or live.fenced:
            await asyncio.to_thread(
                self._revoke_key, session, key.key_id, "agent stopped"
            )
            return None
        recorded = live.session.mcp_key
        try:
            self._save(
                live,
                mcp_key=McpKeyRef(
                    key_id=key.key_id,
                    ref=key.ref,
                    expires_at=key.expires_at,
                    previous=previous,
                ),
            )
        except BaseException:
            # Not recorded (or not known to be): the session keeps its key.
            live.session = live.session.but(mcp_key=recorded)
            await asyncio.shield(
                asyncio.to_thread(self._revoke_key, session, key.key_id, "not recorded")
            )
            raise
        live.mcp_key, live.mcp_key_minted_at = key, now
        live.mcp_renew_at = now + timedelta(seconds=self.settings.mcp_key_seconds / 2)
        return key

    def _revoke_minted(
        self, session: Session, done: asyncio.Future[McpKey], reason: str
    ) -> None:
        """Revoke a key whose mint ended after its caller went away (in a
        thread of its own: the loop may be stopping)."""
        if done.cancelled() or done.exception() is not None:
            return
        threading.Thread(
            target=self._revoke_key,
            args=(session, done.result().key_id, reason),
            daemon=True,
        ).start()

    async def _drop_key(self, live: _Live, reason: str) -> None:
        """No key for this agent any more: the session names none, and the key
        is revoked."""
        key, live.mcp_key = live.mcp_key, None
        live.mcp_renew_at = None
        if key is None:
            return
        try:
            self._save(live, mcp_key=None)
        finally:
            await asyncio.shield(
                asyncio.to_thread(self._revoke_key, live.session, key.key_id, reason)
            )

    def _audit_key(
        self,
        what: str,
        session: Session,
        key_id: str,
        expires_at: datetime | None = None,
        reason: str | None = None,
    ) -> None:
        """The audit event of a key's mint or revocation: its id, never its value."""
        if self.audit is None:
            return
        from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
            AgentSessionMcpKeyMinted,
            AgentSessionMcpKeyRevoked,
        )

        try:
            if what == "minted":
                self.audit(
                    AgentSessionMcpKeyMinted(
                        user=session.owner,
                        session_id=session.id,
                        key_id=key_id,
                        expires_at=expires_at,
                    )
                )
            else:
                self.audit(
                    AgentSessionMcpKeyRevoked(
                        user=session.owner,
                        session_id=session.id,
                        key_id=key_id,
                        reason=reason,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - an audit never stops an agent
            logger.warning(
                f"agent_session {session.id}: key audit failed ({type(exc).__name__})"
            )

    def _revoke_key(self, session: Session, key_id: str, reason: str) -> None:
        """Revoke a session key (any thread). Never raised: a key that cannot
        be revoked still expires, and the MCP route refuses it once the
        session no longer names it."""
        if self.mcp_keys is None:
            return
        try:
            self.mcp_keys.revoke(session, key_id)
        except Exception as exc:  # noqa: BLE001 - logged by type only: no value
            logger.warning(
                f"agent_session {session.id}: key revocation failed "
                f"({type(exc).__name__})"
            )
            return
        self._audit_key("revoked", session, key_id, reason=reason)

    async def _offer_refused(self, live: _Live, at: str) -> AgentSessionError | None:
        """The refusal of the session's workspace offer (the feature, the model
        of its profile copy), or None. It reads the container of the start
        call, stored with the session. A refusal is audited; an offer that is not
        known (``ServiceNotRunningError``) refused nothing."""
        check = self.offer_refusal
        if check is None:
            return None
        session = live.session
        model = session.profile.model if session.profile is not None else None
        offered, live.offered = live.offered, False
        refusal = await asyncio.to_thread(check, session.container, model)
        not_known = isinstance(refusal, ServiceNotRunningError)
        if not_known and offered:
            return None
        if refusal is not None and not not_known:
            self._audit_refused(session, refusal, at)
        return refusal

    def _audit_refused(
        self, session: Session, refusal: AgentSessionError, at: str
    ) -> None:
        if self.audit is None:
            return
        from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
            AgentSessionOfferRefused,
        )

        self.audit(
            AgentSessionOfferRefused(
                user=session.owner,
                session_id=session.id,
                workspace_id=session.workspace_id,
                profile_id=session.profile_id,
                model=session.profile.model if session.profile is not None else None,
                reason=refusal.code.lower(),
                at=at,
            )
        )

    async def _login_withdrawn(self, live: _Live, turn_id: str) -> bool:
        """An agent on a login whose workspace no longer offers own logins:
        the turn is refused (``login_not_offered``) and the agent stops (its
        login's provider goes). The owner resumes it on another credential."""
        credential, chooser = live.credential, self.session_credentials
        if credential is None or not credential.is_login or chooser is None:
            return False
        offered = await asyncio.to_thread(chooser.offered, live.session.container)
        if offered:
            return False
        data: dict[str, Any] = {
            "code": "login_not_offered",
            "message": "Your own logins are not offered in this workspace any more: "
            "resume the session on another credential",
            "turn_id": turn_id,
        }
        with self._lock:
            if live.turn_id == turn_id:
                live.turn_id = None
                live.turn_content = None
                live.turn_source = None
            live.stopping = True
        try:
            self._emit(live, EventKind.ERROR, data)
        except _Fenced:
            pass
        await self._interrupt(live, "login not offered")
        return True

    def stop_on_login(self, login_id: str, reason: str) -> list[str]:
        """Stop at once each live agent that runs on ``login_id`` (its token
        was removed or replaced): its credentials go (the login's provider is
        deleted), an ``error`` event (``login_removed``), state ``stopped``.
        The ids of the sessions stopped. Nothing when no runner runs here."""
        if not self.running:
            return []
        return cast(list[str], self._call(self._stop_on_login(login_id, reason)))

    async def _stop_on_login(self, login_id: str, reason: str) -> list[str]:
        with self._lock:
            lives = [
                live
                for live in self._lives.values()
                if not live.stopping
                and live.credential is not None
                and live.credential.ref == login_id
            ]
            for live in lives:
                live.stopping = True  # a prompt now starts a new agent
        message = (
            "Your login was removed: resume the session on another credential"
            if reason == "removed"
            else "Your login's token was replaced: resume the session to use it"
        )

        async def stop(live: _Live) -> None:
            with use_call_context(live.context):
                try:
                    self._emit(
                        live,
                        EventKind.ERROR,
                        {"code": "login_removed", "reason": reason, "message": message},
                    )
                except _Fenced:
                    pass
                except Exception as exc:  # noqa: BLE001 - the agent still stops
                    logger.warning(
                        f"agent_session {live.session.id}: login_removed not "
                        f"written ({type(exc).__name__})"
                    )
                await self._interrupt(live, "login removed")
                await self._drop_failed(live)
                if self.credentials is not None and live.session.environment_id:
                    # Once more: a grant that ended after the stop goes too.
                    await asyncio.to_thread(self._revoke_credentials, live.session)

        await asyncio.gather(*(stop(live) for live in lives))
        return [live.session.id for live in lives]

    async def _agents_refused(
        self, waits: tuple[float, ...] = ()
    ) -> ServiceNotRunningError | None:
        """Why no agent may start now, or None. ``waits``: the seconds before
        each new try of a read that failed."""
        for wait in (*waits, None):
            try:
                await asyncio.to_thread(self.require_agents)
                return None
            except AgentsStopNotReadError as not_read:
                if wait is None:
                    return not_read
                await asyncio.sleep(wait)
            except ServiceNotRunningError as refusal:
                return refusal
        return None

    async def _refuse_all_stopped(
        self, live: _Live, refusal: ServiceNotRunningError
    ) -> None:
        """An agent that was to come up while all agents are stopped (or while
        that is not known): none starts. The error, and the state of a session
        with no agent. One that waited for a usage limit waits again when the
        stop was not read; else it waits no more: only a person starts it."""
        with self._lock:
            live.stopping = True
        wait = None
        if not isinstance(refusal, AgentsStoppedError) and live.prior_wait is not None:
            wait = self._wait_again(live, live.prior_wait)
        try:
            await self._stop_connection(live)
            self._emit(live, EventKind.ERROR, _refusal_data(refusal, live.turn_id))
            self._end_unstarted_turn(live, StopReason.ERROR)
            final = SessionState.STOPPED if wait else self._without_agent(live)
            if final in FINAL_STATES:
                await self._delete_sandbox(live.session)
            self._status(
                live,
                final,
                "usage limit"
                if wait
                else ALL_STOPPED
                if isinstance(refusal, AgentsStoppedError)
                else START_FAILED,
                runner=None,
                current_turn_id=None,
                usage_wait=wait,
            )
        except _Fenced:
            pass  # another engine holds it now: it writes the state
        finally:
            self._forget(live)

    def _offer_error(
        self, live: _Live, refusal: AgentSessionError, turn_id: str | None
    ) -> None:
        """The ``error`` event of a refused offer. The turn that the prompt
        reserved never starts: no ``turn_start``, nothing to the agent."""
        data: dict[str, Any] = {
            "code": "offer_refused",
            "reason": refusal.code,
            "message": str(refusal),
        }
        if turn_id is not None:
            data["turn_id"] = turn_id
        try:
            self._emit(live, EventKind.ERROR, data)
        finally:
            with self._lock:
                if turn_id is not None and live.turn_id == turn_id:
                    live.turn_id = None
                    live.turn_content = None
                    live.turn_source = None

    def _refuse_offer(
        self, live: _Live, refusal: AgentSessionError, turn_id: str | None
    ) -> None:
        """A resume or a prompt on ``stopped`` that the offer refuses: the
        error, and no agent; the session stays ``stopped``. A bring-up that
        replaces a live agent (the restart of a key renewal) found the session
        live: it is ``stopped`` now, as an idle stop leaves it (no runner, no
        session key), else it stays live with no agent and no engine stops it."""
        with self._lock:
            live.stopping = True
        try:
            self._offer_error(live, refusal, turn_id)
            session = live.session
            if session.state in LIVE_STATES:
                self._status(
                    live,
                    SessionState.STOPPED,
                    "offer refused",
                    runner=None,
                    current_turn_id=None,
                )
            elif (
                session.state == SessionState.STOPPED
                and session.acp_session_id is None
                and session.usage_wait is None
            ):
                # A first start whose usage wait ended (the runner took the
                # wait to continue it): with no ACP session and no wait it
                # cannot start again, so it is failed, as any first start
                # that did not start. It never had a sandbox.
                self._status(
                    live,
                    SessionState.FAILED,
                    "offer refused",
                    runner=None,
                    current_turn_id=None,
                )
        except _Fenced:
            pass  # another engine holds it now: it writes the state
        finally:
            self._forget(live)

    async def _fail_bring_up(
        self, live: _Live, exc: BaseException, *, load: bool
    ) -> None:
        stderr = live.connection.stderr_tail() if live.connection else ""
        with self._lock:
            live.stopping = True
        wait: UsageWait | None = None
        try:
            await self._stop_connection(live)
            if isinstance(exc, CredentialRefused):
                # No credential can run it (a usage limit, no login usable):
                # its own code, and no agent was started. At a usage limit
                # the session waits for the reset, then continues by itself.
                data = exc.event_data()
                if exc.event_code == "usage_limit":
                    wait = self._usage_wait(live, exc.resets_at)
                    data["continues_at"] = wait.until.isoformat()
            elif (
                isinstance(exc, GitIdentityNotReadError) and live.prior_wait is not None
            ):
                # The start after a usage limit: nobody asks for it again, so the
                # session waits again, with the same prompt, for a next try. Its own
                # code: ``resume_failed`` says that somebody must resume it.
                wait = self._wait_again(live, live.prior_wait)
                data = {
                    "code": "git_identity_not_read",
                    "message": NOT_READ_WAITS,
                    "continues_at": wait.until.isoformat(),
                }
            elif isinstance(exc, _ConversationLost):
                # The one failure that no later resume can clear. The session
                # stays ``stopped`` and its sandbox stays: who closes it reads
                # ``sandbox`` first.
                data = {
                    "code": "conversation_lost",
                    "message": _message(exc),
                    "sandbox": exc.sandbox,
                    "stderr": stderr[-STDERR_IN_ERRORS:],
                }
            else:
                data = {
                    "code": "resume_failed" if load else "start_failed",
                    "message": _message(exc),
                    "stderr": stderr[-STDERR_IN_ERRORS:],
                }
            self._emit(live, EventKind.ERROR, data)
            self._end_unstarted_turn(live, StopReason.ERROR)
            # A session that never had an agent session is failed (read only):
            # its sandbox goes. One that had stays stopped and readable, and
            # keeps its sandbox. One that waits for a usage limit stays
            # stopped, also before its first agent session.
            final = SessionState.STOPPED if wait else self._without_agent(live)
            if final in FINAL_STATES:
                await self._delete_sandbox(live.session)
            self._status(
                live,
                final,
                "usage limit" if wait else START_FAILED,
                runner=None,
                current_turn_id=None,
                usage_wait=wait,
            )
        finally:
            self._forget(live)

    @staticmethod
    def _without_agent(live: _Live) -> SessionState:
        """The state of a session whose agent stopped."""
        return (
            SessionState.STOPPED if live.session.acp_session_id else SessionState.FAILED
        )

    def _watch(self, live: _Live, connection: AgentConnection) -> None:
        async def watch() -> None:
            status = await connection.wait()
            await asyncio.sleep(0)  # a turn in progress reports the exit itself
            with self._lock:
                if (
                    live.stopping
                    or live.fenced
                    or live.turn_id is not None
                    or self._lives.get(live.session.id) is not live
                ):
                    return
                live.stopping = True  # from now on, a prompt starts a new agent
            with use_call_context(live.context):
                try:
                    await self._stop_connection(live)
                    self._close_requests(live, SERVICE_ACTOR)
                    if connection.lost:
                        # Its machine went offline: the agent did not stop by
                        # itself, and a prompt or a resume loads it again.
                        self._status(
                            live, SessionState.STOPPED, MACHINE_LOST, runner=None
                        )
                        return
                    self._emit(
                        live,
                        EventKind.ERROR,
                        {
                            "code": "agent_exit",
                            "message": f"The agent stopped (exit status {status})",
                            "stderr": connection.stderr_tail()[-STDERR_IN_ERRORS:],
                        },
                    )
                    self._status(
                        live, SessionState.STOPPED, "agent stopped", runner=None
                    )
                except _Fenced:
                    pass
                finally:
                    self._forget(live)

        self._spawn(live, watch())

    async def _stop_connection(self, live: _Live) -> None:
        live.stopping = True
        live.ready = False
        hub = live.tui
        if hub is not None and hub.ended is None:
            await hub.end(GiveBackReason.ERROR)  # each tab's stream ends
        client, live.client = live.client, None
        connection, live.connection = live.connection, None
        closing = [
            asyncio.ensure_future(target.close())
            for target in (client, connection)
            if target is not None
        ]
        if live.credentials_given and self.credentials is not None:
            # The agent's credentials end with it: idle stop, close, failure,
            # exit, engine shutdown. Never raised: the stop goes on.
            live.credentials_given = False
            closing.append(
                asyncio.ensure_future(
                    asyncio.to_thread(self._revoke_credentials, live.session)
                )
            )
        key, live.mcp_key = live.mcp_key, None
        live.mcp_renew_at = None
        record = live.session.mcp_key
        ended = {key.key_id} if key is not None else set()
        if record is not None and record.previous is not None:
            ended.add(record.previous.key_id)  # in its grace after a rotation
        for key_id in sorted(ended):
            # Its session keys too, at once: the MCP route refuses them now.
            closing.append(
                asyncio.ensure_future(
                    asyncio.to_thread(
                        self._revoke_key, live.session, key_id, "agent stopped"
                    )
                )
            )
        if closing:
            # A cancel of the caller does not stop the closes (no process stays).
            await asyncio.shield(asyncio.gather(*closing, return_exceptions=True))

    def _revoke_credentials(self, session: Session) -> None:
        assert self.credentials is not None
        try:
            self.credentials.revoke(session)
            self._unrevoked.pop(session.id, None)
        except Exception as exc:  # noqa: BLE001 - logged by type only: no value
            self._unrevoked[session.id] = session  # ``_revoke_again``
            logger.warning(
                f"agent_session {session.id}: credential revocation failed "
                f"({type(exc).__name__}): its grants stay in the sandbox until "
                "a later check, the next start or the close"
            )

    def _forget(self, live: _Live) -> None:
        """Drop a live session that has stopped (its writes are done)."""
        with self._lock:
            live.stopping = True
            if self._lives.get(live.session.id) is live:
                del self._lives[live.session.id]
        if live.text_timer is not None:
            live.text_timer.cancel()
            live.text_timer = None
        live.up.set()
        live.down.set()

    async def _drop(self, live: _Live) -> None:
        """Fenced: stop the agent and write nothing."""
        live.fenced = True
        live.stopping = True
        for task in list(live.tasks):
            if task is not asyncio.current_task():
                task.cancel()
        try:
            await self._stop_connection(live)
        finally:
            self._forget(live)

    async def _recover(self, live: _Live, exc: BaseException) -> None:
        """An unexpected error in a background task: the turn ends with
        ``error``, the agent stops, and the session is ``stopped``, so nothing
        stays locked in ``running``."""
        if live.recovering:
            return
        live.recovering = True
        try:
            await self._halt(live)  # its other tasks write nothing more
            if live.fenced:
                return
            turn_id = live.turn_id
            self._emit(
                live,
                EventKind.ERROR,
                {"code": "internal_error", "message": _message(exc)},
                turn_id=turn_id if live.active_turn == turn_id else None,
            )
            if turn_id is not None and live.active_turn == turn_id:
                self._end_turn(
                    live,
                    turn_id,
                    StopReason.ERROR,
                    state=self._without_agent(live),
                    runner=None,
                )
            else:
                self._end_unstarted_turn(live, StopReason.ERROR)
                self._close_requests(live, SERVICE_ACTOR)
                self._status(
                    live,
                    self._without_agent(live),
                    "internal error",
                    runner=None,
                    current_turn_id=None,
                )
        except _Fenced:
            pass  # closed meanwhile, or another runner's now
        except Exception as again:  # noqa: BLE001 - the store may be down too
            # The store keeps the turn open: the next bring-up ends it.
            logger.warning(f"agent_session {live.session.id}: recovery failed: {again}")
        finally:
            self._forget(live)

    # -- turns ------------------------------------------------------------------------

    async def _turn(self, live: _Live, turn_id: str) -> None:
        await live.up.wait()  # never before the agent is up
        if not live.up_ok or live.stopping or live.turn_id != turn_id:
            return  # the bring-up failed, or the turn was cancelled or closed
        if live.offer_checked_turn != turn_id:
            # Each prompt to a live agent: the offer may have changed.
            refusal = await self._offer_refused(live, "prompt")
            if refusal is not None:
                self._offer_error(live, refusal, turn_id)
                return
            if await self._login_withdrawn(live, turn_id):
                return
            if live.stopping or live.turn_id != turn_id:
                return  # cancelled or closed while the offer was read
        content = live.turn_content or []
        live.turn_task = asyncio.current_task()  # type: ignore[assignment]
        live.active_turn = turn_id
        self._emit(live, EventKind.TURN_START, {"turn_id": turn_id}, turn_id=turn_id)
        self._emit(
            live, EventKind.USER_MESSAGE, self._message_data(live), turn_id=turn_id
        )
        self._status(live, SessionState.RUNNING, current_turn_id=turn_id)
        client = live.client
        acp_session_id = live.session.acp_session_id
        if client is None or acp_session_id is None:
            raise RuntimeError("The agent is up but has no client")
        blocks: list[Any] = [_acp_block(block) for block in content]
        profile = live.session.profile
        with_prompt = (
            live.prompt_pending and profile is not None and bool(profile.prompt)
        )
        if with_prompt and profile is not None:
            # A program with no prompt method of its own: the profile's prompt
            # is the first text block of the first prompt (not a user message).
            # It stays pending until a prompt with it returns: a turn that
            # fails, is cancelled or loses its agent gives it to the next one.
            blocks.insert(0, TextContentBlock(type="text", text=profile.prompt))
        try:
            response = await client.prompt(session_id=acp_session_id, prompt=blocks)
            if with_prompt:
                live.prompt_pending = False
        except asyncio.CancelledError:
            raise
        except RequestError as exc:  # the agent answered with an error: it lives
            signal = limit_signal(exc.data)
            if signal is not None and await self._usage_limited(live, turn_id, signal):
                return
            self._emit(
                live,
                EventKind.ERROR,
                {"code": "acp_error", "message": _message(exc)},
                turn_id=turn_id,
            )
            self._end_turn(live, turn_id, StopReason.ERROR)
            return
        except Exception as exc:  # noqa: BLE001 - the stream to the agent is lost
            await self._agent_lost(live, turn_id, exc)
            return
        self._flush_text(live)
        usage = response.usage
        if usage is not None:
            tokens = {
                "input": usage.input_tokens,
                "output": usage.output_tokens,
                "total": usage.total_tokens,
                "thought": usage.thought_tokens,
                "cache_read": usage.cached_read_tokens,
                "cache_write": usage.cached_write_tokens,
            }
            self._emit(
                live,
                EventKind.USAGE,
                {"tokens": {k: v for k, v in tokens.items() if v is not None}},
                turn_id=turn_id,
            )
        try:
            reason = StopReason(response.stop_reason)
        except ValueError:
            reason = StopReason.END_TURN  # a stop reason of a later ACP version
        self._end_turn(live, turn_id, reason)

    def _end_turn(
        self,
        live: _Live,
        turn_id: str,
        reason: StopReason,
        *,
        state: SessionState | None = None,
        detail: str | None = None,
        **changes: Any,
    ) -> None:
        live.active_turn = turn_id
        self._flush_text(live)
        self._close_requests(live, SERVICE_ACTOR)
        self._emit(
            live,
            EventKind.TURN_END,
            {"turn_id": turn_id, "stop_reason": reason.value},
            turn_id=turn_id,
            on_stored=lambda: self._turn_done(live, turn_id),
        )
        self._status(
            live, state or SessionState.IDLE, detail, current_turn_id=None, **changes
        )

    def _end_unstarted_turn(self, live: _Live, reason: StopReason) -> None:
        """A reserved turn that never reached the agent (its bring-up failed, a
        cancel came first): its start, its prompt and its end, so the history
        stays whole. The session's state does not change."""
        turn_id = live.turn_id
        if turn_id is None or live.active_turn == turn_id:
            return
        content = live.turn_content or []

        def started() -> None:
            live.active_turn = turn_id  # stored: an error now ends it, once

        self._emit(
            live,
            EventKind.TURN_START,
            {"turn_id": turn_id},
            turn_id=turn_id,
            on_stored=started,
        )
        data = self._message_data(live)
        data["content"] = content
        self._emit(live, EventKind.USER_MESSAGE, data, turn_id=turn_id)
        self._emit(
            live,
            EventKind.TURN_END,
            {"turn_id": turn_id, "stop_reason": reason.value},
            turn_id=turn_id,
            on_stored=lambda: self._turn_done(live, turn_id),
        )

    def _turn_done(self, live: _Live, turn_id: str) -> None:
        """The turn's end is stored: nothing ends it again."""
        live.active_turn = None
        with self._lock:
            if live.turn_id == turn_id:
                live.turn_id = None
                live.turn_content = None
                live.turn_source = None
                live.turn_task = None

    def _stored_end(self, session: Session, turn_id: str) -> StopReason | None:
        """How ``turn_id`` ended, when the store has its end among the session's
        newest events (an end whose session write failed); None: it has none."""
        recent = self.store.read_events(
            session.id, after_seq=max(0, session.last_seq - 50), limit=100
        )
        for event in recent:
            if (
                event.kind == EventKind.TURN_END
                and event.data.get("turn_id") == turn_id
            ):
                return StopReason(event.data["stop_reason"])
        return None

    async def _agent_lost(self, live: _Live, turn_id: str, exc: BaseException) -> None:
        with self._lock:
            live.stopping = True
        connection = live.connection
        status = None
        if connection is not None:
            with contextlib.suppress(Exception):
                status = await asyncio.wait_for(connection.wait(), timeout=2)
        if connection is not None and connection.lost:
            # Its machine went offline during the turn: not an agent exit. The
            # turn ends ``interrupted`` and the session stays, to resume there.
            try:
                await self._stop_connection(live)
                self._end_turn(
                    live,
                    turn_id,
                    StopReason.INTERRUPTED,
                    state=self._without_agent(live),
                    detail=MACHINE_LOST,
                    runner=None,
                )
            finally:
                self._forget(live)
            return
        stderr = connection.stderr_tail() if connection else ""
        try:
            self._emit(
                live,
                EventKind.ERROR,
                {
                    "code": "agent_exit",
                    "message": f"The agent stopped (exit status {status}): {_message(exc)}",
                    "stderr": stderr[-STDERR_IN_ERRORS:],
                },
                turn_id=turn_id,
            )
            await self._stop_connection(live)
            self._end_turn(
                live, turn_id, StopReason.ERROR, state=SessionState.STOPPED, runner=None
            )
        finally:
            self._forget(live)

    async def _cancel(self, live: _Live, by: str) -> bool:
        try:
            return await self._cancel_turn(live, by)
        except _Fenced:
            await self._drop(live)
            return False

    async def _cancel_turn(self, live: _Live, by: str) -> bool:
        if live.predecessor is not None:
            # A new agent that waits for the old one: the old one writes its
            # last events first, and this one reads the store after them.
            await self._settle(live)
        turn_id = live.turn_id
        if turn_id is None or live.stopping:
            return False
        if live.active_turn != turn_id:
            # Not sent to the agent yet (it may still start): the turn ends
            # here, and its task finds it ended. The agent goes on.
            self._end_unstarted_turn(live, StopReason.CANCELLED)
            return True
        client = live.client
        acp_session_id = live.session.acp_session_id
        if client is not None and acp_session_id is not None:
            with contextlib.suppress(Exception):
                await client.cancel(session_id=acp_session_id)
        # ACP: the client answers each open permission request with ``cancelled``.
        with self._lock:
            requests, live.requests = live.requests, {}
            live.requests_closed += 1
        for request in requests.values():
            _resolve(request.future, (None, by))
        return True

    async def _halt(self, live: _Live) -> None:
        """Stop a live session's tasks and its agent (close, interruption)."""
        with self._lock:
            live.stopping = True
        current = asyncio.current_task()
        tasks = [task for task in live.tasks if task is not current]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(BaseException):
                await task
        await self._stop_connection(live)

    async def _cancel_and_halt(self, live: _Live, by: str) -> bool:
        """Stop a live session's agent after its turn (a takeover, a stop). The
        turn is cancelled first (ACP ``session/cancel``; open requests answer
        ``cancelled``), so the agent's own history has its end; it gets
        ``takeover_cancel_seconds`` for that, then the caller ends it. True
        when there was a turn."""
        live.ending = True
        cancelled = live.turn_id is not None
        if cancelled:
            await self._cancel_turn(live, by)
            turn = live.turn_task
            if turn is not None and not turn.done():
                await asyncio.wait(
                    {turn}, timeout=self.settings.takeover_cancel_seconds
                )
        await self._halt(live)
        await self._settle(live)
        return cancelled

    async def _settle(self, live: _Live) -> None:
        """After ``_halt``: the predecessor is down, and ``live.session`` is the
        stored one, at its newest event."""
        if live.predecessor is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(live.predecessor.down.wait(), CLOSE_TIMEOUT)
            live.predecessor = None
        live.session = self._fresh(live.session.id)

    async def _close(self, session: Session, by: str) -> Session:
        try:
            closed = await self._close_session(session, by)
        except _Fenced:
            raise SessionClosedError(
                f"Session {session.id} is closed, or held by another engine"
            ) from None
        if closed.state in FINAL_STATES:
            # The files first: the sandbox is still there to remove them from.
            await self._remove_files(closed)
            await self._delete_sandbox(closed)  # a close done again tries again
        return closed

    async def _close_session(self, session: Session, by: str) -> Session:
        with self._lock:
            live = self._lives.get(session.id)
            if live is not None:
                # In the same hold: no give-back of its TUI (its exit, a
                # button) starts a new live session after this.
                live.stopping = True
        if live is None:
            current = self._fresh(session.id)
            if current.state in FINAL_STATES:
                return current
            if current.runner not in (None, self.instance_id):
                raise SessionClosedError(f"Session {session.id} runs on another engine")
            live = _Live(session=current, context=_current_context())
            self._close_lease(live, by)
            # No agent answers its requests: they close with the session.
            with self._waits_closed_after(current):
                self._status(
                    live,
                    SessionState.CLOSED,
                    f"closed by {by}",
                    runner=None,
                    current_turn_id=None,
                    open_requests=(),
                    taken_requests=(),
                )
            return live.session
        try:
            if live.tui is not None:
                await live.tui.end(GiveBackReason.CLOSE.value)
            await self._halt(live)
            await self._settle(live)
            if live.session.state in FINAL_STATES:
                return live.session
            if live.terminal:
                live.holder = live.holder or by
            self._close_lease(live, by)
            turn_id = live.turn_id
            if turn_id is not None and live.active_turn == turn_id:
                self._end_turn(
                    live,
                    turn_id,
                    StopReason.CANCELLED,
                    state=SessionState.CLOSED,
                    detail=f"closed by {by}",
                    runner=None,
                )
            else:
                self._end_unstarted_turn(live, StopReason.CANCELLED)
                self._close_requests(live, SERVICE_ACTOR)
                self._status(
                    live,
                    SessionState.CLOSED,
                    f"closed by {by}",
                    runner=None,
                    current_turn_id=None,
                )
            return live.session
        finally:
            self._forget(live)

    def _close_lease(self, live: _Live, by: str) -> None:
        """Before a close: a TUI's lease ends (``give_back``, reason
        ``close``, nothing imported), and so does an import that waits (its
        own reason and ``by``: a give-back that ended the lease already, or an
        engine stop). The session is taken over only while it has a lease. A
        takeover that did not finish leaves no event."""
        session = live.session
        mark = session.import_mark
        taken = session.state == SessionState.TAKEN_OVER and session.lease is not None
        if taken or (mark is not None and mark.reason is not None):
            self._emit(
                live,
                EventKind.GIVE_BACK,
                {
                    "reason": GiveBackReason.CLOSE.value
                    if taken or mark is None
                    else mark.reason,
                    "by": by if taken or mark is None else (mark.by or by),
                    "import": ImportResult.NONE.value,
                    "count": 0,
                },
                lease=None,
                import_mark=None,
            )
            if taken:
                self._audit_terminal(
                    "given_back", live, reason=GiveBackReason.CLOSE.value, by=by
                )
        elif mark is not None or session.lease is not None:
            self._save(live, lease=None, import_mark=None)

    async def _stop_agent(
        self, session: Session, by: str, terminal: bool = False
    ) -> tuple[Session, bool]:
        stopped, cancelled = await self._stop_live(session, by, terminal)
        if stopped.usage_wait is not None and session.id not in self._lives:
            # It met a usage limit just before: it must not start again by
            # itself at the reset.
            stopped = await self._stop_without_agent(session, by)
        return stopped, cancelled

    async def _stop_live(
        self, session: Session, by: str, terminal: bool = False
    ) -> tuple[Session, bool]:
        with self._lock:
            live = self._lives.get(session.id)
            going = live is not None and live.stopping
        if live is None:
            return await self._stop_without_agent(session, by), False
        if going:
            # It stops already (idle, a close): its place is free once it is down.
            await asyncio.wait_for(live.down.wait(), CLOSE_TIMEOUT)
            return self._fresh(session.id), False
        if live.terminal and terminal:
            with self._lock:
                live.stopping = True
            await self._interrupt(live, ASKED_STOP)
            return self._fresh(session.id), False
        if live.terminal:
            # Its owner holds it, or takes it over now: not this stop's to end.
            return live.session, False
        try:
            cancelled = await self._cancel_and_halt(live, by)
            if live.fenced or live.session.state in FINAL_STATES:
                return live.session, cancelled
            if self._without_agent(live) in FINAL_STATES:
                # Stopped before its agent session: nothing loads it again.
                await self._delete_sandbox(live.session)
            self._end_without_agent(live, StopReason.CANCELLED, ASKED_STOP)
            return live.session, cancelled
        except _Fenced:
            await self._drop(live)
            return self._fresh(session.id), False
        finally:
            self._forget(live)

    async def _stop_without_agent(self, session: Session, by: str) -> Session:
        """A stop of a session with no agent here: nothing to stop. One that
        waits for a usage limit waits no more: its agent must not start again
        by itself."""
        current = self._fresh(session.id)
        if current.state in LIVE_STATES and current.runner not in (
            None,
            self.instance_id,
        ):
            raise ServiceNotRunningError(f"Session {session.id} runs on another engine")
        if current.state != SessionState.STOPPED or current.usage_wait is None:
            return current
        live = _Live(session=current, context=_current_context())
        with contextlib.suppress(_Fenced):  # it starts again now, or it is closed
            self._status(
                live,
                self._without_agent(live),
                ASKED_STOP,
                runner=None,
                usage_wait=None,
            )
        stopped = self._fresh(session.id)
        if stopped.state in FINAL_STATES:  # a first start: nothing loads it again
            await self._delete_sandbox(stopped)
        return stopped

    def _end_without_agent(self, live: _Live, reason: StopReason, detail: str) -> None:
        """After ``_halt`` and ``_settle``: the turn ends with ``reason``, the
        open requests close, and the session has the state of one whose agent
        stopped."""
        final = self._without_agent(live)
        turn_id = live.turn_id
        if turn_id is not None and live.active_turn == turn_id:
            self._end_turn(
                live, turn_id, reason, state=final, detail=detail, runner=None
            )
        else:
            self._end_unstarted_turn(live, reason)
        if live.session.state != final or live.session.runner is not None:
            self._close_requests(live, SERVICE_ACTOR)
            self._status(live, final, detail, runner=None, current_turn_id=None)

    async def _interrupt(self, live: _Live, detail: str) -> None:
        try:
            if live.tui is not None:
                await live.tui.end(GiveBackReason.ENGINE_STOP.value)
            await self._halt(live)
            if live.fenced:
                return
            await self._settle(live)
            if live.session.state in FINAL_STATES:
                return
            if live.terminal:
                # A TUI, or a takeover not done: no turn runs. The import of
                # the TUI's turns waits for the next ``session/load``.
                taken = live.session.state == SessionState.TAKEN_OVER
                self._status(
                    live,
                    SessionState.STOPPED,
                    detail,
                    runner=None,
                    current_turn_id=None,
                    **self._lease_end(live, GiveBackReason.ENGINE_STOP, SERVICE_ACTOR),
                )
                if taken:
                    self._audit_terminal(
                        "given_back",
                        live,
                        reason=GiveBackReason.ENGINE_STOP.value,
                        by=SERVICE_ACTOR,
                    )
                return
            self._end_without_agent(live, StopReason.INTERRUPTED, detail)
        except _Fenced:
            pass
        except Exception as exc:  # noqa: BLE001 - every other session still stops
            logger.warning(
                f"agent_session {live.session.id}: interrupting it failed: {exc}"
            )
        finally:
            self._forget(live)

    async def _drop_failed(self, live: _Live) -> None:
        """An agent interrupted before its agent session is ``failed``: nothing
        loads it again, so its sandbox goes."""
        if not live.fenced and live.session.state in FINAL_STATES:
            await self._delete_sandbox(live.session)

    async def _interrupt_all(self, detail: str) -> None:
        with self._lock:
            lives = list(self._lives.values())
            for live in lives:
                live.stopping = True  # no give-back starts a new live session
        await asyncio.gather(*(self._interrupt(live, detail) for live in lives))

        # An agent that still opens has no live session to stop it: stop it here.
        async def stop_opening(opening: asyncio.Future[AgentConnection]) -> None:
            try:
                connection = await asyncio.wait_for(
                    asyncio.shield(opening), CLOSE_TIMEOUT
                )
                await connection.close()
            except Exception as exc:  # noqa: BLE001 - shutdown goes on
                logger.warning(f"agent_session: an opening agent did not stop: {exc}")

        await asyncio.gather(*(stop_opening(o) for o in list(self._opening)))

    async def _end_live(self, live: _Live, data: dict[str, Any], detail: str) -> None:
        """End ``live`` (``stopping`` already) now: the error that says why, its
        turn ``interrupted``, its agent or terminal stopped, its credentials taken
        away, and the session ``stopped`` (``failed``, and its sandbox goes, when
        it had no agent session yet)."""
        with use_call_context(live.context):
            try:
                self._emit(live, EventKind.ERROR, data, turn_id=live.active_turn)
            except _Fenced:
                pass
            except Exception as exc:  # noqa: BLE001 - the agent still stops
                logger.warning(
                    f"agent_session {live.session.id}: {data.get('code')} not "
                    f"written ({type(exc).__name__})"
                )
            await self._interrupt(live, detail)
            await self._drop_failed(live)

    async def _stop_all(self, by: str, ended: list[str] | None = None) -> list[str]:
        ended = [] if ended is None else ended
        with self._lock:
            lives = [live for live in self._lives.values() if not live.stopping]
            # One that stops already is waited for: it may be a restart's first
            # half (a key renewal), whose second half finds the stop.
            going = [live for live in self._lives.values() if live.stopping]
            for live in lives:
                live.stopping = True  # a prompt now starts a new agent: refused
            # Nothing keeps one of them alive from here on.
            ended.extend(live.session.id for live in lives)

        async def down(live: _Live) -> None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(live.down.wait(), CLOSE_TIMEOUT)

        refusal = _refusal_data(AgentsStoppedError())
        await asyncio.gather(
            *(self._end_live(live, refusal, ALL_STOPPED) for live in lives),
            *(down(live) for live in going),
        )
        await self._end_waits(by)
        return ended

    async def _end_waits(self, by: str) -> None:
        """No session starts again by itself at the end of a usage limit. Waits
        that cannot be read stay, and start no agent while all are stopped: the
        next check (``_check_standing``) tries again."""
        try:
            waiting = await asyncio.to_thread(
                lambda: list(
                    self.store.sessions_waiting(
                        self.clock.now() + timedelta(days=EVERY_WAIT_DAYS)
                    )
                )
            )
        except Exception as exc:  # noqa: BLE001 - the agents are ended all the same
            logger.warning(
                "agent_session: the sessions that wait for a usage limit were not "
                f"read, so their waits were not ended ({type(exc).__name__})"
            )
            return
        for session in waiting:
            try:
                await self._stop_without_agent(session, by)
            except Exception as exc:  # noqa: BLE001 - the others still end
                # Not lost: a wait that ends while all agents are stopped starts none.
                logger.warning(
                    f"agent_session {session.id}: its usage wait was not ended "
                    f"({type(exc).__name__})"
                )

    async def _standing_loop(self) -> None:
        """On its own timer: what the other checks wait for (a sandbox, a login's
        vendor) never makes this one late."""
        while True:
            await asyncio.sleep(self.settings.standing_check_seconds)
            try:
                with as_service_account("engine"):
                    await self._check_standing()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"agent_session: the check of the live agents failed ({type(exc).__name__})"
                )

    async def _check_standing(self) -> list[str]:
        """Each live agent, checked again. All agents stopped (by this engine or
        by another one): each one ends. Else one ends when its workspace does
        not offer it any more, or its person may not use it any more (suspended,
        a right taken away). A check that could not be made ends nothing: the
        next one asks again."""
        halted = await self._agents_refused()
        if isinstance(halted, AgentsStoppedError):
            return await self._stop_all(SERVICE_ACTOR)
        check = self.standing
        if check is None:
            return []
        with self._lock:
            lives = [live for live in self._lives.values() if not live.stopping]
        gate = asyncio.Semaphore(STANDING_CHECKS)

        async def ask(live: _Live) -> AgentSessionError | None:
            async with gate:
                try:
                    return await asyncio.to_thread(check, live.session, live.context)
                except Exception as exc:  # noqa: BLE001 - not known: nothing ends
                    logger.warning(
                        f"agent_session {live.session.id}: whether it may go on could "
                        f"not be checked ({type(exc).__name__})"
                    )
                    return None

        ends: list[tuple[_Live, AgentSessionError]] = []
        for live, refusal in zip(
            lives, await asyncio.gather(*(ask(live) for live in lives)), strict=True
        ):
            if refusal is None or isinstance(refusal, ServiceNotRunningError):
                continue
            with self._lock:
                if live.stopping or self._lives.get(live.session.id) is not live:
                    continue
                live.stopping = True
            self._audit_refused(live.session, refusal, "check")
            ends.append((live, refusal))
        # Together: one agent that stops slowly keeps no other one alive.
        await asyncio.gather(
            *(
                self._end_live(live, _refusal_data(refusal), NOT_ALLOWED_NOW)
                for live, refusal in ends
            )
        )
        return [live.session.id for live, _refusal in ends]

    async def _adopt_leftovers(self) -> None:
        """Sessions in a live state that no live runner holds (a crashed engine,
        or one that stopped between two writes): their turn ends with
        ``interrupted``, their waits close, they become ``stopped``."""
        for session in list(self.store.sessions_in_states(LIVE_STATES)):
            if session.runner == self.instance_id:
                continue
            try:
                # Claim it first: the runner it names, if it still runs, is
                # fenced at its next write, before this one writes events.
                claimed = self.store.put_session(session.but(runner=self.instance_id))
                record = claimed.mcp_key
                while record is not None:
                    # The crashed agent's session keys end with it.
                    self._revoke_key(claimed, record.key_id, ENGINE_RESTART)
                    record = record.previous
                newest = self.store.newest_seq(claimed)
                live = _Live(
                    session=claimed.but(last_seq=newest), context=_current_context()
                )
                final = self._without_agent(live)
                # A TUI that ran there ended with its engine: the import of its
                # turns waits for the next ``session/load``.
                taken = claimed.state == SessionState.TAKEN_OVER
                live.holder = claimed.lease.holder if claimed.lease else None
                lease_end = self._lease_end(
                    live, GiveBackReason.ENGINE_STOP, SERVICE_ACTOR
                )
                left = session.current_turn_id
                ended = None if left is None else self._stored_end(live.session, left)
                if ended is not None:
                    # Its end is stored (a session write failed after it).
                    with self._waits_closed_after(session):
                        self._status(
                            live,
                            final,
                            ENGINE_RESTART,
                            runner=None,
                            current_turn_id=None,
                            open_requests=(),
                            taken_requests=(),
                            last_stop_reason=ended,
                            **lease_end,
                        )
                elif left is not None:
                    live.turn_id = live.active_turn = left
                    self._end_turn(
                        live,
                        left,
                        StopReason.INTERRUPTED,
                        state=final,
                        detail=ENGINE_RESTART,
                        runner=None,
                        **lease_end,
                    )
                else:
                    self._close_requests(live, SERVICE_ACTOR)
                if live.session.state != final or live.session.runner is not None:
                    self._status(
                        live,
                        final,
                        ENGINE_RESTART,
                        runner=None,
                        current_turn_id=None,
                        **lease_end,
                    )
                if taken:
                    self._audit_terminal(
                        "given_back",
                        live,
                        reason=GiveBackReason.ENGINE_STOP.value,
                        by=SERVICE_ACTOR,
                    )
                if (
                    self.credentials is not None
                    and live.session.environment_id
                    and not live.session.machine_id
                ):
                    # The crashed engine's grants are in the sandbox: no agent
                    # runs there now.
                    await asyncio.to_thread(self._revoke_credentials, live.session)
            except (_Fenced, StoreConflict):
                logger.info(f"agent_session {session.id}: another engine cleaned it")
            except Exception as exc:  # noqa: BLE001 - one session never stops the start
                logger.warning(f"agent_session {session.id}: cleanup failed: {exc}")
        if self.sandboxes is not None:
            # The sandboxes of sessions that are closed, failed or gone (a close
            # or a failed start whose delete did not happen).
            if not await self._sweep():
                self._sweep_soon()

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.idle_check_seconds)
            try:
                with as_service_account("engine"):
                    await self._stop_idle()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"agent_session: idle check failed: {exc}")
            try:
                with as_service_account("engine"):
                    await self._renew_keys()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"agent_session: key renewal failed ({type(exc).__name__})"
                )
            try:
                with as_service_account("engine"):
                    await self._sweep_again()
                    await self._revoke_again()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"agent_session: the clean-up failed ({type(exc).__name__})"
                )
            try:
                await self._renew_git_credentials()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"agent_session: git credentials not renewed ({type(exc).__name__})"
                )
            try:
                with as_service_account("engine"):
                    await self._watch_logins()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"agent_session: the logins' usage check failed ({type(exc).__name__})"
                )
            try:
                with as_service_account("engine"):
                    await self._continue_waits()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"agent_session: the usage waits' check failed ({type(exc).__name__})"
                )

    async def _stop_idle(self) -> list[str]:
        now = self.clock.now()
        stopping: list[_Live] = []
        unwatched: list[_Live] = []  # TUIs with no tab for too long
        with self._lock:
            for live in self._lives.values():
                if live.tui is not None:
                    lease = live.session.lease
                    if live.stopping or lease is None or live.tui.tab_count:
                        continue
                    since = lease.browser_at or lease.since
                    if (
                        now - since
                    ).total_seconds() >= self.settings.no_browser_seconds:
                        unwatched.append(live)
                    continue
                if (
                    live.stopping
                    or not live.ready
                    or live.turn_id is not None
                    or live.requests
                ):
                    continue
                idle = (now - live.session.last_activity_at).total_seconds()
                if idle >= self.settings.idle_stop_seconds:
                    live.stopping = True  # from now on, a prompt starts a new agent
                    stopping.append(live)
        for live in stopping:
            try:
                await self._stop_connection(live)
                self._status(live, SessionState.STOPPED, IDLE_STOP, runner=None)
            except _Fenced:
                pass
            except Exception as exc:  # noqa: BLE001 - the other agents still stop
                logger.warning(f"agent_session {live.session.id}: idle stop: {exc}")
            finally:
                self._forget(live)
        for live in unwatched:
            try:
                with use_call_context(live.context):
                    await self._end_tui(live, GiveBackReason.NO_BROWSER, SERVICE_ACTOR)
            except Exception as exc:  # noqa: BLE001 - the other ones still end
                logger.warning(
                    f"agent_session {live.session.id}: no-browser give-back failed "
                    f"({type(exc).__name__})"
                )
        return [live.session.id for live in (*stopping, *unwatched)]

    # -- session keys ----------------------------------------------------------------

    async def _renew_keys(self) -> list[str]:
        """End the grace of the keys that a rotation replaced (revoked now),
        then renew each session key that is due (past half its life, or the
        next try after a failure); the ids of the sessions renewed."""
        now = self.clock.now()
        graced: list[_Live] = []
        due: list[_Live] = []
        with self._lock:
            for live in self._lives.values():
                if live.stopping or live.renewing or not live.ready:
                    continue
                record = live.session.mcp_key
                if (
                    record is not None
                    and record.previous is not None
                    and record.previous.expires_at <= now
                ):
                    graced.append(live)
                if (
                    live.mcp_key is not None
                    and live.mcp_renew_at is not None
                    and now >= live.mcp_renew_at
                ):
                    live.renewing = True
                    due.append(live)
        for live in graced:
            try:
                with use_call_context(live.context):
                    await self._end_grace(live)
            except _Fenced:
                await self._drop(live)
            except Exception as exc:  # noqa: BLE001 - tried again at the next check
                logger.warning(
                    f"agent_session {live.session.id}: the end of a key's grace "
                    f"failed ({type(exc).__name__})"
                )
        renewed: list[str] = []
        for live in due:
            try:
                with use_call_context(live.context):
                    if await self._renew_key(live, now):
                        renewed.append(live.session.id)
            except _Fenced:
                await self._drop(live)
            except Exception as exc:  # noqa: BLE001 - the other keys still renew
                self._renewal_failed(live, now)
                logger.warning(
                    f"agent_session {live.session.id}: key renewal failed "
                    f"({type(exc).__name__})"
                )
            finally:
                live.renewing = False
        return renewed

    async def _end_grace(self, live: _Live) -> None:
        """The key a rotation replaced is no longer taken: the session drops
        it, and it is revoked (also when the write fails: the route checks the
        key at IAM first)."""
        record = live.session.mcp_key
        if record is None or record.previous is None:
            return
        try:
            self._save(live, mcp_key=replace(record, previous=None))
        finally:
            await asyncio.shield(
                asyncio.to_thread(
                    self._revoke_key, live.session, record.previous.key_id, "renewed"
                )
            )

    def _renewal_failed(self, live: _Live, now: datetime) -> None:
        """The next try of a failed renewal: later each time (no loop of
        mints and revocations at each check)."""
        live.mcp_failures += 1
        delay = min(
            RENEW_RETRY_SECONDS * 2 ** (live.mcp_failures - 1), RENEW_RETRY_MAX_SECONDS
        )
        live.mcp_renew_at = now + timedelta(seconds=delay)

    async def _renew_key(self, live: _Live, now: datetime) -> bool:
        """Renew ``live``'s key. A delivery that rotates gets the new key under
        the live agent. Else, and when rotations keep failing and the key is
        near its expiry, the agent restarts between turns with
        ``session/load``, if it can load its session."""
        old = live.mcp_key
        profile = live.session.profile
        delivery = self.credentials
        if old is None or profile is None or delivery is None:
            return False
        agent = live.session.agent
        can_restart = bool(agent and agent.load_session and live.session.acp_session_id)
        near_expiry = old.expires_at - now <= timedelta(
            seconds=self.settings.mcp_key_seconds / 4
        )
        if delivery.rotates_live and not (
            live.mcp_failures and near_expiry and can_restart
        ):
            return await self._rotate_key(
                live, old, session_tools(live.session, profile), delivery, now
            )
        if can_restart:
            return await self._restart_for_key(live)
        # No rotation, and the agent cannot load its session: a restart would
        # end the session. The key expires with its life; then the agent's
        # ABI tools are refused until it starts again.
        logger.warning(
            f"agent_session {live.session.id}: the session key cannot be renewed "
            "(no rotation, and the agent cannot load its session): it expires "
            f"at {old.expires_at.isoformat()}"
        )
        live.mcp_renew_at = None
        return False

    async def _rotate_key(
        self,
        live: _Live,
        old: McpKey,
        tools: tuple[str, ...],
        delivery: CredentialDelivery,
        now: datetime,
    ) -> bool:
        """A new key under the live agent. The old key stays taken for
        ``mcp_key_grace_seconds`` (the agent may send it for some seconds
        more), then ``_end_grace`` revokes it. A failed rotation puts the old
        key back and revokes the new one."""
        old_minted_at = live.mcp_key_minted_at
        grace = McpKeyRef(
            key_id=old.key_id,
            ref=old.ref,
            expires_at=min(
                old.expires_at,
                now + timedelta(seconds=self.settings.mcp_key_grace_seconds),
            ),
        )
        key = await self._mint_key(live, tools, previous=grace)
        if key is None:
            return False  # stopped during the mint
        try:
            rotated = await asyncio.to_thread(delivery.rotate, live.session, key.value)
        except Exception as exc:  # noqa: BLE001 - by type only: no value
            logger.warning(
                f"agent_session {live.session.id}: key rotation failed "
                f"({type(exc).__name__})"
            )
            rotated = False
        if live.stopping or live.fenced:
            return False  # ``_stop_connection`` revokes both keys
        if rotated:
            live.mcp_failures = 0
            return True
        # The agent keeps the old key: the session names it again. One failure
        # is counted, also when the write fails: then ``live`` names the old
        # key in memory, so the end of a grace never revokes the agent's key.
        live.mcp_key, live.mcp_key_minted_at = old, old_minted_at
        self._renewal_failed(live, now)
        try:
            self._save(live, mcp_key=old.record)
        except _Fenced:
            raise
        except Exception as exc:  # noqa: BLE001 - the next try writes it
            live.session = live.session.but(mcp_key=old.record)
            logger.warning(
                f"agent_session {live.session.id}: the session's key was not "
                f"written back after a failed rotation ({type(exc).__name__})"
            )
        finally:
            await asyncio.shield(
                asyncio.to_thread(
                    self._revoke_key, live.session, key.key_id, "rotation failed"
                )
            )
        return False

    @staticmethod
    def _successor(live: _Live) -> _Live:
        """The live session that starts the agent of ``live`` again (a key
        renewal, the end of a TUI), in the same call context. An agent that
        the runner moved, or started again after a usage wait (``moving``: its
        context is the engine's, not its owner's in person), stays on the
        login it runs on: the restart keeps ``moving`` and names that login,
        so it never goes to the organisation's key by itself."""
        fresh = _Live(
            session=live.session,
            context=live.context,
            asked=live.asked,
            predecessor=live,
        )
        fresh.identity = live.identity
        if live.moving:
            fresh.moving = True
            credential = live.credential
            if credential is not None and credential.login is not None:
                fresh.credential_choice = credential.ref
        return fresh

    async def _restart_for_key(self, live: _Live) -> bool:
        """No rotation under a live agent: between turns only (no turn, no
        open request), stop it and load its session again; the new agent gets
        a new key in its header. With a turn, the next check tries again, and
        while it is not known that an agent may start."""
        if await self._agents_refused() is not None:
            return False
        with self._lock:
            if live.turn_id is not None or live.requests or live.stopping:
                return False
            live.stopping = True  # from now on, a prompt uses the new agent
            fresh = self._successor(live)
            fresh.bring_up_detail = "key renewal"
            fresh.prompt_pending = live.prompt_pending
            self._lives[live.session.id] = fresh
        try:
            await self._halt(live)  # revokes its key
        finally:
            self._forget(live)  # ``fresh`` stays held
        self._submit(fresh, lambda: self._run_bring_up(fresh, load=True))
        return True

    # -- the usage limit (loop thread) -------------------------------------------------

    @staticmethod
    def _message_data(live: _Live) -> dict[str, Any]:
        """The ``user_message`` of the reserved turn: a prompt of the service
        (the one that continues a turn) says so."""
        data: dict[str, Any] = {"content": live.turn_content or []}
        if live.turn_source is not None:
            data["source"] = live.turn_source
        return data

    def _usage_wait(self, live: _Live, resets_at: datetime | None) -> UsageWait:
        """The wait of a session whose start found no login with room: until
        the earliest reset (``MIN_WAIT_SECONDS`` at least), then the prompt of
        the turn it reserved, if any: the service's (continue) or the
        person's (sent again)."""
        now = self.clock.now()
        until = resets_at or now + timedelta(seconds=OUT_UNKNOWN_SECONDS)
        until = max(until, now + timedelta(seconds=MIN_WAIT_SECONDS))
        turn = live.turn_id if live.active_turn != live.turn_id else None
        prior = live.prior_wait
        groups = _sign_in_groups(live)
        if turn is None and prior is not None:
            # A resume before the reset, still with no room: the prompt of
            # the wait it came from stays (the continue prompt, or the
            # person's prompt to send again).
            return UsageWait(
                until=until,
                continue_turn=prior.continue_turn,
                resend_turn=prior.resend_turn,
                groups=groups,
            )
        service = live.turn_source == SERVICE_SOURCE
        return UsageWait(
            until=until,
            continue_turn=turn is not None and service,
            resend_turn=turn if turn is not None and not service else None,
            groups=groups,
        )

    def _wait_again(self, live: _Live, prior: UsageWait) -> UsageWait:
        """The wait of a session whose start from ``prior`` could not read what it
        needs: ``MIN_WAIT_SECONDS`` from now, or ``prior``'s own time when it is
        later. The turn that the runner reserved for the wait's prompt goes, with
        nothing written of it: the wait still names that prompt."""
        with self._lock:
            if live.turn_id is not None and live.turn_id == live.waited_turn:
                live.turn_id = live.turn_content = live.turn_source = None
        return self._usage_wait(live, prior.until)

    async def _usage_limited(
        self, live: _Live, turn_id: str, signal: LimitSignal
    ) -> bool:
        """A turn on a login ended at a rate limit. Its usage is read at once:
        a login at its limit is ``out`` until its reset, and the session moves
        to the next login of its owner's order that has room (then a short
        prompt continues the turn), or waits for the earliest reset. Never to
        the organisation's key. False: a short throttle (or a session that
        cannot load its agent session again): the turn fails as any error."""
        credential, chooser = live.credential, self.session_credentials
        if chooser is None or credential is None or credential.login is None:
            return False
        login = await asyncio.to_thread(
            chooser.limit_reached, credential, live.session, signal
        )
        if login is None or not chooser.is_out(login):
            return False
        session = live.session
        if not (
            session.agent and session.agent.load_session and session.acp_session_id
        ):
            return False  # no session/load: the agent stays, the turn fails
        profile = session.profile or await asyncio.to_thread(
            self.profiles.resolve, session.profile_id, session.workspace_id
        )
        if profile is None:
            return False
        if live.stopping or live.ending:
            return True  # closed, stopped or interrupted: that ends the turn
        try:
            target = await asyncio.to_thread(
                lambda: chooser.choose(
                    session, profile, None, live.context, moving=True
                )
            )
        except CredentialRefused as refused:
            await self._wait_after_turn(live, turn_id, refused, login)
            return True
        if target is None or target.login is None:
            return False
        await self._switch(live, turn_id, target, login)
        return True

    async def _switch(
        self, live: _Live, turn_id: str, target: Credential, out: Login
    ) -> None:
        """Move a live session whose login is out to ``target`` (another login
        of its owner): the turn ends, the agent stops (its login's provider
        goes), a new agent starts on ``target`` and loads the session, and a
        short prompt continues the turn."""
        with self._lock:
            if live.stopping or live.ending:
                return  # what stops it ends the turn
            live.stopping = True  # from now on, a prompt uses the new agent
            fresh = _Live(session=live.session, context=live.context, predecessor=live)
            fresh.identity = live.identity
            fresh.bring_up_detail = "usage limit"
            fresh.prompt_pending = live.prompt_pending
            fresh.credential_choice = target.ref
            fresh.moving = True
            fresh.moved_from = (out.id, out.out_until)
            next_turn = fresh.turn_id = self.ids.new("turn")
            fresh.turn_content = [{"type": "text", "text": CONTINUE_PROMPT}]
            fresh.turn_source = SERVICE_SOURCE
            self._lives[live.session.id] = fresh
        try:
            self._end_turn(live, turn_id, StopReason.ERROR)
            await self._halt(live)  # revokes its login's provider
        except BaseException:
            self._forget(fresh)  # nothing starts: the session is fenced or failed
            raise
        finally:
            self._forget(live)  # ``fresh`` stays held
        self._submit(fresh, lambda: self._run_bring_up(fresh, load=True))
        self._submit(fresh, lambda: self._turn(fresh, next_turn))

    async def _wait_after_turn(
        self, live: _Live, turn_id: str, refused: CredentialRefused, out: Login
    ) -> None:
        """No login of the owner has room (``usage_limit``): the agent stops,
        the session is ``stopped`` and waits until the earliest reset; then
        the runner starts it again and continues the turn. Any other refusal
        (the offer ended): its error, and no wait."""
        with self._lock:
            if live.stopping or live.ending:
                return  # what stops it ends the turn
            live.stopping = True
        wait: UsageWait | None = None
        data = refused.event_data()
        if refused.event_code == "usage_limit":
            now = self.clock.now()
            until = refused.resets_at or out.out_until
            until = max(
                until or now + timedelta(seconds=OUT_UNKNOWN_SECONDS),
                now + timedelta(seconds=MIN_WAIT_SECONDS),
            )
            wait = UsageWait(
                until=until, continue_turn=True, groups=_sign_in_groups(live)
            )
            data["continues_at"] = until.isoformat()
        try:
            self._emit(live, EventKind.ERROR, data, turn_id=turn_id)
            await self._stop_connection(live)
            self._end_turn(
                live,
                turn_id,
                StopReason.ERROR,
                state=SessionState.STOPPED,
                detail="usage limit" if wait else refused.event_code,
                runner=None,
                usage_wait=wait,
            )
        except _Fenced:
            pass
        finally:
            self._forget(live)

    async def _watch_logins(self) -> list[str]:
        """The 5-minute reading of each login a live agent runs on (one
        reading for a login, whatever its sessions). A reading at its limit
        marks it ``out`` at once; each idle agent on it (no turn, no open
        request) then moves to the next login with room. A login that no
        live agent uses is not read."""
        chooser = self.session_credentials
        if chooser is None:
            return []
        now = self.clock.now()
        due: dict[str, list[_Live]] = {}
        with self._lock:
            for live in self._lives.values():
                credential = live.credential
                if (
                    live.stopping
                    or not live.ready
                    or live.terminal
                    or credential is None
                    or credential.login is None
                    or live.usage_watch_at is None
                    or now < live.usage_watch_at
                ):
                    continue
                due.setdefault(credential.ref, []).append(live)
        read: list[str] = []
        for login_id, lives in due.items():
            first = lives[0]
            for live in lives:
                live.usage_watch_at = now + timedelta(seconds=USAGE_WATCH_SECONDS)
            try:
                with use_call_context(_engine_for(first.session)):
                    login = await asyncio.to_thread(
                        chooser.watch, login_id, first.session.owner
                    )
            except Exception as exc:  # noqa: BLE001 - the other logins still read
                logger.warning(
                    f"agent_session: the usage of login {login_id} was not read "
                    f"({type(exc).__name__})"
                )
                continue
            read.append(login_id)
            if login is None or not chooser.is_out(login):
                continue
            for live in lives:
                try:
                    await self._move_idle(live, login)
                except _Fenced:
                    await self._drop(live)
                except Exception as exc:  # noqa: BLE001 - the others still move
                    logger.warning(
                        f"agent_session {live.session.id}: the move to another "
                        f"login failed ({type(exc).__name__})"
                    )
        return read

    async def _move_idle(self, live: _Live, out: Login) -> None:
        """An idle agent whose login went out: the next login of its owner
        with room, between turns only (a turn's own error moves it). None
        with room: it stays, and its next turn waits."""
        chooser = self.session_credentials
        assert chooser is not None
        with self._lock:
            if live.stopping or live.turn_id is not None or live.requests:
                return
        session = live.session
        if not (
            session.agent and session.agent.load_session and session.acp_session_id
        ):
            return
        profile = session.profile or await asyncio.to_thread(
            self.profiles.resolve, session.profile_id, session.workspace_id
        )
        if profile is None:
            return
        try:
            with use_call_context(live.context):
                target = await asyncio.to_thread(
                    lambda: chooser.choose(
                        session, profile, None, live.context, moving=True
                    )
                )
        except CredentialRefused:
            return
        if target is None or target.login is None:
            return
        if await self._agents_refused() is not None:
            return  # no agent may start, or it is not known: this one stays
        with self._lock:
            if live.stopping or live.turn_id is not None or live.requests:
                return
            live.stopping = True
            fresh = _Live(session=live.session, context=live.context, predecessor=live)
            fresh.identity = live.identity
            fresh.bring_up_detail = "usage limit"
            fresh.prompt_pending = live.prompt_pending
            fresh.credential_choice = target.ref
            fresh.moving = True
            fresh.moved_from = (out.id, out.out_until)
            self._lives[live.session.id] = fresh
        try:
            await self._halt(live)
        finally:
            self._forget(live)
        self._submit(fresh, lambda: self._run_bring_up(fresh, load=True))

    async def _continue_waits(self) -> list[str]:
        """Each session whose usage wait is over starts again on the first
        login of its owner's order with room (``moving``: never the
        organisation's key; the offers are read again), with the prompt its
        wait names. A wait is taken once, by a compare-and-set that clears it:
        a second run, or a resume that came first, finds none."""
        if self.session_credentials is None:
            return []
        if await self._agents_refused() is not None:
            return []  # all agents are stopped, or it is not known: each wait stays
        now = self.clock.now()
        waiting = await asyncio.to_thread(
            lambda: list(self.store.sessions_waiting(now))
        )
        started: list[str] = []
        for session in waiting:
            try:
                if await self._continue(session, now):
                    started.append(session.id)
            except Exception as exc:  # noqa: BLE001 - the others still continue
                logger.warning(
                    f"agent_session {session.id}: the end of its usage wait failed "
                    f"({type(exc).__name__})"
                )
        return started

    async def _continue(self, session: Session, now: datetime) -> bool:
        wait = session.usage_wait
        if wait is None or wait.until > now:
            return False
        with self._lock:
            if session.id in self._lives:
                return False  # its agent runs here: a resume or a prompt came first
            full = self._places_used() >= self.settings.max_live_agents
        if full:
            return False  # the next check tries again
        if session.state != SessionState.STOPPED or not (
            _loads(session) or _waited_first_start(session)
        ):
            # Not a session that can start again: its wait goes.
            with contextlib.suppress(StoreConflict, StoredSessionNotFound):
                await asyncio.to_thread(
                    self.store.put_session, session.but(usage_wait=None)
                )
            return False
        # With the groups of the owner's sign-in, as the check of the live agents
        # has them: for this question, and for that check once the agent runs.
        context = _engine_for(session, wait.groups or ())
        if self.standing is not None:
            refusal = await asyncio.to_thread(self.standing, session, context)
            if isinstance(refusal, ServiceNotRunningError):
                return False  # not known: it waits, and the next check asks again
            if isinstance(refusal, PersonNotAllowedError):
                if wait.groups is None and not refusal.barred:
                    # A group of their sign-in may give the right, and is not
                    # known: nothing starts, and the wait stays for their prompt.
                    return False
                await self._end_wait(session, refusal)
                return False
        content: list[dict[str, Any]] | None = None
        lost = False  # the person's prompt to send again was not found
        if wait.continue_turn:
            content = [{"type": "text", "text": CONTINUE_PROMPT}]
        elif wait.resend_turn is not None:
            content = await asyncio.to_thread(
                self._prompt_of, session, wait.resend_turn
            )
            lost = not content
        try:
            # Taken once: a second run, or a resume, finds the wait gone.
            claimed = await asyncio.to_thread(
                self.store.put_session, session.but(usage_wait=None)
            )
        except (StoreConflict, StoredSessionNotFound):
            return False
        with self._lock:
            if claimed.id in self._lives:
                return False
            try:
                live = self._reserve(claimed, context)
            except CapacityError:
                live = None
            if live is not None:
                live.moving = True
                live.prior_wait = wait
                load = _loads(claimed)
                live.recheck_offer = not load
                live.bring_up_detail = "usage limit over"
                credential = claimed.credential
                if credential is not None and credential != ORGANISATION_CREDENTIAL:
                    # Back on a login: the status names it, and the reset.
                    live.moved_from = (credential, wait.until)
                turn_id = None
                if content:
                    turn_id = live.turn_id = self.ids.new("turn")
                    live.waited_turn = turn_id
                    live.turn_content = content
                    live.turn_source = SERVICE_SOURCE if wait.continue_turn else None
        if live is None:
            # No room after all: the wait goes back, for the next check.
            with contextlib.suppress(StoreConflict, StoredSessionNotFound):
                await asyncio.to_thread(
                    self.store.put_session, claimed.but(usage_wait=wait)
                )
            return False
        if lost:
            with contextlib.suppress(_Fenced):
                self._emit(
                    live,
                    EventKind.ERROR,
                    {
                        "code": "internal_error",
                        "message": "The prompt that waited for the usage limit "
                        "was not found: send it again",
                    },
                )
        self._submit(live, lambda: self._run_bring_up(live, load=load))
        if turn_id is not None:
            started_turn = turn_id
            self._submit(live, lambda: self._turn(live, started_turn))
        return True

    async def _end_wait(self, session: Session, refusal: AgentSessionError) -> None:
        """A session that would start again now, and may not: it waits no more.
        One that waited for its first start is ``failed``, and its sandbox goes."""
        live = _Live(session=session, context=_engine_for(session))
        self._audit_refused(session, refusal, "check")
        with contextlib.suppress(_Fenced):  # a resume came first, or it is closed
            self._emit(live, EventKind.ERROR, _refusal_data(refusal))
            self._status(
                live,
                self._without_agent(live),
                NOT_ALLOWED_NOW,
                runner=None,
                usage_wait=None,
            )
            if live.session.state in FINAL_STATES:
                await self._delete_sandbox(live.session)

    def _prompt_of(self, session: Session, turn_id: str) -> list[dict[str, Any]] | None:
        """The person's prompt of ``turn_id``, from its ``user_message`` (a
        prompt that a usage limit kept from the agent): the events are read
        from the newest back, a page at a time, until it is found."""
        page = 100
        end = session.last_seq
        while end > 0:
            start = max(0, end - page)
            events = self.store.read_events(session.id, after_seq=start, limit=page)
            for event in reversed(events):
                if event.seq > end:
                    continue
                if event.kind == EventKind.USER_MESSAGE and event.turn_id == turn_id:
                    content = event.data.get("content")
                    return list(content) if isinstance(content, list) else None
            end = start
        return None

    # -- terminal takeover (loop thread) ---------------------------------------------

    async def _take_over(self, live: _Live, by: str, cancel_turn: bool) -> Session:
        """The takeover, as a task of the TUI's live session (a close or an
        engine stop cancels it): stop the ACP agent (its turn cancelled), count
        the history with a short ``session/load`` (the import mark), open the
        TUI, write ``taken_over`` and the ``takeover`` event."""
        task = asyncio.current_task()
        assert task is not None
        live.tasks.add(task)
        old = live.predecessor
        turn_cancelled = False
        pending: ImportMark | None = None  # a give-back's import that waits
        try:
            if old is not None and not old.stopping:
                turn_cancelled = await self._stop_for_takeover(old, by)
            await self._settle(live)
            session = live.session
            if session.state in FINAL_STATES:
                raise SessionClosedError(
                    f"Session {session.id} is {session.state.value}"
                )
            pending = session.import_mark
            profile = session.profile
            assert profile is not None  # checked by take_over
            identity = live.identity  # read before the ACP agent stopped
            placement = dict(profile.placement)
            placement.update(await self._sandbox_for(live, identity))
            live.launch_placement = dict(placement)  # a file goes there too
            secret_env = await self._credentials_for(live, profile)
            updates = await self._replay(live, profile, placement, secret_env, identity)
            if pending is not None:
                # The TUI of an earlier takeover, given back by an engine stop:
                # its turns first, from the same replay.
                self._import(live, updates, pending)
                pending = None
            self._save(live, import_mark=import_mark_of(updates))
            connection = await self._open(
                self._terminal_spec(
                    live.session, profile, placement, secret_env, identity
                ),
                terminal=TERMINAL_SIZE,
            )
            live.connection = connection
            if live.stopping:  # closed or interrupted while it opened
                live.connection = None
                await asyncio.shield(connection.close())
                raise asyncio.CancelledError()
            hub = TerminalHub(
                session_id=session.id,
                holder=by,
                connection=connection,
                loop=asyncio.get_running_loop(),
                size=TERMINAL_SIZE,
                limits=TerminalLimits(buffer_bytes=self.settings.terminal_buffer_bytes),
                new_id=lambda: self.ids.new("tab"),
                on_writer=lambda writer, previous: self._on_writer(
                    live, writer, previous
                ),
                on_tabs=lambda count: self._on_tabs(live),
                on_exit=lambda: self._on_tui_exit(live),
                on_give_back=lambda tab: self._give_back_for(live),
                state=SessionState.TAKEN_OVER.value,
            )
            live.tui = hub
            # The person works in the TUI, which reports nothing here.
            live.settings = asked_settings(profile)
            self._tell_settings(live)
            now = self.clock.now()
            self._status(
                live,
                SessionState.TAKEN_OVER,
                f"taken over by {by}",
                runner=self.instance_id,
                current_turn_id=None,
                open_requests=(),
                taken_requests=(),
                mcp_key=None,
                lease=TerminalLease(holder=by, since=now, browser_at=now),
                sandbox_created_at=live.sandbox_created_at,
            )
            self._emit(
                live, EventKind.TAKEOVER, {"by": by, "turn_cancelled": turn_cancelled}
            )
            hub.start()
            self._audit_terminal("taken_over", live, turn_cancelled=turn_cancelled)
            return live.session
        except asyncio.CancelledError:
            raise  # a close or an engine stop: it writes the state
        except _Fenced:
            await self._drop(live)
            raise SessionClosedError(
                f"Session {live.session.id} is closed, or held by another engine"
            ) from None
        except Exception as exc:
            await self._fail_takeover(live, exc, pending)
            if isinstance(exc, AgentSessionError):
                raise
            raise TakeoverUnsupportedError(
                f"The agent's terminal did not start: {_message(exc)}"
            ) from None
        finally:
            live.tasks.discard(task)

    async def _stop_for_takeover(self, old: _Live, by: str) -> bool:
        """Stop the ACP agent of a takeover. A turn that did not end when it
        was cancelled ends ``cancelled`` here. True when a turn was
        cancelled."""
        try:
            cancelled = await self._cancel_and_halt(old, by)
            if old.session.state not in FINAL_STATES:
                left = old.turn_id
                if left is not None and old.active_turn == left:
                    self._end_turn(
                        old,
                        left,
                        StopReason.CANCELLED,
                        state=SessionState.STOPPED,
                        detail=TAKEN_OVER_STOP,
                    )
                elif left is not None:
                    self._end_unstarted_turn(old, StopReason.CANCELLED)
                if old.session.open_requests:
                    self._close_requests(old, SERVICE_ACTOR)
            return cancelled
        finally:
            self._forget(old)

    async def _replay(
        self,
        live: _Live,
        profile: Profile,
        placement: dict[str, str],
        secret_env: dict[str, str],
        identity: GitIdentity | None,
    ) -> list[Any]:
        """The history as ``session/load`` replays it, from a short ACP
        process of the program (no ABI tools, nothing written)."""
        session = live.session
        acp_session_id = session.acp_session_id
        assert acp_session_id is not None
        updates: list[Any] = []
        connection = await self._open(
            LaunchSpec(
                command=profile.command,
                args=profile.args,
                env=_launch_env(profile.env, identity),
                cwd=profile.cwd,
                placement=placement,
                owner=session.owner,
                session_id=session.id,
                workspace_id=session.workspace_id,
                container=session.container,
                secret_env=secret_env,
            )
        )
        client: ClientSideConnection | None = None
        try:
            client = ClientSideConnection(
                cast(Any, _ReplayClient(updates)),
                ByteStreamTransport(connection),
                use_unstable_protocol=True,
            )
            init = await client.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=CLIENT_CAPABILITIES,
                client_info=Implementation(name=CLIENT_NAME, version=_core_version()),
            )
            capabilities = init.agent_capabilities
            if not (capabilities and capabilities.load_session):
                raise TakeoverUnsupportedError(
                    f"The agent of session {session.id} cannot load its session again"
                )
            await client.load_session(
                cwd=connection.cwd,
                session_id=acp_session_id,
                mcp_servers=[],
                **_prompt_meta(profile, live.session),
            )
            await _updates_handled(client, acp_session_id)
            return list(updates)
        finally:
            closing = [
                asyncio.ensure_future(target.close())
                for target in (client, connection)
                if target is not None
            ]
            await asyncio.shield(asyncio.gather(*closing, return_exceptions=True))

    @staticmethod
    def _terminal_spec(
        session: Session,
        profile: Profile,
        placement: dict[str, str],
        secret_env: dict[str, str],
        identity: GitIdentity | None = None,
    ) -> LaunchSpec:
        """The TUI's launch: the profile's ``terminal`` with the ACP session
        id, the program's environment and the TUI's first-run settings."""
        acp_session_id = session.acp_session_id or ""
        if not _ACP_SESSION_ID.match(acp_session_id):
            raise TakeoverUnsupportedError(
                f"The ACP session id of session {session.id} cannot go in a command"
            )
        argv = [
            part.replace(TERMINAL_SESSION_ID, acp_session_id)
            for part in profile.terminal
        ]
        return LaunchSpec(
            command=argv[0],
            args=tuple(argv[1:]),
            env=_launch_env({**profile.env, **profile.terminal_env}, identity),
            cwd=profile.cwd,
            placement=placement,
            owner=session.owner,
            session_id=session.id,
            workspace_id=session.workspace_id,
            container=session.container,
            secret_env=secret_env,
        )

    async def _fail_takeover(
        self, live: _Live, exc: BaseException, pending: ImportMark | None
    ) -> None:
        """A takeover that failed after the ACP agent stopped: an ``error``
        event (``takeover_failed``), state ``stopped``; a resume or a prompt
        starts the ACP agent again. ``pending``: an import that still waits."""
        with self._lock:
            live.stopping = True
        try:
            await self._stop_connection(live)
            if live.fenced or live.session.state in FINAL_STATES:
                return
            self._emit(
                live,
                EventKind.ERROR,
                {"code": "takeover_failed", "message": _message(exc)},
            )
            self._status(
                live,
                SessionState.STOPPED,
                "takeover failed",
                runner=None,
                current_turn_id=None,
                lease=None,
                import_mark=pending,
            )
        except _Fenced:
            pass
        except Exception as again:  # noqa: BLE001 - the store may be down too
            logger.warning(
                f"agent_session {live.session.id}: a failed takeover was not "
                f"written ({type(again).__name__})"
            )
        finally:
            self._forget(live)

    async def _end_tui(
        self, live: _Live, reason: GiveBackReason, by: str
    ) -> _Live | None:
        """End a TUI (a give-back, its exit, no browser): the tabs' streams
        end, the PTY closes, the lease goes and the import mark gets the
        reason; then a new live session brings the ACP agent up with
        ``session/load``, which imports the TUI's turns. The new live session,
        or None when the TUI was ending already."""
        with self._lock:
            if live.stopping or live.tui is None:
                return None
            live.stopping = True
            fresh = self._successor(live)
            fresh.bring_up_detail = "give back"
            if self._lives.get(live.session.id) is live:
                self._lives[live.session.id] = fresh
        submitted = False
        try:
            try:
                await live.tui.end(reason.value)
                await self._halt(live)
                fresh.starting_written = self._end_lease(live, reason, by)
            except _Fenced:
                pass
            except Exception as exc:  # noqa: BLE001 - the bring-up still runs
                logger.warning(
                    f"agent_session {live.session.id}: the end of its terminal "
                    f"lease was not written ({type(exc).__name__})"
                )
            finally:
                self._forget(live)
            with self._lock:
                # A close or an engine stop that holds ``fresh`` stops it: no
                # bring-up then.
                submitted = not fresh.stopping
            if submitted:
                self._submit(fresh, lambda: self._run_bring_up(fresh, load=True))
        finally:
            if not submitted:
                # Cancelled (a close or an engine stop halted ``live``), or
                # stopped: ``fresh`` never stays in the live sessions.
                self._forget(fresh)
        return fresh if submitted else None

    def _end_lease(self, live: _Live, reason: GiveBackReason, by: str) -> bool:
        """No lease any more, and the state is ``starting`` (the agent of the
        give-back); the import mark says how it ended (the next
        ``session/load`` imports and writes ``give_back``). Audited. True when
        it wrote."""
        written = False
        if not live.fenced and live.session.state not in FINAL_STATES:
            mark = live.session.import_mark
            if mark is None:  # its write was lost: no replay matches it
                logger.info(
                    f"agent_session {live.session.id}: no import mark: the "
                    "terminal's turns will not be imported"
                )
                mark = ImportMark(count=UNKNOWN_HISTORY)
            self._status(
                live,
                SessionState.STARTING,
                "give back",
                runner=self.instance_id,
                lease=None,
                import_mark=replace(mark, reason=reason.value, by=by),
            )
            written = True
        self._audit_terminal("given_back", live, reason=reason.value, by=by)
        return written

    def _lease_end(
        self, live: _Live, reason: GiveBackReason, by: str
    ) -> dict[str, Any]:
        """The session changes of a lease that ends with the agent stopped
        (an engine stop, an adoption): the import waits for the next
        ``session/load``. A takeover that did not finish (no ``taken_over``)
        leaves no mark of its own."""
        session = live.session
        mark = session.import_mark
        changes: dict[str, Any] = {}
        if session.lease is not None:
            changes["lease"] = None
        if mark is None or mark.reason is not None:
            return changes  # none, or an import that waits already
        if session.state == SessionState.TAKEN_OVER:
            changes["import_mark"] = replace(mark, reason=reason.value, by=by)
        else:
            changes["import_mark"] = None
        return changes

    def _import(self, live: _Live, updates: list[Any], mark: ImportMark) -> None:
        """The TUI's turns: the replayed updates after the mark become events
        (``source: terminal``) when the replay starts with the history the
        mark counted (``done``), else none (``skipped``). Then ``give_back``,
        and the mark goes."""
        matched = replay_matches(updates, mark)
        count = 0
        if matched:
            count = self._write_imported(live, history_of(updates)[mark.count :])
        else:
            logger.info(
                f"agent_session {live.session.id}: the replay "
                f"({len(history_of(updates))} history updates) does not match "
                f"the import mark ({mark.count}): the terminal's turns are not "
                "imported"
            )
        self._emit(
            live,
            EventKind.GIVE_BACK,
            {
                "reason": mark.reason or GiveBackReason.ERROR.value,
                "by": mark.by or SERVICE_ACTOR,
                "import": (
                    ImportResult.DONE if matched else ImportResult.SKIPPED
                ).value,
                "count": count,
            },
            import_mark=None,
            # The person worked on in the terminal (or did, for all that is
            # known): the turn before the takeover is not the last one.
            **({} if matched and not count else {"last_stop_reason": None}),
        )

    def _write_imported(self, live: _Live, updates: list[Any]) -> int:
        """Write a TUI's updates as events with ``source: terminal`` and no
        turn (history updates only): user messages, merged text, tool calls,
        diffs, plans. A user message ends where another starts: a new ACP
        ``messageId``, or, with no ids, a second text block (a TUI prompt is
        one). The number of events written."""
        source = {"source": SOURCE_TERMINAL}
        text: tuple[str, str] | None = None
        user: list[dict[str, Any]] = []
        user_id: str | None = None
        written = 0

        def emit(kind: EventKind, data: dict[str, Any], **changes: Any) -> None:
            nonlocal written
            self._emit(live, kind, {**data, **source}, **changes)
            written += 1

        def flush() -> None:
            nonlocal text, user, user_id
            if text is not None and text[1]:
                emit(EventKind.TEXT, {"role": text[0], "text": text[1]})
            if user:
                emit(EventKind.USER_MESSAGE, {"content": user})
            text, user, user_id = None, [], None

        for update in updates:
            if isinstance(update, AgentMessageChunk | AgentThoughtChunk):
                piece = _text_of(update.content)
                if not piece:
                    continue
                role = "agent" if isinstance(update, AgentMessageChunk) else "thought"
                if user or (text is not None and text[0] != role):
                    flush()
                text = (role, (text[1] if text else "") + piece)
                if len(text[1].encode()) >= self.settings.text_merge_bytes:
                    flush()
            elif isinstance(update, UserMessageChunk):
                piece = _text_of(update.content)
                if not piece:
                    continue
                message_id = update.message_id
                # The same ``messageId`` goes on; no id: a second text block.
                if text is not None or (
                    user and (message_id is None or message_id != user_id)
                ):
                    flush()
                user.append({"type": "text", "text": piece})
                user_id = message_id
            else:
                flush()
                for kind, data, changes in _update_events(update):
                    emit(kind, data, **changes)
        flush()
        return written

    # -- the hub's callbacks (loop thread) --

    def _on_writer(self, live: _Live, writer: str | None, previous: str | None) -> None:
        """The tab with the keyboard changed: the lease says which (tab ids
        only), audited."""
        lease = live.session.lease
        if live.stopping or live.fenced or lease is None:
            return
        try:
            with use_call_context(live.context):
                self._save(live, lease=replace(lease, writer=writer))
        except _Fenced:
            asyncio.ensure_future(self._drop(live))
            return
        except Exception as exc:  # noqa: BLE001 - the terminal goes on
            logger.warning(
                f"agent_session {live.session.id}: the terminal lease was not "
                f"written ({type(exc).__name__})"
            )
        self._audit_terminal(
            "writer", live, writer=writer or None, previous_writer=previous or None
        )

    def _on_tabs(self, live: _Live) -> None:
        """A tab attached or left: the lease's ``browser_at`` is now (the
        no-browser time counts from the last tab)."""
        lease = live.session.lease
        if live.stopping or live.fenced or lease is None:
            return
        try:
            with use_call_context(live.context):
                self._save(live, lease=replace(lease, browser_at=self.clock.now()))
        except _Fenced:
            asyncio.ensure_future(self._drop(live))
        except Exception as exc:  # noqa: BLE001 - the terminal goes on
            logger.warning(
                f"agent_session {live.session.id}: the terminal lease was not "
                f"written ({type(exc).__name__})"
            )

    def _on_tui_exit(self, live: _Live) -> None:
        """The TUI exited by itself: give the agent back."""

        async def exited() -> None:
            with use_call_context(live.context):
                await self._end_tui(
                    live, GiveBackReason.TUI_EXIT, live.holder or SERVICE_ACTOR
                )

        self._spawn(live, exited())

    def _give_back_for(self, live: _Live) -> None:
        """A tab's give-back with no handler of the service (in process): as
        the holder (any thread but the loop's)."""
        self.give_back(live.session, live.holder or SERVICE_ACTOR)

    def _audit_terminal(self, what: str, live: _Live, **fields: Any) -> None:
        """The audit events of a takeover, a give-back and a writer change:
        metadata only, never a terminal byte."""
        if self.audit is None:
            return
        from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
            AgentSessionGivenBack,
            AgentSessionTakenOver,
            AgentSessionTerminalWriterChanged,
        )

        kinds = {
            "taken_over": AgentSessionTakenOver,
            "given_back": AgentSessionGivenBack,
            "writer": AgentSessionTerminalWriterChanged,
        }
        try:
            self.audit(
                kinds[what](
                    user=live.holder or live.session.owner,
                    session_id=live.session.id,
                    **fields,
                )
            )
        except Exception as exc:  # noqa: BLE001 - an audit never stops an agent
            logger.warning(
                f"agent_session {live.session.id}: terminal audit failed "
                f"({type(exc).__name__})"
            )


def _acp_block(block: dict[str, Any]) -> Any:
    """A prompt's block as ACP's: text, or a link to a file of the session
    (the service checked it)."""
    if block.get("type") == "resource_link":
        return ResourceContentBlock(
            type="resource_link",
            uri=block["uri"],
            name=block["name"],
            mime_type=block.get("mimeType"),
            size=block.get("size"),
        )
    return TextContentBlock(type="text", text=block.get("text", ""))


def _declares_http_mcp(capabilities: Any) -> bool:
    """The agent takes HTTP MCP servers (``mcpCapabilities.http``)."""
    mcp = getattr(capabilities, "mcp_capabilities", None)
    return bool(mcp is not None and getattr(mcp, "http", False))


def _with_effort(profile: Profile, effort: str) -> Profile:
    """The session's copy with a resume's effort; empty: the profile's own, as
    a start with none."""
    return replace(profile, effort=effort or profile.own_effort)


def _launch_env(env: Mapping[str, str], identity: GitIdentity | None) -> dict[str, str]:
    """The environment of an agent's launch: the program's and the profile's
    ``env``, then git's variables for its owner, which nothing in it changes."""
    return {**env, **(identity.environment() if identity is not None else {})}


def _prompt_meta(profile: Profile, session: Session) -> dict[str, Any]:
    """The ``_meta`` of ``session/new`` and ``session/load``: the profile's
    ``meta`` (its program's ``tools_meta``, for a work agent) or its
    ``task_meta`` (for a session with the Work tools), and for a program
    whose prompt method is ``acp_meta``, ``systemPrompt`` with ``append``, so
    the agent keeps its own system prompt and adds the profile's."""
    has_task_tools = not session.machine_id and any(
        tool in WORK_TOOLS for tool in session_tools(session, profile)
    )
    given = profile.task_meta if has_task_tools else profile.meta
    meta = json.loads(json.dumps(given)) if given else {}
    if profile.prompt and profile.prompt_method == "acp_meta":
        meta["systemPrompt"] = {"append": profile.prompt}
    return meta


def _refusal_data(
    refusal: AgentSessionError, turn_id: str | None = None
) -> dict[str, Any]:
    """The ``error`` event of an agent that may not run (now, or any more)."""
    data: dict[str, Any] = {"code": refusal.code.lower(), "message": str(refusal)}
    if turn_id is not None:
        data["turn_id"] = turn_id
    return data


def _resolve(future: asyncio.Future[Any], value: Any) -> None:
    if not future.done():
        future.set_result(value)


async def _updates_handled(client: ClientSideConnection, session_id: str) -> None:
    """Wait for the ``session/update`` notifications received so far."""
    tracker = getattr(client, "_session_updates", None)
    wait = getattr(tracker, "wait", None)
    for _ in range(3):
        await asyncio.sleep(0)
    if wait is not None:
        await wait(session_id)


def _message(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    data = getattr(exc, "data", None)
    if isinstance(data, dict) and data.get("details"):
        text = f"{text}: {data['details']}"
    return text[:2000]


async def _conversation_gone(
    client: Any, exc: RequestError, acp_session_id: str, cwd: str
) -> bool:
    """Whether a ``session/load`` failed because the agent does not have the
    conversation. ACP's code says so (Claude Code); Codex says it in the
    details of an internal error. OpenCode (1.19.6) answers every failure of
    its session store with one internal error, so its own ``session/list``
    decides: only a whole list with no such session says that it is gone. A
    list that fails, or that has more pages, says nothing: not gone."""
    if exc.code == CONVERSATION_NOT_FOUND:
        return True
    data = exc.data if isinstance(exc.data, dict) else {}
    if exc.code != INTERNAL_ERROR:
        return False
    if str(data.get("details") or "").startswith(CODEX_NOT_FOUND):
        return True
    if data.get("service") != "session":
        return False
    try:
        listed = await asyncio.wait_for(client.list_sessions(cwd=cwd), LIST_SECONDS)
    except Exception as failed:  # noqa: BLE001 - no proof of a loss
        logger.warning(
            f"agent_session: session/list after a failed load: {_message(failed)}"
        )
        return False
    return not listed.next_cursor and all(
        s.session_id != acp_session_id for s in listed.sessions
    )


def _sandbox_after_loss(live: _Live) -> str:
    """What became of the sandbox of a lost conversation: see
    ``_ConversationLost``."""
    before, now = live.session.sandbox_created_at, live.sandbox_created_at
    return "replaced" if before and now and before != now else "kept"


def _loads(session: Session) -> bool:
    """Whether a start of the session's agent loads its ACP session again
    (``session/load``); else it is a first ``session/new``."""
    return session.acp_session_id is not None


def _waited_first_start(session: Session) -> bool:
    """A session whose first start waits for a usage limit: stopped, with no
    ACP session yet. A resume or a prompt starts it with ``session/new``."""
    return session.acp_session_id is None and session.usage_wait is not None


def _sign_in_groups(live: _Live) -> tuple[str, ...] | None:
    """The groups that the owner's sign-in carried in the call of ``live``; None
    when that call was not for its owner."""
    for caller in (live.context.user, live.context.principal):
        if caller is not None and caller.id == live.session.owner:
            return tuple(sorted(caller.groups))
    return None


def _engine_for(session: Session, groups: Iterable[str] = ()) -> CallContext:
    """The engine, for the session's owner (a person, or a service account), in
    the container of its start: the runner's own work on a session (its 5-minute
    reading, the end of its usage wait). Its activity entries are the owner's.
    ``groups``: of the owner's sign-in, when they are known."""
    return CallContext(
        principal=service_account("engine"),
        on_behalf_of=replace(owner_principal(session.owner), groups=frozenset(groups)),
        container=session.container,
    )


def _current_context() -> CallContext:
    from naas_abi_core.engine.call_context import current_call_context

    return current_call_context()


__all__ = ["AcpRunner", "RunnerSettings", "fit_event_data"]
