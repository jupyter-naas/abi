"""The ACP runner: it holds each live agent of this engine.

It runs on its own asyncio loop thread in the serving engine and is the only
writer of a session's events while the session names it (``runner``). Each
event is written create-only (``seq`` = the session's ``last_seq`` + 1), then
the session moves to it by compare-and-set, then the event goes out live. A
write that loses (another engine took the session) stops the live session at
once, with no more writes.

ACP: stable methods only to the agent (``initialize``, ``session/new``,
``session/load``, ``session/set_mode``, ``session/prompt``, ``session/cancel``).
From the agent: ``session/update``, ``session/request_permission``, and
``elicitation/create`` when it sends it (the client declares form elicitation;
the library refuses that method unless ``use_unstable_protocol`` is on).

No turn deadline and no "no event" limit. An idle agent (no turn, no open
request) stops after ``idle_stop_seconds``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import threading
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import Future
from dataclasses import dataclass, field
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
    Implementation,
    RequestPermissionResponse,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    UsageUpdate,
)

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    FINAL_STATES,
    LIVE_STATES,
    AgentConnection,
    AgentInfo,
    AgentTransport,
    Answer,
    CapacityError,
    Clock,
    EventKind,
    Ids,
    InvalidAnswerError,
    LaunchSpec,
    LivePublisher,
    ProfileResolver,
    RequestNotOpenError,
    ResumeUnsupportedError,
    ServiceNotRunningError,
    Session,
    SessionClosedError,
    SessionEvent,
    SessionState,
    SessionStore,
    StopReason,
    StoreConflict,
    TurnRunningError,
    WaitNotifier,
)

CLIENT_NAME = "naas-abi"
STDERR_IN_ERRORS = 2048
CLOSE_TIMEOUT = 30.0
SERVICE_ACTOR = "service"  # ``by`` of what the service closes itself


@dataclass(frozen=True)
class RunnerSettings:
    max_live_agents: int = 8
    idle_stop_seconds: float = 1800.0
    idle_check_seconds: float = 30.0
    text_merge_seconds: float = 0.25
    text_merge_bytes: int = 4096
    max_event_bytes: int = 256 * 1024


class _Fenced(Exception):
    """Another engine runs this session now: write nothing more."""


@dataclass
class _Request:
    id: str
    kind: EventKind  # PERMISSION or QUESTION
    future: asyncio.Future[tuple[Answer | None, str]]
    option_ids: tuple[str, ...] = ()


@dataclass
class _Live:
    session: Session
    context: CallContext
    connection: AgentConnection | None = None
    client: ClientSideConnection | None = None
    ready: bool = False
    turn_id: str | None = None  # reserved by prompt (TURN_RUNNING from then)
    active_turn: str | None = None  # started: the turn of the agent's events
    turn_task: asyncio.Task[None] | None = None
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    requests: dict[str, _Request] = field(default_factory=dict)
    replaying: bool = False
    text: tuple[str, str] | None = None  # (role, text) not yet written
    text_timer: asyncio.TimerHandle | None = None
    stopping: bool = False  # the runner stops it: its exit is expected
    fenced: bool = False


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
        self._runner._on_update(self._live, update)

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
        return None


CLIENT_CAPABILITIES = ClientCapabilities(
    fs=FileSystemCapabilities(read_text_file=False, write_text_file=False),
    terminal=False,
    elicitation=ElicitationCapabilities(form=ElicitationFormCapabilities()),
)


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
    ) -> None:
        self.store, self.transport, self.publisher = store, transport, publisher
        self.waits, self.profiles, self.clock, self.ids = waits, profiles, clock, ids
        self.settings = settings or RunnerSettings()
        self.instance_id: str | None = None
        self._lock = (
            threading.RLock()
        )  # guards _lives and each live's turn and requests
        self._lives: dict[str, _Live] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._idle_task: Future[None] | None = None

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
        with as_service_account("engine"):
            self._call(self._adopt_leftovers(), timeout=None)
        if self.settings.idle_check_seconds > 0:
            self._idle_task = asyncio.run_coroutine_threadsafe(self._idle_loop(), loop)

    def stop(self) -> None:
        """End each running turn with ``interrupted``, close the waits, stop the
        agents and clear ``runner``; then stop the loop. Before the lease goes."""
        loop = self._loop
        if loop is None:
            return
        if self._idle_task is not None:
            self._idle_task.cancel()
        try:
            with as_service_account("engine"):
                self._call(self._interrupt_all("engine shutdown"), timeout=60)
        except Exception as exc:  # noqa: BLE001 - shutdown goes on
            logger.warning(
                f"agent_session: interrupting the live sessions failed: {exc}"
            )
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=10)
        self._loop = None
        self._thread = None
        self.instance_id = None

    def _call(
        self, coro: Coroutine[Any, Any, Any], timeout: float | None = CLOSE_TIMEOUT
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
            except Exception as exc:  # noqa: BLE001 - a bug must not stop the loop
                logger.exception(f"agent_session {live.session.id}: {exc}")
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
        with self._lock:
            return len(self._lives)

    def is_live(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._lives

    def _reserve(self, session: Session, context: CallContext) -> _Live:
        """A slot for a live agent (the caller holds the lock)."""
        if len(self._lives) >= self.settings.max_live_agents:
            raise CapacityError(
                f"This engine runs {self.settings.max_live_agents} live agents already"
            )
        live = _Live(session=session, context=context)
        self._lives[session.id] = live
        return live

    def start_session(
        self, session: Session, prompt: list[dict[str, Any]] | None
    ) -> str | None:
        """Run a new session's agent; the first prompt's turn id, if any."""
        self._require_loop()
        with self._lock:
            live = self._reserve(session, _current_context())
            turn_id = self.ids.new("turn") if prompt else None
            live.turn_id = turn_id

        async def run() -> None:
            if not await self._bring_up(live, load=False):
                return
            if turn_id is not None and prompt is not None:
                await self._turn(live, turn_id, prompt)

        self._submit(live, run)
        return turn_id

    def check_can_run(self, session: Session) -> None:
        """Refuse what cannot start or resume the agent of a stored session."""
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session.id} is {session.state.value}")
        if session.state == SessionState.STOPPED and not (
            session.agent and session.agent.load_session and session.acp_session_id
        ):
            raise ResumeUnsupportedError(
                f"The agent of session {session.id} cannot load a session again"
            )

    def prompt(self, session: Session, content: list[dict[str, Any]]) -> str:
        self._require_loop()
        with self._lock:
            live = self._lives.get(session.id)
            if live is not None and live.turn_id is not None:
                raise TurnRunningError(f"A turn runs in session {session.id}")
            if live is None:
                self.check_can_run(session)
                live = self._reserve(session, _current_context())
                resume = True
            else:
                resume = False
            turn_id = live.turn_id = self.ids.new("turn")

        async def run() -> None:
            if resume and not await self._bring_up(live, load=True):
                await self._turn_never_started(live, turn_id, content)
                return
            await self._turn(live, turn_id, content)

        self._submit(live, run)
        return turn_id

    def resume(self, session: Session) -> SessionState:
        self._require_loop()
        with self._lock:
            if session.id in self._lives:
                return self._lives[session.id].session.state
            self.check_can_run(session)
            live = self._reserve(session, _current_context())

        async def run() -> None:
            await self._bring_up(live, load=True)

        self._submit(live, run)
        return SessionState.STARTING

    def answer(
        self, session_id: str, request_id: str, answer: Answer, by: str
    ) -> EventKind:
        with self._lock:
            live = self._lives.get(session_id)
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
            live = self._lives.get(session_id)
            if live is None or live.turn_id is None:
                return False
        self._call(self._cancel(live, by))
        return True

    def close(self, session: Session, by: str) -> Session:
        return self._call(self._close(session, by))

    def check_idle(self) -> list[str]:
        """Stop the idle agents now (the periodic check does it too); their ids."""
        return self._call(self._stop_idle())

    # -- writes (loop thread) -------------------------------------------------------

    def _emit(
        self,
        live: _Live,
        kind: EventKind,
        data: dict[str, Any],
        *,
        turn_id: str | None = None,
        **changes: Any,
    ) -> SessionEvent:
        if live.fenced:
            raise _Fenced()
        if kind != EventKind.TEXT:
            self._flush_text(live)
        now = self.clock.now()
        event = SessionEvent(
            session_id=live.session.id,
            seq=live.session.last_seq + 1,
            at=now,
            turn_id=turn_id,
            kind=kind,
            data=fit_event_data(data, self.settings.max_event_bytes),
        )
        try:
            self.store.append_event(event)
        except StoreConflict as exc:
            live.fenced = True
            raise _Fenced() from exc
        self._save(
            live, last_seq=event.seq, updated_at=now, last_activity_at=now, **changes
        )
        self.publisher.publish(event)
        return event

    def _save(self, live: _Live, **changes: Any) -> None:
        session = live.session.but(**changes)
        try:
            live.session = self.store.put_session(session)
            return
        except StoreConflict:
            pass
        current = self.store.get_session(session.id)
        if (
            current.runner not in (None, self.instance_id)
            or current.state in FINAL_STATES
        ):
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
        **changes: Any,
    ) -> None:
        self._emit(
            live,
            EventKind.STATUS,
            {"state": state.value, "detail": detail},
            turn_id=live.active_turn
            if state in (SessionState.RUNNING, SessionState.WAITING)
            else None,
            state=state,
            **changes,
        )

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
        try:
            self._flush_text(live)
        except _Fenced:
            asyncio.ensure_future(self._drop(live))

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
            return  # session/load sends again what is stored already
        turn = live.active_turn
        if isinstance(update, AgentMessageChunk | AgentThoughtChunk):
            text = _text_of(update.content)
            if text:
                role = "agent" if isinstance(update, AgentMessageChunk) else "thought"
                self._add_text(live, role, text)
        elif isinstance(update, ToolCallStart | ToolCallProgress):
            data, diffs = _tool_call_data(update)
            self._emit(live, EventKind.TOOL_CALL, data, turn_id=turn)
            for diff in diffs:
                self._emit(
                    live,
                    EventKind.DIFF,
                    {
                        "tool_call_id": update.tool_call_id,
                        "path": diff.path,
                        "old_text": diff.old_text,
                        "new_text": diff.new_text,
                    },
                    turn_id=turn,
                )
        elif isinstance(update, AgentPlanUpdate):
            self._emit(
                live,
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
                turn_id=turn,
            )
        elif isinstance(update, UsageUpdate):
            usage: dict[str, Any] = {
                "context": {"used": update.used, "size": update.size}
            }
            if update.cost is not None:
                usage["cost"] = {
                    "amount": update.cost.amount,
                    "currency": update.cost.currency,
                }
            self._emit(live, EventKind.USAGE, usage, turn_id=turn)
        elif isinstance(update, CurrentModeUpdate):
            self._emit(
                live,
                EventKind.MODE,
                {"mode": update.current_mode_id},
                turn_id=turn,
                mode=update.current_mode_id,
            )
        # Other updates (available commands, ...) are not stored.

    async def _ask(
        self,
        live: _Live,
        kind: EventKind,
        data: dict[str, Any],
        *,
        option_ids: tuple[str, ...] = (),
        title: str,
    ) -> tuple[Answer | None, str]:
        """Open a request, wait for its answer (no limit), write the answer."""
        request_id = self.ids.new("request")
        future: asyncio.Future[tuple[Answer | None, str]] = (
            asyncio.get_running_loop().create_future()
        )
        request = _Request(request_id, kind, future, option_ids)
        open_requests = (*live.session.open_requests, (request_id, kind.value))
        with self._lock:
            live.requests[request_id] = request
        try:
            self._emit(
                live,
                kind,
                {"request_id": request_id, **data},
                turn_id=live.active_turn,
                open_requests=open_requests,
            )
            if live.session.state == SessionState.RUNNING:
                self._status(live, SessionState.WAITING)
        except _Fenced:
            with self._lock:
                live.requests.pop(request_id, None)
            raise
        self.waits.open(live.session, request_id, kind, title)
        answer, by = await future  # cancelled with the turn or the connection
        self._answered(live, request_id, kind, answer, by)
        return answer, by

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
            live, answer_kind, data, turn_id=live.active_turn, open_requests=remaining
        )
        self.waits.close(live.session, request_id)
        if not remaining and live.session.state == SessionState.WAITING:
            self._status(live, SessionState.RUNNING)

    def _close_requests(self, live: _Live, by: str) -> None:
        """Every open request ends cancelled (cancel, turn end, interruption, close)."""
        with self._lock:
            requests, live.requests = live.requests, {}
        for request in requests.values():
            if not request.future.done():
                request.future.cancel()
        for request_id, kind in live.session.open_requests:
            self._answered(live, request_id, EventKind(kind), None, by)

    # -- agent life ---------------------------------------------------------------

    async def _bring_up(self, live: _Live, *, load: bool) -> bool:
        """Start the agent: ``session/new`` (and the profile's mode), or
        ``session/load``. False when it failed (the error is written)."""
        session = live.session
        try:
            self._status(
                live,
                SessionState.STARTING,
                "resume" if load else None,
                runner=self.instance_id,
            )
            profile = self.profiles.resolve(session.profile_id, session.workspace_id)
            connection = await self.transport.open(
                LaunchSpec(
                    command=profile.command,
                    args=profile.args,
                    env=dict(profile.env),
                    cwd=profile.cwd,
                    placement=dict(profile.placement),
                    owner=session.owner,
                    session_id=session.id,
                )
            )
            live.connection = connection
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
            if load:
                if not agent.load_session or not session.acp_session_id:
                    raise ResumeUnsupportedError(
                        "The agent cannot load its session again"
                    )
                live.replaying = True
                loaded = await client.load_session(
                    cwd=connection.cwd,
                    session_id=session.acp_session_id,
                    mcp_servers=[],
                )
                await _updates_handled(client, session.acp_session_id)
                mode = (
                    loaded.modes.current_mode_id
                    if loaded and loaded.modes
                    else live.session.mode
                )
                acp_session_id = session.acp_session_id
            else:
                created = await client.new_session(cwd=connection.cwd, mcp_servers=[])
                acp_session_id = created.session_id
                mode = created.modes.current_mode_id if created.modes else None
                live.session = live.session.but(acp_session_id=acp_session_id)
                if profile.mode and profile.mode != mode:
                    await client.set_session_mode(
                        session_id=acp_session_id, mode_id=profile.mode
                    )
                    mode = profile.mode
            live.ready = True
            self._watch(live, connection)
            self._status(
                live,
                SessionState.IDLE,
                acp_session_id=acp_session_id,
                agent=agent,
                mode=mode,
            )
            return True
        except asyncio.CancelledError:
            raise
        except _Fenced:
            raise
        except Exception as exc:  # noqa: BLE001 - written as an error event
            live.replaying = False
            await self._fail_bring_up(live, exc, load=load)
            return False

    async def _fail_bring_up(
        self, live: _Live, exc: BaseException, *, load: bool
    ) -> None:
        stderr = live.connection.stderr_tail() if live.connection else ""
        await self._stop_connection(live)
        self._emit(
            live,
            EventKind.ERROR,
            {
                "code": "resume_failed" if load else "start_failed",
                "message": _message(exc),
                "stderr": stderr[-STDERR_IN_ERRORS:],
            },
        )
        # A session that never had an agent session is failed (read only); one
        # that had stays stopped and readable.
        state = (
            SessionState.STOPPED if live.session.acp_session_id else SessionState.FAILED
        )
        self._status(live, state, "start failed", runner=None, current_turn_id=None)
        self._forget(live)

    def _watch(self, live: _Live, connection: AgentConnection) -> None:
        async def watch() -> None:
            status = await connection.wait()
            if (
                live.stopping
                or live.fenced
                or self._lives.get(live.session.id) is not live
            ):
                return
            await asyncio.sleep(0)  # a turn in progress reports the exit itself
            if live.turn_id is not None:
                return
            with use_call_context(live.context):
                try:
                    self._emit(
                        live,
                        EventKind.ERROR,
                        {
                            "code": "agent_exit",
                            "message": f"The agent stopped (exit status {status})",
                            "stderr": connection.stderr_tail()[-STDERR_IN_ERRORS:],
                        },
                    )
                    await self._stop_connection(live)
                    self._status(
                        live, SessionState.STOPPED, "agent stopped", runner=None
                    )
                except _Fenced:
                    await self._drop(live)
                    return
                self._forget(live)

        task = asyncio.ensure_future(watch())
        live.tasks.add(task)
        task.add_done_callback(live.tasks.discard)

    async def _stop_connection(self, live: _Live) -> None:
        live.stopping = True
        live.ready = False
        client, live.client = live.client, None
        connection, live.connection = live.connection, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.close()

    def _forget(self, live: _Live) -> None:
        with self._lock:
            if self._lives.get(live.session.id) is live:
                del self._lives[live.session.id]

    async def _drop(self, live: _Live) -> None:
        """Fenced: stop the agent and write nothing."""
        live.fenced = True
        live.stopping = True
        for task in list(live.tasks):
            if task is not asyncio.current_task():
                task.cancel()
        await self._stop_connection(live)
        self._forget(live)

    # -- turns ------------------------------------------------------------------------

    async def _turn(
        self, live: _Live, turn_id: str, content: list[dict[str, Any]]
    ) -> None:
        live.turn_task = asyncio.current_task()  # type: ignore[assignment]
        live.active_turn = turn_id
        self._emit(live, EventKind.TURN_START, {"turn_id": turn_id}, turn_id=turn_id)
        self._emit(live, EventKind.USER_MESSAGE, {"content": content}, turn_id=turn_id)
        self._status(live, SessionState.RUNNING, current_turn_id=turn_id)
        live.replaying = False
        client = live.client
        assert client is not None and live.session.acp_session_id is not None
        try:
            response = await client.prompt(
                session_id=live.session.acp_session_id,
                prompt=[
                    TextContentBlock(type="text", text=block.get("text", ""))
                    for block in content
                    if block.get("type", "text") == "text"
                ],
            )
        except asyncio.CancelledError:
            raise
        except RequestError as exc:  # the agent answered with an error: it lives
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
        self._end_turn(live, turn_id, StopReason(response.stop_reason))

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
        )
        live.active_turn = None
        with self._lock:
            if live.turn_id == turn_id:
                live.turn_id = None
                live.turn_task = None
        self._status(
            live, state or SessionState.IDLE, detail, current_turn_id=None, **changes
        )

    async def _agent_lost(self, live: _Live, turn_id: str, exc: BaseException) -> None:
        connection = live.connection
        status = None
        if connection is not None:
            with contextlib.suppress(Exception):
                status = await asyncio.wait_for(connection.wait(), timeout=2)
        stderr = connection.stderr_tail() if connection else ""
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
        self._forget(live)

    async def _turn_never_started(
        self, live: _Live, turn_id: str, content: list[dict[str, Any]]
    ) -> None:
        """The prompt of a stopped session whose agent did not come back."""
        # _fail_bring_up wrote the error and forgot the live session.
        self._emit(live, EventKind.TURN_START, {"turn_id": turn_id}, turn_id=turn_id)
        self._emit(live, EventKind.USER_MESSAGE, {"content": content}, turn_id=turn_id)
        self._emit(
            live,
            EventKind.TURN_END,
            {"turn_id": turn_id, "stop_reason": StopReason.ERROR.value},
            turn_id=turn_id,
        )

    async def _cancel(self, live: _Live, by: str) -> None:
        turn_id = live.turn_id
        if turn_id is None:
            return
        client = live.client
        if client is None or not live.ready:
            # The agent is not up yet: the turn never reached it.
            task = live.turn_task
            for running in list(live.tasks):
                if running is not asyncio.current_task():
                    running.cancel()
            if task is not None:
                with contextlib.suppress(BaseException):
                    await task
            await self._stop_connection(live)
            self._end_turn(
                live,
                turn_id,
                StopReason.CANCELLED,
                state=SessionState.STOPPED
                if live.session.acp_session_id
                else SessionState.FAILED,
                runner=None,
            )
            self._forget(live)
            return
        acp_session_id = live.session.acp_session_id
        if acp_session_id is not None:
            with contextlib.suppress(Exception):
                await client.cancel(session_id=acp_session_id)
        # ACP: the client answers each open permission request with ``cancelled``.
        with self._lock:
            requests, live.requests = live.requests, {}
        for request in requests.values():
            _resolve(request.future, (None, by))

    async def _close(self, session: Session, by: str) -> Session:
        live = self._lives.get(session.id)
        if live is None:
            current = self.store.get_session(session.id)
            if current.state in FINAL_STATES:
                return current
            if current.runner not in (None, self.instance_id):
                raise SessionClosedError(f"Session {session.id} runs on another engine")
            live = _Live(session=current, context=_current_context())
            self._status(
                live,
                SessionState.CLOSED,
                f"closed by {by}",
                runner=None,
                current_turn_id=None,
            )
            return live.session
        turn_id = live.turn_id
        live.stopping = True
        for task in list(live.tasks):
            task.cancel()
        for task in list(live.tasks):
            with contextlib.suppress(BaseException):
                await task
        await self._stop_connection(live)
        if turn_id is not None:
            self._end_turn(
                live,
                turn_id,
                StopReason.CANCELLED,
                state=SessionState.CLOSED,
                detail=f"closed by {by}",
                runner=None,
            )
        else:
            self._close_requests(live, SERVICE_ACTOR)
            self._status(live, SessionState.CLOSED, f"closed by {by}", runner=None)
        self._forget(live)
        return live.session

    async def _interrupt(self, live: _Live, detail: str) -> None:
        turn_id = live.turn_id
        live.stopping = True
        for task in list(live.tasks):
            task.cancel()
        for task in list(live.tasks):
            with contextlib.suppress(BaseException):
                await task
        await self._stop_connection(live)
        if live.fenced:
            self._forget(live)
            return
        try:
            final = (
                SessionState.STOPPED
                if live.session.acp_session_id
                else SessionState.FAILED
            )
            if turn_id is not None:
                self._end_turn(
                    live,
                    turn_id,
                    StopReason.INTERRUPTED,
                    state=final,
                    detail=detail,
                    runner=None,
                )
            if live.session.state != final or live.session.runner is not None:
                self._status(live, final, detail, runner=None, current_turn_id=None)
        except _Fenced:
            pass
        self._forget(live)

    async def _interrupt_all(self, detail: str) -> None:
        with self._lock:
            lives = list(self._lives.values())
        await asyncio.gather(
            *(self._interrupt(live, detail) for live in lives), return_exceptions=True
        )

    async def _adopt_leftovers(self) -> None:
        """Sessions in a live state that no live runner holds (a crashed engine,
        or one that stopped between two writes): their turn ends with
        ``interrupted``, their waits close, they become ``stopped``."""
        for session in list(self.store.sessions_in_states(LIVE_STATES)):
            if session.runner == self.instance_id:
                continue
            try:
                newest = self.store.newest_seq(session)
                live = _Live(
                    session=session.but(last_seq=newest), context=_current_context()
                )
                live.turn_id = session.current_turn_id
                final = (
                    SessionState.STOPPED
                    if session.acp_session_id
                    else SessionState.FAILED
                )
                if session.current_turn_id is not None:
                    self._end_turn(
                        live,
                        session.current_turn_id,
                        StopReason.INTERRUPTED,
                        state=final,
                        detail="engine restart",
                        runner=None,
                    )
                else:
                    self._close_requests(live, SERVICE_ACTOR)
                if live.session.state != final or live.session.runner is not None:
                    self._status(
                        live, final, "engine restart", runner=None, current_turn_id=None
                    )
            except (_Fenced, StoreConflict):
                logger.info(f"agent_session {session.id}: another engine cleaned it")
            except Exception as exc:  # noqa: BLE001 - one session never stops the start
                logger.warning(f"agent_session {session.id}: cleanup failed: {exc}")

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.idle_check_seconds)
            try:
                with as_service_account("engine"):
                    await self._stop_idle()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"agent_session: idle check failed: {exc}")

    async def _stop_idle(self) -> list[str]:
        now = self.clock.now()
        stopped: list[str] = []
        with self._lock:
            lives = list(self._lives.values())
        for live in lives:
            if not live.ready or live.turn_id is not None or live.requests:
                continue
            idle = (now - live.session.last_activity_at).total_seconds()
            if idle < self.settings.idle_stop_seconds:
                continue
            await self._stop_connection(live)
            try:
                self._status(live, SessionState.STOPPED, "idle", runner=None)
            except _Fenced:
                pass
            self._forget(live)
            stopped.append(live.session.id)
        return stopped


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


def _current_context() -> CallContext:
    from naas_abi_core.engine.call_context import current_call_context

    return current_call_context()


__all__ = ["AcpRunner", "RunnerSettings", "fit_event_data"]
