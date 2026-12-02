"""The pull request records of tasks, in the work service's documents.

`pull_requests/<task>`, in its task's project partition: one document per task, saved by CAS on the version it was
read at (0: create-only). `open` is indexed: the refresh reads the open ones of a project. The forge and the checks are
nested values. Read by task or by project: never every record of the platform.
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
    CheckState,
    ForgeInfo,
    PullCheck,
    PullRequestChanged,
    PullRequestRecord,
    PullState,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

PULL_REQUESTS = Collection(
    "pull_requests",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="open", type="bool", indexed=True),
    ),
)


def record_data(record: PullRequestRecord) -> dict[str, Value]:
    forge: Value = (
        None
        if record.forge is None
        else {
            "kind": record.forge.kind,
            "host": record.forge.host,
            "owner": record.forge.owner,
            "repo": record.forge.repo,
            "scheme": record.forge.scheme,
        }
    )
    checks: list[Value] = [
        {"name": check.name, "state": check.state.value, "link": check.link}
        for check in record.checks
    ]
    return {
        "task": record.task_id,
        "open": record.state is PullState.OPEN and record.number is not None,
        "number": record.number,
        "url": record.url,
        "state": record.state.value if record.state is not None else None,
        "head": record.head,
        "base": record.base,
        "head_commit": record.head_commit,
        "mergeable": record.mergeable,
        "checks": checks,
        "reason": record.reason,
        "failed": record.failed,
        "pushed": record.pushed,
        "pushed_head": record.pushed_head,
        "forge": forge,
        "read_at": record.read_at,
        "updated_at": record.updated_at,
        "conflict_head": record.conflict_head,
        "opened_base": record.opened_base,
        "moved_on_forge": record.moved_on_forge,
        "held_reason": record.held_reason,
        "held_failed": record.held_failed,
    }


def record_of(stored: Stored) -> PullRequestRecord:
    data: dict[str, Any] = stored.data
    forge = data["forge"]
    return PullRequestRecord(
        data["task"],
        data["project"],
        number=data["number"],
        url=data["url"],
        state=PullState(data["state"]) if data["state"] is not None else None,
        head=data["head"],
        base=data["base"],
        head_commit=data["head_commit"],
        mergeable=data["mergeable"],
        checks=tuple(
            PullCheck(check["name"], CheckState(check["state"]), check["link"])
            for check in data["checks"]
        ),
        reason=data["reason"],
        failed=data["failed"],
        pushed=data["pushed"],
        pushed_head=data["pushed_head"],
        forge=(
            ForgeInfo(
                forge["kind"],
                forge["host"],
                forge["owner"],
                forge["repo"],
                forge["scheme"],
            )
            if forge is not None
            else None
        ),
        read_at=data["read_at"],
        updated_at=data["updated_at"],
        conflict_head=data["conflict_head"],
        opened_base=data["opened_base"],
        moved_on_forge=data["moved_on_forge"],
        held_reason=data["held_reason"],
        held_failed=data["held_failed"],
        version=stored.version,
    )


class DocumentPullRequestRepository:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def save(self, record: PullRequestRecord) -> PullRequestRecord:
        try:
            version = await self._store.put(
                PULL_REQUESTS,
                str(record.task_id),
                Partition.project(record.project_id),
                record_data(record),
                if_version=record.version,
            )
        except VersionConflict as conflict:
            raise PullRequestChanged(
                f"The pull request record of task {record.task_id} was saved since it was read."
            ) from conflict
        return dataclasses.replace(record, version=version)

    async def get(self, task_id: int) -> PullRequestRecord | None:
        stored = await self._store.get(PULL_REQUESTS, str(task_id))
        return record_of(stored) if stored is not None else None

    async def of_project(self, project_id: int) -> list[PullRequestRecord]:
        return _by_task(
            await self._store.all(PULL_REQUESTS, [("project", "eq", project_id)])
        )

    async def open_of_project(self, project_id: int) -> list[PullRequestRecord]:
        return _by_task(
            await self._store.all(
                PULL_REQUESTS, [("project", "eq", project_id), ("open", "eq", True)]
            )
        )

    async def delete(self, task_id: int) -> None:
        await self._store.delete(PULL_REQUESTS, str(task_id))


def _by_task(found: list[Stored]) -> list[PullRequestRecord]:
    return sorted((record_of(stored) for stored in found), key=lambda r: r.task_id)
