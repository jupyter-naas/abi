"""The sandbox policy store on the Document Service: SQLite, and PostgreSQL
with ``DOCUMENT_TEST_POSTGRES_DSN``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreDocumentAdapter import (
    FAILURES,
    SANDBOX_POLICIES,
    SandboxPolicyStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter_test import (
    root,  # noqa: F401 - the fixture: SQLite, and PostgreSQL when configured
)
from naas_abi_core.services.agent_session.tests.agent_session__sandbox_policy_store__generic_test import (
    ORG,
    T0,
    GenericSandboxPolicyStoreTest,
    a_floor,
)


def wired(documents) -> SandboxPolicyStoreDocumentAdapter:
    store = SandboxPolicyStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=documents))
    return store


class TestSandboxPolicyStoreDocument(GenericSandboxPolicyStoreTest):
    @pytest.fixture
    def store(self, root):  # noqa: F811
        return wired(root)


def test_the_store_lives_in_the_sessions_namespace(root):  # noqa: F811
    store = wired(root)
    store.put(a_floor())
    store.first_failure("w1.e1", "hash-a", T0)
    documents = root.for_namespace(NAMESPACE)
    assert {SANDBOX_POLICIES, FAILURES} <= set(documents.collections())
    stored = documents.get(SANDBOX_POLICIES, ORG)
    assert stored.data["_schema"] == 1
    assert stored.data["container"] == ORG
    assert documents.exists(FAILURES, "w1.e1@hash-a")


def test_two_writers_one_wins(root):  # noqa: F811
    from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict

    first, second = wired(root), wired(root)
    stored = first.put(a_floor())
    first.put(stored.but(blocked=()))
    with pytest.raises(StoreConflict):
        second.put(stored.but(allowed=()))


def test_an_unwired_store_says_so():
    with pytest.raises(RuntimeError, match="not wired"):
        SandboxPolicyStoreDocumentAdapter().get(ORG)
