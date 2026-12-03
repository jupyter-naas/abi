"""The machine store on the Document Service: SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreDocumentAdapter import (
    CODES,
    MACHINES,
    MachineStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter_test import (
    root,  # noqa: F401 - the fixture: SQLite, and PostgreSQL when configured
)
from naas_abi_core.services.agent_session.tests.agent_session__machine_store__generic_test import (
    GenericMachineStoreTest,
    a_code,
    a_machine,
)


def wired(documents) -> MachineStoreDocumentAdapter:
    store = MachineStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=documents))
    return store


class TestMachineStoreDocument(GenericMachineStoreTest):
    @pytest.fixture
    def store(self, root):  # noqa: F811
        return wired(root)


def test_the_store_lives_in_the_sessions_namespace_with_its_indexes(root):  # noqa: F811
    store = wired(root)
    store.create_machine(a_machine("m1"))
    code = store.create_code(a_code())
    documents = root.for_namespace(NAMESPACE)
    assert {MACHINES, CODES} <= set(documents.collections())
    assert documents.get(MACHINES, "m1").data["_schema"] == 1
    # The code's document is named by its SHA-256 and holds no code.
    stored = documents.get(CODES, code.digest)
    assert "ACDE" not in str(stored.data)
    indexed = {
        name: {f.name for f in documents.collection_spec(name).fields if f.indexed}
        for name in (MACHINES, CODES)
    }
    assert indexed == {
        MACHINES: {"owner", "state", "created_at", "subject_token"},
        CODES: {"owner"},
    }


def test_an_unwired_store_says_so():
    with pytest.raises(RuntimeError, match="not wired"):
        MachineStoreDocumentAdapter().get_machine("m1")
