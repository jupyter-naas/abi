"""A taken-over session's terminal in the browser: the WebSocket
``/api/agent-sessions/{session_id}/terminal``.

The owner takes the agent over (``POST /{id}/takeover``); then each of the
owner's browser tabs opens this socket. It is one tab of the core service's
``attach_terminal``: in process, or through the client engine's
``agent_session`` client over NATS when this process is not the serving
engine. The runner gives the TUI's output to every tab, and takes input from
one tab only, the writer.

**The handshake.** Each refusal comes before the accept, with its HTTP status
(the WebSocket denial response) when the server can send one:

1. ``Origin`` is one of the API's CORS origins (``core/origins``), else 403:
   the browser sends the session cookie with a handshake that a page of any
   site starts, and CORS does not apply to WebSockets.
2. The session cookie signs in, as the Socket.IO handshake does
   (``services/oidc``); no cookie, or one of an ended session or a suspended
   user: 401. A cookie session that runs a view (``services/view_as``): 403.
   No bearer credential is taken.
3. The engine has the service, the caller sees the session, and the caller may
   use the feature ``agent_session`` in its workspace: else 404, as the other
   routes of a session.
4. At most ``MAX_SOCKETS`` open terminal sockets in this process, and
   ``MAX_SOCKETS_PER_USER`` of one user: else 503 ``CAPACITY``.
5. ``attach_terminal`` (``agent_session:TakeOver``, the owner only: else 403;
   ``NOT_TAKEN_OVER`` 409, the engine's ``CAPACITY`` 503, ...).

The query gives the tab's first size: ``cols`` and ``rows`` (1 to 1000;
80 by 24 when not given).

**While it is open**, the caller's rights are read again every
``RIGHTS_RECHECK_SECONDS``: the cookie session (ended, a suspended user, a
view started), the session (still seen, still the caller's), the use of the
feature in its workspace, and ``agent_session:TakeOver``. Each check is made
with the cookie session's current groups (an identity provider's refresh
writes them), not those of the handshake. When one is gone, the tab is
detached first (no input and no output pass after it), then the socket
closes with 1008. A check that fails (IAM or the database not there) is tried
again at the next tick: ``RIGHTS_CHECK_FAILURES`` in a row close it with 1011.

**A lost stream.** A tab over NATS that ends with ``error`` (its frame stream
closed: a short drop of the broker) while the session is still taken over
sends no ``ended``: the socket closes with 1011, and the browser attaches
again.

**Wire format.** Binary messages carry terminal bytes, both ways. Text
messages carry one JSON control message each:

* from the browser: ``{"type": "resize", "cols": c, "rows": r}``,
  ``{"type": "take_keyboard"}``, ``{"type": "give_back"}``;
* to the browser: ``{"type": "status", "state", "writer", "holder"}`` (at the
  attach, and when the writer moves), ``{"type": "ended", "reason"}`` (the
  give-back reason, ``detached`` or ``slow``; the socket then closes with
  1000), and ``{"type": "error", "code", "message"}`` (a control message that
  was refused, a give-back that failed).

A message holds at most ``MAX_MESSAGE_BYTES`` (1 MiB), a control message
``MAX_CONTROL_BYTES``: more closes the socket with 1009.

**The bytes rule.** Raw terminal bytes are never stored or logged. They pass
through memory only. No log line, error text or trace of this module holds a
frame's content: a failure logs its exception's class name, never its message.
A WebSocket scope gets no trace span (``core/tracing``). On uvicorn's logger
(``WebSocketLogFilter``), a WebSocket line of this path shows the path only,
and the WebSocket library's debug lines of each frame (the frame's first bytes)
are dropped: such a line cannot tell which socket it is of.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

import anyio
from fastapi import APIRouter, Depends, Query, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from naas_abi.apps.nexus.apps.api.app.core.origins import origin_allowed
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    FEATURE,
    NOT_FOUND,
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    CallContext,
    Principal,
    service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    AgentSessionError,
    AgentSessions,
    GiveBackReason,
    InvalidContentError,
    NotOwnerError,
    Session,
    SessionNotFoundError,
    SessionState,
    TerminalEnded,
    TerminalMessage,
    TerminalSize,
    TerminalStatus,
    TerminalStream,
)
from naas_abi_core.services.agent_session.iam_catalog import CATALOG
from naas_abi_core.services.agent_session.MachinePorts import MachineNotFoundError
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from starlette.datastructures import Headers
from starlette.websockets import WebSocketDisconnect

_log = logging.getLogger(__name__)

TERMINAL_PATH = "/api/agent-sessions/{session_id}/terminal"
# While a socket is open, the caller's rights are read again this often.
RIGHTS_RECHECK_SECONDS = 60.0
# Checks of the rights that may fail in a row before the socket closes (1011).
RIGHTS_CHECK_FAILURES = 3
# The largest message, both ways; the largest control message.
MAX_MESSAGE_BYTES = TERMINAL_MESSAGE_BYTES
MAX_CONTROL_BYTES = 4096
# Open terminal sockets in this process, and of one user in it.
MAX_SOCKETS = 64
MAX_SOCKETS_PER_USER = 8
# The longest one blocking read of a tab waits, in its thread.
READ_SECONDS = 1.0
# The re-check's clock (a test replaces it).
_sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep

# Close codes (RFC 6455, section 7.4.1).
NORMAL, GOING_AWAY, POLICY, TOO_LARGE, ERROR = 1000, 1001, 1008, 1009, 1011
ACCESS_ENDED = "Your access to this terminal ended"
NO_ORIGIN = "This page may not open the terminal"
SIGN_IN = "Sign in to open the terminal"
NO_VIEW = "A view opens no terminal"
NOT_THE_OWNER = "Only the owner of a session opens its terminal"
NOT_ALLOWED = "You may not use this terminal"
STREAM_LOST = "The terminal stream was lost"


# -- who signs in --------------------------------------------------------------------


@dataclass(frozen=True)
class TerminalCaller:
    """Who opened a terminal socket: the IAM principal of the cookie session,
    its groups, and what signs it in again at each check (never logged)."""

    user_id: str
    groups: frozenset[str] = frozenset()
    session_id: str | None = None
    secret: str = field(default="", repr=False)

    def context(self) -> CallContext:
        """``api`` on behalf of the caller, as the identity middleware makes it."""
        return replace(
            ANONYMOUS,
            principal=service_account("api"),
            on_behalf_of=Principal(id=self.user_id, kind="user", groups=self.groups),
            scope=None,
            container=None,
            triggered_via="api",
        )


class SignInRefused(Exception):
    """A handshake that signs nobody in: its HTTP status and its detail."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class TerminalSignIn(ABC):
    """How a terminal socket signs in, and whether it still is signed in."""

    @abstractmethod
    async def sign_in(self, headers: Headers) -> TerminalCaller:
        """The caller of a handshake, or ``SignInRefused``."""

    @abstractmethod
    async def still_signed_in(self, caller: TerminalCaller) -> TerminalCaller | None:
        """The caller as its sign-in is now (its current groups), or None when
        the sign-in is no longer good. Raises when it cannot say (the check
        is tried again)."""


