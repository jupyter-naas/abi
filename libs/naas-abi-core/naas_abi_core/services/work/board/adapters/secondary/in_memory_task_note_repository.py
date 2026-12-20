import itertools
from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.models import (
    LineComment,
    NoteKind,
    TaskNote,
)


class InMemoryTaskNoteRepository:
    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._notes: list[tuple[int, TaskNote]] = []  # with its project

    async def add(
        self,
        project_id: int,
        task_id: int,
        author: str,
        kind: NoteKind,
        body: str,
        now: datetime,
        from_task_id: int | None = None,
        comments: Sequence[LineComment] = (),
        by: Actor | None = None,
        key: str | None = None,
    ) -> TaskNote:
        note = TaskNote(
            next(self._ids),
            task_id,
            author,
            kind,
            body,
            now,
            from_task_id,
            tuple(comments),
            by,
            key,
        )
        self._notes.append((project_id, note))
        return note

    async def of_key(self, task_id: int, key: str) -> TaskNote | None:
        return next(
            (n for _, n in self._notes if n.task_id == task_id and n.key == key), None
        )

    async def of_task(self, task_id: int) -> list[TaskNote]:
        return [note for _, note in self._notes if note.task_id == task_id]

    async def of_project(self, project_id: int) -> list[TaskNote]:
        return [note for project, note in self._notes if project == project_id]

    async def delete_task(self, task_id: int) -> None:
        self._notes = [
            (project, note) for project, note in self._notes if note.task_id != task_id
        ]
