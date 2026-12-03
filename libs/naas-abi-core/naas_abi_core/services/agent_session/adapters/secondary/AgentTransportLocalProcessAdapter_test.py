"""The local-process transport: the transport contract with the fake ACP agent,
the development-only gate, and what the agent gets of the engine."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportLocalProcessAdapter import (
    SINGLE_USER_ONLY,
    AgentTransportLocalProcessAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec
from naas_abi_core.services.agent_session.tests.agent_session_transport__generic_test import (
    GenericAgentTransportTest,
    Rpc,
    said_json,
)

FAKE_AGENT = (
    "-m",
    "naas_abi_core.services.agent_session.testing.fake_acp_agent",
    "--state-dir",
    "state",
)


def fake_spec(owner: str = "alice", session_id: str = "s1", **changes) -> LaunchSpec:
    return LaunchSpec(
        command=sys.executable,
        args=FAKE_AGENT,
        env={"AGENT_SETTING": "on"},
        owner=owner,
        session_id=session_id,
        **changes,
    )


class TestLocalProcessTransport(GenericAgentTransportTest):
    HAS_PROCESSES = True

    @pytest.fixture
    def transport(self, tmp_path: Path):
        return AgentTransportLocalProcessAdapter(
            root=str(tmp_path / "agents"), single_user_development=True
        )

    def spec(self, owner: str = "alice", session_id: str = "s1") -> LaunchSpec:
        return fake_spec(owner, session_id)

    def state_dir(self, transport, owner, session_id):
        return transport.folder(owner, session_id) / "state"


def test_it_refuses_to_start_without_single_user_development(tmp_path):
    with pytest.raises(ValueError, match="single_user_development"):
        AgentTransportLocalProcessAdapter(root=str(tmp_path))
    assert "single-user development" in SINGLE_USER_ONLY


def test_the_agent_gets_no_engine_environment_and_a_folder_of_its_own(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "an-engine-key")
    monkeypatch.setenv("POSTGRES_URL", "postgresql://engine")
    monkeypatch.setenv("LANG", "C.UTF-8")
    transport = AgentTransportLocalProcessAdapter(
        root=str(tmp_path / "agents"), single_user_development=True
    )

    async def run() -> dict:
        connection = await transport.open(fake_spec())
        try:
            rpc = Rpc(connection)
            session_id = await rpc.open_session()
            await rpc.prompt(session_id, "env")
            return said_json(rpc)
        finally:
            await connection.close()

    seen = asyncio.run(run())
    folder = transport.folder("alice", "s1")
    assert seen["cwd"] == str(folder)
    assert "OPENAI_API_KEY" not in seen["env"] and "POSTGRES_URL" not in seen["env"]
    assert {"PATH", "HOME", "LANG", "AGENT_SETTING", "TMPDIR"} <= set(seen["env"])
    assert (folder / ".home").is_dir()


def test_the_folder_names_are_checked(tmp_path):
    transport = AgentTransportLocalProcessAdapter(
        root=str(tmp_path / "agents"), single_user_development=True
    )
    with pytest.raises(ValueError):
        transport.folder("../alice", "s1")
    with pytest.raises(ValueError):
        asyncio.run(transport.open(fake_spec(cwd="../../elsewhere")))
