"""NATS client of ``agent_session``: ``AgentSessions`` on a remote serving
engine (``AgentSessionPrimaryAdapterNATS``).

A client engine's ``services.agent_session``. Each operation is one request
and reply (on a private ``nats_rpc.NatsRPCClient``), made for the current
call's user; the service's refusals come back as the same exceptions
(``raise_for_error``). Calls are never replayed: a timeout can hide a
completed operation. ``close(session_id)`` closes a session;
``close_connection()`` closes the client's NATS connection (the engine does it
at shutdown).

``stream`` follows a session over a ``follow`` transfer stream: stored events
after ``after_seq``, then live ones (``FollowStream``). The first ``open`` is
made in the call, so a refusal (``SessionNotFoundError``...) is raised there.
A thread of the stream then reads the frames into a bounded buffer: when the
reader is slow, the thread waits, and so does the server. When the stream ends
without its last frame (the serving engine drained, a transfer expired, the
connection dropped), it opens the follow again from the last ``seq`` it got,
and drops what it got already: no gap and no duplicate.

- A transfer that the engine ends (a drain) is opened again at once.
- A transfer that fails is opened again after a backoff (0.05 s, doubled, at
  most 2 s). The give-up timer starts at the first failure and is reset only
  by an event, or by a transfer that stayed up for ``reconnect_seconds``.
  After ``reconnect_seconds`` of failures: ``ServiceNotRunningError``.
- A refusal at an open, a frame or an event this client cannot read (an event
  kind it does not know), or a gap in the ``seq``: raised to the reader at once.
- Close the stream after use (a context manager). A stream that is dropped
  without ``close`` stops its thread when it is garbage collected.
"""

from __future__ import annotations

import builtins
import contextvars
import queue
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from typing import Any, Self

from google.protobuf.message import DecodeError
from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb
from nats.errors import NoRespondersError

from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import NatsRPCClient
from naas_abi_core.services.agent_session.adapters.agent_session_codec import (
    answer_to_pb,
    content_to_pb,
    decode_frame,
    pb_to_event,
    pb_to_session,
)
from naas_abi_core.services.agent_session.adapters.agent_session_nats_contract import (
    AUTH_HEADER,
    FOLLOW,
    RETRYABLE,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
    raise_for_error,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    AgentSessions,
    Answer,
    ServiceNotRunningError,
    Session,
    SessionEvent,
    SessionEventStream,
    SessionPage,
    SessionState,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)

# Events a follow holds for its reader; past it, the reading thread waits.
FOLLOW_BUFFER = 1000
FIRST_DELAY_SECONDS = 0.05
MAX_DELAY_SECONDS = 2.0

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
    """The wire: request and reply, and ``follow`` transfers."""

    def call(
        self,
        operation: str,
        request: Any,
        response_cls: Any,
        session_id: str | None,
    ) -> Any:
        request.context.CopyFrom(self._context())
        try:
            response = self._call(
                f"{SUBJECT_PREFIX}.{operation}", request, response_cls
            )
        except NoRespondersError:
            raise ServiceNotRunningError("No engine serves agent sessions") from None
        if response.HasField("error"):
            raise_for_error(response.error.code, response.error.message, session_id)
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
    ) -> Session:
        request = pb.StartRequest(
            workspace_id=workspace_id,
            profile_id=profile_id,
            prompt=content_to_pb(prompt) if prompt else [],
        )
        if title is not None:
            request.title = title
        response = self._rpc.call("start", request, pb.StartResponse, None)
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

    def resume(self, session_id: str) -> SessionState:
        request = pb.ResumeRequest(session_id=session_id)
        response = self._rpc.call("resume", request, pb.ResumeResponse, session_id)
        return SessionState(response.state)

    def close(self, session_id: str) -> Session:
        request = pb.CloseRequest(session_id=session_id)
        response = self._rpc.call("close", request, pb.CloseResponse, session_id)
        return pb_to_session(response.session)

    @staticmethod
    def _filter(
        workspace_id: str | None,
        state: SessionState | None,
        cursor: str | None,
        limit: int,
    ) -> pb.SessionFilter:
        message = pb.SessionFilter(limit=limit)
        if workspace_id is not None:
            message.workspace_id = workspace_id
        if state is not None:
            message.state = SessionState(state).value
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
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        request = pb.ListRequest(
            filter=self._filter(workspace_id, state, cursor, limit)
        )
        return self._page(self._rpc.call("list", request, pb.ListResponse, None))

    def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        request = pb.ListAllRequest(
            filter=self._filter(workspace_id, state, cursor, limit)
        )
        response = self._rpc.call("list_all", request, pb.ListAllResponse, None)
        return self._page(response)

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


