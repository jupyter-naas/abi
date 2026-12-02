"""The ``MachineStore`` contract: each adapter's test subclasses
``GenericMachineStoreTest`` and gives a ``store`` fixture on an empty store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreInMemoryAdapter import (
    MachineStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.MachinePorts import (
    Machine,
    MachineState,
    MachineStore,
    StoredCodeNotFound,
    StoredEnrolCode,
    StoredMachineNotFound,
    code_digest,
)

T0 = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def a_machine(id: str, *, owner: str = "alice", minute: int = 0) -> Machine:
    return Machine(
        id=id,
        owner=owner,
        name=f"Laptop {id}",
        account_id=f"sa_{id}",
        account_name=f"machine/laptop-{id}",
        subject_token=f"TOKEN{id}".replace("-", ""),
        os="linux",
        arch="x86_64",
        node_version="1.0.0",
        created_at=T0 + timedelta(minutes=minute),
    )


def a_code(code: str = "ACDE-FGHJ", *, owner: str = "alice") -> StoredEnrolCode:
    digest = code_digest(code)
    assert digest is not None
    return StoredEnrolCode(
        digest=digest,
        owner=owner,
        created_at=T0,
        expires_at=T0 + timedelta(minutes=10),
    )


class GenericMachineStoreTest:
    @pytest.fixture
    def store(self) -> MachineStore:
        raise NotImplementedError

    # -- codes ------------------------------------------------------------------

    def test_a_code_is_created_once_and_read_by_its_digest(self, store):
        stored = store.create_code(a_code())
        assert stored.version >= 1
        assert store.get_code(stored.digest) == stored
        with pytest.raises(StoreConflict):
            store.create_code(a_code())
        with pytest.raises(StoredCodeNotFound):
            store.get_code(code_digest("ACDE-ACDE"))

    def test_a_code_is_used_once(self, store):
        stored = store.create_code(a_code())
        used = store.put_code(stored.but(used_at=T0))
        assert used.used_at == T0 and used.version > stored.version
        with pytest.raises(StoreConflict):
            store.put_code(stored.but(used_at=T0))  # the same read, again
        assert not store.get_code(stored.digest).open(T0)

    def test_codes_of_an_owner_and_their_deletion(self, store):
        mine = store.create_code(a_code("ACDE-FGHJ"))
        store.create_code(a_code("ACDE-FGHK", owner="bob"))
        assert [c.digest for c in store.codes_of("alice")] == [mine.digest]
        store.delete_code(mine.but(version=mine.version + 5))  # a stale version
        assert store.codes_of("alice")
        store.delete_code(mine)
        assert store.codes_of("alice") == []
        store.delete_code(mine)  # again: nothing

    # -- machines ---------------------------------------------------------------

    def test_a_machine_is_created_once_and_written_at_its_version(self, store):
        stored = store.create_machine(a_machine("m1"))
        assert stored.version >= 1
        with pytest.raises(StoreConflict):
            store.create_machine(a_machine("m1"))
        seen = store.put_machine(stored.but(last_seen_at=T0, direct_allowed=True))
        assert seen.version > stored.version
        with pytest.raises(StoreConflict):
            store.put_machine(stored.but(state=MachineState.REMOVED))
        read = store.get_machine("m1")
        assert read.last_seen_at == T0 and read.direct_allowed is True
        assert read.online is False  # never stored
        with pytest.raises(StoredMachineNotFound):
            store.get_machine("m2")

    def test_a_machine_is_found_by_its_token(self, store):
        store.create_machine(a_machine("m1"))
        store.create_machine(a_machine("m2"))
        assert store.find_by_token("TOKENm2").id == "m2"
        assert store.find_by_token("NONE") is None

    def test_lists_are_newest_first_by_owner_and_state_and_paged(self, store):
        for minute in range(5):
            store.create_machine(a_machine(f"a{minute}", minute=minute))
        store.create_machine(a_machine("b0", owner="bob", minute=9))
        removed = store.get_machine("a1")
        store.put_machine(removed.but(state=MachineState.REMOVED, removed_at=T0))
        mine = store.list_machines(owner="alice")
        assert [m.id for m in mine.items] == ["a4", "a3", "a2", "a1", "a0"]
        active = store.list_machines(owner="alice", state=MachineState.ACTIVE)
        assert [m.id for m in active.items] == ["a4", "a3", "a2", "a0"]
        assert store.list_machines().items[0].id == "b0"
        first = store.list_machines(owner="alice", limit=2)
        assert len(first.items) == 2 and first.cursor
        rest = store.list_machines(owner="alice", limit=10, cursor=first.cursor)
        assert [m.id for m in first.items + rest.items] == [
            "a4",
            "a3",
            "a2",
            "a1",
            "a0",
        ]
        assert [m.id for m in store.iterate_machines(owner="bob")] == ["b0"]


class TestMachineStoreInMemory(GenericMachineStoreTest):
    @pytest.fixture
    def store(self):
        return MachineStoreInMemoryAdapter()
