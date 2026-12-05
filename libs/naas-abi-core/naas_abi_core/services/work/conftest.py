"""Fixtures of the work service's tests.

- `anyio_backend`: async tests run on asyncio. Each test module marks itself `pytestmark = pytest.mark.anyio`.
- `document_root`: the engine's document root on SQLite (a temporary file) and on PostgreSQL
  (`DOCUMENT_TEST_POSTGRES_DSN`, a throwaway schema; skipped when the variable is not set, failed when the database
  does not answer). A test that asks for it, or for a fixture built on it, runs once on each database.
- `work_store`: the work service's `WorkStore` on that root, with the change events of the host
  (`OutboxChangeEvents`): each write of a project's or a workspace's documents puts its event in the outbox.
- `object_storage`: an object storage service on the file-system adapter, in a temporary folder.

To bind a contract to the document adapters, subclass it and build the adapter from `work_store`; to bind it to the
in-memory adapter, subclass it again and build the in-memory adapter.
"""

from collections.abc import Iterator

import pytest

from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.document.tests.postgres_schema import (
    throwaway_postgres_adapter,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(params=["sqlite", "postgresql"])
def document_root(request, tmp_path) -> Iterator[DocumentService]:
    if request.param == "sqlite":
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        try:
            yield DocumentService._for_engine(adapter)
        finally:
            adapter.close()
    else:
        with throwaway_postgres_adapter("work_test_") as postgres:
            yield DocumentService._for_engine(postgres)


@pytest.fixture
def work_store(document_root) -> WorkStore:
    return WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents())


@pytest.fixture
def object_storage(tmp_path) -> ObjectStorageService:
    return ObjectStorageService(
        ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects"))
    )
