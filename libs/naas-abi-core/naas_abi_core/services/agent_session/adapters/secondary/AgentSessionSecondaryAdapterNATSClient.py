"""NATS client of ``agent_session``: ``AgentSessions`` on a remote serving
engine (``AgentSessionPrimaryAdapterNATS``).

A client engine's ``services.agent_session``. Each operation is one request
and reply (``nats_rpc.NatsRPCClient``), made for the current call's user; the
service's refusals come back as the same exceptions (``raise_for_error``).
Calls are never replayed: a timeout can hide a completed operation.

``stream`` follows a session over a ``follow`` transfer stream: stored events
after ``after_seq``, then live ones. The first ``open`` is made in the call, so
a refusal (``SessionNotFoundError``...) is raised there. A thread of the stream
then reads the frames. When the stream ends without its last frame (the
serving engine drained, a transfer expired, the connection dropped), it opens
the follow again from the last ``seq`` it got, and drops what it got already:
no gap and no duplicate. It gives up after ``reconnect_seconds`` with no
engine to answer (``ServiceNotRunningError``).
"""

from __future__ import annotations

import builtins
import contextvars
import queue
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from typing import Any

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

_END = object()


def _final(exc: BaseException) -> bool:
    """A refusal that opening the follow again would only repeat."""
    if isinstance(exc, (ResourceNotFoundError, PermissionDeniedError)):
        return True
    return isinstance(exc, AgentSessionError) and exc.code not in RETRYABLE


class AgentSessionSecondaryAdapterNATSClient(NatsRPCClient, AgentSessions):
    """Calls a remote ``AgentSessionPrimaryAdapterNATS`` over NATS."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
        *,
        reconnect_seconds: float = 60.0,
    ) -> None:
        super().__init__(
            nats_url, credentials, timeout_seconds, auth_header=AUTH_HEADER
        )
        self.reconnect_seconds = reconnect_seconds

    def _rpc(self, operation: str, request: Any, response_cls: Any, session_id=""):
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
        response = self._rpc("start", request, pb.StartResponse, "-")
        return pb_to_session(response.session)

    def prompt(
        self, session_id: str, content: str | builtins.list[dict[str, Any]]
    ) -> str:
        request = pb.PromptRequest(
            session_id=session_id, content=content_to_pb(content)
        )
        return self._rpc("prompt", request, pb.PromptResponse, session_id).turn_id

    def answer(self, session_id: str, request_id: str, answer: Answer) -> None:
        request = answer_to_pb(
            answer, pb.AnswerRequest(session_id=session_id, request_id=request_id)
        )
        self._rpc("answer", request, pb.AnswerResponse, session_id)

    def cancel(self, session_id: str) -> bool:
        request = pb.CancelRequest(session_id=session_id)
        return self._rpc("cancel", request, pb.CancelResponse, session_id).cancelled

    def resume(self, session_id: str) -> SessionState:
        request = pb.ResumeRequest(session_id=session_id)
        response = self._rpc("resume", request, pb.ResumeResponse, session_id)
        return SessionState(response.state)

    def close(self, session_id: str | None = None) -> Session:  # type: ignore[override]
        """Close a session. Without a session id: close this client's
        connection (``NatsRPCClient.close``), as the engine does at shutdown."""
        if session_id is None:
            super().close()
            return None  # type: ignore[return-value]
        request = pb.CloseRequest(session_id=session_id)
        response = self._rpc("close", request, pb.CloseResponse, session_id)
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
        return self._page(self._rpc("list", request, pb.ListResponse))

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
        return self._page(self._rpc("list_all", request, pb.ListAllResponse))

    def get(self, session_id: str) -> Session:
        response = self._rpc(
            "get", pb.GetRequest(session_id=session_id), pb.GetResponse, session_id
        )
        return pb_to_session(response.session)

    def events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> builtins.list[SessionEvent]:
        request = pb.EventsRequest(
            session_id=session_id, after_seq=after_seq, limit=limit
        )
        response = self._rpc("events", request, pb.EventsResponse, session_id)
        return [pb_to_event(e) for e in response.events]

    def stream(self, session_id: str, *, after_seq: int = 0) -> SessionEventStream:
        return FollowStream(self, session_id, max(0, after_seq))

    # -- follow ------------------------------------------------------------------------

    def _open_follow(
        self, session_id: str, after_seq: int, stop: Callable[[], bool]
    ) -> tuple[AbstractContextManager, Iterator[bytes]]:
        """One ``follow`` transfer, opened and started: its context (leaving it
        closes the transfer) and its frames. Refusals raise here."""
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
        return stream, frames


class FollowStream(SessionEventStream):
    """``SessionEventStream`` over ``follow`` transfers (see the module)."""

    def __init__(
        self,
        client: AgentSessionSecondaryAdapterNATSClient,
        session_id: str,
        after_seq: int,
    ) -> None:
        self._client, self._session_id = client, session_id
        self._last = after_seq  # the newest seq received
        self._items: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._left = threading.Event()
        self.ended = False
        # The first open in the call: its refusal is the caller's.
        opened = client._open_follow(session_id, after_seq, self._left.is_set)
        # The thread runs as the caller (its user, container and trace).
        context = contextvars.copy_context()
        self._thread = threading.Thread(
            target=context.run,
            args=(self._run, opened),
            name="agent-session-follow",
            daemon=True,
        )
        self._thread.start()

    @property
    def next_seq(self) -> int:
        return self._last + 1

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        if self.ended:
            return None
        try:
            item = self._items.get(timeout=timeout)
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
        self._left.set()

    # -- the reading thread ------------------------------------------------------------

    def _run(self, opened: tuple[AbstractContextManager, Iterator[bytes]]) -> None:
        try:
            while True:
                if self._read(*opened):
                    self._items.put(_END)
                    return
                if self._left.is_set():
                    return
                opened = self._reopen()
        except BaseException as exc:  # noqa: BLE001 - the reader raises it
            self._items.put(exc)

    def _read(self, stream: AbstractContextManager, frames: Iterator[bytes]) -> bool:
        """Put the frames' new events; True at the session's end, False when
        the transfer ended first (drained, expired, dropped) or the reader left."""
        try:
            for frame in frames:
                events, end = decode_frame(frame)
                for event in events:
                    if event.seq <= self._last:
                        continue  # got already, before a reopen
                    if event.seq != self._last + 1:
                        raise RuntimeError(f"Follow skipped to seq {event.seq}")
                    self._last = event.seq
                    self._items.put(event)
                if end:
                    return True
            return False
        except Exception as exc:  # noqa: BLE001 - open it again from the last seq
            logger.debug(
                f"agent_session follow of {self._session_id} stopped "
                f"({type(exc).__name__}); opening it again"
            )
            return False
        finally:
            try:
                stream.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001 - idle expiry releases it
                logger.debug(f"Closing a follow failed: {type(exc).__name__}")

    def _reopen(self) -> tuple[AbstractContextManager, Iterator[bytes]]:
        """Open the follow again after the last seq; wait while no engine
        answers, for up to ``reconnect_seconds``."""
        give_up = time.monotonic() + self._client.reconnect_seconds
        delay = 0.05
        while True:
            if self._left.is_set():
                raise ServiceNotRunningError("The follow was closed")
            try:
                return self._client._open_follow(
                    self._session_id, self._last, self._left.is_set
                )
            except Exception as exc:
                if _final(exc):
                    raise
                if time.monotonic() >= give_up:
                    raise ServiceNotRunningError(
                        "No engine serves agent sessions"
                    ) from exc
            self._left.wait(delay)
            delay = min(delay * 2, 2.0)
