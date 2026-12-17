"""The session store on the Document Service: SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``."""

from __future__ import annotations

import os
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_from_data,
    session_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    EVENTS,
    NAMESPACE,
    SESSIONS,
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.tests.agent_session__session_store__generic_test import (
    GenericSessionStoreTest,
    a_session,
    an_event,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService


def _postgres_root():
    dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run on PostgreSQL documents")
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (
        DocumentSecondaryAdapterPostgreSQL,
    )

    adapter = DocumentSecondaryAdapterPostgreSQL(
        dsn=dsn, schema="agent_session_test_" + uuid4().hex
    )
    return DocumentService._for_engine(adapter), adapter


@pytest.fixture(params=["sqlite", "postgresql"])
def root(request, tmp_path):
    """The engine's document root, as ``wire_services`` hands it over."""
    if request.param == "sqlite":
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        root = DocumentService._for_engine(adapter)
    else:
        root, adapter = _postgres_root()
    yield root
    adapter.close()


def wired(root) -> SessionStoreDocumentAdapter:
    store = SessionStoreDocumentAdapter()
    store.wire_services(SimpleNamespace(document=root))
    return store


class TestSessionStoreDocument(GenericSessionStoreTest):
    @pytest.fixture
    def store(self, root):
        return wired(root)


def test_the_store_lives_in_its_namespace_with_its_indexes(root):
    store = wired(root)
    store.create_session(a_session("s1"))
    store.append_event(an_event("s1", 1))
    documents = root.for_namespace(NAMESPACE)
    assert set(documents.collections()) == {SESSIONS, EVENTS}
    assert documents.exists(EVENTS, "s1#00000000000000000001")
    assert documents.get(SESSIONS, "s1").data["_schema"] == 2
    assert documents.get(EVENTS, "s1#00000000000000000001").data["_schema"] == 1
    indexed = {
        name: {f.name for f in documents.collection_spec(name).fields if f.indexed}
        for name in (SESSIONS, EVENTS)
    }
    assert indexed == {
        SESSIONS: {"owner", "workspace_id", "state", "created_at", "wait_until"},
        EVENTS: {"session_id", "seq"},
    }


def test_two_writers_never_store_one_seq_twice(root):
    first, second = wired(root), wired(root)
    first.append_event(an_event("s1", 1))
    with pytest.raises(StoreConflict):
        second.append_event(an_event("s1", 1))
    second.append_event(an_event("s1", 2))
    assert [e.seq for e in first.read_events("s1")] == [1, 2]


def test_an_unwired_store_says_so():
    with pytest.raises(RuntimeError, match="not wired"):
        SessionStoreDocumentAdapter().get_session("s1")


@pytest.mark.parametrize(
    ("acp_session_id", "machine_id", "credential"),
    [
        # Started on ABI before own logins: the organisation's key.
        ("acp-1", None, "organisation"),
        # On a machine: the node's credentials, not one of ABI's.
        ("acp-1", "m1", None),
        # Never started: none chosen yet.
        (None, None, None),
    ],
)
def test_a_session_of_schema_1_reads_with_its_credential(
    acp_session_id, machine_id, credential
):
    data = session_to_data(
        replace(a_session("s1"), acp_session_id=acp_session_id, machine_id=machine_id)
    )
    data["_schema"] = 1
    del data["credential"]
    assert session_from_data(data, 1).credential == credential


def test_a_session_keeps_its_credential_never_a_value():
    data = session_to_data(replace(a_session("s1"), credential="login-1"))
    assert data["credential"] == "login-1"
    assert session_from_data(data, 1).credential == "login-1"


def test_a_request_keeps_whether_another_service_took_its_wait():
    session = replace(
        a_session("s1"),
        open_requests=(("r-1", "permission"), ("r-2", "question")),
        taken_requests=("r-2",),
    )
    data = session_to_data(session)
    assert [request["taken"] for request in data["open_requests"]] == [False, True]
    assert session_from_data(data, data["_schema"]).taken_requests == ("r-2",)


def test_a_session_keeps_where_its_branch_is_cut_from():
    session = replace(
        a_session("s1"),
        repository="github:acme/app",
        branch="t/1",
        cut_from=("family/7", "main"),
    )
    data = session_to_data(session)
    assert data["cut_from"] == ["family/7", "main"]
    read = session_from_data(data, 1)
    assert (read.repository, read.cut_from) == ("github:acme/app", ("family/7", "main"))
    # A session stored before: the default branch.
    del data["cut_from"]
    assert session_from_data(data, 1).cut_from == ()
