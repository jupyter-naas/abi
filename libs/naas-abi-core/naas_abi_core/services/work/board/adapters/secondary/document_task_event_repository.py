"""Each task's history, in the work service's documents.

`task_events`, in the task's project partition. An event recorded on its own has the id `<task>:<seq>`, and is real at
once. An event written with a change of its task (the stage-change protocol, `store.ops`) has the id
`<task>:<task version>:<op>:e<place>` (`op_document_id`), written create-only: a repeat of the same change at the same
version finds it and keeps it. It is marked real by CAS once its task is saved.

`seq` orders the events: the time of the first write in nanoseconds, then a count, so events written together keep
their order. The board applies the rule for readers (`TaskEvent`); the sweep rule is the board's (`sweep_history`).
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Collection as Sized
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    MAX_IN_VALUES,
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.actor import Actor, actor_of
from naas_abi_core.services.work.board.domain.models import EventKind, TaskEvent
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)
from naas_abi_core.services.work.store.ops import op_document_id, stage_op_parts

EVENTS = Collection(
    "task_events",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="op", type="string", indexed=True),
        FieldSpec(name="real", type="bool", indexed=True),
        FieldSpec(name="at", type="datetime"),
        FieldSpec(name="seq", type="string"),
    ),
    schema=2,
    # Shape 2: the review round a move opened (`sent_back`, `head`, `note_id`).
    upcasts={
        1: lambda data: {**data, "sent_back": False, "head": None, "note_id": None}
    },
)
HEAD_ATTEMPTS = 10
MARK_ATTEMPTS = 10

_last = 0
_count = itertools.count()
_seq_lock = threading.Lock()


def _seq() -> str:
    """A string that sorts after every one this process made before: nanoseconds, then a count."""
    global _last
    with _seq_lock:
        _last = max(_last + 1, time.time_ns())
        return f"{_last:020d}{next(_count) % 1_000_000:06d}"


def event_data(event: TaskEvent, seq: str) -> dict[str, Value]:
    return {
        "task": event.task_id,
        "kind": event.kind.value,
        "author": event.author,
        "at": event.at,
        "by_id": event.by.id if event.by else None,
        "by_name": event.by.name if event.by else None,
        "source": event.source,
        "target": event.target,
        "field": event.field,
        "edit": event.edit,
        "sent_back": event.sent_back,
        "head": event.head,
        "note_id": event.note_id,
        "op": event.op,
        "task_version": event.task_version,
        "real": event.real,
        "seq": seq,
    }


def event_of(stored: Stored) -> TaskEvent:
    data: dict[str, Any] = stored.data
    by: Actor | None = actor_of(data["by_id"], data["by_name"])
    return TaskEvent(
        stored.id,
        data["task"],
        EventKind(data["kind"]),
        data["author"],
        data["at"],
        by,
        data["source"],
        data["target"],
        data["field"],
        data["edit"],
        data["sent_back"],
        data["head"],
        data["note_id"],
        project_id=data["project"],
        op=data["op"],
        task_version=data["task_version"],
        real=data["real"],
    )


class DocumentTaskEventRepository:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def add(
        self,
        project_id: int,
        task_id: int,
        kind: EventKind,
        author: str,
        at: datetime,
        by: Actor | None = None,
        source: str | None = None,
        target: str | None = None,
        field: str | None = None,
    ) -> TaskEvent:
        event = TaskEvent(
            "",
            task_id,
            kind,
            author,
            at,
            by,
            source,
            target,
            field,
            project_id=project_id,
        )
        [added] = await self.add_many([event])
        return added

    async def add_many(self, events: Sequence[TaskEvent]) -> list[TaskEvent]:
        added = []
        places: dict[tuple[int, int, str], int] = {}
        for event in events:
            seq = _seq()
            if event.op is None:
                document_id = f"{event.task_id}:{seq}"
                data = event_data(event, seq) | {"real": True}
                await self._store.put(
                    EVENTS,
                    document_id,
                    Partition.project(event.project_id),
                    data,
                    if_version=0,
                )
                added.append(event_of(await self._get(document_id)))
                continue
            key = (event.task_id, event.task_version, event.op)
            place = places[key] = places.get(key, -1) + 1
            document_id = op_document_id(
                event.task_id, event.task_version, event.op, f"e{place}"
            )
            data = event_data(event, seq) | {"real": False}
            try:
                await self._store.put(
                    EVENTS,
                    document_id,
                    Partition.project(event.project_id),
                    data,
                    if_version=0,
                )
            except VersionConflict:
                # Written by an earlier attempt of the same change: that one stands.
                stored = await self._get(document_id)
                if stored.data["op"] != event.op:
                    raise
            added.append(event_of(await self._get(document_id)))
        return added

    async def mark_real(self, task_id: int, entries: Sequence[str]) -> None:
        for entry in entries:
            op, version = stage_op_parts(entry)
            for stored in await self._store.all(
                EVENTS, [("task", "eq", task_id), ("op", "eq", op)]
            ):
                if stored.data["task_version"] == version and not stored.data["real"]:
                    await self._mark(stored)

    async def of_task(self, task_id: int) -> list[TaskEvent]:
        return _ordered(await self._store.all(EVENTS, [("task", "eq", task_id)]))

    async def of_tasks(self, task_ids: Sized[int]) -> list[TaskEvent]:
        wanted = sorted(set(task_ids))
        found: list[Stored] = []
        for start in range(0, len(wanted), MAX_IN_VALUES):
            chunk: list[Value] = list(wanted[start : start + MAX_IN_VALUES])
            found += await self._store.all(EVENTS, [("task", "in", chunk)])
        return _ordered(found)

    async def of_op(self, task_id: int, op: str) -> list[TaskEvent]:
        return _ordered(
            await self._store.all(EVENTS, [("task", "eq", task_id), ("op", "eq", op)])
        )

    async def set_head(self, task_id: int, event_id: str, head: str) -> bool:
        """By CAS on the version read, reading it again on a conflict (it was marked real meanwhile)."""
        for _ in range(HEAD_ATTEMPTS):
            stored = await self._store.get(EVENTS, event_id)
            if (
                stored is None
                or stored.data["task"] != task_id
                or stored.data["head"] is not None
            ):
                return False
            data = {k: v for k, v in stored.data.items() if k != "project"} | {
                "head": head
            }
            try:
                await self._store.put(
                    EVENTS,
                    stored.id,
                    Partition.project(stored.data["project"]),
                    data,
                    if_version=stored.version,
                )
                return True
            except VersionConflict:
                continue
        return False

    async def unsettled(self, project_id: int) -> list[TaskEvent]:
        return _ordered(
            await self._store.all(
                EVENTS, [("project", "eq", project_id), ("real", "eq", False)]
            )
        )

    async def delete(self, task_id: int, event_ids: Sequence[str]) -> None:
        for event_id in event_ids:
            stored = await self._store.get(EVENTS, event_id)
            if stored is not None and stored.data["task"] == task_id:
                await self._store.delete(EVENTS, event_id)

    async def delete_task(self, task_id: int) -> None:
        for stored in await self._store.all(EVENTS, [("task", "eq", task_id)]):
            await self._store.delete(EVENTS, stored.id)

    async def _get(self, document_id: str) -> Stored:
        stored = await self._store.get(EVENTS, document_id)
        assert stored is not None
        return stored

    async def _mark(self, stored: Stored | None) -> None:
        """Marks the event real by CAS on the version read, reading it again on a conflict: safe to repeat."""
        for _ in range(MARK_ATTEMPTS):
            if stored is None or stored.data["real"]:
                return
            data = {k: v for k, v in stored.data.items() if k != "project"} | {
                "real": True
            }
            try:
                await self._store.put(
                    EVENTS,
                    stored.id,
                    Partition.project(stored.data["project"]),
                    data,
                    if_version=stored.version,
                )
                return
            except VersionConflict:
                stored = await self._store.get(EVENTS, stored.id)


def _ordered(found: Sequence[Stored]) -> list[TaskEvent]:
    return [
        event_of(stored)
        for stored in sorted(found, key=lambda stored: (stored.data["seq"], stored.id))
    ]
