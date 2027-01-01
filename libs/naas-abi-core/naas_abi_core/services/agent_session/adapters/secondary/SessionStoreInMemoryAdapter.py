"""Sessions and events in this process's memory (tests, development)."""

from __future__ import annotations

import copy
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentsStop,
    Session,
    SessionEvent,
    SessionPage,
    SessionState,
    SessionStore,
    StoreConflict,
    StoredSessionNotFound,
)


class SessionStoreInMemoryAdapter(SessionStore):
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._events: dict[str, dict[int, SessionEvent]] = {}
        self._agents_stop = AgentsStop()
        self._lock = threading.Lock()

    def get_agents_stop(self) -> AgentsStop:
        with self._lock:
            return self._agents_stop

    def put_agents_stop(self, stop: AgentsStop) -> AgentsStop:
        with self._lock:
            if stop.version != self._agents_stop.version:
                raise StoreConflict("The stop of all agents is at another version")
            self._agents_stop = replace(stop, version=stop.version + 1)
            return self._agents_stop

    def create_session(self, session: Session) -> Session:
        with self._lock:
            if session.id in self._sessions:
                raise StoreConflict(f"Session {session.id} exists")
            stored = session.but(version=1)
            self._sessions[session.id] = stored
            return stored

    def put_session(self, session: Session) -> Session:
        with self._lock:
            current = self._sessions.get(session.id)
            if current is None or current.version != session.version:
                raise StoreConflict(f"Session {session.id} is at another version")
            stored = session.but(version=session.version + 1)
            self._sessions[session.id] = stored
            return stored

    def get_session(self, session_id: str) -> Session:
        with self._lock:
            try:
                return self._sessions[session_id]
            except KeyError:
                raise StoredSessionNotFound(session_id) from None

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
    ) -> SessionPage:
        with self._lock:
            found = [
                s
                for s in self._sessions.values()
                if (owner is None or s.owner == owner)
                and (workspace_id is None or s.workspace_id == workspace_id)
                and (state is None or s.state == state)
                and (repository is None or s.repository == repository)
                and (branch is None or s.branch == branch)
            ]
        found.sort(key=lambda s: (s.created_at, s.id), reverse=True)
        start = int(cursor) if cursor else 0
        page = found[start : start + limit]
        more = start + limit < len(found)
        return SessionPage(items=page, cursor=str(start + limit) if more else None)

    def sessions_in_states(self, states: frozenset[SessionState]) -> Iterator[Session]:
        with self._lock:
            found = [s for s in self._sessions.values() if s.state in states]
        yield from found

    def sessions_waiting(self, until: datetime) -> Iterator[Session]:
        with self._lock:
            found = [
                s
                for s in self._sessions.values()
                if s.usage_wait is not None and s.usage_wait.until <= until
            ]
        yield from found

    def append_event(self, event: SessionEvent) -> None:
        with self._lock:
            events = self._events.setdefault(event.session_id, {})
            if event.seq in events:
                raise StoreConflict(f"Event {event.seq} is stored already")
            if event.seq < 1 or (event.seq > 1 and event.seq - 1 not in events):
                raise StoreConflict(f"Event {event.seq} does not follow the newest")
            events[event.seq] = copy.deepcopy(event)

    def read_events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> list[SessionEvent]:
        with self._lock:
            events = self._events.get(session_id, {})
            seqs = sorted(seq for seq in events if seq > after_seq)[:limit]
            return [copy.deepcopy(events[seq]) for seq in seqs]

    def event_exists(self, session_id: str, seq: int) -> bool:
        with self._lock:
            return seq in self._events.get(session_id, {})
