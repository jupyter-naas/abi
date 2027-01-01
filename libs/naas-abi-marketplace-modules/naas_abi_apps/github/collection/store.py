"""Writes of the collection: dataset rows in batches, item contents as objects.

Rows are upserted on each table's primary key (``mode="upsert"``), so a
second run updates the rows it collects again instead of adding them. A batch
never holds two rows of the same key (the last one wins): the dataset service
refuses duplicates within one upsert.
"""

from __future__ import annotations

import json
from typing import Any

from naas_abi_apps.github.collection.mapping import split_key
from naas_abi_apps.github.collection.tables import (
    GITHUB_DATASET_NAMESPACE,
    SYNC_STATE_V1,
    TABLE_PRIMARY_KEYS,
    TABLE_SPECS,
)
from naas_abi_sdk.services.errors import ServiceError

BATCH_SIZE = 200
DATASET_ALREADY_EXISTS = "DATASET_ALREADY_EXISTS"


def dedupe_rows(
    rows: list[dict[str, Any]], key_columns: tuple[str, ...]
) -> list[dict[str, Any]]:
    """The last row of each primary key, in first-seen order."""
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        merged[tuple(row.get(column) for column in key_columns)] = row
    return list(merged.values())


class CollectionStore:
    """The dataset tables and object storage of one collection run.

    ``add`` buffers rows per table and writes a table's batch once it holds
    ``batch_size`` rows; ``flush`` writes what is left. Call ``flush`` before
    ``write_sync_state``: a scope's mark moves only once its rows are written.
    """

    def __init__(
        self, dataset: Any, storage: Any, *, batch_size: int = BATCH_SIZE
    ) -> None:
        self.dataset = dataset
        self.storage = storage
        self.batch_size = batch_size
        self.pending: dict[str, list[dict[str, Any]]] = {}
        self.written: dict[str, int] = {}
        self.objects = 0

    async def ensure_tables(self) -> None:
        """Create the tables that are missing (another replica may create one
        first: that is not an error)."""
        existing = {
            str(info.name).lower()
            for info in await self.dataset.list(namespace=GITHUB_DATASET_NAMESPACE)
        }
        for spec in TABLE_SPECS:
            if spec.name.lower() in existing:
                continue
            try:
                await self.dataset.create(spec)
            except ServiceError as exc:
                if getattr(exc, "code", "") != DATASET_ALREADY_EXISTS:
                    raise

    async def sync_states(self) -> dict[str, dict[str, Any]]:
        """Every ``sync_state_v1`` row, by scope (a few rows: one per
        repository and board)."""
        result = await self.dataset.query(
            f"SELECT scope, last_synced_at, backfilled_at FROM {SYNC_STATE_V1}",  # nosec B608
            namespace=GITHUB_DATASET_NAMESPACE,
        )
        return {str(row["scope"]): dict(row) for row in result.rows if row.get("scope")}

    async def put_content(self, key: str, content: dict[str, Any]) -> None:
        """One item's full content, as JSON, at ``key`` (overwritten)."""
        prefix, name = split_key(key)
        payload = json.dumps(content, indent=2, ensure_ascii=False, default=str)
        await self.storage.put_object(prefix, name, payload.encode("utf-8"))
        self.objects += 1

    async def add(self, table: str, row: dict[str, Any]) -> None:
        rows = self.pending.setdefault(table, [])
        rows.append(row)
        if len(rows) >= self.batch_size:
            await self._write(table)

    async def flush(self) -> None:
        for table in list(self.pending):
            await self._write(table)

    async def write_sync_state(self, row: dict[str, Any]) -> None:
        await self.flush()
        await self.dataset.write(
            SYNC_STATE_V1, [row], namespace=GITHUB_DATASET_NAMESPACE, mode="upsert"
        )

    async def _write(self, table: str) -> None:
        rows = self.pending.pop(table, [])
        if not rows:
            return
        unique = dedupe_rows(rows, TABLE_PRIMARY_KEYS[table])
        await self.dataset.write(
            table, unique, namespace=GITHUB_DATASET_NAMESPACE, mode="upsert"
        )
        self.written[table] = self.written.get(table, 0) + len(unique)
