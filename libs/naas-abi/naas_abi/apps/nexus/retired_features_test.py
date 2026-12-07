"""A configuration that still names the removed ``tasks`` feature starts: the key is
dropped from every feature setting, with one warning for each setting that names it, in
the mounted (``naas_abi`` module) and the standalone Nexus configuration."""

from __future__ import annotations

import logging

import pytest
from naas_abi import ABIModule
from naas_abi.apps.nexus import retired_features
from naas_abi.apps.nexus.apps.api.app.core.config import (
    FeatureFlagsConfig as NexusFlags,
)
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS

ModuleFlags = (
    ABIModule.Configuration.model_fields["nexus_config"]
    .annotation.model_fields["feature_flags"]  # type: ignore[union-attr]
    .annotation
)

OLD = {
    "enabled_features": ["chat", "tasks", "files"],
    "level_features": {"viewer": ["chat", "tasks"], "member": ["tasks"]},
    "role_baseline": {"owner": ["tasks", "chat"], "admin": ["chat"]},
    "organization_overrides": {"org-1": {"owner": ["tasks"]}},
    # A workspace whose slug is "tasks" keeps its overrides; its "tasks" feature goes.
    "workspace_overrides": {"tasks": {"tasks": True, "chat": False}},
}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(retired_features, "_warned", set())


def _warnings(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records if r.name == retired_features.__name__
    ]


@pytest.mark.parametrize("model", [NexusFlags, ModuleFlags], ids=["nexus", "module"])
def test_an_old_configuration_starts_without_the_tasks_feature(model, caplog) -> None:
    caplog.set_level(logging.WARNING)
    flags = model(**OLD)

    assert flags.enabled_features == ["chat", "files"]
    assert flags.level_features == {"viewer": ["chat"], "member": []}
    assert flags.role_baseline == {"owner": ["chat"], "admin": ["chat"]}
    assert flags.organization_overrides == {"org-1": {"owner": []}}
    assert flags.workspace_overrides == {"tasks": {"chat": False}}
    warned = _warnings(caplog)
    assert len(warned) == 5
    for setting in OLD:
        assert any(
            f"feature_flags.{setting} names the feature 'tasks'" in w for w in warned
        )
    assert all("can be removed from the configuration" in w for w in warned)


def test_each_setting_is_warned_about_once(caplog) -> None:
    caplog.set_level(logging.WARNING)
    NexusFlags(enabled_features=["tasks"])
    NexusFlags(enabled_features=["chat", "tasks"])
    ModuleFlags(enabled_features=["tasks"])
    assert len(_warnings(caplog)) == 1


def test_a_configuration_without_it_is_not_warned(caplog) -> None:
    caplog.set_level(logging.WARNING)
    NexusFlags()
    NexusFlags(enabled_features=["chat"], level_features={"viewer": ["chat"]})
    ModuleFlags()
    assert _warnings(caplog) == []


def test_nexus_has_no_tasks_feature() -> None:
    assert "tasks" not in KNOWN_FEATURE_KEYS
    assert "tasks" not in NexusFlags().enabled_features
    assert "tasks" not in ModuleFlags().enabled_features
    for features in NexusFlags().role_baseline.values():
        assert "tasks" not in features
