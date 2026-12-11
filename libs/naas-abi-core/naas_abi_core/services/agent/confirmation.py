"""Human confirmation of agent tool calls.

A turn that has read untrusted content (a document, a web page, a tool result)
must not change who has access, write files or skills, run a shell or send data
out on its own. A tool that does is wrapped with ``needs_confirmation``: called
in a turn, it changes nothing, stores the call (``PendingToolCall``) and answers
that the user was asked. The boundary that runs the turn and can show a prompt
(the Nexus chat) binds a ``ConfirmationChannel``, streams what it was asked
(``drain``) as an approve/deny prompt, and the user's answer, a request of their
own, runs the stored call or drops it (``run_confirmation``).

- The call runs as the turn that asked: in a copy of the context the tool was
  called in (the user, the workspace, the coding workspace), never the
  approving request's. Only the turn's user can answer it, once, within
  ``ttl_s``.
- No channel bound (the OpenAI-compatible API, a script, a CLI): the tool
  refuses. Nothing can confirm there.
- ``when`` limits the confirmation to some calls (a fetch of a URL the user did
  not give). ``TurnTrust`` holds what the user gave this turn: the URLs of their
  own message, and those search results returned.
- What the user decided reaches the conversation's next turn
  (``take_resolutions``).

Pending calls live in this process: an answer that reaches another process, or
comes after a restart, finds nothing (``ConfirmationNotFound``) and the user
asks again.
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar
from uuid import uuid4

from naas_abi_core.services.agent.context import agent_chat_id

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

AWAITING_CONFIRMATION = "awaiting_confirmation"
RUNNING = "running"
CONFIRMATION_TTL_S = 15 * 60
# How long an answer is kept: its outcome for the card, its note for the next turn.
RESOLUTION_TTL_S = 24 * 60 * 60
_MAX_ARGUMENT_CHARS = 2_000
_MAX_RESOLUTIONS_PER_THREAD = 20

NO_CHANNEL_MESSAGE = (
    "This action needs the user's confirmation, and this session cannot ask for "
    "it (no chat window to approve it in). Nothing was done. Tell the user to "
    "ask for it again from the Nexus chat, or to do it in the app."
)
AWAITING_MESSAGE = (
    "Nothing was done yet: the user was asked to approve this action in the "
    "chat, and it runs only when they do. Do not call the tool again for it. "
    "Tell the user what is waiting for their approval, then stop."
)

_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]}]+", re.IGNORECASE)


class ConfirmationNotFound(LookupError):
    """No pending call with this id for this user: unknown, answered, expired."""


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_ARGUMENT_CHARS:
            return value[:_MAX_ARGUMENT_CHARS] + f"… [{len(value)} characters]"
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return _jsonable(str(value))


@dataclass
class PendingToolCall:
    """A tool call waiting for its user's answer."""

    id: str
    tool: str
    summary: str
    arguments: dict[str, Any]
    user_id: str | None
    thread_id: str | None
    expires_at: float
    run: Callable[[], Any] = field(repr=False)
    context: contextvars.Context = field(repr=False)
    # Run when the user declines (a waiting process told no); None: nothing to tell.
    on_decline: Callable[[], Any] | None = field(default=None, repr=False)

    def view(self) -> dict[str, Any]:
        """What the prompt shows: the tool, a summary and the arguments."""
        return {
            "id": self.id,
            "tool": self.tool,
            "summary": self.summary,
            "arguments": _jsonable(self.arguments),
            "expires_in_s": max(0, int(self.expires_at - time.monotonic())),
        }


@dataclass(frozen=True)
class Resolution:
    """What the user decided about one pending call."""

    tool: str
    summary: str
    approved: bool
    outcome: str


