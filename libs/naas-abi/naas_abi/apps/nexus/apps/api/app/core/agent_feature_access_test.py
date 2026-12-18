from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.core.agent_feature_access import (
    caller_feature_flags,
    feature_agent_visible,
    feature_keys_of,
    filter_feature_agents,
)

APPS = "naas_abi.agents.AppsAgent/AppsAgent"
ONTOLOGY = "naas_abi.agents.OntologyAgent/OntologyAgent"
CATALOG = "naas_abi.agents.AgentCatalogAgent/AgentCatalogAgent"
SETTINGS = "naas_abi.agents.SettingsAgent/SettingsAgent"
DOCUMENTS = "naas_abi.agents.DocumentsAgent/DocumentsAgent"
SHEETS = "naas_abi.agents.SheetsAgent/SheetsAgent"
ABI = "naas_abi.agents.AbiAgent/AbiAgent"
AXI = "axi.agents.AxiAgent/AxiAgent"


@dataclass
class Row:
    id: str
    class_name: str | None
    is_default: bool = False


def test_office_agent_follows_its_feature() -> None:
    assert feature_agent_visible(APPS, {"apps": True}) is True
    assert feature_agent_visible(APPS, {"apps": False}) is False
    assert feature_agent_visible(APPS, {}) is False


def test_multi_feature_agent_survives_on_any_one() -> None:
    assert feature_agent_visible(SETTINGS, {"settings": False, "settings.workspace": True}) is True
    assert (
        feature_agent_visible(SETTINGS, {"settings": False, "settings.workspace": False}) is False
    )


def test_non_office_agents_are_never_gated() -> None:
    for class_name in (ABI, AXI, None, "", "AppsAgent"):
        assert feature_agent_visible(class_name, {}) is True


def test_a_lookalike_from_another_module_is_not_gated() -> None:
    assert feature_agent_visible("acme.agents.AppsAgent/AppsAgent", {}) is True


def test_filter_keeps_the_allowed_features_and_the_default() -> None:
    rows = [
        Row("1", AXI, is_default=True),
        Row("2", APPS),
        Row("3", ONTOLOGY),
        Row("4", CATALOG),
    ]
    kept = filter_feature_agents(rows, {"apps": True, "files": True, "ontology": True})
    assert [row.id for row in kept] == ["1", "2", "3"]


def test_filter_never_drops_the_default_office_agent() -> None:
    rows = [Row("1", APPS, is_default=True)]
    assert filter_feature_agents(rows, {"apps": False}) == rows


def test_the_features_to_ask_about_are_the_office_agents_only() -> None:
    rows = [Row("1", AXI), Row("2", APPS), Row("3", SETTINGS), Row("4", None)]
    keys = feature_keys_of(rows)
    assert {"apps", "settings"} <= keys
    assert keys == feature_keys_of([Row("2", APPS), Row("3", SETTINGS)])


@pytest.mark.asyncio
async def test_the_caller_holds_the_features_iam_grants_their_role(team) -> None:
    # The deployment defaults: members open files but not apps; admins open both.
    keys = {"apps", "files", "no-such-feature"}
    assert await caller_feature_flags(SimpleNamespace(id="member"), "ws-1", keys) == {
        "apps": False,
        "files": True,
        "no-such-feature": False,
    }
    assert await caller_feature_flags(SimpleNamespace(id="admin"), "ws-1", keys) == {
        "apps": True,
        "files": True,
        "no-such-feature": False,
    }
    # Somebody who holds nothing in the workspace holds no feature of it.
    assert await caller_feature_flags(SimpleNamespace(id="stranger"), "ws-1", keys) == {
        "apps": False,
        "files": False,
        "no-such-feature": False,
    }


def test_the_usable_class_names_are_the_listed_agents_within_the_features() -> None:
    from naas_abi.apps.nexus.apps.api.app.core.agent_feature_access import (
        caller_usable_class_names,
    )

    rows = [Row("1", AXI), Row("2", APPS), Row("3", ONTOLOGY), Row("4", None)]
    # No on/off state: every listed agent counts, within the caller's features.
    assert caller_usable_class_names(rows, {"apps": True}) == frozenset({AXI, APPS})


@pytest.mark.parametrize("class_name, key", [(DOCUMENTS, "documents"), (SHEETS, "sheets")])
def test_documents_and_sheets_follow_their_feature(class_name: str, key: str) -> None:
    """They sat outside the registry's lookups, so nothing gated them (#1725)."""
    rows = [Row("1", AXI, is_default=True), Row("2", class_name)]
    assert feature_keys_of(rows) == {key}
    assert [row.id for row in filter_feature_agents(rows, {key: False})] == ["1"]
    assert [row.id for row in filter_feature_agents(rows, {})] == ["1"]
    assert [row.id for row in filter_feature_agents(rows, {key: True})] == ["1", "2"]


@pytest.mark.asyncio
async def test_only_a_caller_with_documents_and_sheets_lists_their_agents() -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
    from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam

    # Admins hold Documents and Sheets; members hold neither.
    flags = FeatureFlagsConfig(
        enabled_features=["chat", "documents", "sheets"],
        role_baseline={
            "owner": ["chat", "documents", "sheets"],
            "admin": ["chat", "documents", "sheets"],
            "member": ["chat"],
            "viewer": ["chat"],
        },
    )
    nexus = NexusIam(flags)
    scope = nexus.workspace("org-1", "ws-1")
    for user in ("admin", "member"):
        nexus.grant(user, user, scope)
    rows = [Row("1", AXI, is_default=True), Row("2", DOCUMENTS), Row("3", SHEETS)]

    async def listed(user_id: str) -> list[str]:
        user = SimpleNamespace(id=user_id)
        held = await caller_feature_flags(user, "ws-1", feature_keys_of(rows))
        return [row.id for row in filter_feature_agents(rows, held)]

    with nexus.installed():
        assert await listed("member") == ["1"]
        assert await listed("admin") == ["1", "2", "3"]
