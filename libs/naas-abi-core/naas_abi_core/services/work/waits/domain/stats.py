"""The waiting KPI, counted from the history: per day in the viewer's timezone, and per project.

- Time is counted per task (a wait on no task, per its agent session): its waits' intervals are merged, so two agents
  waiting at once count once. A moment counts as waiting on you when any open wait of the task is on you then,
  otherwise as waiting on a coordinator when one is on a coordinator.
- Working time is the task's working spans, merged the same way.
- Only time the service was up counts: from each run's start to its last sign of life (the latest run's is now).
- A wait counts on the day it opened; its time-to-unblock (its time open, the API's downtime left out) on the day it
  closed, where one that ended while on a coordinator also counts as unblocked by it. The longest waits of a day
  are those that opened that day, still open ones counted up to now.
- A range's totals, per project, per workspace and for everything, are the sums of their days, with time-to-unblock
  taken over every wait closed in the range: medians can't be added up."""

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from naas_abi_core.services.work.waits.domain.models import (
    DayStats,
    History,
    InvalidStatsRange,
    LongWait,
    On,
    ProjectPlace,
    StatsReport,
    Totals,
    WaitSpan,
    WorkspacePlace,
)

MAX_DAYS = 400
LONGEST = 5
# The days a range may hold: far from the ends of what dates and times can hold, in any timezone.
FIRST_DAY = date(1970, 1, 1)
LAST_DAY = date(9998, 12, 31)

Interval = tuple[datetime, datetime]


def merged(intervals: Iterable[Interval]) -> list[Interval]:
    """The union of the intervals, as disjoint intervals in order. Empty ones go."""
    out: list[Interval] = []
    for start, end in sorted(i for i in intervals if i[0] < i[1]):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def intersected(a: Sequence[Interval], b: Sequence[Interval]) -> list[Interval]:
    """Where two merged lists overlap."""
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        start, end = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if start < end:
            out.append((start, end))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def without(a: Sequence[Interval], b: Sequence[Interval]) -> list[Interval]:
    """`a` but where `b` is: both merged."""
    out = []
    for start, end in a:
        cursor = start
        for cut_start, cut_end in b:
            if cut_end <= cursor or cut_start >= end:
                continue
            if cut_start > cursor:
                out.append((cursor, cut_start))
            cursor = max(cursor, cut_end)
        if cursor < end:
            out.append((cursor, end))
    return out


def seconds(intervals: Iterable[Interval]) -> float:
    return sum((end - start).total_seconds() for start, end in intervals)


def days_of(first: date, last: date, tz: ZoneInfo) -> list[tuple[date, Interval]]:
    """Each day from `first` to `last`, both included, from its midnight to the next in `tz`: 23 or 25 hours on a DST
    change. In UTC: Python subtracts and compares two times of one zone by their wall clocks, which a DST change breaks."""
    if first < FIRST_DAY or last > LAST_DAY:
        raise InvalidStatsRange(f"Ask for days from {FIRST_DAY} to {LAST_DAY}.")
    if last < first:
        raise InvalidStatsRange("`from` comes after `to`.")
    if (last - first).days >= MAX_DAYS:
        raise InvalidStatsRange(f"Ask for {MAX_DAYS} days at most.")
    out = []
    day = first
    while day <= last:
        start = datetime.combine(day, time(), tz).astimezone(UTC)
        end = datetime.combine(day + timedelta(days=1), time(), tz).astimezone(UTC)
        out.append((day, (start, end)))
        day += timedelta(days=1)
    return out


def uptime(history: History, now: datetime) -> list[Interval]:
    """When the service was up: each run until its last sign of life, the latest until now."""
    runs = sorted(history.uptimes, key=lambda u: u.start)
    return merged(
        (u.start, now if index == len(runs) - 1 else u.alive)
        for index, u in enumerate(runs)
    )


def _hands(span: WaitSpan, on: On, now: datetime) -> list[Interval]:
    return [(hand.start, hand.end or now) for hand in span.hands if hand.on is on]


def _open_for(span: WaitSpan, up: Sequence[Interval], now: datetime) -> float:
    return seconds(intersected(up, merged([(span.opened, span.closed or now)])))


def _p90(values: Sequence[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.9 * len(ordered)) - 1]


