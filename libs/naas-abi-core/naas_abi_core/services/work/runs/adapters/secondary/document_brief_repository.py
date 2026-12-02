"""The join briefs of agent sessions, in the work service's documents: `run_briefs/<task>:<session>`, in the task's
project partition. Each agent session of a task keeps its latest brief; a save is a CAS on the version it was read at.
Read by task, or by project and status: never every brief of the platform."""

from __future__ import annotations

import dataclasses

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.runs.domain.models import (
    Brief,
    BriefStatus,
    RunChanged,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

BRIEFS = Collection(
    "run_briefs",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="status", type="string", indexed=True),
        FieldSpec(name="requested_at", type="datetime", indexed=True),
    ),
)


def _id(task_id: int, session_id: str) -> str:
    return f"{task_id}:{session_id}"


def _data(brief: Brief) -> dict[str, Value]:
    return {
        "task": brief.task_id,
        "session": brief.session_id,
        "status": brief.status.value,
        "requested_at": brief.requested_at,
        "sent_at": brief.sent_at,
        "error": brief.error,
    }


def _brief(stored: Stored) -> Brief:
    data = stored.data
    return Brief(
        data["task"],
        data["project"],
        data["session"],
        BriefStatus(data["status"]),
        data["requested_at"],
        data["sent_at"],
        data["error"],
        version=stored.version,
    )


def _ordered(found: list[Stored]) -> list[Brief]:
    briefs = [_brief(stored) for stored in found]
    return sorted(briefs, key=lambda b: (b.requested_at, b.task_id, b.session_id))


class DocumentBriefRepository:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def save(self, brief: Brief) -> Brief:
        try:
            version = await self._store.put(
                BRIEFS,
                _id(brief.task_id, brief.session_id),
                Partition.project(brief.project_id),
                _data(brief),
                if_version=brief.version or None,
            )
        except VersionConflict as conflict:
            raise RunChanged(
                "The brief was saved since it was read: read it again."
            ) from conflict
        return dataclasses.replace(brief, version=version)

    async def of_task(self, task_id: int) -> list[Brief]:
        return _ordered(await self._store.all(BRIEFS, [("task", "eq", task_id)]))

    async def waiting(self, project_id: int) -> list[Brief]:
        return await self._of_status(project_id, BriefStatus.WAITING)

    async def sending(self, project_id: int) -> list[Brief]:
        return await self._of_status(project_id, BriefStatus.SENDING)

    async def _of_status(self, project_id: int, status: BriefStatus) -> list[Brief]:
        return _ordered(
            await self._store.all(
                BRIEFS,
                [("project", "eq", project_id), ("status", "eq", status.value)],
                order_by=("requested_at", "asc"),
            )
        )
