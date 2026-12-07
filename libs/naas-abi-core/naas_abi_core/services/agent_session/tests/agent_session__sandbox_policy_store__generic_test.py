"""The ``SandboxPolicyStore`` contract: each adapter's test subclasses
``GenericSandboxPolicyStoreTest`` and gives a ``store`` fixture on an empty
store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    AllowedHost,
    HostPattern,
    SandboxPolicyDocument,
    SandboxPolicyStore,
)

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
ORG = "abi:nexus:organization/org-1"
WS = "abi:nexus:organization/org-1/nexus:workspace/ws-1"
PROJECT = WS + "/work:project/p-1"


def a_floor(**changes) -> SandboxPolicyDocument:
    document = SandboxPolicyDocument(
        container=ORG,
        allowed=(
            AllowedHost(host="pypi.org"),
            AllowedHost(
                host="*.example.com",
                port=8443,
                binaries=("/usr/bin/curl", "/usr/bin/python3"),
                protocol="rest",
                access="read-only",
                note="Docs",
            ),
            AllowedHost(
                host="db.example.com", port=5432, protocol="tcp", access="full"
            ),
        ),
        blocked=(HostPattern(host="*.bad.example"), HostPattern("evil.example", 443)),
        may_allow=(HostPattern("*.example.com"), HostPattern("pypi.org")),
        access_requests=False,
        updated_by="alice",
        updated_at=T0,
    )
    return document.but(**changes)


class GenericSandboxPolicyStoreTest:
    @pytest.fixture
    def store(self) -> SandboxPolicyStore:
        raise NotImplementedError

    def test_none_until_stored(self, store):
        assert store.get(ORG) is None

    def test_a_document_is_stored_whole_at_version_one(self, store):
        stored = store.put(a_floor())
        assert stored.version >= 1
        assert store.get(ORG) == stored
        assert stored == a_floor(version=stored.version)

    def test_version_zero_creates_only(self, store):
        store.put(a_floor())
        with pytest.raises(StoreConflict):
            store.put(a_floor())

    def test_a_write_at_another_version_loses(self, store):
        first = store.put(a_floor())
        second = store.put(first.but(blocked=()))
        assert second.version > first.version
        assert store.get(ORG).blocked == ()
        with pytest.raises(StoreConflict):
            store.put(first.but(allowed=()))
        assert store.get(ORG) == second

    def test_one_document_per_container(self, store):
        store.put(a_floor())
        store.put(
            SandboxPolicyDocument(container=WS, blocked=(HostPattern("x.example"),))
        )
        store.put(SandboxPolicyDocument(container=PROJECT))
        assert store.get(WS).blocked == (HostPattern("x.example"),)
        assert store.get(PROJECT).allowed == ()
        assert store.get(ORG).access_requests is False
        assert store.get(WS).access_requests is True
        assert store.get(WS + "/work:project/p-2") is None

    def test_a_failure_is_first_once_per_sandbox_and_hash(self, store):
        assert store.first_failure("w1.e1", "hash-a", T0) is True
        assert store.first_failure("w1.e1", "hash-a", T0) is False
        assert store.first_failure("w1.e1", "hash-b", T0) is True
        assert store.first_failure("w1.e2", "hash-a", T0) is True

    def test_the_failures_of_gone_sandboxes_are_forgotten(self, store):
        for sandbox, policy_hash in (
            ("w1.e1", "hash-a"),
            ("w1.e1", "compose:KeyError"),
            ("w1.e2", "hash-a"),
            ("w1.e3", "hash-a"),
        ):
            store.first_failure(sandbox, policy_hash, T0)
        assert store.forget_failures({"w1.e2"}) == 3
        assert store.forget_failures({"w1.e2"}) == 0
        # A live sandbox keeps its failure; a gone one's is first again.
        assert store.first_failure("w1.e2", "hash-a", T0) is False
        assert store.first_failure("w1.e1", "hash-a", T0) is True

    def test_a_record_is_first_once(self, store):
        assert store.first_record("3f0c-uid-1", T0) is True
        assert store.first_record("3f0c-uid-1", T0) is False
        assert store.first_record("3f0c-uid-2", T0) is True
        # A key of any text, as long as the store keeps it.
        assert store.first_record("gap:1765000000000:12", T0) is True
        assert store.first_record("gap:1765000000000:12", T0) is False

    def test_old_record_marks_are_forgotten(self, store):
        later = T0 + timedelta(days=2)
        store.first_record("old", T0)
        store.first_record("new", later)
        assert store.forget_records(T0 + timedelta(days=1)) == 1
        assert store.forget_records(T0 + timedelta(days=1)) == 0
        assert store.first_record("old", later) is True
        assert store.first_record("new", later) is False

    def test_an_unmarked_record_is_first_again(self, store):
        assert store.first_record("3f0c-uid-1", T0) is True
        store.unmark_record("3f0c-uid-1")
        assert store.first_record("3f0c-uid-1", T0) is True
        store.unmark_record("never-marked")  # nothing, no error


class TestSandboxPolicyStoreInMemory(GenericSandboxPolicyStoreTest):
    @pytest.fixture
    def store(self):
        return SandboxPolicyStoreInMemoryAdapter()
