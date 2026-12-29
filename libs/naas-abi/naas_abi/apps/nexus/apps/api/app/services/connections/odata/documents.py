"""What a feed says of itself (OData 4.0): the service document and ``$metadata``, and the
JSON of its rows. Of a ``Table`` alone: where the rows come from is not known here.

Types: string ``Edm.String``, integer ``Edm.Int32``, bigint ``Edm.Int64``, double
``Edm.Double``, boolean ``Edm.Boolean``, date ``Edm.Date``, timestamp
``Edm.DateTimeOffset`` (stored in UTC, so written with ``Z``), json ``Edm.String`` (the
nested value as JSON text). Every column may be empty (null).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator
from itertools import chain, islice
from typing import Any
from xml.sax.saxutils import quoteattr

from naas_abi.apps.nexus.apps.api.app.services.connections.odata.filter import FUNCTIONS
from naas_abi.apps.nexus.apps.api.app.services.connections.odata.options import Query
from naas_abi.apps.nexus.apps.api.app.services.connections.port import ROW, Table

EDM = {
    "string": "Edm.String",
    "integer": "Edm.Int32",
    "bigint": "Edm.Int64",
    "double": "Edm.Double",
    "boolean": "Edm.Boolean",
    "date": "Edm.Date",
    "timestamp": "Edm.DateTimeOffset",
    "json": "Edm.String",
}
# An entity type may not be named as one of its properties: no column starts with "_".
_TYPE = "_Record"
_CAPABILITIES = "Org.OData.Capabilities.V1"
# Rows put together in one write to the socket.
_CHUNK = 500
_OFFSET = re.compile(r"(Z|[+-]\d\d:\d\d)$")


def service_document(table: Table, root: str) -> dict[str, Any]:
    return {
        "@odata.context": f"{root}/$metadata",
        "value": [{"name": table.name, "kind": "EntitySet", "url": table.name}],
    }


def metadata_document(table: Table) -> str:
    precision = {"timestamp": ' Precision="6"'}
    properties = "".join(
        f"<Property Name={quoteattr(c.name)} Type={quoteattr(EDM[c.type])}"
        f"{precision.get(c.type, '')}/>"
        for c in table.columns
    )
    nested = "".join(
        f"<PropertyPath>{c.name}</PropertyPath>" for c in table.columns if c.type == "json"
    )
    limits = "".join(
        f'<Annotation Term="{_CAPABILITIES}.{term}"><Record><PropertyValue Property="{name}">'
        f"<Collection>{nested}</Collection></PropertyValue></Record></Annotation>"
        for term, name in (
            ("FilterRestrictions", "NonFilterableProperties"),
            ("SortRestrictions", "NonSortableProperties"),
        )
        if nested
    )
    functions = "".join(f"<String>{name}</String>" for name in FUNCTIONS)
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<edmx:Edmx Version="4.0" xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx">'
        '<edmx:DataServices><Schema Namespace="Nexus" xmlns="http://docs.oasis-open.org/odata/ns/edm">'
        f'<EntityType Name="{_TYPE}"><Key><PropertyRef Name="{ROW}"/></Key>{properties}'
        f'<Property Name="{ROW}" Type="Edm.Int64" Nullable="false"/></EntityType>'
        '<EntityContainer Name="Container">'
        f'<EntitySet Name={quoteattr(table.name)} EntityType="Nexus.{_TYPE}">{limits}'
        f'<Annotation Term="{_CAPABILITIES}.FilterFunctions"><Collection>{functions}</Collection>'
        "</Annotation></EntitySet></EntityContainer>"
        "</Schema></edmx:DataServices></edmx:Edmx>"
    )


# One encoder for every row: ``json.dumps`` with options makes one at each call.
_text = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode


def _utc(value: str) -> str:
    return value if _OFFSET.search(value) else f"{value}Z"


def _written_as(type_: str, *, big_as_text: bool) -> Callable[[Any], str] | None:
    """How a value is changed for the feed; None when it is written as it is."""
    if type_ == "bigint" and big_as_text:
        return str
    return {"json": _text, "timestamp": _utc}.get(type_)


def rows_document(
    table: Table,
    query: Query,
    rows: Iterable[dict[str, Any]],
    *,
    root: str,
    version: int,
    size: int,
    count: int | None = None,
    context: bool = True,
    big_as_text: bool = False,
) -> Iterator[str]:
    """The page as JSON, in pieces: ``rows`` is read as it is written, and the link to the
    next page comes last. ``rows`` holds one row more than the page when there is one."""
    changes = {
        name: change
        for name in query.columns
        if (change := _written_as(table.column(name).type, big_as_text=big_as_text))  # type: ignore[union-attr]
    }
    rows = iter(rows)
    # Read before anything is written: a query that fails must not have begun an answer.
    first = list(islice(rows, 1))
    head: list[str] = []
    if context:
        shape = f"({','.join(query.columns)})" if query.selected else ""
        head.append(f'"@odata.context":{_text(f"{root}/$metadata#{table.name}{shape}")},')
    if count is not None:
        head.append(f'"@odata.count":{count},')
    yield "{" + "".join(head) + '"value":['

    shown = query.shown(size)
    written, last, more = 0, 0, False
    chunk: list[str] = []
    for row in chain(first, rows):
        if written == shown:
            more = True
            break
        shown_row = {name: row[name] for name in query.columns}
        for name, change in changes.items():
            if shown_row[name] is not None:
                shown_row[name] = change(shown_row[name])
        chunk.append(f"{',' if written else ''}{_text(shown_row)}")
        written, last = written + 1, row[ROW]
        if len(chunk) == _CHUNK:
            yield "".join(chunk)
            chunk.clear()
    following = query.next(table, version, written, last) if more else None
    link = f',"@odata.nextLink":{_text(f"{root}/{table.name}?{following}")}' if following else ""
    yield "".join(chunk) + "]" + link + "}"