def range_stats(
    history: History,
    places: Mapping[int, ProjectPlace],
    days: Sequence[tuple[date, Interval]],
    now: datetime,
) -> StatsReport:
    """Each of `days` (as `days_of` gives them) of each project in `places` that worked or waited, in day then workspace
    then project order, then the range's totals per project, per workspace and for everything. Projects not in `places`
    (not seen, deleted, or none) stay out."""
    rows, unblocked = _day_rows(history, places, days, now)
    by_project: dict[int, list[DayStats]] = defaultdict(list)
    for row in rows:
        by_project[row.project.id].append(row)
    times: dict[int, list[float]] = defaultdict(list)
    for (_, project_id), values in unblocked.items():
        times[project_id] += values
    projects = sorted(
        {row.project for row in rows}, key=lambda p: (p.workspace_name, p.name, p.id)
    )
    workspaces = sorted(
        {WorkspacePlace(p.workspace_id, p.workspace_name) for p in projects},
        key=lambda c: (c.name, c.id),
    )

    def totals(project_ids: Sequence[int]) -> Totals:
        own = [row for project_id in project_ids for row in by_project[project_id]]
        closed = [value for project_id in project_ids for value in times[project_id]]
        return Totals(
            sum(row.working for row in own), sum(row.waiting_on_you for row in own),
            sum(row.waiting_on_coordinator for row in own), sum(row.waits for row in own),
            sum(row.unblocked_by_coordinator for row in own), statistics.median(closed) if closed else None, _p90(closed) if closed else None,
        )  # fmt: skip

    return StatsReport(
        tuple(rows),
        tuple((p, totals([p.id])) for p in projects),
        tuple(
            (c, totals([p.id for p in projects if p.workspace_id == c.id]))
            for c in workspaces
        ),
        totals([p.id for p in projects]),
    )


def _day_rows(
    history: History,
    places: Mapping[int, ProjectPlace],
    days: Sequence[tuple[date, Interval]],
    now: datetime,
) -> tuple[list[DayStats], dict[tuple[date, int], list[float]]]:
    """The days' rows, with the time-to-unblock of each wait closed, per day and project."""
    window = [(days[0][1][0], min(days[-1][1][1], now))]
    up = uptime(history, now)
    counted = intersected(up, window)

    # Per task (or agent session) and project: the time on you, on a coordinator, and working.
    on_you: dict[tuple[str, int], list[Interval]] = defaultdict(list)
    on_coordinator: dict[tuple[str, int], list[Interval]] = defaultdict(list)
    for span in history.waits:
        if (project := span.project_id) is not None and project in places:
            on_you[(span.unit, project)] += _hands(span, On.YOU, now)
            on_coordinator[(span.unit, project)] += _hands(span, On.COORDINATOR, now)
    working: dict[tuple[str, int], list[Interval]] = defaultdict(list)
    for work in history.work:
        if work.project_id in places:
            working[(f"task:{work.task_id}", work.project_id)].append(
                (work.start, work.end or now)
            )

    totals: dict[tuple[date, int], dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )

    def add(key: tuple[str, int], intervals: list[Interval], metric: str) -> None:
        for day, bounds in days:
            if spent := seconds(intersected(intervals, [bounds])):
                totals[(day, key[1])][metric] += spent

    for unit in on_you.keys() | on_coordinator.keys():
        you = intersected(merged(on_you[unit]), counted)
        add(unit, you, "you")
        add(
            unit,
            without(intersected(merged(on_coordinator[unit]), counted), you),
            "coordinator",
        )
    for unit, intervals in working.items():
        add(unit, intersected(merged(intervals), counted), "working")

    def day_of(moment: datetime) -> date | None:
        return next((day for day, (start, end) in days if start <= moment < end), None)

    opened: dict[tuple[date, int], list[WaitSpan]] = defaultdict(list)
    unblocked: dict[tuple[date, int], list[float]] = defaultdict(list)
    by_coordinator: dict[tuple[date, int], int] = defaultdict(int)
    for span in history.waits:
        if (project := span.project_id) is None or project not in places:
            continue
        if (day := day_of(span.opened)) is not None:
            opened[(day, project)].append(span)
        if span.closed is not None and (day := day_of(span.closed)) is not None:
            unblocked[(day, project)].append(_open_for(span, up, now))
            if span.on is On.COORDINATOR:
                by_coordinator[(day, project)] += 1

    rows = []
    for key in totals.keys() | opened.keys() | unblocked.keys():
        day, project_id = key
        spans, times, total = (
            opened.get(key, []),
            unblocked.get(key, []),
            totals.get(key, {}),
        )
        longest = sorted(
            (
                LongWait(
                    s.id, s.task_id, s.kind, _open_for(s, up, now), s.closed is None
                )
                for s in spans
            ),
            key=lambda wait: (-wait.seconds, wait.wait_id),
        )[:LONGEST]
        rows.append(
            DayStats(
                day,
                places[project_id],
                total.get("working", 0.0),
                total.get("you", 0.0),
                total.get("coordinator", 0.0),
                len(spans),
                by_coordinator.get(key, 0),
                statistics.median(times) if times else None,
                _p90(times) if times else None,
                tuple(longest),
            )
        )
    return sorted(
        rows,
        key=lambda row: (
            row.day,
            row.project.workspace_name,
            row.project.name,
            row.project.id,
        ),
    ), unblocked
