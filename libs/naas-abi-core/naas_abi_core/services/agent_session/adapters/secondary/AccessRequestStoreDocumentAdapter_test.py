"""The access request store on the Document Service: SQLite, and PostgreSQL
with ``DOCUMENT_TEST_POSTGRES_DSN``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreDocumentAdapter import (
    ACCESS_REQUESTS,
    AccessRequestStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter_test import (
    root,  # noqa: F401 - the fixture: SQLite, and PostgreSQL when configured
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.tests.agent_session__access_request_store__generic_test import (
    GenericAccessRequestStoreTest,
    a_request,
)


def wired(documents) -> AccessRequestStoreDocumentAdapter:
    store = AccessRequestStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=documents))
    return store


class TestAccessRequestStoreDocument(GenericAccessRequestStoreTest):
    @pytest.fixture
    def store(self, root):  # noqa: F811
        return wired(root)


def test_the_store_lives_in_the_sessions_namespace(root):  # noqa: F811
    store = wired(root)
    request = store.create(a_request())
    documents = root.for_namespace(NAMESPACE)
    assert ACCESS_REQUESTS in set(documents.collections())
    stored = documents.get(ACCESS_REQUESTS, request.id)
    assert stored.data["_schema"] == 1
    assert stored.data["host"] == "api.example.com"
    assert "review_token" not in stored.data
    assert "never-stored" not in repr(stored.data)


def test_two_writers_one_wins(root):  # noqa: F811
    first, second = wired(root), wired(root)
    stored = first.create(a_request())
    first.put(stored.but(state="rejected"))
    with pytest.raises(StoreConflict):
        second.put(stored.but(state="approved"))
