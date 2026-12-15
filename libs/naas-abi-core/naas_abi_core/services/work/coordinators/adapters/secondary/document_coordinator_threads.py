"""Every coordinator's threads, in the work service's documents: `coordinator_threads/<organisation>:<n>`, numbered by
the organisation's counter `coordinator_threads`, in the coordinator's partition. A save replaces it. Since when it
follows each task (`followed`) is kept as JSON, with its times in ISO 8601."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec, Value
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    KEY,
    NUMBER,
    ORGANISATION,
    STATE,
    OrganisationDocuments,
    from_iso,
    iso,
    partition_of,
    person_of,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    CoordinatorThread,
    NewThread,
    Opener,
    ThreadStatus,
    key_of,
    key_text,
)
from naas_abi_core.services.work.store.documents import Collection, Stored, WorkStore

THREADS = Collection(
    "coordinator_threads",
    None,
    (
        ORGANISATION,
        KEY,
        NUMBER,
        STATE,
        FieldSpec(name="ended_at", type="datetime", indexed=True),
    ),
    person=person_of,
)
COUNTER = "coordinator_threads"


def _thread_data(thread: CoordinatorThread) -> dict[str, Value]:
    return {
        "number": thread.id,
        "key": key_text(thread.key),
        "state": thread.status.value,
        "title": thread.title,
        "opening": thread.opening,
        "opener": {
            "name": thread.opener.name,
            "principal_id": thread.opener.principal_id,
            "coordinator": thread.opener.coordinator,
        },
        "projects": list(thread.projects),
        "tasks": list(thread.tasks),
        "opened_at": thread.opened_at,
        "updated_at": thread.updated_at,
        "summary": thread.summary,
        "ended_at": thread.ended_at,
        "followed": [[task_id, iso(at)] for task_id, at in thread.followed],
    }


def _thread(stored: Stored) -> CoordinatorThread:
    data: dict[str, Any] = stored.data
    opener = data["opener"]
    return CoordinatorThread(
        data["number"],
        key_of(data["key"]),
        data["title"],
        data["opening"],
        Opener(opener["name"], opener["principal_id"], opener["coordinator"]),
        tuple(data["projects"]),
        tuple(data["tasks"]),
        ThreadStatus(data["state"]),
        utc(data["opened_at"]),  # type: ignore[arg-type]
        utc(data["updated_at"]),  # type: ignore[arg-type]
        data["summary"],
        utc(data["ended_at"]),
        tuple((task_id, from_iso(at)) for task_id, at in data["followed"]),
    )


class DocumentCoordinatorThreads:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def add(self, thread: NewThread) -> CoordinatorThread:
        number = await self._documents.next_number(COUNTER)
        kept = CoordinatorThread(
            number,
            thread.key,
            thread.title,
            thread.opening,
            thread.opener,
            thread.projects,
            thread.tasks,
            ThreadStatus.OPEN,
            utc(thread.at),  # type: ignore[arg-type]
            utc(thread.at),  # type: ignore[arg-type]
        )
        await self.save(kept)
        return kept

    async def get(self, thread_id: int) -> CoordinatorThread | None:
        stored = await self._documents.get(THREADS, self._documents.numbered(thread_id))
        return _thread(stored) if stored is not None else None

    async def of(self, key: CoordinatorKey) -> list[CoordinatorThread]:
        return await self._threads(("key", "eq", key_text(key)))

    async def opened(self) -> list[CoordinatorThread]:
        return await self._threads(("state", "eq", ThreadStatus.OPEN.value))

    async def unclosed(self) -> list[CoordinatorThread]:
        return await self._threads(("state", "ne", ThreadStatus.CLOSED.value))

    async def listed(self, ended: int) -> list[CoordinatorThread]:
        """Two reads: the open threads, and the ended ones, of which each coordinator's last `ended` are kept."""
        listed = await self.opened()
        by_key: dict[CoordinatorKey, list[CoordinatorThread]] = defaultdict(list)
        if ended > 0:
            for thread in await self._threads(("state", "ne", ThreadStatus.OPEN.value)):
                by_key[thread.key].append(thread)
        for threads in by_key.values():
            threads.sort(key=lambda t: (t.ended_at or t.updated_at, t.id), reverse=True)
            listed.extend(threads[:ended])
        return sorted(listed, key=lambda t: t.id)

    async def save(self, thread: CoordinatorThread) -> None:
        await self._documents.put(
            THREADS,
            self._documents.numbered(thread.id),
            partition_of(thread.key),
            _thread_data(thread),
        )

    async def _threads(self, *predicates: Any) -> list[CoordinatorThread]:
        return [
            _thread(stored)
            for stored in await self._documents.all(
                THREADS, *predicates, order_by=("number", "asc")
            )
        ]
