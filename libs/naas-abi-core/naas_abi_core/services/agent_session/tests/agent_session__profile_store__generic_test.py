"""The ``ProfileStore`` contract: each adapter's test subclasses
``GenericProfileStoreTest`` and gives a ``store`` fixture on an empty store."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreInMemoryAdapter import (
    ProfileStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.ProfilePorts import (
    AgentProfile,
    ProfileSpec,
    ProfileStore,
    StoredProfileNotFound,
)

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
WS = "abi:nexus:organization/org-1/nexus:workspace/{}"


def a_profile(
    id: str = "reviewer", *, workspace: str = "ws-1", model: str = "model-a"
) -> AgentProfile:
    return AgentProfile(
        id=id,
        spec=ProfileSpec(
            name=f"Profile {id}",
            description="Reviews a change",
            program="fake",
            model=model,
            tools=("list_agents", "ask"),
            prompt="Be brief.",
            mode="default",
            runs="local",
            secrets={"model_key": "FAKE_MODEL_KEY"},
            env={"FAKE_LEVEL": "2"},
        ),
        workspace_id=workspace,
        container=WS.format(workspace),
        created_by="alice",
        created_at=T0,
        updated_at=T0,
    )


class GenericProfileStoreTest:
    @pytest.fixture
    def store(self) -> ProfileStore:
        raise NotImplementedError

    def test_a_profile_is_created_once_and_read_whole(self, store):
        stored = store.create(a_profile())
        assert stored.version >= 1
        assert store.get("ws-1", "reviewer") == stored
        with pytest.raises(StoreConflict):
            store.create(a_profile())

    def test_a_profile_id_is_unique_in_its_workspace_only(self, store):
        one = store.create(a_profile(workspace="ws-1"))
        two = store.create(a_profile(workspace="ws-2", model="model-b"))
        assert store.get("ws-1", "reviewer") == one
        assert store.get("ws-2", "reviewer") == two
        assert store.get("ws-2", "reviewer").spec.model == "model-b"

    def test_a_missing_profile_is_not_found(self, store):
        store.create(a_profile(workspace="ws-1"))
        with pytest.raises(StoredProfileNotFound):
            store.get("ws-2", "reviewer")
        with pytest.raises(StoredProfileNotFound):
            store.get("ws-1", "other")

    def test_put_is_a_compare_and_set_on_the_version(self, store):
        stored = store.create(a_profile())
        changed = store.put(stored.but(spec=a_profile(model="model-b").spec))
        assert changed.version > stored.version
        assert store.get("ws-1", "reviewer").spec.model == "model-b"
        with pytest.raises(StoreConflict):
            store.put(stored.but(spec=a_profile(model="model-c").spec))  # stale
        assert store.get("ws-1", "reviewer").spec.model == "model-b"
        with pytest.raises(StoreConflict):
            store.put(a_profile("never"))  # version 0: never stored

    def test_delete_is_a_compare_and_set_on_the_version(self, store):
        stored = store.create(a_profile())
        changed = store.put(stored)
        with pytest.raises(StoreConflict):
            store.delete("ws-1", "reviewer", stored.version)  # stale
        store.delete("ws-1", "reviewer", changed.version)
        with pytest.raises(StoredProfileNotFound):
            store.get("ws-1", "reviewer")
        with pytest.raises(StoreConflict):
            store.delete("ws-1", "reviewer", changed.version)  # gone

    def test_a_workspace_lists_its_own_profiles_by_id(self, store):
        for id in ("zeta", "alpha", "mid"):
            store.create(a_profile(id))
        store.create(a_profile("other", workspace="ws-2"))
        assert [p.id for p in store.list("ws-1")] == ["alpha", "mid", "zeta"]
        assert [p.id for p in store.list("ws-2")] == ["other"]
        assert store.list("ws-3") == []

    def test_no_value_but_names(self, store):
        """A profile holds a secret's key name, never its value."""
        store.create(a_profile())
        got = store.get("ws-1", "reviewer")
        assert got.spec.secrets == {"model_key": "FAKE_MODEL_KEY"}


class TestProfileStoreInMemory(GenericProfileStoreTest):
    @pytest.fixture
    def store(self):
        return ProfileStoreInMemoryAdapter()
