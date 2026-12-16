"""The notes written on tasks, in the work service's documents.

- `task_notes`, id `<project>:<note id>`, in the task's project partition: the note with its comments on code lines,
  when it stays under `NOTE_BYTES`. Note ids count per project (counter `notes`), so they sort in the order the notes
  were written.
- `task_note_comments`, id `<note document id>:<place>`: the comments of a note that would be larger, one document
  each, written before the note (create-only). The note then says how many it has apart (`comments_apart`), and a
  reader ignores comments without their note.

Deleting a task's notes deletes each note, then its comments.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec, Value
from naas_abi_core.services.work.actor import Actor, actor_of
from naas_abi_core.services.work.board.domain.models import (
    CommentSide,
    LineComment,
    NoteKind,
    TaskNote,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Put,
    Stored,
    WorkStore,
    Write,
)

NOTES = Collection(
    "task_notes",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="number", type="int"),
    ),
    schema=2,
    upcasts={
        1: lambda data: {**data, "key": None}
    },  # shape 2: the call's idempotency key
)
COMMENTS = Collection(
    "task_note_comments",
    "project",
    (FieldSpec(name="note", type="string", indexed=True),),
)
COUNTER = "notes"
# A document is at most 2 MB of UTF-8 JSON: a note keeps its comments while it stays well below.
NOTE_BYTES = 1_536 * 1024


def comment_data(comment: LineComment) -> dict[str, Value]:
    return {
        "path": comment.path,
        "side": comment.side.value,
        "line": comment.line,
        "end_line": comment.end_line,
        "commit": comment.commit,
        "text": comment.text,
        "body": comment.body,
    }


def comment_of(data: dict[str, Any]) -> LineComment:
    return LineComment(
        data["path"],
        CommentSide(data["side"]),
        data["line"],
        data["end_line"],
        data["commit"],
        data["text"],
        data["body"],
    )


def size(data: dict[str, Value]) -> int:
    """The size of the document as UTF-8 JSON, about as the document port counts it."""
    return len(json.dumps(data, default=str, ensure_ascii=False).encode())


class DocumentTaskNoteRepository:
    def __init__(self, store: WorkStore, note_bytes: int = NOTE_BYTES) -> None:
        """`note_bytes`: the size above which a note's comments are documents of their own."""
        self._store = store
        self._note_bytes = note_bytes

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
        partition = Partition.project(project_id)
        number = await self._store.next_number(partition, COUNTER)
        note_id = f"{project_id}:{number}"
        data: dict[str, Value] = {
            "task": task_id,
            "number": number,
            "author": author,
            "kind": kind.value,
            "body": body,
            "created_at": now,
            "from_task_id": from_task_id,
            "by_id": by.id if by else None,
            "by_name": by.name if by else None,
            "comments": [comment_data(c) for c in comments],
            "comments_apart": 0,
            "key": key,
        }
        writes: list[Write] = []
        if size(data) > self._note_bytes:
            writes = [
                Put(
                    COMMENTS,
                    f"{note_id}:{place:04d}",
                    partition,
                    {
                        "note": note_id,
                        "task": task_id,
                        "place": place,
                        **comment_data(c),
                    },
                    if_version=0,
                )
                for place, c in enumerate(comments)
            ]
            data |= {"comments": [], "comments_apart": len(comments)}
        await self._store.write(
            [*writes, Put(NOTES, note_id, partition, data, if_version=0)]
        )
        return TaskNote(
            number,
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

    async def of_key(self, task_id: int, key: str) -> TaskNote | None:
        """Among the task's notes: a task has few, and a key is looked for once per call that carries one."""
        found = [
            note
            for note in await self._store.all(NOTES, [("task", "eq", task_id)])
            if note.data["key"] == key
        ]
        notes = await self._notes(found)
        return notes[0] if notes else None

    async def of_task(self, task_id: int) -> list[TaskNote]:
        return await self._notes(
            await self._store.all(NOTES, [("task", "eq", task_id)])
        )

    async def of_project(self, project_id: int) -> list[TaskNote]:
        return await self._notes(
            await self._store.all(NOTES, [("project", "eq", project_id)])
        )

    async def delete_task(self, task_id: int) -> None:
        for note in await self._store.all(NOTES, [("task", "eq", task_id)]):
            apart = await self._apart(note) if note.data["comments_apart"] else []
            await self._store.write(
                [
                    Delete(NOTES, note.id, note.partition),
                    *(Delete(COMMENTS, c.id, c.partition) for c in apart),
                ]
            )

    async def _notes(self, found: Sequence[Stored]) -> list[TaskNote]:
        notes = []
        for note in sorted(found, key=lambda note: note.data["number"]):
            data = note.data
            comments = [comment_of(c) for c in data["comments"]]
            if data["comments_apart"]:
                comments = [comment_of(c.data) for c in await self._apart(note)]
            notes.append(
                TaskNote(
                    data["number"],
                    data["task"],
                    data["author"],
                    NoteKind(data["kind"]),
                    data["body"],
                    data["created_at"],
                    data["from_task_id"],
                    tuple(comments),
                    actor_of(data["by_id"], data["by_name"]),
                    data["key"],
                )
            )
        return notes

    async def _apart(self, note: Stored) -> list[Stored]:
        found = await self._store.all(COMMENTS, [("note", "eq", note.id)])
        return sorted(found, key=lambda comment: comment.data["place"])
