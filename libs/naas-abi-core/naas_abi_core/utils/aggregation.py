"""Figures over many records, computed where the records are stored.

Counts, the newest date and a quantile, per group: only the figures leave the
store. ``fold`` says what they are, over a few fields of each record
(``paths_of``). A store that groups its rows itself answers the same ones: the
Document Service's contract tests compare the two.

Used by the Document Service and the activity log (``aggregate``); on the wire,
``engine/nats_aggregation``.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import islice
from typing import Any, TypeAlias

# A record's field, then the keys inside it: each one literal.
Path: TypeAlias = tuple[str, ...]
Scalar: TypeAlias = str | int | float | bool | datetime | None

MAX_GROUPINGS = 16
MAX_PATHS = 32
# Rows ``fold`` sums at a time.
BATCH = 2_000


@dataclass(frozen=True)
class Key:
    """What a group shares: the value at ``path``. With ``since`` and
    ``step_seconds``, the start of the step a datetime falls in, counted from
    ``since``. An absent field, a list, an object and bytes group as None."""

    path: Path
    since: datetime | None = None
    step_seconds: int | None = None


@dataclass(frozen=True)
class Grouping:
    """The records sharing ``by`` (all of them when empty), counted, with the
    newest datetime at ``latest`` and the nearest-rank ``quantile`` of the
    numbers at ``quantile_of``. Other values are left out of both."""

    by: tuple[Key, ...] = ()
    latest: Path | None = None
    quantile_of: Path | None = None
    quantile: float = 0.95


@dataclass(frozen=True)
class Group:
    keys: tuple[Scalar, ...]
    count: int
    latest: datetime | None = None
    quantile: int | float | None = None


@dataclass(frozen=True)
class Aggregation:
    """Each grouping's groups, in the order asked (the groups in no order).
    ``truncated``: more records matched than the limit."""

    groupings: tuple[tuple[Group, ...], ...]
    truncated: bool = False


def paths_of(groupings: Sequence[Grouping]) -> tuple[Path, ...]:
    """The fields the figures need of each record, in the order ``fold`` takes them."""
    paths: dict[Path, None] = {}
    for grouping in groupings:
        for path in (
            *(key.path for key in grouping.by),
            grouping.latest,
            grouping.quantile_of,
        ):
            if path is not None:
                paths[path] = None
    return tuple(paths)


def validate_groupings(groupings: Iterable[Grouping]) -> tuple[Grouping, ...]:
    """A validated snapshot of ``groupings``."""
    groupings = tuple(groupings)
    if not 1 <= len(groupings) <= MAX_GROUPINGS:
        raise ValueError(f"An aggregation has 1 to {MAX_GROUPINGS} groupings")
    for grouping in groupings:
        if not 0 < grouping.quantile <= 1:
            raise ValueError("A quantile is above 0 and at most 1")
        for key in grouping.by:
            if (key.since is None) != (key.step_seconds is None):
                raise ValueError("since and step_seconds go together")
            if key.since is not None and key.since.utcoffset() is None:
                raise ValueError("since must be timezone-aware")
            if key.step_seconds is not None and (
                type(key.step_seconds) is not int or key.step_seconds < 1
            ):
                raise ValueError("step_seconds must be a positive integer")
    paths = paths_of(groupings)
    if len(paths) > MAX_PATHS:
        raise ValueError(f"An aggregation reads at most {MAX_PATHS} fields")
    for path in paths:
        if not path or not all(
            isinstance(name, str) and name and "\x00" not in name for name in path
        ):
            raise ValueError("A path is one or more nonempty names without NUL")
    return groupings


def validate_limit(limit: int | None) -> None:
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be a positive integer or None")


def _cells(key: Key, column: Sequence[Any]) -> list[Any]:
    """A column as dictionary keys: a step by its number, a boolean apart from
    the number it equals in Python."""
    if key.since is not None:
        since, step = key.since, timedelta(seconds=key.step_seconds or 1)
        return [
            (value - since) // step if isinstance(value, datetime) else None
            for value in column
        ]
    return [value if type(value) is str else _cell(value) for value in column]


def _cell(value: Any) -> Any:
    if type(value) is bool:
        return (value,)
    return value if isinstance(value, (str, int, float, datetime)) else None


def shared_value(key: Key, cell: Any) -> Scalar:
    """What a group shares, from the cell it was grouped by."""
    if key.since is not None and cell is not None:
        return key.since + cell * timedelta(seconds=key.step_seconds or 1)
    return cell[0] if type(cell) is tuple else cell


def nearest_rank(numbers: list[int | float], quantile: float) -> int | float | None:
    if not numbers:
        return None
    numbers.sort()
    return numbers[max(0, math.ceil(quantile * len(numbers)) - 1)]


def fold(
    rows: Iterable[Sequence[Any]],
    groupings: Sequence[Grouping],
    limit: int | None,
    decode: Callable[[Any], Any] | None = None,
) -> Aggregation:
    """The figures of ``rows``, each one record's values at ``paths_of(groupings)``;
    of the first ``limit`` of them, ``truncated`` when there is one more.
    ``decode`` reads a value as its store holds it (a string is held as it is).

    Rows are taken ``BATCH`` at a time and summed column by column: a value two
    groupings share is read once."""
    paths = paths_of(groupings)
    keys = {key for grouping in groupings for key in grouping.by}
    counts: list[Counter[Any]] = [Counter() for _ in groupings]
    newest: list[dict[Any, datetime]] = [{} for _ in groupings]
    numbers: list[dict[Any, list[int | float]]] = [{} for _ in groupings]
    truncated = False
    rows = iter(rows)
    left = limit
    while True:
        if left is not None and left <= 0:
            truncated = next(rows, None) is not None
            break
        batch = list(islice(rows, BATCH if left is None else min(BATCH, left)))
        if not batch:
            break
        if left is not None:
            left -= len(batch)
        columns: dict[Path, Sequence[Any]] = dict(
            zip(paths, zip(*batch, strict=True), strict=True)
        )
        if decode is not None:
            columns = {
                path: [v if type(v) is str else decode(v) for v in column]
                for path, column in columns.items()
            }
        cells = {key: _cells(key, columns[key.path]) for key in keys}
        for i, grouping in enumerate(groupings):
            shared: list[Any] = (
                list(zip(*(cells[key] for key in grouping.by), strict=True))
                if grouping.by
                else [()] * len(batch)
            )
            counts[i].update(shared)
            if grouping.latest is not None:
                dates = newest[i]
                for group, at in zip(shared, columns[grouping.latest], strict=True):
                    if isinstance(at, datetime) and (
                        group not in dates or at > dates[group]
                    ):
                        dates[group] = at
            if grouping.quantile_of is not None:
                ranked = numbers[i]
                for group, number in zip(
                    shared, columns[grouping.quantile_of], strict=True
                ):
                    if type(number) in (int, float) and math.isfinite(number):
                        ranked.setdefault(group, []).append(number)
    return Aggregation(
        tuple(
            tuple(
                Group(
                    tuple(
                        shared_value(key, cell)
                        for key, cell in zip(grouping.by, group, strict=True)
                    ),
                    count,
                    newest[i].get(group),
                    nearest_rank(numbers[i].get(group, []), grouping.quantile),
                )
                for group, count in counts[i].items()
            )
            for i, grouping in enumerate(groupings)
        ),
        truncated,
    )
