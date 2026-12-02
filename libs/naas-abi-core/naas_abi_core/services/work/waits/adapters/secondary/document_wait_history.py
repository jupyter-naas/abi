"""The wait history in the work service's documents. Spans are kept indefinitely; each read takes what is open, or what
ended in its range, through an indexed time field: never every span of the platform.

- `wait_spans/<n>`: one span of a wait, with its hands (`hands`, oldest first). In its project's partition, else its
  workspace's, else the platform's. While open it holds `open_id` (its wait id, a sparse `unique`): a wait opens once,
  and a repeat of `open` finds it open. A close or a hand-over is a CAS on the span.
- `wait_work_spans/<n>`: one working span of a task, in its project's partition. While open it holds `open_task` (its
  task id, a sparse `unique`): a task works once.
- `wait_uptimes/<n>`: one run of the service, on the platform; `n` grows with each run, and the latest is the one an
  `alive` moves on by CAS.

Ids come from platform counters (`wait_spans`, `wait_work_spans`, `wait_uptimes`)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    UniqueViolation,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)
from naas_abi_core.services.work.waits.domain.models import (
    Hand,
    History,
    On,
    TaskPlace,
    Uptime,
    Wait,
    WaitKind,
    WaitSpan,
    WorkSpan,
)

MAX_ATTEMPTS = 10  # CAS attempts of a close or a hand-over before it gives up

WAIT_SPANS = Collection(
    "wait_spans",
    None,
    (
        FieldSpec(name="open_id", type="string", unique=True),
        FieldSpec(name="open", type="bool", indexed=True),
        FieldSpec(name="opened", type="datetime", indexed=True),
        FieldSpec(name="closed", type="datetime", indexed=True),
        FieldSpec(name="project", type="int", indexed=True),
        FieldSpec(name="workspace", type="string", indexed=True),
    ),
)
WORK_SPANS = Collection(
    "wait_work_spans",
    "project",
    (
        FieldSpec(name="open_task", type="int", unique=True),
        FieldSpec(name="open", type="bool", indexed=True),
        FieldSpec(name="start", type="datetime", indexed=True),
        FieldSpec(name="end", type="datetime", indexed=True),
    ),
)
UPTIMES = Collection(
    "wait_uptimes",
    "platform",
    (
        FieldSpec(name="n", type="int", indexed=True),
        FieldSpec(name="alive", type="datetime", indexed=True),
    ),
)


class HistoryBusy(RuntimeError):
    """A span changed too many times in a row while it was being changed."""


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    return _utc(value).isoformat() if value is not None else None


def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return _utc(value)


def _wait_partition(project_id: int | None, workspace_id: str | None) -> Partition:
    if project_id is not None:
        return Partition.project(project_id)
    if workspace_id is not None:
        return Partition.workspace(workspace_id)
    return Partition.platform()


def _hands_data(hands: Iterable[Hand]) -> list[Value]:
    return [
        {"on": hand.on.value, "start": _iso(hand.start), "end": _iso(hand.end)}
        for hand in hands
    ]


def _span_data(span: WaitSpan) -> dict[str, Value]:
    return {
        "wait_id": span.id,
        "open_id": span.id if span.closed is None else None,
        "open": span.closed is None,
        "kind": span.kind.value,
        "task": span.task_id,
        "project": span.project_id,
        "workspace": span.workspace_id,
        "session": span.session_id,
        "opened": span.opened,
        "closed": span.closed,
        "hands": _hands_data(span.hands),
    }


def _span(stored: Stored) -> WaitSpan:
    data = stored.data
    hands = tuple(
        Hand(
            On(hand["on"]),
            _time(hand["start"]) or datetime.min.replace(tzinfo=UTC),
            _time(hand["end"]),
        )
        for hand in data["hands"]
    )
    return WaitSpan(
        data["wait_id"],
        WaitKind(data["kind"]),
        data["task"],
        data["project"],
        data["workspace"],
        data["session"],
        _time(data["opened"]) or datetime.min.replace(tzinfo=UTC),
        _time(data["closed"]),
        hands,
    )


def _work(stored: Stored) -> WorkSpan:
    data = stored.data
    return WorkSpan(
        data["task"],
        data["project"],
        data["workspace"],
        _time(data["start"]) or datetime.min.replace(tzinfo=UTC),
        _time(data["end"]),
    )


def _uptime(stored: Stored) -> Uptime:
    data = stored.data
    return Uptime(
        _time(data["start"]) or datetime.min.replace(tzinfo=UTC),
        _time(data["alive"]) or datetime.min.replace(tzinfo=UTC),
    )


def _order(stored: Stored) -> tuple[int, str]:
    return (len(stored.id), stored.id)  # ids are counter numbers: shorter is older


class DocumentWaitHistory:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    # Runs of the service

    async def begin(self, at: datetime) -> Uptime | None:
        before = await self._latest_uptime()
        n = await self._store.next_number(Partition.platform(), UPTIMES.name)
        await self._store.put(
            UPTIMES,
            str(n),
            Partition.platform(),
            {"n": n, "start": _utc(at), "alive": _utc(at)},
            if_version=0,
        )
        return _uptime(before) if before is not None else None

    async def alive(self, at: datetime) -> None:
        for _ in range(MAX_ATTEMPTS):
            latest = await self._latest_uptime()
            if latest is None:
                return
            if (_time(latest.data["alive"]) or _utc(at)) >= _utc(at):
                return
            try:
                await self._store.put(
                    UPTIMES,
                    latest.id,
                    Partition.platform(),
                    {**latest.data, "alive": _utc(at)},
                    if_version=latest.version,
                )
            except VersionConflict:
                continue
            return
        raise HistoryBusy(
            "The service's run changed while it was marked alive: try again."
        )

    async def _latest_uptime(self) -> Stored | None:
        page, _ = await self._store.find(UPTIMES, order_by=("n", "desc"), limit=1)
        return page[0] if page else None

    # Waits

    async def open_waits(self) -> list[WaitSpan]:
        found = await self._store.all(WAIT_SPANS, [("open", "eq", True)])
        return [
            _span(stored)
            for stored in sorted(found, key=lambda s: (_span(s).opened, _order(s)))
        ]

    async def open(self, wait: Wait, at: datetime) -> None:
        if await self._open_span(wait.id) is not None:
            return
        at = _utc(at)
        span = WaitSpan(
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
        n = await self._store.next_number(Partition.platform(), WAIT_SPANS.name)
        try:
            await self._store.put(
                WAIT_SPANS,
                str(n),
                _wait_partition(wait.project_id, wait.workspace_id),
                _span_data(span),
                if_version=0,
            )
        except UniqueViolation:
            return  # another writer opened it: open already

    async def close(self, wait_ids: Iterable[str], at: datetime) -> None:
        at = _utc(at)
        for wait_id in dict.fromkeys(wait_ids):
            await self._change(wait_id, lambda span: _closed(span, at))

    async def hand_over(self, wait_id: str, on: On, at: datetime) -> None:
        at = _utc(at)
        await self._change(wait_id, lambda span: _handed(span, on, at))

    async def _open_span(self, wait_id: str) -> Stored | None:
        page, _ = await self._store.find(
            WAIT_SPANS, [("open_id", "eq", wait_id)], limit=1
        )
        return page[0] if page else None

    async def _change(self, wait_id: str, change: Any) -> None:
        """Changes the open span of the wait by CAS, reading it again on a conflict. Nothing when it is not open, or
        the change leaves it as it is."""
        for _ in range(MAX_ATTEMPTS):
            stored = await self._open_span(wait_id)
            if stored is None:
                return
            span = _span(stored)
            changed = change(span)
            if changed == span:
                return
            try:
                await self._store.put(
                    WAIT_SPANS,
                    stored.id,
                    _wait_partition(span.project_id, span.workspace_id),
                    _span_data(changed),
                    if_version=stored.version,
                )
            except VersionConflict:
                continue
            return
        raise HistoryBusy(
            f"The wait {wait_id} changed while it was being changed: try again."
        )

    # Working spans

    async def working(self) -> list[WorkSpan]:
        found = await self._store.all(WORK_SPANS, [("open", "eq", True)])
        return [
            _work(stored)
            for stored in sorted(found, key=lambda s: (_work(s).start, _order(s)))
        ]

    async def start_work(self, task: TaskPlace, at: datetime) -> None:
        page, _ = await self._store.find(
            WORK_SPANS, [("open_task", "eq", task.task_id)], limit=1
        )
        if page:
            return
        n = await self._store.next_number(Partition.platform(), WORK_SPANS.name)
        try:
            await self._store.put(
                WORK_SPANS,
                str(n),
                Partition.project(task.project_id),
                {
                    "task": task.task_id,
                    "open_task": task.task_id,
                    "open": True,
                    "workspace": task.workspace_id,
                    "start": _utc(at),
                    "end": None,
                },
                if_version=0,
            )
        except UniqueViolation:
            return  # another writer started it: it works already

    async def stop_work(self, task_ids: Iterable[int], at: datetime) -> None:
        ids: list[Value] = list(dict.fromkeys(task_ids))
        if not ids:
            return
        for stored in await self._store.all(WORK_SPANS, [("open_task", "in", ids)]):
            try:
                await self._store.put(
                    WORK_SPANS,
                    stored.id,
                    Partition.project(stored.data["project"]),
                    {**stored.data, "open_task": None, "open": False, "end": _utc(at)},
                    if_version=stored.version,
                )
            except VersionConflict:
                continue  # stopped meanwhile by another writer

    # The history

    async def history(self, start: datetime, end: datetime) -> History:
        start, end = _utc(start), _utc(end)
        open_waits = await self._store.all(
            WAIT_SPANS, [("open", "eq", True), ("opened", "lt", end)]
        )
        closed_waits = await self._store.all(
            WAIT_SPANS, [("closed", "gt", start), ("opened", "lt", end)]
        )
        waits = sorted(
            [*open_waits, *closed_waits], key=lambda s: (_span(s).opened, _order(s))
        )
        open_work = await self._store.all(
            WORK_SPANS, [("open", "eq", True), ("start", "lt", end)]
        )
        ended_work = await self._store.all(
            WORK_SPANS, [("end", "gt", start), ("start", "lt", end)]
        )
        work = sorted(
            [*open_work, *ended_work], key=lambda s: (_work(s).start, _order(s))
        )
        spans = [_span(s) for s in waits]
        works = [_work(s) for s in work]
        earliest = min(
            [start, *(span.opened for span in spans), *(span.start for span in works)]
        )
        latest = await self._latest_uptime()
        runs = {
            stored.id: stored
            for stored in await self._store.all(UPTIMES, [("alive", "gt", earliest)])
            if _time(stored.data["start"]) is not None
            and (_time(stored.data["start"]) or end) < end
        }
        if latest is not None:
            runs[latest.id] = latest
        uptimes = tuple(
            _uptime(stored)
            for stored in sorted(runs.values(), key=lambda s: s.data["n"])
        )
        return History(tuple(spans), tuple(works), uptimes)


def _closed(span: WaitSpan, at: datetime) -> WaitSpan:
    hands = (*span.hands[:-1], _ended(span.hands[-1], at))
    return WaitSpan(
        span.id,
        span.kind,
        span.task_id,
        span.project_id,
        span.workspace_id,
        span.session_id,
        span.opened,
        at,
        hands,
    )


def _handed(span: WaitSpan, on: On, at: datetime) -> WaitSpan:
    if span.on is on:
        return span
    hands = (*span.hands[:-1], _ended(span.hands[-1], at), Hand(on, at))
    return WaitSpan(
        span.id,
        span.kind,
        span.task_id,
        span.project_id,
        span.workspace_id,
        span.session_id,
        span.opened,
        span.closed,
        hands,
    )


def _ended(hand: Hand, at: datetime) -> Hand:
    return Hand(hand.on, hand.start, at)
