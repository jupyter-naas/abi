"""``agent_session``: ABI's one agent system. Every agent speaks ACP.

The service checks each operation with IAM (``iam_catalog.py``), reads from
its store, and hands the agent work to the runner (``AgentSessionRunner.py``),
which runs on the serving engine. See ``AGENTS.md``.
"""

from __future__ import annotations

import builtins
import queue
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from naas_abi_core.engine.call_context import ANONYMOUS_PRINCIPAL, call_subject
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    FINAL_STATES,
    AgentSessions,
    AgentTransport,
    Answer,
    CapacityError,
    Clock,
    EventKind,
    Ids,
    InvalidContentError,
    LivePublisher,
    ProfileResolver,
    RandomIds,
    Session,
    SessionClosedError,
    SessionEvent,
    SessionEventStream,
    SessionNotFoundError,
    SessionPage,
    SessionState,
    SessionStore,
    StoredSessionNotFound,
    SystemClock,
    WaitNotifier,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import (
    AcpRunner,
    RunnerSettings,
)
from naas_abi_core.services.agent_session.iam_catalog import CATALOG
from naas_abi_core.services.agent_session.MachinePorts import (
    MachineAccounts,
    MachineStore,
)
from naas_abi_core.services.agent_session.MachineService import MachineService
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionAnswered,
    AgentSessionCancelled,
    AgentSessionClosed,
    AgentSessionPrompted,
    AgentSessionStarted,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.ServiceBase import ServiceBase

if TYPE_CHECKING:
    from naas_abi_core.engine.IEngine import IEngine


