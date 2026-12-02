import dataclasses
from collections.abc import Iterable
from datetime import UTC, datetime

from naas_abi_core.services.work.waits.domain.models import (
    Hand,
    History,
    On,
    TaskPlace,
    Uptime,
    Wait,
    WaitSpan,
    WorkSpan,
)


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _overlaps(
    start: datetime, end: datetime | None, since: datetime, until: datetime
) -> bool:
    return start < until and (end is None or end > since)


class InMemoryWaitHistory:
    def __init__(self) -> None:
        self._waits: list[WaitSpan] = []
        self._work: list[WorkSpan] = []
        self._uptimes: list[Uptime] = []

    async def begin(self, at: datetime) -> Uptime | None:
        before = self._uptimes[-1] if self._uptimes else None
        self._uptimes.append(Uptime(_utc(at), _utc(at)))
        return before

    async def alive(self, at: datetime) -> None:
        if self._uptimes:
            self._uptimes[-1] = dataclasses.replace(
                self._uptimes[-1], alive=max(self._uptimes[-1].alive, _utc(at))
            )

    async def open_waits(self) -> list[WaitSpan]:
        return sorted(
            (wait for wait in self._waits if wait.closed is None),
            key=lambda wait: wait.opened,
        )

    async def open(self, wait: Wait, at: datetime) -> None:
        if any(span.id == wait.id and span.closed is None for span in self._waits):
            return
        at = _utc(at)
        self._waits.append(
            WaitSpan(
                wait.id,
                wait.kind,
                wait.task_id,
                wait.project_id,
                wait.workspace_id,
                wait.session_id,
                at,
                None,
                (Hand(wait.on, at),),
            )
        )

    async def close(self, wait_ids: Iterable[str], at: datetime) -> None:
        ids, at = set(wait_ids), _utc(at)
        for index, span in enumerate(self._waits):
            if span.closed is None and span.id in ids:
                hands = (*span.hands[:-1], dataclasses.replace(span.hands[-1], end=at))
                self._waits[index] = dataclasses.replace(span, closed=at, hands=hands)

    async def hand_over(self, wait_id: str, on: On, at: datetime) -> None:
        at = _utc(at)
        for index, span in enumerate(self._waits):
            if span.closed is None and span.id == wait_id and span.on is not on:
                hands = (
                    *span.hands[:-1],
                    dataclasses.replace(span.hands[-1], end=at),
                    Hand(on, at),
                )
                self._waits[index] = dataclasses.replace(span, hands=hands)

    async def working(self) -> list[WorkSpan]:
        return sorted(
            (span for span in self._work if span.end is None),
            key=lambda span: span.start,
        )

    async def start_work(self, task: TaskPlace, at: datetime) -> None:
        if not any(
            span.task_id == task.task_id and span.end is None for span in self._work
        ):
            self._work.append(
                WorkSpan(task.task_id, task.project_id, task.workspace_id, _utc(at))
            )

    async def stop_work(self, task_ids: Iterable[int], at: datetime) -> None:
        ids = set(task_ids)
        self._work = [
            dataclasses.replace(span, end=_utc(at))
            if span.end is None and span.task_id in ids
            else span
            for span in self._work
        ]

    async def history(self, start: datetime, end: datetime) -> History:
        waits = tuple(
            span
            for span in self._waits
            if _overlaps(span.opened, span.closed, start, end)
        )
        work = tuple(
            span for span in self._work if _overlaps(span.start, span.end, start, end)
        )
        earliest = min(
            [start, *(span.opened for span in waits), *(span.start for span in work)]
        )
        last = len(self._uptimes) - 1
        uptimes = tuple(
            u
            for n, u in enumerate(self._uptimes)
            if n == last or _overlaps(u.start, u.alive, earliest, end)
        )
        return History(waits, work, uptimes)
