"""The in-memory transport: the transport contract with the fake ACP agent."""

from __future__ import annotations

from pathlib import Path

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec
from naas_abi_core.services.agent_session.tests.agent_session_transport__generic_test import (
    GenericAgentTransportTest,
)


class TestInMemoryTransport(GenericAgentTransportTest):
    HAS_PROCESSES = False  # agents are coroutines: no child to stop

    @pytest.fixture
    def transport(self, tmp_path: Path):
        return AgentTransportInMemoryAdapter(
            state_root=str(tmp_path / "agents"), files_root=str(tmp_path / "files")
        )

    def spec(self, owner: str = "alice", session_id: str = "s1") -> LaunchSpec:
        return LaunchSpec(command="fake-acp-agent", owner=owner, session_id=session_id)

    def readable(self, transport, target, relative):
        local = transport.session_folder(target) / relative
        return str(local), local


def test_it_needs_an_agent_or_a_state_root():
    with pytest.raises(ValueError):
        AgentTransportInMemoryAdapter()
