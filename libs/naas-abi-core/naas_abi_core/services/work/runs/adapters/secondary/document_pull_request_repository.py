"""The pull request records of tasks, in the work service's documents.

`pull_requests/<task>`, in its task's project partition: one document per task, saved by CAS on the version it was
read at (0: create-only). `open` is indexed: the refresh reads the open ones of a project. The checks are nested values;
`repository` is the `source_control` id of the repository its pull request is in. Read by task or by project: never
every record of the platform. Shape 2: `repository`; a shape 1 record's host-based forge reads as no repository, and its
pull request as none the work service follows (`_no_repository`). Shape 3: `review_entered` and `reviewed`; a shape 2
record reads with the head it last pushed as the one reviewed (`_reviewed_as_pushed`). Shape 4: `reviewed_from`; a
shape 3 record reads with its `reviewed` as the head of the task's own branch too (`_reviewed_from_as_reviewed`).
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
    schema=4,
    upcasts={
        1: lambda data: _no_repository(data),
        2: lambda data: _reviewed_as_pushed(data),
        3: lambda data: _reviewed_from_as_reviewed(data),
    },
)


def _reviewed_from_as_reviewed(data: dict[str, Any]) -> dict[str, Any]:
    """A shape 3 record: the head that was reviewed is the head of the task's own branch, as it is for a pull request
    from that branch. For a task that lands on a new branch it may be the new branch's head instead: then its branch is
    not at it, and Done lands nothing until the task goes through the column that opens its pull request again."""
    return {**data, "reviewed_from": data.get("reviewed")}


def _reviewed_as_pushed(data: dict[str, Any]) -> dict[str, Any]:
    """A shape 2 record: the head it last pushed is the one Done merged then (`pushed`), so it is the head that was
    reviewed; a record with a pull request or such a head entered the column that opens it."""
    pushed = data.get("pushed")
    return {
        **data,
        "review_entered": data.get("number") is not None or pushed is not None,
        "reviewed": pushed,
    }


def _no_repository(data: dict[str, Any]) -> dict[str, Any]:
    """A shape 1 record: its forge was a host, so it names no repository of `source_control`, and its pull request is
    none the work service follows any more. Its number goes too, so no step reads, merges or closes it (a number with no
    repository says nothing of where it is); its reason keeps its link."""
    shaped = {key: value for key, value in data.items() if key != "forge"}
    shaped["repository"] = None
    if shaped.get("number") is None:
        return shaped
    link = f" ({shaped['url']})" if shaped.get("url") else ""
    return {
        **shaped,
        "number": None,
        "url": None,
        "state": None,
        "open": False,
        "head_commit": None,
        "mergeable": None,
        "checks": [],
        "pushed": None,
        "pushed_head": None,
        "failed": False,
        "reason": f"PR #{shaped['number']}{link} was opened before the project named its repository in source "
        "control: the work service doesn't follow it. The next push opens one in the project's repository.",
    }


def record_data(record: PullRequestRecord) -> dict[str, Value]:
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
        "repository": record.forge.repository if record.forge is not None else None,
        "read_at": record.read_at,
        "updated_at": record.updated_at,
        "conflict_head": record.conflict_head,
        "opened_base": record.opened_base,
        "moved_on_forge": record.moved_on_forge,
        "held_reason": record.held_reason,
        "held_failed": record.held_failed,
        "review_entered": record.review_entered,
        "reviewed": record.reviewed,
        "reviewed_from": record.reviewed_from,
    }


def record_of(stored: Stored) -> PullRequestRecord:
    data: dict[str, Any] = stored.data
    repository = data["repository"]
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
        forge=ForgeInfo(repository) if repository is not None else None,
        read_at=data["read_at"],
        updated_at=data["updated_at"],
        conflict_head=data["conflict_head"],
        opened_base=data["opened_base"],
        moved_on_forge=data["moved_on_forge"],
        held_reason=data["held_reason"],
        held_failed=data["held_failed"],
        review_entered=data["review_entered"],
        reviewed=data["reviewed"],
        reviewed_from=data["reviewed_from"],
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
