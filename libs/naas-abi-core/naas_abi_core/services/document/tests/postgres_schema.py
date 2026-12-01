"""A PostgreSQL document adapter on a throwaway schema, for the tests of services that store documents.

Runs on the database the document tests use (``DOCUMENT_TEST_POSTGRES_DSN``). Without the variable, the test that asks
for it skips. With the variable set and the database down, the adapter does not open and the test fails, as the
document service's own PostgreSQL tests do.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest

DSN_VARIABLE = "DOCUMENT_TEST_POSTGRES_DSN"


@contextmanager
def throwaway_postgres_adapter(prefix: str = "document_test_") -> Iterator:
    """A ``DocumentSecondaryAdapterPostgreSQL`` on a new schema named ``<prefix><random hex>``, which is dropped
    afterwards."""
    dsn = os.environ.get(DSN_VARIABLE)
    if not dsn:
        pytest.skip(f"Set {DSN_VARIABLE} to run on PostgreSQL documents")
    import psycopg
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (
        DocumentSecondaryAdapterPostgreSQL,
    )
    from psycopg import sql

    schema = prefix + uuid4().hex
    adapter = None
    try:
        # Built inside the try: an adapter that fails while it provisions the schema still has the schema dropped.
        adapter = DocumentSecondaryAdapterPostgreSQL(dsn=dsn, schema=schema)
        yield adapter
    finally:
        try:
            if adapter is not None:
                adapter.close()
        finally:
            with psycopg.connect(dsn) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                        sql.Identifier(schema)
                    )
                )