class PendingConfirmations:
    """Pending calls of this process, by id; the outcome of each answered one,
    by id; and the answers given, by thread.

    A call nobody answers within ``ttl_s`` expires: it is declined (its
    ``on_decline`` runs, so a process waiting on it is told no). ``sweep`` does
    it; with ``sweep_every_s`` a daemon thread sweeps on its own (``PENDING``),
    else every ``put`` and ``take`` does.
    """

    def __init__(
        self,
        ttl_s: float = CONFIRMATION_TTL_S,
        *,
        sweep_every_s: float | None = None,
        keep_s: float = RESOLUTION_TTL_S,
    ) -> None:
        self.ttl_s = ttl_s
        self.keep_s = keep_s
        self._lock = threading.Lock()
        self._pending: dict[str, PendingToolCall] = {}
        self._outcomes: dict[str, tuple[str, float, dict[str, Any]]] = {}
        self._resolved: dict[tuple[str, str], list[tuple[float, Resolution]]] = {}
        self._sweep_every_s = sweep_every_s
        self._sweeper: threading.Thread | None = None

    def _take_expired(self, now: float) -> list[PendingToolCall]:
        expired = [p for p in self._pending.values() if p.expires_at <= now]
        for pending in expired:
            del self._pending[pending.id]
        for done in [k for k, entry in self._outcomes.items() if entry[1] <= now]:
            del self._outcomes[done]
        for thread, notes in list(self._resolved.items()):
            notes[:] = [(at, n) for at, n in notes if at > now]
            if not notes:
                del self._resolved[thread]
        return expired

    def _decline_expired(self, expired: list[PendingToolCall]) -> None:
        for pending in expired:
            _decline(pending)
            self.resolve(pending, approved=False, outcome="expired")

    def sweep(self) -> int:
        """Decline every call past its time; how many."""
        with self._lock:
            expired = self._take_expired(time.monotonic())
        self._decline_expired(expired)
        return len(expired)

    def _start_sweeper(self) -> None:
        if self._sweep_every_s is None or self._sweeper is not None:
            return
        interval = self._sweep_every_s

        def _loop() -> None:
            while True:
                time.sleep(interval)
                try:
                    self.sweep()
                except Exception:
                    logger.exception("confirmation sweep failed")

        self._sweeper = threading.Thread(
            target=_loop, name="confirmation-sweeper", daemon=True
        )
        self._sweeper.start()

    def put(self, pending: PendingToolCall) -> None:
        with self._lock:
            expired = self._take_expired(time.monotonic())
            self._pending[pending.id] = pending
            self._start_sweeper()
        self._decline_expired(expired)

    def take(self, confirmation_id: str, *, user_id: str) -> PendingToolCall:
        """Remove and return the call ``user_id`` may answer."""
        with self._lock:
            expired = self._take_expired(time.monotonic())
            pending = self._pending.get(confirmation_id)
            found = pending is not None and bool(user_id) and pending.user_id == user_id
            if found:
                del self._pending[confirmation_id]
        self._decline_expired(expired)
        if not found or pending is None:
            raise ConfirmationNotFound(confirmation_id)
        return pending

    def record(self, pending: PendingToolCall, outcome: dict[str, Any]) -> None:
        """Keep what an answered call came to, for its user to read back."""
        with self._lock:
            self._outcomes[pending.id] = (
                pending.user_id or "",
                time.monotonic() + self.keep_s,
                outcome,
            )

    def outcome(self, confirmation_id: str, *, user_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._outcomes.get(confirmation_id)
            pending = self._pending.get(confirmation_id)
        if entry is not None and user_id and entry[0] == user_id:
            return dict(entry[2])
        if pending is not None and user_id and pending.user_id == user_id:
            return {"status": "pending", "id": pending.id, "summary": pending.summary}
        raise ConfirmationNotFound(confirmation_id)

    def resolve(
        self, pending: PendingToolCall, *, approved: bool, outcome: str
    ) -> None:
        if not pending.thread_id or not pending.user_id:
            return
        key = (pending.thread_id, pending.user_id)
        note = Resolution(pending.tool, pending.summary, approved, outcome)
        with self._lock:
            notes = self._resolved.setdefault(key, [])
            notes.append((time.monotonic() + self.keep_s, note))
            del notes[:-_MAX_RESOLUTIONS_PER_THREAD]

    def take_resolutions(self, thread_id: str, *, user_id: str) -> list[Resolution]:
        """The answers given in ``thread_id`` since the last call, oldest first."""
        now = time.monotonic()
        with self._lock:
            notes = self._resolved.pop((thread_id, user_id), [])
        return [note for at, note in notes if at > now]


def _decline(pending: PendingToolCall) -> None:
    """Tell whatever waits on ``pending`` no (its ``on_decline``), as the turn."""
    if pending.on_decline is None:
        return
    try:
        pending.context.copy().run(pending.on_decline)
    except Exception:
        logger.exception("declining %s failed", pending.tool)


PENDING = PendingConfirmations(sweep_every_s=30.0)


class ConfirmationChannel:
    """A turn whose user can answer a confirmation prompt (bound by the chat)."""

    def __init__(
        self,
        *,
        user_id: str,
        thread_id: str | None,
        store: PendingConfirmations | None = None,
    ) -> None:
        self.user_id = user_id
        self.thread_id = thread_id
        self.store = store or PENDING
        self._lock = threading.Lock()
        self._asked: list[PendingToolCall] = []

    def ask(self, pending: PendingToolCall) -> None:
        self.store.put(pending)
        with self._lock:
            self._asked.append(pending)

    def drain(self) -> list[PendingToolCall]:
        """The calls asked since the last drain, for the prompt to show."""
        with self._lock:
            asked, self._asked = self._asked, []
        return asked


# The approved call running now (set by ``_execute``); None in a turn.
_confirmed_call: contextvars.ContextVar[PendingToolCall | None] = (
    contextvars.ContextVar("agent_confirmed_call", default=None)
)
agent_confirmation_channel: contextvars.ContextVar[ConfirmationChannel | None] = (
    contextvars.ContextVar("agent_confirmation_channel", default=None)
)
_granted: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "agent_confirmations_granted", default=False
)


