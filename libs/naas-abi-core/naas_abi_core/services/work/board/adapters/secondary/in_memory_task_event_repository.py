import dataclasses
import itertools
from collections.abc import Collection, Sequence
from datetime import datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.models import EventKind, TaskEvent
from naas_abi_core.services.work.store.ops import stage_op


class InMemoryTaskEventRepository:
    """Events held in memory, in the order they were written. An event of a change is kept once per op, task version
    and place in its write, as the document adapter keeps it."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._events: list[TaskEvent] = []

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
            f"{next(self._ids):020}",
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
        self._events.append(event)
        return event

    async def add_many(self, events: Sequence[TaskEvent]) -> list[TaskEvent]:
        added = []
        for place, event in enumerate(events):
            if event.op is not None:
                key = (event.task_id, event.task_version, event.op, place)
                stored = next(
                    (e for e in self._events if _key(e, self._events) == key), None
                )
                if stored is not None:
                    added.append(stored)
                    continue
                event = dataclasses.replace(event, real=False)
            added.append(dataclasses.replace(event, id=f"{next(self._ids):020}"))
            self._events.append(added[-1])
        return added

    async def mark_real(self, task_id: int, entries: Sequence[str]) -> None:
        wanted = set(entries)
        self._events = [
            dataclasses.replace(event, real=True)
            if event.task_id == task_id
            and event.op is not None
            and stage_op(event.op, event.task_version) in wanted
            else event
            for event in self._events
        ]

    async def of_task(self, task_id: int) -> list[TaskEvent]:
        return [event for event in self._events if event.task_id == task_id]

    async def of_tasks(self, task_ids: Collection[int]) -> list[TaskEvent]:
        wanted = set(task_ids)
        return [event for event in self._events if event.task_id in wanted]

    async def of_op(self, task_id: int, op: str) -> list[TaskEvent]:
        return [
            event
            for event in self._events
            if event.task_id == task_id and event.op == op
        ]

    async def set_head(self, task_id: int, event_id: str, head: str) -> bool:
        for place, event in enumerate(self._events):
            if event.id == event_id and event.task_id == task_id:
                if event.head is not None:
                    return False
                self._events[place] = dataclasses.replace(event, head=head)
                return True
        return False

    async def unsettled(self, project_id: int) -> list[TaskEvent]:
        return [
            event
            for event in self._events
            if event.project_id == project_id and not event.real
        ]

    async def delete(self, task_id: int, event_ids: Sequence[str]) -> None:
        gone = set(event_ids)
        self._events = [
            event
            for event in self._events
            if not (event.task_id == task_id and event.id in gone)
        ]

    async def delete_task(self, task_id: int) -> None:
        self._events = [event for event in self._events if event.task_id != task_id]


def _key(
    event: TaskEvent, events: Sequence[TaskEvent]
) -> tuple[int, int, str | None, int]:
    """An event of a change by its task, task version, op and place among the events of that write."""
    same = [
        e
        for e in events
        if (e.task_id, e.task_version, e.op)
        == (event.task_id, event.task_version, event.op)
    ]
    return (
        event.task_id,
        event.task_version,
        event.op,
        next(i for i, e in enumerate(same) if e is event),
    )
