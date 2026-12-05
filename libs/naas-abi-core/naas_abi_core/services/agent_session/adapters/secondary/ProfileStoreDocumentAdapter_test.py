"""The profile store on the Document Service: SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (
    PROFILES,
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter_test import (
    root,  # noqa: F401 - the fixture: SQLite, and PostgreSQL when configured
)
from naas_abi_core.services.agent_session.tests.agent_session__profile_store__generic_test import (
    GenericProfileStoreTest,
    a_profile,
)


def wired(documents) -> ProfileStoreDocumentAdapter:
    store = ProfileStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=documents))
    return store


class TestProfileStoreDocument(GenericProfileStoreTest):
    @pytest.fixture
    def store(self, root):  # noqa: F811
        return wired(root)


def test_the_store_lives_in_the_sessions_namespace_with_its_index(root):  # noqa: F811
    store = wired(root)
    store.create(a_profile())
    documents = root.for_namespace(NAMESPACE)
    assert PROFILES in set(documents.collections())
    stored = documents.get(PROFILES, "ws-1:reviewer")
    assert stored.data["_schema"] == 1
    assert stored.data["secrets"] == {"model_key": "FAKE_MODEL_KEY"}
    indexed = {f.name for f in documents.collection_spec(PROFILES).fields if f.indexed}
    assert indexed == {"workspace_id"}


def test_an_unwired_store_says_so():
    with pytest.raises(RuntimeError, match="not wired"):
        ProfileStoreDocumentAdapter().get("ws-1", "reviewer")