@contextmanager
def confirmations_granted() -> Iterator[None]:
    """Run guarded tools directly: the caller is itself the user's confirmation
    (a test, a route the user called for exactly this action). Never for a turn."""
    token = _granted.set(True)
    try:
        yield
    finally:
        _granted.reset(token)


def needs_confirmation(
    summary: Callable[..., str],
    *,
    when: Callable[..., bool] | None = None,
    name: str | None = None,
) -> Callable[[F], F]:
    """Make the decorated tool function ask its user before it runs.

    Put it under ``@tool`` (the tool keeps the function's name, signature and
    docstring). ``summary`` and ``when`` receive the call's arguments by name,
    defaults applied: ``summary`` says in a line what will happen, ``when``
    (default: always) says whether this call needs a confirmation.
    """

    def decorate(fn: F) -> F:
        signature = inspect.signature(fn)
        tool_name = name or fn.__name__

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = dict(bound.arguments)
            if _granted.get() or (when is not None and not when(**arguments)):
                return fn(*args, **kwargs)
            channel = agent_confirmation_channel.get()
            if channel is None:
                return {"error": NO_CHANNEL_MESSAGE, "needs_confirmation": True}
            try:
                text = str(summary(**arguments))
            except Exception:  # noqa: BLE001 - a summary never blocks the prompt
                text = f"Run {tool_name}"
            pending = PendingToolCall(
                id=uuid4().hex,
                tool=tool_name,
                summary=text,
                arguments=arguments,
                user_id=channel.user_id,
                thread_id=channel.thread_id or agent_chat_id.get(),
                expires_at=time.monotonic() + channel.store.ttl_s,
                run=functools.partial(fn, *args, **kwargs),
                context=contextvars.copy_context(),
            )
            channel.ask(pending)
            return {
                "status": AWAITING_CONFIRMATION,
                "confirmation_id": pending.id,
                "action": text,
                "message": AWAITING_MESSAGE,
            }

        wrapper.__needs_confirmation__ = True  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorate


def url_has_userinfo(url: str) -> bool:
    """Whether ``url`` carries userinfo (``user:pass@``): an HTTP client sends it
    to the host as credentials, a way to carry data out in a header."""
    try:
        return "@" in urllib.parse.urlsplit((url or "").strip()).netloc
    except ValueError:
        return True


USERINFO_REFUSAL = (
    "This URL carries credentials before its host (user:password@). Nothing was "
    "fetched: public pages never need them. Do not retry it in another spelling."
)


