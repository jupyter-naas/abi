"""What each open thread last heard of each task it follows, in the work service's documents:
`coordinator_task_marks/<organisation>:<thread>:<task>`, in the partition of the task's project (the platform's when
it has none). Thread numbers are the organisation's own: the organisation in the id keeps two organisations apart."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    ORGANISATION,
    OrganisationDocuments,
    project_partition,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import TaskMark
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Stored,
    WorkStore,
)

MARKS = Collection(
    "coordinator_task_marks",
    None,
    (
        ORGANISATION,
        FieldSpec(name="thread", type="int", indexed=True),
        FieldSpec(name="task", type="int", indexed=True),
    ),
)


def _mark(stored: Stored) -> TaskMark:
    data: dict[str, Any] = stored.data
    return TaskMark(
        data["thread"],
        data["task"],
        data["stage"],
        data["landing"],
        utc(data["landing_at"]),
        data["held"],
        data["project_id"],
    )


class DocumentTaskMarks:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def all(self) -> list[TaskMark]:
        marks = [_mark(stored) for stored in await self._documents.all(MARKS)]
        return sorted(marks, key=lambda m: (m.thread_id, m.task_id))

    async def save(self, mark: TaskMark) -> None:
        await self._documents.put(
            MARKS,
            self._id(mark.thread_id, mark.task_id),
            project_partition(mark.project_id),
            {
                "thread": mark.thread_id,
                "task": mark.task_id,
                "stage": mark.stage,
                "landing": mark.landing,
                "landing_at": mark.landing_at,
                "held": mark.held,
                "project_id": mark.project_id,
            },
        )

    async def remove(self, keys: list[tuple[int, int]]) -> None:
        await self._documents.write(
            [Delete(MARKS, self._id(thread, task)) for thread, task in keys]
        )

    def _id(self, thread_id: int, task_id: int) -> str:
        return f"{self._documents.organisation}:{thread_id}:{task_id}"
