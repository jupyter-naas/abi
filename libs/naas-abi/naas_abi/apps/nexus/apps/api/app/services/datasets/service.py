from __future__ import annotations

import contextvars
import dataclasses
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import UTC
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.datasets.csv_tables import (
    MAX_CSV_BYTES,
    CsvError,
    create_from_csv,
    parse_csv,
    typed_rows,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.datasets__schema import (
    DatasetColumnData,
    DatasetCsvError,
    DatasetCsvTooLargeError,
    DatasetInfoData,
    DatasetPartitionData,
    DatasetQueryResultData,
    DatasetQueryTimeoutError,
    DatasetServiceUnavailableError,
    DatasetSnapshotData,
    InvalidDatasetIdentifierError,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.row_counts import count_rows
from naas_abi.apps.nexus.apps.api.app.services.datasets.sql_safe import (
    DEFAULT_PREVIEW_LIMIT,
    DEFAULT_QUERY_LIMIT,
    MAX_PREVIEW_LIMIT,
    MAX_QUERY_LIMIT,
    assert_read_only_sql,
    clamp_limit,
    preview_sql,
    wrap_limit,
)
from naas_abi_core.services.dataset.DatasetPort import (
    IDENTIFIER_PATTERN,
    DatasetAlreadyExistsError,
    DatasetInfo,
    DatasetNotFoundError,
    DatasetSchemaError,
    DatasetStats,
    WriteMode,
)
from naas_abi_core.services.dataset.DatasetService import DatasetService

_IDENTIFIER = re.compile(IDENTIFIER_PATTERN)
_QUERY_TIMEOUT_SECONDS = 15.0
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="nexus-datasets")
logger = logging.getLogger(__name__)


class DatasetsService:
    """The catalog, SQL and CSV writes over the engine's DatasetService.

    Writes go through the kernel service in the caller's call context, so the
    kernel's IAM decides them too (``dataset:Create``, ``Write``, ``Drop``)."""

    def __init__(self, dataset: DatasetService | None):
        self._dataset = dataset

    def list(self, *, namespace: str | None = None) -> list[DatasetInfoData]:
        """The catalog's tables (``namespace``'s alone if given), without their
        stats: the caller keeps the ones it may list, then asks ``with_stats``."""
        dataset = self._require_dataset()
        if namespace is not None:
            self._require_identifier("namespace", namespace)
        return [self._to_info(item) for item in dataset.list(namespace=namespace)]

    def with_stats(self, infos: list[DatasetInfoData]) -> list[DatasetInfoData]:
        """``infos`` with their last change and size (``_with_stats``), read for
        their own namespace when they share one; several namespaces take one
        catalog read, which keeps only ``infos``' tables."""
        namespaces = {info.namespace for info in infos}
        only = next(iter(namespaces)) if len(namespaces) == 1 else None
        return self._with_stats(infos, namespace=only)

    def row_counts(self, items: list[DatasetInfoData]) -> dict[tuple[str, str], int]:
        """Rows per ``(namespace, name)`` of ``items`` alone, best effort: one count
        query per namespace, kept until the namespace changes (``row_counts.py``).

        A namespace whose count fails is left out (its tables have no count).
        """
        dataset = self._require_dataset()
        names: dict[str, list[str]] = {}
        for item in items:
            names.setdefault(item.namespace, []).append(item.name)
        counts: dict[tuple[str, str], int] = {}
        for namespace, tables in names.items():
            found = count_rows(dataset, namespace, tables)
            for name, rows in (found or {}).items():
                counts[(namespace, name)] = rows
        return counts

    def describe(self, name: str, *, namespace: str) -> DatasetInfoData:
        dataset = self._require_dataset()
        self._require_identifier("name", name)
        self._require_identifier("namespace", namespace)
        info = self._to_info(dataset.describe(name, namespace=namespace))
        return self._with_stats([info], namespace=info.namespace)[0]

    def history(self, name: str, *, namespace: str) -> list[DatasetSnapshotData]:
        """The snapshots that created or changed the table, oldest first: each
        one a ``snapshot_id`` for ``preview`` and ``query``."""
        dataset = self._require_dataset()
        self._require_identifier("name", name)
        self._require_identifier("namespace", namespace)
        return [
            DatasetSnapshotData(
                snapshot_id=item.snapshot_id, created_at=item.created_at.astimezone(UTC)
            )
            for item in dataset.history(name, namespace=namespace)
        ]

    def create_from_csv(self, name: str, *, namespace: str, content: bytes) -> DatasetInfoData:
        """A new table ``namespace.name`` from CSV: one text column per header
        column, then the rows. ``DatasetAlreadyExistsError`` if it exists."""
        dataset = self._require_dataset()
        self._require_identifier("name", name)
        self._require_identifier("namespace", namespace)
        header, body = self._parse(content)
        bad = [h for h in header if not _IDENTIFIER.fullmatch(h)]
        if bad:
            raise DatasetCsvError(
                f"Column {bad[0]!r} must start with a letter, then letters, digits or underscores"
            )
        if self._exists(dataset, name, namespace):
            raise DatasetAlreadyExistsError(name, namespace)
        try:
            create_from_csv(dataset, namespace, name, header, body)
        except (DatasetSchemaError, ValueError) as exc:  # pydantic errors are ValueErrors
            raise DatasetCsvError(str(exc)) from exc
        return self.describe(name, namespace=namespace)

    def upload_csv(
        self, name: str, *, namespace: str, content: bytes, mode: WriteMode
    ) -> DatasetInfoData:
        """CSV rows into the existing table ``namespace.name``: added after its
        rows (``append``) or in their place (``replace``). Header columns must be
        the table's; cells are converted to the column types."""
        dataset = self._require_dataset()
        self._require_identifier("name", name)
        self._require_identifier("namespace", namespace)
        header, body = self._parse(content)
        info = dataset.describe(name, namespace=namespace)
        try:
            rows = typed_rows(info, header, body)
            dataset.write(name, rows, namespace=namespace, mode=mode)
        except (CsvError, DatasetSchemaError, ValueError) as exc:
            raise DatasetCsvError(str(exc)) from exc
        return self.describe(name, namespace=namespace)

    def drop(self, name: str, *, namespace: str) -> None:
        """Drop ``namespace.name``: ``DatasetNotFoundError`` if there is none."""
        dataset = self._require_dataset()
        self._require_identifier("name", name)
        self._require_identifier("namespace", namespace)
        dataset.drop(name, namespace=namespace)

    @staticmethod
    def _parse(content: bytes) -> tuple[list[str], list[list[str]]]:
        if len(content) > MAX_CSV_BYTES:
            raise DatasetCsvTooLargeError(len(content), MAX_CSV_BYTES)
        try:
            return parse_csv(content)
        except CsvError as exc:
            raise DatasetCsvError(str(exc)) from exc

    @staticmethod
    def _exists(dataset: DatasetService, name: str, namespace: str) -> bool:
        try:
            dataset.describe(name, namespace=namespace)
        except DatasetNotFoundError:
            return False
        return True

    def _with_stats(
        self, infos: list[DatasetInfoData], *, namespace: str | None
    ) -> list[DatasetInfoData]:
        """``infos`` with their last change and size, best effort: a backend
        without stats (``NotImplementedError``) or a failure leaves them None
        and the listing still answers."""
        if not infos:
            return infos
        try:
            stats: dict[tuple[str, str], DatasetStats] = {
                (item.namespace, item.name): item
                for item in self._require_dataset().stats(namespace=namespace)
            }
        except NotImplementedError:
            return infos
        except Exception as exc:  # noqa: BLE001 - optional figures, never fail the list
            logger.warning("Dataset stats unavailable: %s", type(exc).__name__)
            return infos
        out = []
        for info in infos:
            item = stats.get((info.namespace, info.name))
            if item is not None:
                info = dataclasses.replace(
                    info,
                    updated_at=(item.updated_at.astimezone(UTC) if item.updated_at else None),
                    size_bytes=item.size_bytes,
                )
            out.append(info)
        return out

    def preview(
        self,
        name: str,
        *,
        namespace: str,
        limit: int | None = None,
        snapshot_id: int | None = None,
    ) -> DatasetQueryResultData:
        self.describe(name, namespace=namespace)
        capped = clamp_limit(limit, default=DEFAULT_PREVIEW_LIMIT, maximum=MAX_PREVIEW_LIMIT)
        return self._execute(
            preview_sql(name, capped),
            namespace=namespace,
            snapshot_id=snapshot_id,
            limit=capped,
            wrap=False,
        )

    def query(
        self,
        sql: str,
        *,
        namespace: str,
        limit: int | None = None,
        snapshot_id: int | None = None,
    ) -> DatasetQueryResultData:
        self._require_dataset()
        self._require_identifier("namespace", namespace)
        cleaned = assert_read_only_sql(sql)
        capped = clamp_limit(limit, default=DEFAULT_QUERY_LIMIT, maximum=MAX_QUERY_LIMIT)
        return self._execute(
            cleaned,
            namespace=namespace,
            snapshot_id=snapshot_id,
            limit=capped,
            wrap=True,
        )

    def _execute(
        self,
        sql: str,
        *,
        namespace: str,
        snapshot_id: int | None,
        limit: int,
        wrap: bool,
    ) -> DatasetQueryResultData:
        dataset = self._require_dataset()
        statement = wrap_limit(sql, limit) if wrap else sql
        # In the caller's call context: the kernel decides each dataset for them.
        future = _executor.submit(
            contextvars.copy_context().run,
            dataset.query,
            statement,
            namespace=namespace,
            snapshot_id=snapshot_id,
        )
        try:
            result = future.result(timeout=_QUERY_TIMEOUT_SECONDS)
        except FuturesTimeout as exc:
            raise DatasetQueryTimeoutError(_QUERY_TIMEOUT_SECONDS) from exc
        rows = [_jsonable_row(row) for row in result.rows]
        truncated = wrap and len(rows) >= limit
        return DatasetQueryResultData(
            columns=list(result.columns),
            rows=rows,
            truncated=truncated,
            limit=limit,
        )

    def _require_dataset(self) -> DatasetService:
        if self._dataset is None:
            raise DatasetServiceUnavailableError()
        return self._dataset

    @staticmethod
    def _require_identifier(label: str, value: str) -> str:
        text = str(value).strip()
        if not _IDENTIFIER.fullmatch(text):
            raise InvalidDatasetIdentifierError(label, value)
        return text

    @staticmethod
    def _to_info(info: DatasetInfo) -> DatasetInfoData:
        return DatasetInfoData(
            name=info.name,
            namespace=info.namespace,
            columns=tuple(DatasetColumnData(name=col.name, type=col.type) for col in info.columns),
            partitions=tuple(
                DatasetPartitionData(column=part.column, transform=part.transform)
                for part in info.partitions
            ),
            primary_key=info.primary_key,
            snapshot_id=info.snapshot_id,
            location=info.location,
        )


def _jsonable_row(row: dict[str, Any]) -> dict[str, Any]:
    from decimal import Decimal

    out: dict[str, Any] = {}
    for key, value in row.items():
        if hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif isinstance(value, (bytes, bytearray)):
            out[key] = value.decode("utf-8", errors="replace")
        elif isinstance(value, Decimal):
            out[key] = float(value)
        elif isinstance(value, (int, float, str, bool)) or value is None:
            out[key] = value
        else:
            out[key] = str(value)
    return out
