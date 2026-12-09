"""The ``LoginStore`` contract: each adapter's test subclasses
``GenericLoginStoreTest`` and gives a ``store`` fixture on an empty store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
    LoginStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
    Login,
    LoginOrder,
    LoginState,
    LoginStore,
    Sealed,
    StoredLoginNotFound,
    UsageReading,
    UsageWindow,
)

T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def a_login(
    id: str, *, owner: str = "alice", minute: int = 0, kind: str = CLAUDE_CODE_TOKEN
) -> Login:
    at = T0 + timedelta(minutes=minute)
    return Login(
        id=id,
        owner=owner,
        kind=kind,
        name=f"Login {id}",
        created_at=at,
        updated_at=at,
        token_set_at=at,
        acknowledged_at=at,
        acknowledgement_version=1,
        key_id="0a1b2c3d",
        sealed=Sealed(nonce="bm9uY2U", ciphertext="Y2lwaGVy"),
        reading=UsageReading(
            read_at=at,
            windows=(
                UsageWindow("five_hour", 12.5, at + timedelta(hours=5)),
                UsageWindow("seven_day", 40.0, None),
            ),
            extra_usage=False,
        ),
        usage_checked_at=at,
    )


class GenericLoginStoreTest:
    @pytest.fixture
    def store(self) -> LoginStore:
        raise NotImplementedError

    def test_a_login_is_created_once_and_read_back_whole(self, store):
        stored = store.create_login(a_login("l1"))
        assert stored.version >= 1
        read = store.get_login("l1")
        assert read == stored
        assert read.sealed == Sealed(nonce="bm9uY2U", ciphertext="Y2lwaGVy")
        assert (
            read.reading is not None
            and read.reading.window("five_hour").utilization == 12.5
        )
        with pytest.raises(StoreConflict):
            store.create_login(a_login("l1"))
        with pytest.raises(StoredLoginNotFound):
            store.get_login("nope")

    def test_a_write_is_a_compare_and_set(self, store):
        stored = store.create_login(a_login("l1"))
        renamed = store.put_login(stored.but(name="Work", state=LoginState.REJECTED))
        assert renamed.version > stored.version
        assert store.get_login("l1").name == "Work"
        assert store.get_login("l1").state == LoginState.REJECTED
        with pytest.raises(StoreConflict):
            store.put_login(stored.but(name="Stale"))  # the old read
        with pytest.raises(StoreConflict):
            store.put_login(a_login("never").but(version=1))

    def test_an_empty_reading_and_no_seal_are_kept(self, store):
        stored = store.create_login(
            a_login("l1").but(reading=None, usage_available=False, out_until=T0)
        )
        read = store.get_login(stored.id)
        assert read.reading is None and read.usage_available is False
        assert read.out_until == T0

    def test_logins_of_an_owner_oldest_first_and_by_kind(self, store):
        store.create_login(a_login("b", minute=2))
        store.create_login(a_login("a", minute=1))
        store.create_login(a_login("c", owner="bob"))
        store.create_login(a_login("d", minute=3, kind="other_kind"))
        assert [x.id for x in store.logins_of("alice")] == ["a", "b", "d"]
        assert [x.id for x in store.logins_of("alice", kind=CLAUDE_CODE_TOKEN)] == [
            "a",
            "b",
        ]
        assert [x.id for x in store.logins_of("bob")] == ["c"]
        assert store.logins_of("carol") == []

    def test_a_delete_is_at_its_version(self, store):
        stored = store.create_login(a_login("l1"))
        newer = store.put_login(stored.but(name="Newer"))
        with pytest.raises(StoreConflict):
            store.delete_login(stored)
        store.delete_login(newer)
        with pytest.raises(StoredLoginNotFound):
            store.get_login("l1")
        store.delete_login(newer)  # gone already: nothing

    def test_the_order_is_one_per_owner_and_kind(self, store):
        assert store.get_order("alice", CLAUDE_CODE_TOKEN) is None
        first = store.put_order(LoginOrder("alice", CLAUDE_CODE_TOKEN, ("l1",)))
        assert first.version >= 1
        with pytest.raises(StoreConflict):
            store.put_order(
                LoginOrder("alice", CLAUDE_CODE_TOKEN, ("l2",))
            )  # version 0
        second = store.put_order(first.but(entries=("l1", ORGANISATION)))
        assert store.get_order("alice", CLAUDE_CODE_TOKEN) == second
        with pytest.raises(StoreConflict):
            store.put_order(first.but(entries=()))  # the old read
        assert store.get_order("bob", CLAUDE_CODE_TOKEN) is None
        assert store.get_order("alice", "other_kind") is None


class TestLoginStoreInMemory(GenericLoginStoreTest):
    @pytest.fixture
    def store(self) -> LoginStore:
        return LoginStoreInMemoryAdapter()