class CookieSignIn(TerminalSignIn):
    """The session cookie of a sign-in through an identity provider
    (``services/oidc``), as the Socket.IO handshake reads it. A session that
    runs a view opens no terminal: it would let the viewer type as the
    person."""

    async def _session(self, secret: str) -> Any:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime as oidc_runtime

        async with AsyncSessionLocal() as db:
            return await oidc_runtime.RUNTIME.service(db).resolve(secret)

    async def _viewing(self, session_id: str) -> bool:
        from naas_abi.apps.nexus.apps.api.app.services.view_as import runtime as view_as_runtime

        return await view_as_runtime.is_viewing(session_id)

    async def sign_in(self, headers: Headers) -> TerminalCaller:
        from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime as oidc_runtime

        secret = oidc_runtime.session_secret(headers)
        if secret is None:
            raise SignInRefused(401, SIGN_IN)
        try:
            session = await self._session(secret)
            viewing = session is not None and await self._viewing(session.id)
        except Exception as exc:  # noqa: BLE001 - fail closed
            _log.warning("A terminal socket's sign-in could not be read (%s)", type(exc).__name__)
            raise SignInRefused(401, SIGN_IN) from None
        if session is None:
            raise SignInRefused(401, SIGN_IN)
        if viewing:
            raise SignInRefused(403, NO_VIEW)
        return self._caller(session, secret)

    @staticmethod
    def _caller(session: Any, secret: str) -> TerminalCaller:
        return TerminalCaller(
            user_id=session.user_id,
            groups=frozenset(session.group_ids or ()),
            session_id=session.id,
            secret=secret,
        )

    async def still_signed_in(self, caller: TerminalCaller) -> TerminalCaller | None:
        # The groups too: a refresh at the identity provider writes the new ones.
        session = await self._session(caller.secret)
        if session is None or session.user_id != caller.user_id:
            return None
        if await self._viewing(session.id):
            return None
        return self._caller(session, caller.secret)


