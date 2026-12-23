"""The dev stack's seed (`config.yaml`, read by `abi dev up`): every workspace of the
dev organization offers Abi and the office agents of the features the stack enables,
so Abi can hand a deck or a document over to its agent on a fresh stack."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "config.yaml"
# The office agents and the feature each one serves.
OFFICE_AGENTS = {
    "slides": "naas_abi SlidesAgent",
    "documents": "naas_abi DocumentsAgent",
    "sheets": "naas_abi SheetsAgent",
}


def _nexus_config() -> tuple[dict, str]:
    config = yaml.safe_load(CONFIG.read_text())
    module = next(m for m in config["modules"] if m["module"] == "naas_abi")
    return module["config"]["nexus_config"], config["default_agent"].strip()


def test_every_dev_workspace_offers_abi_and_the_enabled_office_agents() -> None:
    nexus, default_agent = _nexus_config()
    enabled = set(nexus["feature_flags"]["enabled_features"])
    wanted = {default_agent} | {
        ref for feature, ref in OFFICE_AGENTS.items() if feature in enabled
    }
    assert "naas_abi SlidesAgent" in wanted
    workspaces = [ws for org in nexus["organizations"] for ws in org["workspaces"]]
    assert workspaces
    for workspace in workspaces:
        assert set(workspace.get("agents") or ()) == wanted, workspace["slug"]


def test_the_dev_seed_is_a_valid_workspace_seed() -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import OrganizationSeedConfig

    nexus, _ = _nexus_config()
    for org in nexus["organizations"]:
        seed = OrganizationSeedConfig.model_validate(
            {**org, "owner_email": "admin@example.org"}
            | {
                "workspaces": [
                    {**ws, "owner_email": "admin@example.org"}
                    for ws in org["workspaces"]
                ]
            }
        )
        assert all(ws.agents for ws in seed.workspaces)
