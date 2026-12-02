"""Rows per table of one namespace, in one ``UNION ALL`` count query, cached.

Shared by the workspace datasets (``/api/datasets/rows``, a table's page) and the
Platform resources adapter (``sysadmin/adapters/secondary/dataset_resources.py``).
The counts are a nicety: when the query fails, the caller gets None and lists the
tables without them.

A count reads every table it names, so it is never recomputed while the namespace
is unchanged: the counts are kept per namespace with its ``namespace_version``
(the last snapshot that changed one of its tables) and a new version counts again.
Callers asking for the same namespace at once wait for one count instead of each
starting their own: a count is not cancelled when its caller gives up, so parallel
copies of it only pile up on the dataset service. Counts are the tables' facts,
not the caller's: each caller passes only the tables it may list.
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Iterable
from typing import Any

from naas_abi_core import logger


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class _Counted:
    """One namespace's counts at one version."""

    __slots__ = ("version", "rows")

    def __init__(self, version: int, rows: dict[str, int]) -> None:
        self.version = version
        self.rows = rows


class _Store:
    """The counts of one dataset service, and one lock per namespace."""

    def __init__(self) -> None:
        self.counted: dict[str, _Counted] = {}
        self.locks: dict[str, threading.Lock] = {}
        self.guard = threading.Lock()

    def lock(self, namespace: str) -> threading.Lock:
        with self.guard:
            return self.locks.setdefault(namespace, threading.Lock())


_stores: weakref.WeakKeyDictionary[Any, _Store] = weakref.WeakKeyDictionary()
_stores_guard = threading.Lock()


def _store_of(datasets: Any) -> _Store | None:
    with _stores_guard:
        try:
            store = _stores.get(datasets)
            if store is None:
                store = _stores[datasets] = _Store()
            return store
        except TypeError:  # not weak-referenceable: count without a cache
            return None


def _version(datasets: Any, namespace: str) -> int | None:
    try:
        version = datasets.namespace_version(namespace)
    except Exception as exc:  # noqa: BLE001 - no version: count, do not cache
        logger.debug(f"datasets: no version for {namespace} ({type(exc).__name__})")
        return None
    return version if isinstance(version, int) else None


def _count(datasets: Any, namespace: str, tables: list[str]) -> dict[str, int] | None:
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


def count_rows(datasets: Any, namespace: str, names: Iterable[str]) -> dict[str, int] | None:
    """``{table: rows}`` for ``names`` in ``namespace``, or None when the count fails.

    ``datasets`` is the engine's ``DatasetService`` (anything with its ``query``;
    with its ``namespace_version`` too, the counts are kept until the namespace
    changes). Only the tables not counted at the current version are counted.
    """
    tables = list(dict.fromkeys(names))
    if not tables:
        return {}
    store = _store_of(datasets)
    if store is None:
        return _count(datasets, namespace, tables)
    with store.lock(namespace):
        version = _version(datasets, namespace)
        known = store.counted.get(namespace)
        if known is None or version is None or known.version != version:
            known = None
        missing = [name for name in tables if known is None or name not in known.rows]
        if missing:
            found = _count(datasets, namespace, missing)
            if found is None:
                if known is None:
                    return None
                # The cached ones still answer; the others stay uncounted.
                return {name: known.rows[name] for name in tables if name in known.rows}
            rows = {**(known.rows if known else {}), **found}
            if version is not None:
                store.counted[namespace] = _Counted(version, rows)
        else:
            rows = known.rows if known else {}
        return {name: rows[name] for name in tables if name in rows}