COOKIE_SIGN_IN = CookieSignIn()


def get_terminal_sign_in() -> TerminalSignIn:
    """The sign-in of terminal sockets (a test replaces it)."""
    return COOKIE_SIGN_IN


# -- limits --------------------------------------------------------------------------


class TerminalSlots:
    """The open terminal sockets of this process: at most ``total``, and
    ``per_user`` of one user."""

    def __init__(self, total: int, per_user: int) -> None:
        self.total = total
        self.per_user = per_user
        self._lock = threading.Lock()
        self.count = 0
        self._of: dict[str, int] = {}

    def take(self, user_id: str) -> Callable[[], None] | None:
        """A place, and the function that gives it back (once); None when full."""
        with self._lock:
            if self.count >= self.total or self._of.get(user_id, 0) >= self.per_user:
                return None
            self.count += 1
            self._of[user_id] = self._of.get(user_id, 0) + 1
        given = threading.Event()

        def release() -> None:
            with self._lock:
                if given.is_set():
                    return
                given.set()
                self.count -= 1
                left = self._of.get(user_id, 0) - 1
                if left > 0:
                    self._of[user_id] = left
                else:
                    self._of.pop(user_id, None)

        return release


SLOTS = TerminalSlots(MAX_SOCKETS, MAX_SOCKETS_PER_USER)


# -- the rights ----------------------------------------------------------------------


