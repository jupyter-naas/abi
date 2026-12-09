"""The ``AccessRequestStore`` contract: each adapter's test subclasses
``GenericAccessRequestStoreTest`` and gives a ``store`` fixture on an empty
store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    APPROVED,
    PENDING,
    REJECTED,
    AccessRequest,
    AccessRequestStore,
    request_id,
)
from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreInMemoryAdapter import (
    AccessRequestStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    DraftChunk,
    Placement,
)

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
WS = "abi:nexus:organization/org-1/nexus:workspace/ws-1"


def a_request(
    chunk_id: str = "chunk-1",
    *,
    sandbox_id: str = "w1.a",
    placement: Placement = Placement("org-1", "ws-1"),
    minutes: int = 0,
    host: str = "api.example.com",
) -> AccessRequest:
    return AccessRequest.of_chunk(
        DraftChunk(
            id=chunk_id,
            host=host,
            port=8443,
            binary="/usr/bin/curl",
            rule_name=f"allow_{host}_8443",
            binaries=("/usr/bin/curl",),
            review_token="never-stored",
        ),
        sandbox_id=sandbox_id,
        session_id=f"s-{sandbox_id}",
        owner="u-owen",
        container=placement.container(),
        placement=placement,
        at=T0 + timedelta(minutes=minutes),
    )


class GenericAccessRequestStoreTest:
    @pytest.fixture
    def store(self) -> AccessRequestStore:
        raise NotImplementedError

    def test_none_until_created(self, store):
        assert store.get(request_id("w1.a", "chunk-1")) is None

    def test_a_request_round_trips(self, store):
        stored = store.create(a_request())
        assert stored.version >= 1
        got = store.get(stored.id)
        assert got == stored
        assert got.placement == Placement("org-1", "ws-1")
        assert got.rule["binaries"] == ["/usr/bin/curl"]
        assert got.created_at == T0
        assert "never-stored" not in repr(got)

    def test_create_is_create_only(self, store):
        store.create(a_request())
        with pytest.raises(StoreConflict):
            store.create(a_request())

    def test_put_is_a_compare_and_set(self, store):
        stored = store.create(a_request())
        answered = store.put(
            stored.but(
                state=APPROVED, scope="sandbox", decided_by="u-ada", decided_at=T0
            )
        )
        assert answered.version > stored.version
        assert store.get(stored.id).state == APPROVED
        with pytest.raises(StoreConflict):
            store.put(stored.but(state=REJECTED))
        with pytest.raises(StoreConflict):
            store.put(a_request("never-stored"))

    def test_a_list_is_of_a_placement_newest_first(self, store):
        ws_1 = [store.create(a_request(f"c{n}", minutes=n)) for n in range(3)]
        project = store.create(
            a_request(
                "p",
                sandbox_id="p1.a",
                placement=Placement("org-1", "ws-1", "p-1"),
                minutes=5,
            )
        )
        other = store.create(
            a_request(
                "o", sandbox_id="w2.a", placement=Placement("org-1", "ws-2"), minutes=6
            )
        )
        store.create(
            a_request(
                "x", sandbox_id="x.a", placement=Placement("org-2", "ws-9"), minutes=7
            )
        )
        workspace = store.list(placement=Placement("org-1", "ws-1"))
        assert [r.id for r in workspace.items] == [project.id] + [
            r.id for r in reversed(ws_1)
        ]
        organisation = store.list(placement=Placement("org-1"))
        assert {r.id for r in organisation.items} == {
            *(r.id for r in ws_1),
            project.id,
            other.id,
        }
        only = store.list(placement=Placement("org-1", "ws-1", "p-1"))
        assert [r.id for r in only.items] == [project.id]

    def test_a_list_filters_by_state_and_pages(self, store):
        created = [store.create(a_request(f"c{n}", minutes=n)) for n in range(5)]
        store.put(created[0].but(state=REJECTED))
        pending = store.list(placement=Placement("org-1", "ws-1"), state=PENDING)
        assert len(pending.items) == 4
        seen: list[str] = []
        cursor = None
        while True:
            page = store.list(
                placement=Placement("org-1", "ws-1"), cursor=cursor, limit=2
            )
            seen += [r.id for r in page.items]
            cursor = page.cursor
            if not cursor:
                break
        assert seen == [r.id for r in reversed(created)]

    def test_pending_and_grants(self, store):
        first = store.create(a_request("c1", minutes=1))
        second = store.create(a_request("c2", minutes=2, host="b.example.com"))
        third = store.create(a_request("c3", minutes=3, host="c.example.com"))
        other = store.create(a_request("c4", sandbox_id="w1.b", minutes=4))
        store.put(first.but(state=APPROVED, scope="sandbox", decided_at=T0))
        store.put(second.but(state=APPROVED, scope="workspace", decided_at=T0))
        store.put(other.but(state=APPROVED, scope="sandbox", decided_at=T0))
        assert {r.id for r in store.pending()} == {third.id}
        fourth = store.create(a_request("c5", sandbox_id="w1.c", minutes=5))
        assert {r.id for r in store.pending()} == {third.id, fourth.id}
        assert [r.id for r in store.pending(session_id="s-w1.c")] == [fourth.id]
        assert [r.id for r in store.pending(session_id="s-w1.a")] == [third.id]
        assert list(store.pending(session_id="s-none")) == []
        assert [r.id for r in store.grants("w1.a")] == [first.id]
        assert [r.id for r in store.grants("w1.b")] == [other.id]
        assert store.grants("w1.none") == []


class TestAccessRequestStoreInMemory(GenericAccessRequestStoreTest):
    @pytest.fixture
    def store(self):
        return AccessRequestStoreInMemoryAdapter()
