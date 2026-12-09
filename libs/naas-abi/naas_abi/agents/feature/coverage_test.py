"""Every Nexus feature has its agent (#1726).

Each key of ``KNOWN_FEATURE_KEYS`` maps to a naas_abi agent in the registry
(``registry.py``) and in the web map (``lib/feature-office-agents.ts``), but those of
``WITHOUT_AGENT``, by design. A feature added without an agent fails here: give it
one, or say here why it has none.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

import pytest
from naas_abi.agents.feature import registry
from naas_abi.agents.feature.registry import FeatureAgentSpec
from naas_abi.apps.nexus.apps.api.app.core.agent_feature_access import (
    feature_agent_visible,
)
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.tools.nexus_source_tools import PACKAGE_ROOT

# Chat answers with the workspace default agent (Abi when the workspace sets none),
# not an office agent. Home is no feature key (the default agent answers there too).
# Agent sessions: each session is a conversation with an agent of its own (its profile's).
# Work: a task's agents are its workflow's, each in an agent session of its own.
WITHOUT_AGENT = frozenset({"chat", "agent_session", "work"})
# Web-only keys (sections of Settings) bound to the Settings agent, as ``settings``.
SETTINGS_SUB_KEYS = ("settings.workspace", "settings.organization")

WEB_ROOT = PACKAGE_ROOT / "apps/nexus/apps/web/src/lib"
WEB_MAP = WEB_ROOT / "feature-office-agents.ts"
WEB_FEATURE_KEYS = WEB_ROOT / "feature-access.ts"
_WEB_ROW = re.compile(
    r"^\s*'?([a-z]+(?:\.[a-z]+)?)'?:\s*\{\s*name:\s*'[^']*',\s*className:\s*'(\w+)'",
    re.MULTILINE,
)


def _specs() -> tuple[FeatureAgentSpec, ...]:
    """Every office agent: the gated ones, and those not gated yet if any remain."""
    return tuple(registry.FEATURE_AGENTS) + tuple(
        getattr(registry, "ADDITIONAL_FEATURE_OFFICE_AGENTS", ())
    )


def _registry_agents() -> dict[str, str]:
    """Feature key -> agent class, from the registry."""
    found: dict[str, str] = {}
    for spec in _specs():
        for key in spec.feature_keys:
            assert key not in found, (
                f"{key} has two agents: {found[key]}, {spec.class_name}"
            )
            found[key] = spec.class_name
    return found


def _web_agents() -> dict[str, str]:
    """Feature key -> agent class, from ``FEATURE_OFFICE_AGENTS`` in the web map."""
    text = WEB_MAP.read_text(encoding="utf-8")
    block = text.split("FEATURE_OFFICE_AGENTS", 1)[1].split("};", 1)[0]
    return dict(_WEB_ROW.findall(block))


def _web_feature_keys() -> list[str]:
    """``FEATURE_KEYS`` of the web's ``lib/feature-access.ts``."""
    text = WEB_FEATURE_KEYS.read_text(encoding="utf-8")
    block = text.split("FEATURE_KEYS: FeatureKey[] = [", 1)[1].split("]", 1)[0]
    return re.findall(r"'([a-z.]+)'", block)


def _without_agent(keys: Iterable[str], agents: Mapping[str, str]) -> list[str]:
    return [key for key in keys if key not in WITHOUT_AGENT and key not in agents]


def _needs_web() -> None:
    if not WEB_MAP.is_file():
        pytest.skip("web sources not shipped")


def test_a_feature_without_an_agent_is_caught() -> None:
    agents = _registry_agents()
    assert _without_agent((*KNOWN_FEATURE_KEYS, "newfeature"), agents) == ["newfeature"]


def test_every_feature_has_an_agent_in_the_registry() -> None:
    missing = _without_agent(KNOWN_FEATURE_KEYS, _registry_agents())
    assert not missing, f"no agent in registry.py for {missing}"


def test_every_feature_has_an_agent_in_the_web_map() -> None:
    _needs_web()
    missing = _without_agent(KNOWN_FEATURE_KEYS, _web_agents())
    assert not missing, f"no agent in feature-office-agents.ts for {missing}"


def test_every_web_feature_key_has_an_agent() -> None:
    """The web's keys: the API's, and the Settings sections."""
    _needs_web()
    keys = _web_feature_keys()
    assert set(KNOWN_FEATURE_KEYS) <= set(keys)
    missing = _without_agent(keys, _web_agents())
    assert not missing, f"no agent in feature-office-agents.ts for {missing}"


def test_the_exceptions_are_real_features_without_an_agent() -> None:
    """A stale exception (a key renamed, or one that got its agent) fails too."""
    assert WITHOUT_AGENT <= set(KNOWN_FEATURE_KEYS)
    assert not WITHOUT_AGENT & set(_registry_agents())
    if WEB_MAP.is_file():
        assert not WITHOUT_AGENT & set(_web_agents())


def test_the_settings_sections_are_the_settings_agent_s() -> None:
    _needs_web()
    for key in ("settings", *SETTINGS_SUB_KEYS):
        assert _registry_agents()[key] == "SettingsAgent", key
        assert _web_agents()[key] == "SettingsAgent", key


def test_the_registry_and_the_web_map_agree() -> None:
    _needs_web()
    assert _web_agents() == _registry_agents()


@pytest.mark.parametrize("spec", registry.FEATURE_AGENTS, ids=lambda s: s.class_name)
def test_each_feature_agent_is_hidden_without_its_feature(
    spec: FeatureAgentSpec,
) -> None:
    class_name = f"{spec.module}/{spec.class_name}"
    assert feature_agent_visible(class_name, {}) is False
    for key in spec.feature_keys:
        assert feature_agent_visible(class_name, {key: True}) is True, key
