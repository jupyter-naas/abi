"""The links of tasks that come after other tasks, in the work service's documents.

`task_links/<task id>`, in the task's project partition: one document per task holding its own links (at most
`MAX_TASK_LINKS`), with `comes_after_ids` (the tasks it comes after) and `after_projects` (their projects) for the
reads the other way. Each change of a task's links is one CAS on its document. Across projects:

- marking the links to a task landed is a find, then a CAS on each document that holds one;
- cutting them is a find, then a CAS (or a delete, for the last link) on each.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.board.domain.models import (
    MAX_TASK_LINKS,
    AfterKind,
    InvalidTask,
    TaskLink,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

LINKS = Collection(
    "task_links",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="comes_after_ids", type="json"),
        FieldSpec(name="after_projects", type="json"),
    ),
)
CAS_ATTEMPTS = 10


def _link(task_id: int, data: dict[str, Any]) -> TaskLink:
    return TaskLink(
        task_id,
        data["other"],
        AfterKind(data["kind"]),
        data["created_at"],
        data["by"],
        data["landed_at"],
    )


def _data(link: TaskLink, other_project: int) -> dict[str, Value]:
    return {
        "other": link.other_id,
        "other_project": other_project,
        "kind": link.kind.value,
        "created_at": link.created_at,
        "by": link.by,
        "landed_at": link.landed_at,
    }


def _links(stored: Stored) -> list[TaskLink]:
    return [_link(stored.data["task"], data) for data in stored.data["links"]]


def _ordered(links: list[TaskLink]) -> list[TaskLink]:
    return sorted(links, key=lambda link: (link.task_id, link.other_id))


class DocumentTaskLinks:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def of_project(self, project_id: int) -> list[TaskLink]:
        found = await self._store.all(LINKS, [("project", "eq", project_id)])
        return _ordered([link for stored in found for link in _links(stored)])

    async def to_project(self, project_id: int) -> list[TaskLink]:
        found = await self._store.all(
            LINKS, [("after_projects", "contains", project_id)]
        )
        return _ordered(
            [
                _link(stored.data["task"], data)
                for stored in found
                for data in stored.data["links"]
                if data["other_project"] == project_id
            ]
        )

    async def of_task(self, task_id: int) -> list[TaskLink]:
        stored = await self._store.get(LINKS, str(task_id))
        return _ordered(_links(stored)) if stored is not None else []

    async def to_task(self, other_id: int) -> list[TaskLink]:
        found = await self._store.all(
            LINKS, [("comes_after_ids", "contains", other_id)]
        )
        return _ordered(
            [
                link
                for stored in found
                for link in _links(stored)
                if link.other_id == other_id
            ]
        )

    async def touching(self, task_id: int) -> list[TaskLink]:
        return _ordered([*await self.of_task(task_id), *await self.to_task(task_id)])

    async def put(
        self, link: TaskLink, project_id: int, other_project_id: int
    ) -> TaskLink:
        def change(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
            kept = [data for data in links if data["other"] != link.other_id]
            if len(kept) == len(links) and len(links) >= MAX_TASK_LINKS:
                raise InvalidTask(
                    f"#{link.task_id} comes after {MAX_TASK_LINKS} tasks already, the most a task does."
                )
            return [*kept, _data(link, other_project_id)]

        await self._change(link.task_id, change, project_id)
        return link

    async def remove(self, task_id: int, other_id: int) -> TaskLink | None:
        removed: list[TaskLink] = []

        def change(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
            removed[:] = [
                _link(task_id, data) for data in links if data["other"] == other_id
            ]
            return [data for data in links if data["other"] != other_id]

        await self._change(task_id, change)
        return removed[0] if removed else None

    async def mark_landed(self, other_id: int, at: datetime) -> list[TaskLink]:
        marked: list[TaskLink] = []
        for stored in await self._store.all(
            LINKS, [("comes_after_ids", "contains", other_id)]
        ):
            task_id = stored.data["task"]
            changed: list[TaskLink] = []

            def change(
                links: list[dict[str, Any]],
                task_id: int = task_id,
                changed: list[TaskLink] = changed,
            ) -> list[dict[str, Any]]:
                changed.clear()
                out = []
                for data in links:
                    if data["other"] == other_id and data["landed_at"] is None:
                        data = {**data, "landed_at": at}
                        changed.append(_link(task_id, data))
                    out.append(data)
                return out

            await self._change(task_id, change)
            marked += changed
        return _ordered(marked)

    async def cut(self, other_id: int) -> list[TaskLink]:
        cut: list[TaskLink] = []
        for stored in await self._store.all(
            LINKS, [("comes_after_ids", "contains", other_id)]
        ):
            task_id = stored.data["task"]
            gone: list[TaskLink] = []

            def change(
                links: list[dict[str, Any]],
                task_id: int = task_id,
                gone: list[TaskLink] = gone,
            ) -> list[dict[str, Any]]:
                gone[:] = [
                    _link(task_id, data) for data in links if data["other"] == other_id
                ]
                return [data for data in links if data["other"] != other_id]

            await self._change(task_id, change)
            cut += gone
        return _ordered(cut)

    async def delete_task(self, task_id: int) -> None:
        await self._store.delete(LINKS, str(task_id))

    async def _change(
        self,
        task_id: int,
        change: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
        project_id: int | None = None,
    ) -> None:
        """Changes a task's links by CAS on its document, reading it again on a conflict: a task with no link left has
        no document. `project_id` is needed for a task with no document yet."""
        for _ in range(CAS_ATTEMPTS):
            stored = await self._store.get(LINKS, str(task_id))
            links = (
                [dict(data) for data in stored.data["links"]]
                if stored is not None
                else []
            )
            changed = change(links)
            try:
                if not changed:
                    if stored is not None:
                        await self._store.delete(
                            LINKS, str(task_id), if_version=stored.version
                        )
                    return
                project = stored.data["project"] if stored is not None else project_id
                assert project is not None, "a task's first link needs its project"
                changed.sort(key=lambda data: data["other"])
                data: dict[str, Value] = {
                    "task": task_id,
                    "links": changed,  # type: ignore[dict-item]
                    "comes_after_ids": sorted({link["other"] for link in changed}),
                    "after_projects": sorted(
                        {link["other_project"] for link in changed}
                    ),
                }
                await self._store.put(
                    LINKS,
                    str(task_id),
                    Partition.project(project),
                    data,
                    if_version=stored.version if stored is not None else 0,
                )
                return
            except VersionConflict:
                continue
        raise InvalidTask(f"#{task_id}'s links kept changing: try again.")
