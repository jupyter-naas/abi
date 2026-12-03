"""Agents gated by a feature beyond the registry's office agents (#1726): the
Orchestrations and Vectors agents as IAM grants their feature, CodingAgent bound to
Code, and the Ontology Engineer, ungated by design."""

from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.core.agent_feature_access import (
    caller_feature_flags,
    feature_agent_visible,
    feature_keys_of,
    filter_feature_agents,
)

ABI = "naas_abi.agents.AbiAgent/AbiAgent"


@dataclass
class Row:
    id: str
    class_name: str | None
    is_default: bool = False


ORCHESTRATIONS = "naas_abi.agents.OrchestrationsAgent/OrchestrationsAgent"
CODING = "naas_abi.agents.CodingAgent/CodingAgent"
ONTOLOGY_ENGINEER = "naas_abi.agents.OntologyEngineerAgent/OntologyEngineerAgent"


@pytest.mark.asyncio
async def test_the_orchestrations_agent_is_listed_to_those_who_hold_the_feature(team) -> None:
    # Workspace admins hold Orchestrations by default, members do not.
    rows = [Row("1", ABI), Row("2", ORCHESTRATIONS)]
    assert feature_keys_of(rows) == {"orchestrations"}
    for user, listed in (("admin", ["1", "2"]), ("member", ["1"]), ("stranger", ["1"])):
        flags = await caller_feature_flags(SimpleNamespace(id=user), "ws-1", feature_keys_of(rows))
        assert [row.id for row in filter_feature_agents(rows, flags)] == listed, user


VECTORS = "naas_abi.agents.VectorsAgent/VectorsAgent"


@pytest.mark.asyncio
async def test_the_vectors_agent_is_listed_to_those_who_hold_the_feature(team) -> None:
    # Every workspace role holds Vectors by default; a stranger holds nothing.
    rows = [Row("1", ABI), Row("2", VECTORS)]
    assert feature_keys_of(rows) == {"vectors"}
    for user, listed in (
        ("admin", ["1", "2"]),
        ("member", ["1", "2"]),
        ("viewer", ["1", "2"]),
        ("stranger", ["1"]),
    ):
        flags = await caller_feature_flags(SimpleNamespace(id=user), "ws-1", feature_keys_of(rows))
        assert [row.id for row in filter_feature_agents(rows, flags)] == listed, user
    assert feature_agent_visible(VECTORS, {"vectors": False}) is False
    # Only naas_abi's own: another module's VectorsAgent is not gated.
    assert feature_agent_visible("acme.agents.VectorsAgent/VectorsAgent", {}) is True


def test_the_coding_agent_follows_code() -> None:
    assert feature_agent_visible(CODING, {"code": True}) is True
    assert feature_agent_visible(CODING, {"code": False}) is False
    assert feature_agent_visible(CODING, {}) is False
    assert feature_keys_of([Row("1", CODING)]) == {"code"}
    # Only naas_abi's own: another module's CodingAgent is not gated.
    assert feature_agent_visible("acme.agents.CodingAgent/CodingAgent", {}) is True


def test_the_ontology_engineer_is_not_gated_by_ontology() -> None:
    """BFO modeling advice, no tool over a workspace's data: any feature may need it."""
    assert feature_agent_visible(ONTOLOGY_ENGINEER, {"ontology": False}) is True
    assert feature_keys_of([Row("1", ONTOLOGY_ENGINEER)]) == set()
