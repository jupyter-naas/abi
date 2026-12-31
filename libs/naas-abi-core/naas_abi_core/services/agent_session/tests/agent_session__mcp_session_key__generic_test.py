"""The ``McpSessionKey`` contract: each adapter's test subclasses
``GenericMcpSessionKeyTest`` and gives ``keys`` and ``session``, and says
whether a key's value still works (``works``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (
    McpSessionKeyIAMAdapter,
    McpSessionKeyInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Session
from naas_abi_core.services.agent_session.McpKeyPorts import (
    ASK,
    LIST_AGENTS,
    McpKey,
    McpSessionKey,
    mcp_resource,
)
from naas_abi_core.services.agent_session.tests.port_support import a_session
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness


class GenericMcpSessionKeyTest:
    @pytest.fixture
    def keys(self) -> McpSessionKey:
        raise NotImplementedError

    @pytest.fixture
    def session(self) -> Session:
        raise NotImplementedError

    def works(self, keys: McpSessionKey, session: Session, key: McpKey) -> bool:
        raise NotImplementedError

    @staticmethod
    def mint(keys: McpSessionKey, session: Session, ref: str = "ref-1") -> McpKey:
        return keys.mint(
            session,
            ref=ref,
            tools=(LIST_AGENTS, ASK),
            expires_at=datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1),
        )

    def test_a_minted_key_works_and_names_its_reference_and_its_end(
        self, keys, session
    ):
        before = datetime.now(UTC)
        key = self.mint(keys, session)
        assert key.key_id and key.value and key.ref == "ref-1"
        assert before < key.expires_at <= before + timedelta(hours=1, seconds=1)
        assert self.works(keys, session, key)

    def test_the_value_is_in_no_repr_and_no_record(self, keys, session):
        key = self.mint(keys, session)
        assert key.value not in repr(key)
        assert key.value not in repr(key.record)
        assert (key.record.key_id, key.record.ref) == (key.key_id, key.ref)

    def test_a_renewed_key_works_beside_the_old_one_until_that_is_revoked(
        self, keys, session
    ):
        """The runner gives the new key first, and revokes the old one after a grace."""
        old, new = self.mint(keys, session), self.mint(keys, session, "ref-2")
        assert old.key_id != new.key_id and old.value != new.value
        assert self.works(keys, session, old) and self.works(keys, session, new)
        keys.revoke(session, old.key_id)
        assert not self.works(keys, session, old)
        assert self.works(keys, session, new)

    def test_a_revoke_can_be_done_again(self, keys, session):
        key = self.mint(keys, session)
        keys.revoke(session, key.key_id)
        keys.revoke(session, key.key_id)
        assert not self.works(keys, session, key)

    def test_a_revoke_of_a_key_that_is_gone_is_no_error(self, keys, session):
        keys.revoke(session, "key_that_never_was")


class TestMcpSessionKeyInMemory(GenericMcpSessionKeyTest):
    @pytest.fixture
    def keys(self) -> McpSessionKey:
        return McpSessionKeyInMemoryAdapter()

    @pytest.fixture
    def session(self) -> Session:
        return a_session()

    def works(self, keys, session, key) -> bool:
        assert isinstance(keys, McpSessionKeyInMemoryAdapter)
        return keys.active.get(key.value) == (session.id, key.ref)


class TestMcpSessionKeyIAM(GenericMcpSessionKeyTest):
    @pytest.fixture
    def people(self) -> IAMHarness:
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        return IAMHarness(iam)

    @pytest.fixture
    def keys(self, people) -> McpSessionKey:
        self.iam = people.iam
        return McpSessionKeyIAMAdapter(people.iam)

    @pytest.fixture
    def session(self, people) -> Session:
        people.register("ws-1")
        return a_session(owner=people.user("alice").id)

    def works(self, keys, session, key) -> bool:
        """The key is its session's: IAM finds its owner by it, bound to the session and the reference."""
        try:
            record, principal = self.iam.authenticate_user_key(key.value)
        except KeyRefusedError:
            return False
        assert principal.id == session.owner
        return record.resource == mcp_resource(session.id, key.ref)
