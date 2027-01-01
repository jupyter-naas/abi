"""The landings of tasks, in the work service's documents.

`task_landings/<task>`, in its task's project partition: one document per task, its latest landing, saved by CAS on
the version it was read at (0: create-only). Read by task or by project: never every landing of the platform.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.runs.domain.models import (
    LandingChanged,
    LandingStatus,
    TaskLanding,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

LANDINGS = Collection(
    "task_landings",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="status", type="string", indexed=True),
    ),
)


def landing_data(landing: TaskLanding) -> dict[str, Value]:
    return {
        "task": landing.task_id,
        "status": landing.status.value,
        "branch": landing.branch,
        "started_at": landing.started_at,
        "base": landing.base,
        "commit": landing.commit,
        "pushed_to": landing.pushed_to,
        "conflicts": list(landing.conflicts),
        "error": landing.error,
        "ended_at": landing.ended_at,
        "git_refused": landing.git_refused,
        "onto": landing.onto,
        "pull_request": landing.pull_request,
        "branch_note": landing.branch_note,
        "pull_number": landing.pull_number,
        "waiting": landing.waiting,
        "acting_for": landing.acting_for,
        "nothing": landing.nothing,
        "approved": landing.approved,
    }


def landing_of(stored: Stored) -> TaskLanding:
    data: dict[str, Any] = stored.data
    return TaskLanding(
        data["task"],
        data["project"],
        LandingStatus(data["status"]),
        data["branch"],
        data["started_at"],
        base=data["base"],
        commit=data["commit"],
        pushed_to=data["pushed_to"],
        conflicts=tuple(data["conflicts"]),
        error=data["error"],
        ended_at=data["ended_at"],
        git_refused=data["git_refused"],
        onto=data["onto"],
        pull_request=data["pull_request"],
        branch_note=data["branch_note"],
        pull_number=data["pull_number"],
        waiting=data["waiting"],
        acting_for=data.get("acting_for"),
        nothing=data.get("nothing"),
        approved=data.get("approved"),
        version=stored.version,
    )


class DocumentLandingRepository:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def save(self, landing: TaskLanding) -> TaskLanding:
        try:
            version = await self._store.put(
                LANDINGS,
                str(landing.task_id),
                Partition.project(landing.project_id),
                landing_data(landing),
                if_version=landing.version,
            )
        except VersionConflict as conflict:
            raise LandingChanged(
                f"The landing of task {landing.task_id} was saved since it was read."
            ) from conflict
        return dataclasses.replace(landing, version=version)

    async def get(self, task_id: int) -> TaskLanding | None:
        stored = await self._store.get(LANDINGS, str(task_id))
        return landing_of(stored) if stored is not None else None

    async def of_project(self, project_id: int) -> list[TaskLanding]:
        found = await self._store.all(LANDINGS, [("project", "eq", project_id)])
        return sorted(
            (landing_of(stored) for stored in found),
            key=lambda landing: landing.task_id,
        )

    async def delete(self, task_id: int) -> None:
        await self._store.delete(LANDINGS, str(task_id))