class _Follower:
    """The reading thread of a ``FollowStream``. It holds no reference to its
    stream, so a stream dropped without ``close`` can be collected (its
    finalizer sets ``left``)."""

    def __init__(
        self,
        rpc: _AgentSessionRPC,
        session_id: str,
        after_seq: int,
        reconnect_seconds: float,
    ) -> None:
        self.rpc, self.session_id = rpc, session_id
        self.reconnect_seconds = reconnect_seconds
        self.last = after_seq  # the newest seq received
        self.items: queue.Queue[Any] = queue.Queue(maxsize=FOLLOW_BUFFER)
        self.left = threading.Event()
        self.failing_since: float | None = None
        self.delay = FIRST_DELAY_SECONDS

    def open(self) -> Opened:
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
                now = time.monotonic()
                if got or now - opened[2] >= self.reconnect_seconds:
                    self.failing_since, self.delay = None, FIRST_DELAY_SECONDS
                if failure is not None:
                    self.failed(failure, now)
                elif not got:
                    self.left.wait(FIRST_DELAY_SECONDS)  # ended with nothing
                opened = self.reopen()
        except _Left:
            return
        except BaseException as exc:  # noqa: BLE001 - the reader raises it
            try:
                self.put(exc)
            except _Left:
                return

    def read(self, opened: Opened) -> tuple[int | None, BaseException | None]:
        """Put the transfer's new events. ``(None, None)`` at the session's
        end; ``(n, None)`` when the transfer ended first (a drain) after ``n``
        events; ``(n, error)`` when it failed."""
        stream, frames, _ = opened
        got = 0
        try:
            for frame in frames:
                try:
                    events, end = decode_frame(frame)
                except (ValueError, DecodeError) as exc:
                    raise FollowUnreadableError(
                        f"An unreadable follow frame: {exc}"
                    ) from exc
                for event in events:
                    if event.seq <= self.last:
                        continue  # got already, before a reopen
                    if event.seq != self.last + 1:
                        raise FollowUnreadableError(
                            f"The follow skipped to seq {event.seq}"
                        )
                    self.put(event)
                    self.last = event.seq
                    got += 1
                if end:
                    return None, None
            if self.left.is_set():
                raise _Left()
            return got, None
        except (FollowUnreadableError, _Left):
            raise
        except Exception as exc:  # noqa: BLE001 - open it again from the last seq
            logger.debug(
                f"agent_session follow of {self.session_id} failed "
                f"({type(exc).__name__}); opening it again"
            )
            return got, exc
        finally:
            try:
                stream.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001 - idle expiry releases it
                logger.debug(f"Closing a follow failed: {type(exc).__name__}")

    def failed(self, failure: BaseException, now: float) -> None:
        """Count a failure; give up after ``reconnect_seconds``, else back off."""
        self.failing_since = self.failing_since or now
        if now - self.failing_since >= self.reconnect_seconds:
            raise ServiceNotRunningError("No engine serves agent sessions") from failure
        if self.left.wait(self.delay):
            raise _Left()
        self.delay = min(self.delay * 2, MAX_DELAY_SECONDS)

    def reopen(self) -> Opened:
        """Open the follow again after the last seq."""
        while True:
            if self.left.is_set():
                raise _Left()
            try:
                return self.open()
            except Exception as exc:
                if _final(exc):
                    raise
                self.failed(exc, time.monotonic())


class FollowStream(SessionEventStream):
    """``SessionEventStream`` over ``follow`` transfers (see the module)."""

    def __init__(
        self,
        rpc: _AgentSessionRPC,
        session_id: str,
        after_seq: int,
        reconnect_seconds: float,
    ) -> None:
        follower = _Follower(rpc, session_id, after_seq, reconnect_seconds)
        opened = follower.open()  # in the call: its refusal is the caller's
        self._follower = follower
        self.ended = False
        # The thread runs as the caller (its user, container and trace).
        context = contextvars.copy_context()
        threading.Thread(
            target=context.run,
            args=(follower.run, opened),
            name="agent-session-follow",
            daemon=True,
        ).start()
        weakref.finalize(self, follower.left.set)

    @property
    def next_seq(self) -> int:
        return self._follower.last + 1

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        if self.ended:
            return None
        try:
            item = self._follower.items.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is _END:
            self.close()
            return None
        if isinstance(item, BaseException):
            self.close()
            raise item
        return item

    def close(self) -> None:
        self.ended = True
        self._follower.left.set()
