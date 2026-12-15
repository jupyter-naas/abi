"""The profile a work agent's session starts: the coordinators' or the Masters' when the service names one, else its
provider's."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.agent_session_agents import (
    AgentSessionAgents,
)
from naas_abi_core.services.work.runs.domain.models import Phase, SessionStart
from naas_abi_core.services.work.runs.domain.providers import AgentPreset


class Sessions:
    def __init__(self) -> None:
        self.profiles: list[str] = []

    def start(self, *, profile_id: str, **_: Any) -> Any:
        self.profiles.append(profile_id)
        return SimpleNamespace(id=f"s{len(self.profiles)}")


def _start(phase: Phase, run_id: str) -> SessionStart:
    return SessionStart(
        run_id=run_id,
        workspace_id="ws-1",
        project_id=7,
        task_id=None,
        agent="coordinator",
        phase=phase,
        preset=AgentPreset("claude"),
        label="Coordinator",
        brief="Hello.",
    )


async def _home(organisation: str) -> tuple[str, int] | None:
    return None


def _agents(sessions: Sessions, **profiles: str | None) -> AgentSessionAgents:
    return AgentSessionAgents(
        sessions,
        lambda workspace, project: f"{workspace}/work:project/{project}",
        lambda workspace: workspace,
        _home,
        {"claude": "claude-code"},
        **profiles,
    )


@pytest.mark.parametrize(
    "profiles, expected",
    [
        ({}, ["claude-code", "claude-code"]),
        (
            {"coordinator_profile": "coordinator", "master_profile": "master"},
            ["coordinator", "master"],
        ),
        ({"coordinator_profile": "coordinator"}, ["coordinator", "claude-code"]),
    ],
)
def test_a_work_agent_starts_its_phase_s_profile_or_its_provider_s(profiles, expected):
    sessions = Sessions()
    agents = _agents(sessions, **profiles)

    async def both() -> None:
        await agents.start(_start(Phase.COORDINATOR, "c1"))
        await agents.start(_start(Phase.MASTER, "m1"))

    asyncio.run(both())
    assert sessions.profiles == expected
