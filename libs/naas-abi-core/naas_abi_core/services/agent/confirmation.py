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
CONFIRMATION_TTL_S = 15 * 60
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
    """Pending calls of this process, by id, and the answers given, by thread."""

    def __init__(self, ttl_s: float = CONFIRMATION_TTL_S) -> None:
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._pending: dict[str, PendingToolCall] = {}
        self._resolved: dict[tuple[str, str], list[Resolution]] = {}

    def _expire(self, now: float) -> None:
        for key in [k for k, p in self._pending.items() if p.expires_at <= now]:
            del self._pending[key]

    def put(self, pending: PendingToolCall) -> None:
        with self._lock:
            self._expire(time.monotonic())
            self._pending[pending.id] = pending

    def take(self, confirmation_id: str, *, user_id: str) -> PendingToolCall:
        """Remove and return the call ``user_id`` may answer."""
        with self._lock:
            self._expire(time.monotonic())
            pending = self._pending.get(confirmation_id)
            if pending is None or not user_id or pending.user_id != user_id:
                raise ConfirmationNotFound(confirmation_id)
            del self._pending[confirmation_id]
            return pending

    def resolve(
        self, pending: PendingToolCall, *, approved: bool, outcome: str
    ) -> None:
        if not pending.thread_id or not pending.user_id:
            return
        key = (pending.thread_id, pending.user_id)
        with self._lock:
            notes = self._resolved.setdefault(key, [])
            notes.append(Resolution(pending.tool, pending.summary, approved, outcome))
            del notes[:-_MAX_RESOLUTIONS_PER_THREAD]

    def take_resolutions(self, thread_id: str, *, user_id: str) -> list[Resolution]:
        """The answers given in ``thread_id`` since the last call, oldest first."""
        with self._lock:
            return self._resolved.pop((thread_id, user_id), [])


PENDING = PendingConfirmations()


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


def run_confirmation(
    confirmation_id: str,
    *,
    user_id: str,
    approve: bool,
    store: PendingConfirmations | None = None,
) -> dict[str, Any]:
    """Answer a pending call: run it (``approve``) as the turn that asked, or
    drop it. Raises ``ConfirmationNotFound`` when ``user_id`` has no such call."""
    store = store or PENDING
    pending = store.take(confirmation_id, user_id=user_id)
    if not approve:
        if pending.on_decline is not None:
            try:
                pending.context.copy().run(pending.on_decline)
            except Exception:
                logger.exception("declining %s failed", pending.tool)
        store.resolve(pending, approved=False, outcome="declined")
        return {"status": "declined", "id": pending.id, "summary": pending.summary}

    def _call() -> Any:
        # The turn's identity, never a turn's channel: what runs now is confirmed.
        agent_confirmation_channel.set(None)
        _granted.set(False)
        return pending.run()

    try:
        result = pending.context.copy().run(_call)
    except Exception:
        logger.exception("confirmed tool %s failed", pending.tool)
        store.resolve(pending, approved=True, outcome="failed")
        return {
            "status": "failed",
            "id": pending.id,
            "summary": pending.summary,
            "error": f"{pending.tool} failed. Check the server logs.",
        }
    status, line = _outcome(result)
    store.resolve(pending, approved=True, outcome=line)
    return {
        "status": status,
        "id": pending.id,
        "summary": pending.summary,
        "result": _jsonable(result),
    }


def resolutions_note(resolutions: Iterable[Resolution]) -> str:
    """A line per answer, for the next turn's message; '' for none."""
    lines = []
    for note in resolutions:
        if note.approved:
            lines.append(f"- approved and ran ({note.outcome}): {note.summary}")
        else:
            lines.append(f"- declined, not done: {note.summary}")
    if not lines:
        return ""
    return (
        "Actions you asked the user to confirm since your last answer:\n"
        + "\n".join(lines)
    )


def _url_key(url: str) -> str:
    parsed = urllib.parse.urlparse((url or "").strip())
    return urllib.parse.urlunparse(
        (
            (parsed.scheme or "").lower(),
            (parsed.netloc or "").lower(),
            parsed.path or "",
            "",
            parsed.query or "",
            "",
        )
    )


def urls_in(text: str) -> list[str]:
    return [m.rstrip(".,;:!?") for m in _URL_RE.findall(text or "")]


class TurnTrust:
    """What the user gave this turn: the URLs of their own message, and the
    search results the turn's searches returned."""

    def __init__(self, urls: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._urls: set[str] = set()
        self.add(urls)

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
    "confirmations_granted",
    "needs_confirmation",
    "request_confirmation",
    "resolutions_note",
    "run_confirmation",
    "trust_urls",
    "url_given_this_turn",
    "urls_in",
]
