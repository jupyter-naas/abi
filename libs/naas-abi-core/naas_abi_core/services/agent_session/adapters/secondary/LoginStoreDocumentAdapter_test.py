"""The login store on the Document Service: SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreDocumentAdapter import (
    LOGINS,
    ORDERS,
    LoginStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter_test import (
    root,  # noqa: F401 - the fixture: SQLite, and PostgreSQL when configured
)
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    LoginOrder,
)
from naas_abi_core.services.agent_session.tests.agent_session__login_store__generic_test import (
    GenericLoginStoreTest,
    a_login,
)


def wired(documents) -> LoginStoreDocumentAdapter:
    store = LoginStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=documents))
    return store


class TestLoginStoreDocument(GenericLoginStoreTest):
    @pytest.fixture
    def store(self, root):  # noqa: F811
        return wired(root)


def test_the_store_lives_in_the_sessions_namespace_with_its_indexes(root):  # noqa: F811
    store = wired(root)
    store.create_login(a_login("l1"))
    store.put_order(LoginOrder("alice", CLAUDE_CODE_TOKEN, ("l1",)))
    documents = root.for_namespace(NAMESPACE)
    assert {LOGINS, ORDERS} <= set(documents.collections())
    stored = documents.get(LOGINS, "l1").data
    assert stored["_schema"] == 1
    assert set(stored["sealed"]) == {"nonce", "ciphertext"}
    assert documents.get(ORDERS, f"alice#{CLAUDE_CODE_TOKEN}").data["entries"] == ["l1"]
    indexed = {
        name: {f.name for f in documents.collection_spec(name).fields if f.indexed}
        for name in (LOGINS, ORDERS)
    }
    assert indexed == {LOGINS: {"owner", "created_at"}, ORDERS: {"owner"}}


def test_an_unwired_store_says_so():
    with pytest.raises(RuntimeError, match="not wired"):
        LoginStoreDocumentAdapter().get_login("l1")
