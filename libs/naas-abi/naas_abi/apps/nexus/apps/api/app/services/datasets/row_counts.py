"""Rows per table of one namespace, in one ``UNION ALL`` count query.

Shared by the workspace datasets list (``/api/datasets``) and the Platform
resources adapter (``sysadmin/adapters/secondary/dataset_resources.py``). The
counts are a nicety: when the query fails, the caller gets None and lists the
tables without them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from naas_abi_core import logger


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def count_rows(datasets: Any, namespace: str, names: Iterable[str]) -> dict[str, int] | None:
    """``{table: rows}`` for ``names`` in ``namespace``, or None when the count fails.

    ``datasets`` is the engine's ``DatasetService`` (anything with its ``query``).
    """
    tables = list(dict.fromkeys(names))
    if not tables:
        return {}
    sql = " UNION ALL ".join(
        "SELECT '{}' AS t, COUNT(*) AS n FROM {}".format(  # nosec B608 - identifiers
            name.replace("'", "''"), _quote(name)
        )
        for name in tables
    )
    try:
        result = datasets.query(sql, namespace=namespace)
    except Exception as exc:  # noqa: BLE001 - counts are a nicety; the list still works
        logger.debug(f"datasets: no row counts for {namespace} ({type(exc).__name__})")
        return None
    return {str(row["t"]): int(row["n"]) for row in result.rows}