def _may_take_over(session: Session) -> bool:
    """``agent_session:TakeOver`` on the session, for the call's caller, as the
    core service checks it at the attach (in a worker thread)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime

    iam = runtime.iam()
    guard = ServiceGuard(CATALOG, lambda: iam)
    return guard.allowed("TakeOver", "session", [session.owner, session.id])


async def rights_kept(
    sign_in: TerminalSignIn,
    caller: TerminalCaller,
    service: AgentSessions,
    session_id: str,
) -> TerminalCaller | None:
    """The caller as it is now (its current groups) when it still may hold the
    session's terminal: signed in (no suspended user, no view), the session
    seen and the caller's own, the feature used in its workspace, and
    ``TakeOver``; else None. Raises when a check cannot be made."""
    current = await sign_in.still_signed_in(caller)
    if current is None:
        return None
    with use_call_context(current.context()):
        try:
            session = await run_in_threadpool(service.get, session_id)
        except (SessionNotFoundError, MachineNotFoundError, PermissionDeniedError):
            return None
        if session.owner != current.user_id:
            return None
        if not await authz.AUTHZ.allowed("UseFeature", workspace=session.workspace_id, id=FEATURE):
            return None
        if not await run_in_threadpool(_may_take_over, session):
            return None
    return current


# -- the handshake -------------------------------------------------------------------


def _close_reason(reason: str) -> str:
    """At most 123 bytes of UTF-8, as a close frame holds."""
    return reason.encode()[:123].decode(errors="ignore")


async def _deny(websocket: WebSocket, status: int, detail: Any) -> None:
    """Refuse a handshake: with its HTTP status when the server can send one
    (the WebSocket denial response), else with a close before the accept,
    which the server answers 403."""
    if "websocket.http.response" in websocket.scope.get("extensions", {}):
        await websocket.send_denial_response(JSONResponse({"detail": detail}, status_code=status))
        return
    text = detail.get("code", "") if isinstance(detail, dict) else str(detail)
    await websocket.close(code=POLICY if status < 500 else ERROR, reason=_close_reason(text))


def _refusal(exc: BaseException) -> tuple[int, Any] | None:
    """The HTTP status and detail of a refused attach; None for another error."""
    if isinstance(exc, (SessionNotFoundError, MachineNotFoundError)):
        return 404, NOT_FOUND
    if isinstance(exc, NotOwnerError):
        return 403, NOT_THE_OWNER
    if isinstance(exc, PermissionDeniedError):
        return 403, NOT_ALLOWED
    if isinstance(exc, AgentSessionError):
        return exc.status, {"code": exc.code, "message": str(exc)}
    return None


async def terminal_socket(
    websocket: WebSocket,
    session_id: str,
    cols: int = Query(default=80, ge=1, le=TerminalSize.MAX),
    rows: int = Query(default=24, ge=1, le=TerminalSize.MAX),
    service: AgentSessions | None = Depends(get_agent_session_service),
    sign_in: TerminalSignIn = Depends(get_terminal_sign_in),
) -> None:
    """One browser tab on the session's TUI (the module's docstring)."""
    # Also at start (``main.py``); here too, so that any app that mounts the route has it.
    install_websocket_log_filter()
    if not origin_allowed(websocket.app, websocket.headers.get("origin")):
        await _deny(websocket, 403, NO_ORIGIN)
        return
    try:
        caller = await sign_in.sign_in(websocket.headers)
    except SignInRefused as refused:
        await _deny(websocket, refused.status, refused.detail)
        return
    with use_call_context(caller.context()):
        await _open(websocket, session_id, TerminalSize(cols, rows), service, sign_in, caller)


async def _open(
    websocket: WebSocket,
    session_id: str,
    size: TerminalSize,
    service: AgentSessions | None,
    sign_in: TerminalSignIn,
    caller: TerminalCaller,
) -> None:
    if service is None:
        await _deny(websocket, 404, NOT_FOUND)
        return
    try:
        session = await run_in_threadpool(service.get, session_id)
    except (SessionNotFoundError, MachineNotFoundError, PermissionDeniedError):
        await _deny(websocket, 404, NOT_FOUND)
        return
    if not await authz.AUTHZ.allowed("UseFeature", workspace=session.workspace_id, id=FEATURE):
        await _deny(websocket, 404, NOT_FOUND)
        return
    if session.owner != caller.user_id:
        # A platform admin reads a session of another; only its owner opens the
        # terminal (over NATS a refusal of the engine would not say which).
        await _deny(websocket, 403, NOT_THE_OWNER)
        return
    release = SLOTS.take(caller.user_id)
    if release is None:
        await _deny(
            websocket,
            503,
            {"code": "CAPACITY", "message": "Too many open terminals: close one first"},
        )
        return
    try:
        try:
            tab = await _attach(service, session_id, size)
        except Exception as exc:  # noqa: BLE001 - a refusal, or a failure: never its text
            refused = _refusal(exc)
            if refused is None:
                _log.warning("A terminal tab could not attach (%s)", type(exc).__name__)
                refused = (503, {"code": "UNAVAILABLE", "message": "The terminal is not available"})
            await _deny(websocket, *refused)
            return
        try:
            await websocket.accept()
        except BaseException:
            await asyncio.shield(_close_tab(tab))
            raise
        await _Relay(websocket, tab, service, sign_in, caller, session_id).run()
    finally:
        release()


async def _attach(service: AgentSessions, session_id: str, size: TerminalSize) -> TerminalStream:
    """``attach_terminal`` in a worker thread. A cancel of the handler (Nexus
    stops) does not stop the thread: a tab that it attaches after the cancel
    is closed, or it would keep the session from its no-browser give-back."""
    attach = asyncio.ensure_future(
        run_in_threadpool(service.attach_terminal, session_id, cols=size.cols, rows=size.rows)
    )
    try:
        return await asyncio.shield(attach)
    except asyncio.CancelledError:
        attach.add_done_callback(_close_late_tab)
        raise


def _close_late_tab(attach: asyncio.Future[TerminalStream]) -> None:
    if attach.cancelled() or attach.exception() is not None:
        return  # no tab (the exception is read: it is not logged as lost)
    _keep(asyncio.ensure_future(_close_tab(attach.result())))


async def _close_tab(tab: TerminalStream) -> None:
    """Detach the tab (its own thread: over NATS it waits for the engine)."""
    try:
        await anyio.to_thread.run_sync(tab.close)
    except Exception as exc:  # noqa: BLE001 - the tab is gone either way
        _log.warning("A terminal tab did not close cleanly (%s)", type(exc).__name__)


# -- the relay -----------------------------------------------------------------------


@dataclass(frozen=True)
class _End:
    """Why a terminal socket ended: who ended it (the browser, the tab, or
    Nexus), with the code and the reason the browser gets."""

    side: str
    code: int
    reason: str = ""


# Give-backs that a closed socket started: they go on (the agent comes back).
_pending: set[asyncio.Future[Any]] = set()


def _keep(task: asyncio.Future[Any]) -> asyncio.Future[Any]:
    _pending.add(task)
    task.add_done_callback(_pending.discard)
    return task


class _Relay:
    """The frames of one socket, both ways, and the re-check of the rights."""

    def __init__(
        self,
        websocket: WebSocket,
        tab: TerminalStream,
        service: AgentSessions,
        sign_in: TerminalSignIn,
        caller: TerminalCaller,
        session_id: str,
    ) -> None:
        self.websocket = websocket
        self.tab = tab
        self.service = service
        self.sign_in = sign_in
        self.caller = caller
        self.session_id = session_id
        # Each kind of call to the tab has a thread of its own, one at a time
        # and in order: open sockets never take the threads of the shared pool.
        self._calls = anyio.CapacityLimiter(1)
        self._reads = anyio.CapacityLimiter(1)
        self._sending = asyncio.Lock()
        self._giving_back: asyncio.Future[Any] | None = None
        # The in-process tab waits on the loop; a remote one (over NATS) in a thread.
        self._native_read = type(tab).areceive is not TerminalStream.areceive

    async def run(self) -> None:
        tasks = [
            asyncio.ensure_future(self._from_browser()),
            asyncio.ensure_future(self._to_browser()),
            asyncio.ensure_future(self._watch_rights()),
        ]
        end = _End("nexus", GOING_AWAY)  # Nexus stops (the relay is cancelled)
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            first = next(task for task in tasks if task in done)
            failure = first.exception()
            if failure is not None:
                # The class only: an exception's text may quote what it read.
                _log.warning("A terminal socket's relay failed (%s)", type(failure).__name__)
                end = _End("nexus", ERROR)
            else:
                end = first.result()
        finally:
            # One unit, shielded: a cancel of this handler never stops it halfway,
            # and the tab is always detached.
            await asyncio.shield(_keep(asyncio.ensure_future(self._end(tasks, end))))

    async def _end(self, tasks: list[asyncio.Future[Any]], end: _End) -> None:
        """The tab first (no input and no output pass after it), then the
        browser's close, unless the browser ended the socket itself."""
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await _close_tab(self.tab)
        if end.side != "browser":
            with contextlib.suppress(Exception):
                await self.websocket.close(code=end.code, reason=_close_reason(end.reason))

    # -- to the tab -----------------------------------------------------------------

    async def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        with use_call_context(self.caller.context()):
            return await anyio.to_thread.run_sync(fn, *args, limiter=self._calls)

    async def _from_browser(self) -> _End:
        try:
            while True:
                message = await self.websocket.receive()
                if message["type"] == "websocket.disconnect":
                    code = message.get("code") or 1005
                    return _End("browser", GOING_AWAY if code == 1006 else code)
                data = message.get("bytes")
                if data is not None:
                    if len(data) > MAX_MESSAGE_BYTES:
                        return _End("nexus", TOO_LARGE, "Message too large")
                    # False: a read-only tab's input, or a full queue (dropped).
                    await self._call(self.tab.send, bytes(data))
                    continue
                text = message.get("text")
                if text is None:
                    continue
                if len(text.encode()) > MAX_CONTROL_BYTES:
                    return _End("nexus", TOO_LARGE, "Control message too large")
                await self._control(text)
        except (WebSocketDisconnect, OSError):
            return _End("browser", GOING_AWAY)

    async def _control(self, text: str) -> None:
        try:
            message = json.loads(text)
        except (ValueError, RecursionError):  # nested brackets: too deep to read
            message = None
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "resize":
            assert isinstance(message, dict)
            cols, rows = message.get("cols"), message.get("rows")
            try:
                if isinstance(cols, bool) or isinstance(rows, bool):
                    raise InvalidContentError("a size is a number")
                size = TerminalSize(cols, rows)  # type: ignore[arg-type]
            except InvalidContentError:
                await self._error(
                    "INVALID_REQUEST",
                    f"A terminal size is 1 to {TerminalSize.MAX} columns and rows",
                )
                return
            await self._call(self.tab.resize, size.cols, size.rows)
        elif kind == "take_keyboard":
            await self._call(self.tab.take_keyboard)
        elif kind == "give_back":
            if self._giving_back is None or self._giving_back.done():
                self._giving_back = _keep(asyncio.ensure_future(self._give_back()))
        else:
            await self._error("INVALID_REQUEST", "Not a control message of the terminal")

    async def _give_back(self) -> None:
        """The owner's ``give_back`` (checked again by the service). The tab then
        gets ``ended``; a refusal goes to this socket as an ``error``."""
        try:
            with use_call_context(self.caller.context()):
                await run_in_threadpool(self.tab.give_back)
        except (SessionNotFoundError, MachineNotFoundError):
            await self._error("NOT_FOUND", NOT_FOUND)
        except NotOwnerError:
            await self._error("FORBIDDEN", NOT_THE_OWNER)
        except PermissionDeniedError:
            await self._error("FORBIDDEN", NOT_ALLOWED)
        except AgentSessionError as exc:
            await self._error(exc.code, str(exc))
        except Exception as exc:  # noqa: BLE001 - the class only, never its text
            _log.warning("A terminal's give-back failed (%s)", type(exc).__name__)
            await self._error("ERROR", "The agent was not given back")

    # -- to the browser -------------------------------------------------------------

    async def _send(self, message: bytes | dict[str, Any]) -> None:
        async with self._sending:
            if isinstance(message, bytes):
                await self.websocket.send_bytes(message)
            else:
                await self.websocket.send_text(json.dumps(message, separators=(",", ":")))

    async def _error(self, code: str, message: str) -> None:
        with contextlib.suppress(Exception):
            await self._send({"type": "error", "code": code, "message": message})

    async def _receive(self) -> TerminalMessage | None:
        if self._native_read:
            return await self.tab.areceive(READ_SECONDS)
        return await anyio.to_thread.run_sync(
            self.tab.receive, READ_SECONDS, limiter=self._reads, abandon_on_cancel=True
        )

    async def _to_browser(self) -> _End:
        try:
            while True:
                message = await self._receive()
                if message is None:
                    continue
                if isinstance(message, bytes):
                    await self._send(message)
                elif isinstance(message, TerminalStatus):
                    await self._send(
                        {
                            "type": "status",
                            "state": message.state,
                            "writer": message.writer,
                            "holder": message.holder,
                        }
                    )
                elif isinstance(message, TerminalEnded):
                    if message.reason == GiveBackReason.ERROR and await self._stream_lost():
                        return _End("nexus", ERROR, STREAM_LOST)
                    await self._send({"type": "ended", "reason": message.reason})
                    return _End("tab", NORMAL, message.reason)
        except (WebSocketDisconnect, OSError):
            return _End("browser", GOING_AWAY)

    async def _stream_lost(self) -> bool:
        """A remote tab's ``error`` end: its frame stream closed (a short drop
        of the broker) when the session is still taken over. The TUI goes on:
        the browser attaches again (1011), the agent did not come back."""
        if self._native_read:
            return False
        try:
            with use_call_context(self.caller.context()):
                session = await run_in_threadpool(self.service.get, self.session_id)
        except Exception as exc:  # noqa: BLE001 - the class only; the browser tries again
            _log.warning("A terminal's session could not be read (%s)", type(exc).__name__)
            return True
        return session.state == SessionState.TAKEN_OVER

    # -- the rights -----------------------------------------------------------------

    async def _watch_rights(self) -> _End:
        failures = 0
        while True:
            await _sleep(RIGHTS_RECHECK_SECONDS)
            try:
                current = await rights_kept(
                    self.sign_in, self.caller, self.service, self.session_id
                )
            except Exception as exc:  # noqa: BLE001 - tried again at the next tick
                failures += 1
                _log.warning(
                    "A terminal socket's rights could not be checked (%s, %d in a row)",
                    type(exc).__name__,
                    failures,
                )
                if failures >= RIGHTS_CHECK_FAILURES:
                    return _End("nexus", ERROR, "The access could not be checked")
                continue
            failures = 0
            if current is None:
                return _End("nexus", POLICY, ACCESS_ENDED)
            # The next calls of this socket go with the groups of now.
            self.caller = current