def refuse_userinfo(*names: str) -> Callable[[F], F]:
    """Refuse a call whose URL argument (``names``) carries userinfo, before it
    is asked or run. Put it under ``@tool``, above ``needs_confirmation``."""

    def decorate(fn: F) -> F:
        signature = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            bound = signature.bind(*args, **kwargs)
            for name in names:
                value = bound.arguments.get(name)
                if isinstance(value, str) and url_has_userinfo(value):
                    return {"error": USERINFO_REFUSAL}
            return fn(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorate


def request_confirmation(
    *,
    tool: str,
    summary: str,
    arguments: dict[str, Any],
    run: Callable[[], Any],
    on_decline: Callable[[], Any] | None = None,
) -> PendingToolCall | None:
    """Put an action to the turn's user outside a tool function (a process
    waiting for an answer, as OpenCode's permission requests); None when the
    turn cannot ask (then refuse)."""
    channel = agent_confirmation_channel.get()
    if channel is None:
        return None
    pending = PendingToolCall(
        id=uuid4().hex,
        tool=tool,
        summary=summary,
        arguments=arguments,
        user_id=channel.user_id,
        thread_id=channel.thread_id or agent_chat_id.get(),
        expires_at=time.monotonic() + channel.store.ttl_s,
        run=run,
        context=contextvars.copy_context(),
        on_decline=on_decline,
    )
    channel.ask(pending)
    return pending


def _outcome(result: Any) -> tuple[str, str]:
    """('done' | 'failed', a short line) for a tool's result."""
    if isinstance(result, dict) and result.get("error"):
        return "failed", str(result["error"])[:300]
    if isinstance(result, str) and result.lower().startswith("error"):
        return "failed", result[:300]
    return "done", "done"


def _execute(pending: PendingToolCall, store: PendingConfirmations) -> dict[str, Any]:
    """Run an approved call as the turn that asked; its outcome."""

    def _call() -> Any:
        # The turn's identity, never a turn's channel: what runs now is confirmed.
        agent_confirmation_channel.set(None)
        _granted.set(False)
        _confirmed_call.set(pending)
        return pending.run()

    try:
        result = pending.context.copy().run(_call)
    except Exception:
        logger.exception("confirmed tool %s failed", pending.tool)
        store.resolve(pending, approved=True, outcome="failed")
        outcome: dict[str, Any] = {
            "status": "failed",
            "id": pending.id,
            "summary": pending.summary,
            "error": f"{pending.tool} failed. Check the server logs.",
        }
    else:
        status, line = _outcome(result)
        store.resolve(pending, approved=True, outcome=line)
        outcome = {
            "status": status,
            "id": pending.id,
            "summary": pending.summary,
            "result": _jsonable(result),
        }
    store.record(pending, outcome)
    return outcome


def _declined(pending: PendingToolCall, store: PendingConfirmations) -> dict[str, Any]:
    _decline(pending)
    store.resolve(pending, approved=False, outcome="declined")
    outcome = {"status": "declined", "id": pending.id, "summary": pending.summary}
    store.record(pending, outcome)
    return outcome


def run_confirmation(
    confirmation_id: str,
    *,
    user_id: str,
    approve: bool,
    store: PendingConfirmations | None = None,
) -> dict[str, Any]:
    """Answer a pending call and wait for it: run it (``approve``) as the turn
    that asked, or decline it. Raises ``ConfirmationNotFound`` when ``user_id``
    has no such call."""
    store = store or PENDING
    pending = store.take(confirmation_id, user_id=user_id)
    if not approve:
        return _declined(pending, store)
    return _execute(pending, store)


def start_confirmation(
    confirmation_id: str,
    *,
    user_id: str,
    approve: bool,
    store: PendingConfirmations | None = None,
) -> dict[str, Any]:
    """Answer a pending call without waiting for it: an approved call runs on a
    thread of its own (a command may take minutes, longer than a proxy holds a
    request) and answers ``running``; ``confirmation_status`` reads how it ended.
    Raises ``ConfirmationNotFound`` when ``user_id`` has no such call."""
    store = store or PENDING
    pending = store.take(confirmation_id, user_id=user_id)
    if not approve:
        return _declined(pending, store)
    running = {"status": "running", "id": pending.id, "summary": pending.summary}
    store.record(pending, running)
    # A turn sent before it ends knows it was approved (and does not ask again).
    store.resolve(pending, approved=True, outcome=RUNNING)
    threading.Thread(
        target=_execute,
        args=(pending, store),
        name=f"confirmed-{pending.tool}",
        daemon=True,
    ).start()
    return running


def confirmation_status(
    confirmation_id: str, *, user_id: str, store: PendingConfirmations | None = None
) -> dict[str, Any]:
    """Where a call of ``user_id`` stands: ``pending``, ``running``, ``done``,
    ``failed``, ``declined``. Raises ``ConfirmationNotFound`` for none (or one
    expired, or answered more than a day ago)."""
    return (store or PENDING).outcome(confirmation_id, user_id=user_id)


def resolutions_note(resolutions: Iterable[Resolution]) -> str:
    """A line per answer, for the next turn's message; '' for none."""
    lines = []
    for note in resolutions:
        if note.approved and note.outcome == RUNNING:
            lines.append(f"- approved, still running: {note.summary}")
        elif note.approved:
            lines.append(f"- approved and ran ({note.outcome}): {note.summary}")
        else:
            lines.append(f"- declined, not done: {note.summary}")
    if not lines:
        return ""
    return (
        "Actions you asked the user to confirm since your last answer:\n"
        + "\n".join(lines)
    )


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _url_key(url: str) -> str:
    """One spelling per URL: scheme and host lower case, no default port, ``/``
    for an empty path, no fragment. '' (never trusted) for a URL with userinfo:
    ``https://<data>@host/p`` sends ``<data>`` to the host as credentials."""
    try:
        parsed = urllib.parse.urlsplit((url or "").strip())
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return ""
    if not scheme or not host or "@" in parsed.netloc:
        return ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port in (None, _DEFAULT_PORTS.get(scheme)) else f"{host}:{port}"
    return urllib.parse.urlunsplit(
        (scheme, netloc, parsed.path or "/", parsed.query, "")
    )


def urls_in(text: str) -> list[str]:
    return [m.rstrip(".,;:!?") for m in _URL_RE.findall(text or "")]


class TurnTrust:
    """What the user gave this turn: the URLs of their own message, and the
    search results the turn's searches returned."""

    def __init__(self, urls: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._urls: set[str] = set()
        self._written: list[str] = []
        self.add(urls)

    def wrote(self, path: str) -> None:
        """A file the turn wrote without asking (inside the project)."""
        with self._lock:
            if path and path not in self._written:
                self._written.append(path)

    def written(self) -> list[str]:
        with self._lock:
            return list(self._written)

    @classmethod
    def from_text(cls, text: str) -> TurnTrust:
        return cls(urls_in(text))

    def add(self, urls: Iterable[str]) -> None:
        keys = {_url_key(u) for u in urls if u}
        with self._lock:
            self._urls.update(k for k in keys if k)

    def trusts(self, url: str) -> bool:
        key = _url_key(url)
        with self._lock:
            return bool(key) and key in self._urls


agent_turn_trust: contextvars.ContextVar[TurnTrust | None] = contextvars.ContextVar(
    "agent_turn_trust", default=None
)


def url_given_this_turn(url: str) -> bool:
    """Whether the user gave ``url`` this turn (see ``TurnTrust``)."""
    trust = agent_turn_trust.get()
    return trust is not None and trust.trusts(url)


class UnaskedWrites:
    """Files the agent wrote without the user's confirmation, by conversation
    and user, until a confirmed command runs there (or a day passes)."""

    def __init__(self, keep_s: float = RESOLUTION_TTL_S) -> None:
        self.keep_s = keep_s
        self._lock = threading.Lock()
        self._written: dict[tuple[str, str], tuple[float, list[str]]] = {}

    def add(self, key: tuple[str, str], path: str) -> None:
        now = time.monotonic()
        with self._lock:
            _, paths = self._written.get(key, (0.0, []))
            if path not in paths:
                paths.append(path)
            self._written[key] = (now + self.keep_s, paths)

    def get(self, key: tuple[str, str]) -> list[str]:
        with self._lock:
            entry = self._written.get(key)
            if entry is None or entry[0] <= time.monotonic():
                self._written.pop(key, None)
                return []
            return list(entry[1])

    def clear(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._written.pop(key, None)


UNASKED_WRITES = UnaskedWrites()


def _conversation_key() -> tuple[str, str] | None:
    """Where unasked writes are kept: the checkout the turn writes to (its
    coding workspace's sidecar), so a file planted from one conversation is
    named in a command approved from another; else the conversation. Keyed
    with the user, from the turn or from the approved call running now."""
    from naas_abi_core.services.agent.context import coder_workspace_base

    running = _confirmed_call.get()
    if running is not None:
        thread, user = running.thread_id, running.user_id
    else:
        channel = agent_confirmation_channel.get()
        if channel is None:
            return None
        thread, user = channel.thread_id or agent_chat_id.get(), channel.user_id
    if not user:
        return None
    checkout = coder_workspace_base.get()
    if checkout:
        return f"checkout:{checkout}", user
    return (thread, user) if thread else None


def note_unconfirmed_write(path: str) -> None:
    """Record a file written without the user's confirmation (a write the user
    approved is not recorded): kept for the conversation when the turn can ask,
    else for the turn."""
    if not path or _confirmed_call.get() is not None:
        return
    key = _conversation_key()
    if key is not None:
        UNASKED_WRITES.add(key, path)
        return
    trust = agent_turn_trust.get()
    if trust is not None:
        trust.wrote(path)


def clear_unconfirmed_writes() -> None:
    """A confirmed command ran: the user was shown what it could run."""
    key = _conversation_key()
    if key is not None:
        UNASKED_WRITES.clear(key)


def with_unconfirmed_writes(summary: str) -> str:
    """``summary``, followed by the files the agent wrote without asking since
    the last confirmed command: a command the user approves may run what they
    hold (a git hook, a Makefile, a package script)."""
    key = _conversation_key()
    written = UNASKED_WRITES.get(key) if key is not None else []
    trust = agent_turn_trust.get()
    for path in trust.written() if trust is not None else []:
        if path not in written:
            written.append(path)
    if not written:
        return summary
    shown = ", ".join(written[:10]) + (
        f" and {len(written) - 10} more" if len(written) > 10 else ""
    )
    return f"{summary} (the agent also wrote, without asking: {shown})"


def trust_urls(urls: Iterable[str]) -> None:
    """Record search results as given this turn (no-op outside a turn)."""
    trust = agent_turn_trust.get()
    if trust is not None:
        trust.add(urls)


def bind_turn(
    *, user_id: str | None, thread_id: str | None, user_message: str, channel: bool
) -> ConfirmationChannel | None:
    """Bind this turn's trust and, when its boundary can show a prompt
    (``channel``), its confirmation channel. Call it where the turn starts."""
    agent_turn_trust.set(TurnTrust.from_text(user_message))
    if not channel or not user_id:
        agent_confirmation_channel.set(None)
        return None
    bound = ConfirmationChannel(user_id=user_id, thread_id=thread_id)
    agent_confirmation_channel.set(bound)
    return bound


__all__ = [
    "AWAITING_CONFIRMATION",
    "PENDING",
    "ConfirmationChannel",
    "ConfirmationNotFound",
    "PendingConfirmations",
    "PendingToolCall",
    "Resolution",
    "TurnTrust",
    "agent_confirmation_channel",
    "agent_turn_trust",
    "bind_turn",
    "clear_unconfirmed_writes",
    "confirmation_status",
    "confirmations_granted",
    "needs_confirmation",
    "note_unconfirmed_write",
    "refuse_userinfo",
    "request_confirmation",
    "resolutions_note",
    "run_confirmation",
    "start_confirmation",
    "trust_urls",
    "url_given_this_turn",
    "url_has_userinfo",
    "urls_in",
    "with_unconfirmed_writes",
]
