"""An agent given no thread gets a fresh one of its own, in every environment.

A fixed default ("1") was one memory thread shared by every agent and caller
that did not name one.
"""

from __future__ import annotations

import uuid

import pytest
from naas_abi_core.services.agent.Agent import (
    Agent,
    AgentConfiguration,
    AgentSharedState,
)
from naas_abi_core.services.agent.Agent_test import scripted


@pytest.fixture(autouse=True, params=["production", "dev"])
def _environment(request, monkeypatch):
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    if request.param == "dev":
        monkeypatch.setenv("ENV", "dev")
    else:
        monkeypatch.delenv("ENV", raising=False)


def build(name: str = "Agent", state: AgentSharedState | None = None) -> Agent:
    # ``state=None`` is the constructor's default: an agent built without one.
    return Agent(
        name=name,
        description="d",
        chat_model=scripted("ok"),
        state=state,
        configuration=AgentConfiguration(system_prompt="s"),
    )


def is_fresh(thread_id: str) -> bool:
    return uuid.UUID(thread_id).version == 4


def test_a_state_without_a_thread_gets_a_fresh_one():
    first, second = AgentSharedState(), AgentSharedState()
    assert is_fresh(first.thread_id) and is_fresh(second.thread_id)
    assert first.thread_id != second.thread_id


def test_agents_built_without_a_state_share_no_thread():
    first, second = build("First"), build("Second")
    assert first.state is not second.state
    assert is_fresh(first.state.thread_id)
    assert first.state.thread_id != second.state.thread_id


def test_a_duplicate_without_a_state_gets_its_own_thread():
    template = build()
    copy = template.duplicate()
    assert is_fresh(copy.state.thread_id)
    assert copy.state.thread_id != template.state.thread_id


def test_a_thread_given_is_kept():
    agent = build(state=AgentSharedState(thread_id="conversation-1"))
    assert agent.state.thread_id == "conversation-1"


def test_no_agent_is_built_on_a_fixed_thread():
    """Agent factories named "0" (and reset() turned it into "1"): one memory
    thread for every agent and caller that used them. Scans every package."""
    import re
    from pathlib import Path

    libs = Path(__file__).resolve().parents[4]
    fixed = re.compile(r"AgentSharedState\(\s*thread_id\s*=\s*[\"'][^\"']*[\"']")
    offenders = [
        f"{path.relative_to(libs)}"
        for path in libs.glob("*/naas_abi*/**/*.py")
        if not path.name.endswith("_test.py")
        and not path.name.startswith("test_")
        and "/tests/" not in path.as_posix()
        and fixed.search(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert offenders == []
