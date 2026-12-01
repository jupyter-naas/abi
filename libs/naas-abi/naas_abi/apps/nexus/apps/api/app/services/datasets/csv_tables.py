"""CSV into dataset tables, shared by the workspace write routes and the Platform
resources adapter (``sysadmin/adapters/secondary/dataset_resources.py``).

The CSV has a header row first; leading ``#`` lines are skipped, so an edited
preview can be saved back. Header cells are trimmed and must be unique, every
line has as many cells as the header.

- A new table gets one ``string`` column per header column, then the rows
  (``create_from_csv``): the create and its first rows succeed together.
- An existing table takes rows whose header columns it has; cells are converted
  to the column types and an empty cell is NULL (``typed_rows``).
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetInfo, DatasetSpec

# What one upload may carry: a single write request of the dataset service, which
# the NATS client sends as one message (the deployments' ``max_payload`` is 8 MiB).
MAX_CSV_BYTES = 8 * 1024 * 1024
TRUE = {"true", "t", "yes", "y", "1"}
FALSE = {"false", "f", "no", "n", "0"}


class CsvError(ValueError):
    """The CSV can't be read or doesn't fit the table; the message says why."""


def parse_csv(content: bytes) -> tuple[list[str], list[list[str]]]:
    """The header and the non-empty records of ``content``."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvError("CSV must be UTF-8 text") from exc
    lines = text.splitlines(keepends=True)
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    try:
        records = list(csv.reader(io.StringIO("".join(lines))))
    except csv.Error as exc:
        raise CsvError(f"invalid CSV: {exc}") from exc
    if not records or not any(h.strip() for h in records[0]):
        raise CsvError("CSV needs a header row")
    header = [h.strip() for h in records[0]]
    if len(set(header)) != len(header):
        raise CsvError("duplicate CSV columns")
    body = [r for r in records[1:] if r]
    for number, record in enumerate(body, start=2):
        if len(record) != len(header):
            raise CsvError(f"line {number} has {len(record)} cells for {len(header)} columns")
    return header, body


def convert(cell: str, column: ColumnSpec, line: int) -> Any:
    """``cell`` as a value of ``column``'s type; an empty cell is None."""
    if cell == "":
        return None
    try:
        if column.type in ("integer", "bigint"):
            return int(cell)
        if column.type == "double":
            return float(cell)
        if column.type == "boolean":
            lowered = cell.strip().lower()
            if lowered in TRUE:
                return True
            if lowered in FALSE:
                return False
            raise ValueError(cell)
        if column.type == "json":
            json.loads(cell)  # the adapter parses it again; fail here with the line
    except ValueError as exc:
        raise CsvError(
            f"line {line}: {cell!r} is not a valid {column.type} for {column.name!r}"
        ) from exc
    return cell


def typed_rows(info: DatasetInfo, header: list[str], body: list[list[str]]) -> list[dict[str, Any]]:
    """The records as rows of the table ``info``: its columns only, typed."""
    columns = {c.name: c for c in info.columns}
    unknown = [h for h in header if h not in columns]
    if unknown:
        raise CsvError(f"unknown columns: {', '.join(unknown)}")
    return [
        {h: convert(cell, columns[h], line) for h, cell in zip(header, record, strict=True)}
        for line, record in enumerate(body, start=2)
    ]


def create_from_csv(
    datasets: Any, namespace: str, name: str, header: list[str], body: list[list[str]]
) -> None:
    """Create ``namespace.name`` with one ``string`` column per header column, then
    append the records. A failed append drops the table: no half-made table."""
    spec = DatasetSpec(
        name=name,
        namespace=namespace,
        columns=tuple(ColumnSpec(name=h, type="string") for h in header),
    )
    datasets.create(spec)
    rows = [dict(zip(header, (c or None for c in record), strict=True)) for record in body]
    if not rows:
        return
    try:
        datasets.write(name, rows, namespace=namespace, mode="append")
    except Exception:
        datasets.drop(name, namespace=namespace)
        raise


__all__ = [
    "FALSE",
    "MAX_CSV_BYTES",
    "TRUE",
    "CsvError",
    "convert",
    "create_from_csv",
    "parse_csv",
    "typed_rows",
]