def text_content(content: str | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A prompt's content blocks: text only in this version."""
    if isinstance(content, str):
        blocks: list[dict[str, Any]] = [{"type": "text", "text": content}]
    else:
        blocks = [dict(block) for block in content]
    if not blocks:
        raise InvalidContentError("A prompt has at least one content block")
    for block in blocks:
        if block.get("type", "text") != "text" or not isinstance(
            block.get("text"), str
        ):
            raise InvalidContentError("A prompt's content blocks are text blocks")
        block["type"] = "text"
    return blocks


class EventStream(SessionEventStream):
    """A session's events after ``after_seq``: stored, then live, with no gap
    and no duplicate.

    It subscribes first, reads the store, then takes live events in ``seq``
    order. A live event past the next ``seq`` (a lost message) makes it read
    the store again; so does ``poll_seconds`` with no live event (a lost last
    message). It ends after the ``status`` event of ``closed`` or ``failed``,
    and at once when the store has nothing more for a session that is closed or
    failed (a stream that starts after its last event).
    """

    PAGE = 500

    def __init__(
        self,
        store: SessionStore,
        publisher: LivePublisher,
        session_id: str,
        after_seq: int,
        poll_seconds: float,
    ) -> None:
        self._store, self._session_id = store, session_id
        self._session_ended = lambda: (
            store.get_session(session_id).state in FINAL_STATES
        )
        self._poll = max(0.05, poll_seconds)
        self._live: queue.SimpleQueue[SessionEvent] = queue.SimpleQueue()
        self._subscription = publisher.subscribe(session_id, self._live.put)
        self._next = max(0, after_seq) + 1
        self._backlog: deque[SessionEvent] = deque()
        self._read_store = True
        self._polled = time.monotonic()  # the last store read or live event
        self._final = False
        self.ended = False

    @property
    def next_seq(self) -> int:
        return self._next

    def _fill(self) -> None:
        self._read_store = False
        self._backlog.extend(
            self._store.read_events(
                self._session_id, after_seq=self._next - 1, limit=self.PAGE
            )
        )
        # After the read: a slow store never makes the next poll due at once.
        self._polled = time.monotonic()
        if len(self._backlog) >= self.PAGE:
            self._read_store = True  # more after this page

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        """The next event; None after ``timeout`` seconds, or at the end."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.ended:
            while self._backlog:
                event = self._backlog.popleft()
                if event.seq != self._next:
                    continue  # sent already, or past a gap (read again below)
                self._next += 1
                if event.kind == EventKind.STATUS and event.data.get("state") in {
                    s.value for s in FINAL_STATES
                }:
                    self._final = True
                    self._read_store = True  # the next read ends it at once
                return event
            if self._read_store:
                self._fill()
                if self._backlog:
                    continue
                if self._final:
                    self.close()
                    return None
                if self._session_ended():
                    # Its last events were stored before its state moved: read
                    # them, then end after the final status.
                    self._fill()
                    if self._backlog:
                        continue
                    self.close()
                    return None
            # The caller's deadline first: a slow store never keeps a read past it.
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                return None
            # The store is read again once ``poll_seconds`` pass with no store
            # read and no live event, however short the caller's timeouts are.
            quiet = now - self._polled
            if quiet >= self._poll:
                self._read_store = True  # the store is the truth
                continue
            wait = self._poll - quiet
            if deadline is not None:
                wait = min(wait, deadline - now)
            try:
                live = self._live.get(timeout=wait)
            except queue.Empty:
                continue
            if live.seq == self._next:
                self._polled = time.monotonic()  # not quiet
                self._backlog.append(live)
            elif live.seq > self._next:
                self._read_store = True  # a gap: the store has it
        return None

    def close(self) -> None:
        if not self.ended:
            self.ended = True
            self._subscription.close()


class AgentSessionService(ServiceBase, AgentSessions):
    """Start, prompt, answer, cancel, resume, close, list, get, events, stream;
    and ``machines``, the enrolled machines (``MachineService``).

    A session is personal: ``session/<owner>/<id>``, placed in the container of
    the start call. Only its owner acts on it. Reads follow IAM: the owner, and
    a platform admin (read only).
    """

    def __init__(
        self,
        *,
        store: SessionStore,
        transport: AgentTransport,
        publisher: LivePublisher,
        waits: WaitNotifier,
        profiles: ProfileResolver,
        clock: Clock | None = None,
        ids: Ids | None = None,
        settings: RunnerSettings | None = None,
        stream_poll_seconds: float = 15.0,
        machine_store: MachineStore | None = None,
        machine_accounts: MachineAccounts | None = None,
    ) -> None:
        super().__init__()
        self.store, self.publisher, self.profiles = store, publisher, profiles
        self.transport, self.waits = transport, waits
        self.clock = clock or SystemClock()
        self.ids = ids or RandomIds()
        self.stream_poll_seconds = stream_poll_seconds
        self.runner = AcpRunner(
            store=store,
            transport=transport,
            publisher=publisher,
            waits=waits,
            profiles=profiles,
            clock=self.clock,
            ids=self.ids,
            settings=settings,
        )
        self._guard = ServiceGuard.of(CATALOG, self)
        if machine_store is None:
            from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreInMemoryAdapter import (
                MachineStoreInMemoryAdapter,
            )

            machine_store = MachineStoreInMemoryAdapter()
        if machine_accounts is None:
            from naas_abi_core.services.agent_session.adapters.secondary.MachineAccountsIAMAdapter import (
                MachineAccountsIAMAdapter,
            )

            machine_accounts = MachineAccountsIAMAdapter()
        self.machines: MachineService = MachineService(
            store=machine_store,
            accounts=machine_accounts,
            guard=self._guard,
            emit=self._emit,
            clock=self.clock,
            new_id=lambda: self.ids.new("machine"),
        )

    def set_services(self, services: IEngine.Services) -> None:
        """Hand the engine's services to the adapters built on them (the
        document store, the bus), as the activity log does."""
        super().set_services(services)
        for adapter in (
            self.store,
            self.publisher,
            self.transport,
            self.waits,
            self.machines.store,
            self.machines.accounts,
        ):
            wire = getattr(adapter, "wire_services", None)
            if callable(wire):
                wire(services)

    # -- the runner (the serving engine) ------------------------------------------------

    def start_runner(self, instance_id: str) -> None:
        """This engine serves: run agents, and clean a crashed runner's sessions."""
        self.runner.start(instance_id)

    def stop_runner(self) -> None:
        """Before the lease goes: end running turns with ``interrupted``."""
        self.runner.stop()

    # -- who ----------------------------------------------------------------------

    @staticmethod
    def _principal() -> str:
        return call_subject() or ANONYMOUS_PRINCIPAL.id

    def _emit(self, event: object) -> None:
        if self.services_wired and self.services.events_available():
            self.services.events.emit(event)

    def _check(self, action: str, session_id: str) -> Session:
        try:
            session = self.store.get_session(session_id)
        except StoredSessionNotFound:
            raise SessionNotFoundError(session_id) from None
        self._guard.require(
            action,
            "session",
            [session.owner, session.id],
            not_found=lambda: SessionNotFoundError(session_id),
        )
        return session

    def _act(self, action: str, session_id: str) -> tuple[Session, str]:
        """A write: IAM, then only the owner (a platform admin reads only)."""
        session = self._check(action, session_id)
        principal = self._principal()
        if self._guard.enforcing and principal != session.owner:
            raise PermissionDeniedError(
                CATALOG.qualified(action),
                f"agent_session:session/{session.owner}/{session.id}",
                message="Only the owner of a session acts on it",
            )
        return session, principal

    # -- operations ----------------------------------------------------------------

    def start(
        self,
        *,
        workspace_id: str,
        profile_id: str,
        title: str | None = None,
        prompt: str | list[dict[str, Any]] | None = None,
    ) -> Session:
        """Write the session (``starting``) and return at once; the agent starts
        in the background, then takes the first prompt if given."""
        principal = self._principal()
        self._guard.create(
            "StartSession",
            "session",
            [principal, "-"],
            not_found=lambda: SessionNotFoundError("-"),
        )
        content = text_content(prompt) if prompt else None
        self.profiles.resolve(profile_id, workspace_id)  # PROFILE_NOT_FOUND
        runner = self.runner
        runner._require_loop()
        if runner.live_count() >= runner.settings.max_live_agents:
            raise CapacityError(
                f"This engine runs {runner.settings.max_live_agents} live agents already"
            )
        now = self.clock.now()
        iam = self._guard.iam
        container = iam.call_container() if iam is not None else None
        session = self.store.create_session(
            Session(
                id=self.ids.new("session"),
                owner=principal,
                workspace_id=workspace_id,
                container=container,
                profile_id=profile_id,
                title=title or "",
                state=SessionState.STARTING,
                created_at=now,
                updated_at=now,
                last_activity_at=now,
                runner=runner.instance_id,
            )
        )
        self._guard.place_new("session", [principal, session.id], action="StartSession")
        try:
            runner.start_session(session, content)
        except CapacityError:
            self.store.put_session(session.but(state=SessionState.FAILED, runner=None))
            raise
        self._emit(
            AgentSessionStarted(
                user=principal,
                session_id=session.id,
                workspace_id=workspace_id,
                profile_id=profile_id,
            )
        )
        return session

    def prompt(self, session_id: str, content: str | list[dict[str, Any]]) -> str:
        """Start a turn; its id at once. On ``stopped``, the agent resumes first."""
        session, principal = self._act("Prompt", session_id)
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session_id} is {session.state.value}")
        turn_id = self.runner.prompt(session, text_content(content))
        self._emit(
            AgentSessionPrompted(user=principal, session_id=session_id, turn_id=turn_id)
        )
        return turn_id

    def answer(self, session_id: str, request_id: str, answer: Answer) -> None:
        """Answer an open permission (an option id) or question (accept with
        content, decline, cancel)."""
        session, principal = self._act("Answer", session_id)
        kind = self.runner.answer(session.id, request_id, answer, principal)
        self._emit(
            AgentSessionAnswered(
                user=principal,
                session_id=session_id,
                request_id=request_id,
                request_kind=kind.value,
            )
        )

    def cancel(self, session_id: str) -> bool:
        """Cancel the running turn (its open permissions answer ``cancelled``);
        False when no turn runs. A process that does not run the runner gives
        ``UNAVAILABLE``, as ``prompt`` does. The audit event is emitted only
        when a turn was cancelled."""
        session, principal = self._act("Cancel", session_id)
        self.runner._require_loop()  # UNAVAILABLE
        cancelled = self.runner.cancel(session.id, principal)
        if cancelled:
            self._emit(AgentSessionCancelled(user=principal, session_id=session_id))
        return cancelled

    def resume(self, session_id: str) -> SessionState:
        """On ``stopped``: start the agent and load its session again."""
        session, _ = self._act("Resume", session_id)
        return self.runner.resume(session)

    def close(self, session_id: str) -> Session:
        """Stop the agent, close the waits, state ``closed``. Can be done again."""
        session, principal = self._act("CloseSession", session_id)
        if session.state in FINAL_STATES:
            return session
        closed = self.runner.close(session, principal)
        self._emit(AgentSessionClosed(user=principal, session_id=session_id))
        return closed

    def list(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        """The caller's own sessions, newest first."""
        page = self.store.list_sessions(
            owner=self._principal(),
            workspace_id=workspace_id,
            state=state,
            cursor=cursor,
            limit=limit,
        )
        return SessionPage(
            items=self._guard.filter(
                "ListSessions", "session", page.items, lambda s: [s.owner, s.id]
            ),
            cursor=page.cursor,
        )

    def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        """Every user's sessions (platform admin), newest first."""
        page = self.store.list_sessions(
            workspace_id=workspace_id, state=state, cursor=cursor, limit=limit
        )
        return SessionPage(
            items=self._guard.filter(
                "ListAllSessions", "session", page.items, lambda s: [s.owner, s.id]
            ),
            cursor=page.cursor,
        )

    def get(self, session_id: str) -> Session:
        return self._check("GetSession", session_id)

    def events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> builtins.list[SessionEvent]:
        """A page of stored events, in ``seq`` order."""
        self._check("ReadEvents", session_id)
        return self.store.read_events(session_id, after_seq=after_seq, limit=limit)

    def stream(self, session_id: str, *, after_seq: int = 0) -> EventStream:
        """Stored events after ``after_seq``, then live ones (close it after use)."""
        self._check("ReadEvents", session_id)
        return EventStream(
            self.store, self.publisher, session_id, after_seq, self.stream_poll_seconds
        )
