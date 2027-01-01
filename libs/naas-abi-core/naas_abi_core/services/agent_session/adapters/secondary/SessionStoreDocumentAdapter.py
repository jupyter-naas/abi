"""Sessions and events in the Document Service.

Namespace ``naas_abi_core.services.agent_session``, used as the service
(``own_storage``): callers are authorized on ``agent_session``, not on its
storage.

- ``sessions``: one document per session, id ``<session id>``; written with
  ``if_version``.
- ``events``: one document per event, id ``<session id>#<seq, 20 digits>``,
  create-only. An event ``n > 1`` is written only when event ``n - 1`` is
  stored, so a session's events are numbered 1..n without a gap.
- ``switches``: one document, ``agents_stop``: the stop of all agents, written
  with ``if_version``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    event_from_data,
    event_id,
    event_to_data,
    session_from_data,
    session_to_data,
)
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
from naas_abi_core.services.document.DocumentPort import (
    MAX_PAGE_SIZE,
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    IndexSpec,
    Predicate,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

NAMESPACE = "naas_abi_core.services.agent_session"
SESSIONS = "sessions"
EVENTS = "events"
SWITCHES = "switches"
AGENTS_STOP = "agents_stop"


class SessionStoreDocumentAdapter(SessionStore):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to this adapter's namespace; the engine binds it
        through ``wire_services`` instead."""
        self._documents = documents
        self._ensured = False

    def wire_services(self, services: Any) -> None:
        self._documents = own_storage(services.document.for_namespace(NAMESPACE))
        self._ensured = False

    def _store(self) -> DocumentService:
        documents = self._documents
        if documents is None:
            raise RuntimeError(
                "The agent_session document store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(
                CollectionSpec(
                    name=SESSIONS,
                    fields=(
                        FieldSpec(name="owner", type="string", indexed=True),
                        FieldSpec(name="workspace_id", type="string", indexed=True),
                        FieldSpec(name="state", type="string", indexed=True),
                        FieldSpec(name="created_at", type="datetime", indexed=True),
                        # Set only while a session waits for a usage limit:
                        # the wait check's one key.
                        FieldSpec(name="wait_until", type="datetime", indexed=True),
                        # Null for a session with no repository.
                        FieldSpec(name="repository", type="string"),
                    ),
                    indexes=(
                        # One person's sessions of one repository, newest first; a
                        # branch filters them.
                        IndexSpec(
                            equal=("owner", "workspace_id", "repository"),
                            sort="created_at",
                        ),
                    ),
                )
            )
            documents.ensure_collection(
                CollectionSpec(
                    name=EVENTS,
                    fields=(
                        FieldSpec(name="session_id", type="string", indexed=True),
                        FieldSpec(name="seq", type="int", indexed=True),
                    ),
                )
            )
            documents.ensure_collection(CollectionSpec(name=SWITCHES, fields=()))
            self._ensured = True
        return documents

    # -- the stop of all agents ---------------------------------------------------

    def get_agents_stop(self) -> AgentsStop:
        try:
            document = self._store().get(SWITCHES, AGENTS_STOP)
        except DocumentNotFound:
            return AgentsStop()
        data: dict[str, Any] = document.data
        at = data.get("at")
        return AgentsStop(
            # Only a stored ``false`` allows agents: what is not one stops them.
            stopped=data.get("stopped") is not False,
            by=data.get("by"),
            at=datetime.fromisoformat(at) if at else None,
            reason=data.get("reason") or "",
            ended=int(data.get("ended") or 0),
            version=document.version,
        )

    def put_agents_stop(self, stop: AgentsStop) -> AgentsStop:
        try:
            stored = self._store().put(
                SWITCHES,
                AGENTS_STOP,
                {
                    "stopped": stop.stopped,
                    "by": stop.by,
                    "at": stop.at.isoformat() if stop.at else None,
                    "reason": stop.reason,
                    "ended": stop.ended,
                },
                if_version=stop.version,
            )
        except VersionConflict as exc:
            raise StoreConflict("The stop of all agents is at another version") from exc
        return replace(stop, version=stored.version)

    # -- sessions -----------------------------------------------------------------

    def create_session(self, session: Session) -> Session:
        try:
            stored = self._store().put(
                SESSIONS, session.id, session_to_data(session), if_version=0
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Session {session.id} exists") from exc
        return session.but(version=stored.version)

    def put_session(self, session: Session) -> Session:
        if session.version < 1:
            raise StoreConflict(f"Session {session.id} was never stored")
        try:
            stored = self._store().put(
                SESSIONS,
                session.id,
                session_to_data(session),
                if_version=session.version,
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Session {session.id} is at another version") from exc
        return session.but(version=stored.version)

    def get_session(self, session_id: str) -> Session:
        try:
            document = self._store().get(SESSIONS, session_id)
        except DocumentNotFound:
            raise StoredSessionNotFound(session_id) from None
        return session_from_data(document.data, document.version)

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
        where: list[Predicate] = []
        if owner is not None:
            where.append(("owner", "eq", owner))
        if workspace_id is not None:
            where.append(("workspace_id", "eq", workspace_id))
        if state is not None:
            where.append(("state", "eq", state.value))
        if repository is not None:
            where.append(("repository", "eq", repository))
        if branch is not None:
            where.append(("branch", "eq", branch))
        page = self._store().find(
            SESSIONS,
            where=where,
            order_by=("created_at", "desc"),
            limit=max(1, min(limit, MAX_PAGE_SIZE)),
            cursor=cursor,
        )
        return SessionPage(
            items=[session_from_data(d.data, d.version) for d in page.items],
            cursor=page.cursor,
        )

    def sessions_in_states(self, states: frozenset[SessionState]) -> Iterator[Session]:
        where: list[Predicate] = [("state", "in", sorted(s.value for s in states))]  # type: ignore[list-item]
        for document in self._store().iterate(SESSIONS, where=where):
            yield session_from_data(document.data, document.version)

    def sessions_waiting(self, until: datetime) -> Iterator[Session]:
        # ``wait_until`` alone: the few waiting sessions, by their own index.
        where: list[Predicate] = [("wait_until", "lte", until)]
        for document in self._store().iterate(SESSIONS, where=where):
            session = session_from_data(document.data, document.version)
            if session.usage_wait is not None:
                yield session

    # -- events -------------------------------------------------------------------

    def append_event(self, event: SessionEvent) -> None:
        documents = self._store()
        if event.seq < 1 or (
            event.seq > 1
            and not documents.exists(EVENTS, event_id(event.session_id, event.seq - 1))
        ):
            raise StoreConflict(f"Event {event.seq} does not follow the newest")
        try:
            documents.put(
                EVENTS,
                event_id(event.session_id, event.seq),
                event_to_data(event),
                if_version=0,
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Event {event.seq} is stored already") from exc

    def read_events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> list[SessionEvent]:
        page = self._store().find(
            EVENTS,
            where=[("session_id", "eq", session_id), ("seq", "gt", after_seq)],
            order_by=("seq", "asc"),
            limit=max(1, min(limit, MAX_PAGE_SIZE)),
        )
        return [event_from_data(d.data) for d in page.items]

    def event_exists(self, session_id: str, seq: int) -> bool:
        return self._store().exists(EVENTS, event_id(session_id, seq))
