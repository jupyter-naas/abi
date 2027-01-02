"""A dataset as the table of a feed.

Every page of a refresh reads the snapshot the first one read, so the table may change
meanwhile. Pages follow DuckLake's ``rowid``, which an append, an upsert, a flush and a
compaction leave as it was: no row is missing or repeated. The kernel decides each query
for the caller (``dataset:Describe``, ``Query``, ``QueryStream``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.connections.port import (
    ROW,
    Call,
    Column,
    Compare,
    Expression,
    Field,
    Literal_,
    Logic,
    Not,
    NotSupported,
    Page,
    Table,
    TableNotFound,
    TableSource,
    VersionGone,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.sql_safe import quote_ident
from naas_abi_core.services.dataset.DatasetPort import (
    DatasetNotFoundError,
    DatasetSnapshotNotFoundError,
)
from naas_abi_core.services.dataset.DatasetService import DatasetService

_ROWID = "rowid"
_COMPARE = {"gt": ">", "ge": ">=", "lt": "<", "le": "<="}
_FUNCTIONS = {
    "startswith": "starts_with",
    "endswith": "ends_with",
    "tolower": "lower",
    "toupper": "upper",
}


class DatasetSource(TableSource):
    def __init__(self, dataset: DatasetService, namespace: str, name: str) -> None:
        self._dataset = dataset
        self._namespace = namespace
        self._name = name

    def describe(self) -> Table:
        try:
            info = self._dataset.describe(self._name, namespace=self._namespace)
        except DatasetNotFoundError as exc:
            raise TableNotFound() from exc
        if any(c.name.lower() == _ROWID for c in info.columns):
            raise NotSupported("A table with a column named rowid cannot be connected")
        return Table(
            name=info.name,
            columns=tuple(Column(c.name, c.type) for c in info.columns),
            version=info.snapshot_id,
        )

    def count(self, version: int, where: Expression | None) -> int:
        try:
            found = self._dataset.query(
                f"SELECT count(*) AS n FROM {quote_ident(self._name)}{_where(where)}",
                namespace=self._namespace,
                snapshot_id=version,
            )
        except DatasetSnapshotNotFoundError as exc:
            raise VersionGone() from exc
        return int(found.rows[0]["n"])

    @contextmanager
    def rows(self, page: Page) -> Iterator[Iterator[dict[str, Any]]]:
        try:
            stream = self._dataset.query_stream(
                self.sql(page), namespace=self._namespace, snapshot_id=page.version
            )
            opened = stream.__enter__()
        except DatasetSnapshotNotFoundError as exc:
            raise VersionGone() from exc
        try:
            yield opened.rows
        finally:
            stream.__exit__(None, None, None)

    def sql(self, page: Page) -> str:
        columns = [f"{_ROWID} AS {quote_ident(ROW)}"]
        columns += [quote_ident(name) for name in page.columns if name != ROW]
        order = [
            f"{_name(name)} {'DESC NULLS LAST' if down else 'ASC NULLS FIRST'}"
            for name, down in page.order
        ]
        after = f"{_ROWID} > {int(page.after)}" if page.after is not None else None
        sql = (
            f"SELECT {', '.join(columns)} FROM {quote_ident(self._name)}{_where(page.where, after)}"
            f" ORDER BY {', '.join([*order, _ROWID])} LIMIT {int(page.limit)}"
        )
        return f"{sql} OFFSET {int(page.skip)}" if page.skip else sql


def _name(name: str) -> str:
    return _ROWID if name == ROW else quote_ident(name)


def _where(where: Expression | None, after: str | None = None) -> str:
    parts = [after] if after else []
    if where is not None:
        parts.append(_sql(where))
    return f" WHERE {' AND '.join(parts)}" if parts else ""


def _sql(node: Expression) -> str:
    """The expression in SQL, with OData's rules for null: it equals itself alone, and is
    neither more nor less than anything."""
    if isinstance(node, Field):
        return _name(node.column.name)
    if isinstance(node, Literal_):
        return _literal(node)
    if isinstance(node, Not):
        return f"(NOT {_sql(node.of)})"
    if isinstance(node, Logic):
        return f"({_sql(node.left)} {node.op.upper()} {_sql(node.right)})"
    if isinstance(node, Call):
        args = ", ".join(_sql(arg) for arg in node.args)
        return f"{_FUNCTIONS.get(node.name, node.name)}({args})"
    assert isinstance(node, Compare)
    left, right = _sql(node.left), _sql(node.right)
    if node.op in ("eq", "ne"):
        return f"({left} IS {'NOT ' if node.op == 'eq' else ''}DISTINCT FROM {right})"
    return f"coalesce({left} {_COMPARE[node.op]} {right}, FALSE)"


def _literal(node: Literal_) -> str:
    if node.kind == "null":
        return "NULL"
    if node.kind == "boolean":
        return "TRUE" if node.value else "FALSE"
    if node.kind == "number":
        return f"({node.value})"  # the text the parser matched as a number
    if node.kind == "date":
        return f"DATE '{node.value.isoformat()}'"
    if node.kind == "timestamp":
        return f"TIMESTAMP '{node.value.replace(tzinfo=None).isoformat(sep=' ')}'"
    return "'" + node.value.replace("'", "''") + "'"