# The terminal's WebSocket, mounted under ``/api/agent-sessions`` (no router-wide
# dependency: the handshake signs in itself).
router = APIRouter()
router.add_api_websocket_route("/{session_id}/terminal", terminal_socket)


# -- logs ----------------------------------------------------------------------------

_TERMINAL_TARGET = re.compile(r"^(/api/agent-sessions/[^/?#]+/terminal)\?.*$")
# The WebSocket library's debug lines on the logger uvicorn gives it: one frame
# (``"< %s"`` read, ``"> %s"`` written, the frame as the argument), the request
# line of a handshake, and each header of the handshake and of its answer.
_FRAME_LINES = ("< %s", "> %s")
_REQUEST_LINE = "< GET %s HTTP/1.1"
_HEADER_LINES = ("< %s: %s", "> %s: %s")
_CREDENTIAL_HEADERS = frozenset({"cookie", "set-cookie", "authorization"})


def _path_only(target: str) -> str:
    return _TERMINAL_TARGET.sub(r"\1", target)


class WebSocketLogFilter(logging.Filter):
    """No terminal byte, no credential and no terminal query in uvicorn's
    WebSocket lines on ``uvicorn.error``:

    * a WebSocket line (``'%s - "WebSocket %s" [accepted]'``, ``403``, a
      denial's status) of a terminal socket shows its path only (its second
      argument is the path with its query);
    * at the debug level, the WebSocket library logs each frame (``"< %s"``,
      ``"> %s"``: the frame's first bytes), the handshake's request line and
      its headers. The frame lines are dropped, for every socket: a frame line
      does not say which socket it is of. The request line of a terminal
      socket shows its path only, and the value of a ``Cookie``,
      ``Set-Cookie`` or ``Authorization`` header is hidden."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if record.msg in _FRAME_LINES:
            return False
        if not isinstance(record.msg, str) or not isinstance(args, tuple):
            return True
        if record.msg == _REQUEST_LINE and len(args) == 1 and isinstance(args[0], str):
            record.args = (_path_only(args[0]),)
        elif record.msg in _HEADER_LINES and len(args) == 2:
            if str(args[0]).lower() in _CREDENTIAL_HEADERS:
                record.args = (args[0], "[hidden]")
        elif '"WebSocket %s"' in record.msg and len(args) >= 2 and isinstance(args[1], str):
            record.args = (args[0], _path_only(args[1]), *args[2:])
        return True


def install_websocket_log_filter() -> None:
    """Install ``WebSocketLogFilter`` on uvicorn's logger, once."""
    error = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, WebSocketLogFilter) for f in error.filters):
        error.addFilter(WebSocketLogFilter())


__all__ = [
    "TERMINAL_PATH",
    "router",
    "TerminalCaller",
    "TerminalSignIn",
    "get_terminal_sign_in",
    "install_websocket_log_filter",
    "terminal_socket",
]
