"""Coordinators' agent sessions, in the work service's documents: `coordinator_sessions/<chat>`, one per coordinator's
main chat (`project:3`) and one per thread (`project:3:thread:7`), in the coordinator's partition. A save replaces
it."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    KEY,
    ORGANISATION,
    THREAD,
    OrganisationDocuments,
    chat_id,
    partition_of,
    person_of,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    CoordinatorSession,
    key_of,
    key_text,
)
from naas_abi_core.services.work.store.documents import Collection, Stored, WorkStore

SESSIONS = Collection(
    "coordinator_sessions", None, (ORGANISATION, KEY, THREAD), person=person_of
)


def _session(stored: Stored) -> CoordinatorSession:
    data: dict[str, Any] = stored.data
    return CoordinatorSession(
        key_of(data["key"]),
        data["provider"],
        data["model"],
        data["effort"],
        session_id=data["session_id"],
        live=data["live"],
        run_id=data["run_id"],
        launching=data["launching"],
        label=data["label"],
        thread_id=data["thread"],
        resume=data["resume"],
        owed=bool(data.get("owed")),
        cut=bool(data.get("cut")),
    )


class DocumentCoordinatorSessions:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def get(
        self, key: CoordinatorKey, thread: int | None = None
    ) -> CoordinatorSession | None:
        stored = await self._documents.get(SESSIONS, chat_id(key, thread))
        return _session(stored) if stored is not None else None

    async def all(self) -> list[CoordinatorSession]:
        sessions = [_session(s) for s in await self._documents.all(SESSIONS)]
        return sorted(sessions, key=lambda s: (s.key.order, s.thread_id or 0))

    async def save(self, session: CoordinatorSession) -> None:
        await self._documents.put(
            SESSIONS,
            chat_id(session.key, session.thread_id),
            partition_of(session.key),
            {
                "key": key_text(session.key),
                "thread": session.thread_id,
                "provider": session.provider,
                "model": session.model,
                "effort": session.effort,
                "session_id": session.session_id,
                "live": session.live,
                "run_id": session.run_id,
                "launching": session.launching,
                "label": session.label,
                "resume": session.resume,
                "owed": session.owed,
                "cut": session.cut,
            },
        )
