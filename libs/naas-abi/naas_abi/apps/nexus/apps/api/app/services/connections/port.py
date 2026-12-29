"""What a feed reads: a table of typed columns, whatever holds it.

``odata/`` turns a ``Table`` and its rows into an OData feed and knows nothing else. A
source (``TableSource``) is one kind of thing Nexus can connect to Excel or Power BI:
a dataset today (``adapters/secondary/datasets.py``).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Literal

ColumnType = Literal[
    "string", "integer", "bigint", "double", "boolean", "date", "timestamp", "json"
]
# The row's own number, the key of every feed: stable in one version of the table, and
# never a column's name (those start with a letter).
ROW = "_row"


class FeedError(Exception):
    """A read refused for what it asks, in words its sender may read."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class BadQuery(FeedError):
    def __init__(self, message: str) -> None:
        super().__init__(400, "BadRequest", message)


class NotSupported(FeedError):
    def __init__(self, message: str) -> None:
        super().__init__(501, "NotImplemented", message)


class VersionGone(FeedError):
    """The version of the table a refresh was reading no longer exists."""

    def __init__(self) -> None:
        super().__init__(
            410, "Gone", "The table's version being read is no longer kept: refresh again"
        )


class TableNotFound(Exception):
    """There is no such table (any more)."""


@dataclass(frozen=True)
class Column:
    name: str
    type: ColumnType


@dataclass(frozen=True)
class Table:
    """``version``: the state of the table every page of one refresh reads."""

    name: str
    columns: tuple[Column, ...]
    version: int

    @property
    def shape(self) -> str:
        """The columns and their types in short: a next page checks they are the same."""
        named = "|".join(f"{c.name}:{c.type}" for c in self.columns)
        return sha256(named.encode()).hexdigest()[:12]

    def column(self, name: str) -> Column | None:
        if name == ROW:
            return Column(ROW, "bigint")
        return next((c for c in self.columns if c.name == name), None)


# -- a filter, as a tree ------------------------------------------------------------------


@dataclass(frozen=True)
class Field:
    column: Column


@dataclass(frozen=True)
class Literal_:
    """``kind``: null, boolean, number, string, date or timestamp (a ``datetime``, UTC)."""

    kind: str
    value: Any


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple[Expression, ...]


@dataclass(frozen=True)
class Compare:
    op: Literal["eq", "ne", "gt", "ge", "lt", "le"]
    left: Expression
    right: Expression


@dataclass(frozen=True)
class Logic:
    op: Literal["and", "or"]
    left: Expression
    right: Expression


@dataclass(frozen=True)
class Not:
    of: Expression


Expression = Field | Literal_ | Call | Compare | Logic | Not


# -- a page ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    """Up to ``limit`` rows of ``version``, each with its ``ROW``.

    In the table's own order, those after row ``after`` (None: from the start); with an
    ``order``, by position. ``skip`` rows are left out first."""

    version: int
    columns: tuple[str, ...]
    limit: int
    where: Expression | None = None
    order: tuple[tuple[str, bool], ...] = ()  # (column, descending)
    after: int | None = None
    skip: int = 0


class TableSource(ABC):
    """One table, read as the current caller: the store below decides for them too."""

    @abstractmethod
    def describe(self) -> Table:
        """The table as it is now. ``TableNotFound`` when there is none."""

    @abstractmethod
    def count(self, version: int, where: Expression | None) -> int:
        """Rows of ``version`` that match."""

    @abstractmethod
    def rows(self, page: Page) -> AbstractContextManager[Iterator[dict[str, Any]]]:
        """The page's rows, read as they are taken, inside the ``with`` block."""
