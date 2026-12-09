"""A ``naas_abi`` configuration that still sets ``opencode_coding_agent`` (the OpenCode coding
agent, removed) starts: the key is dropped, with one warning by the process."""

from __future__ import annotations

import pytest
from naas_abi_core import logger
from naas_abi_core.engine.engine_configuration.EngineConfiguration import GlobalConfig

import naas_abi
from naas_abi import ABIModule


@pytest.fixture
def warnings(monkeypatch):
    monkeypatch.setattr(naas_abi, "_warned_removed_settings", set())
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        yield messages
    finally:
        logger.remove(sink)


def _configuration(**settings) -> ABIModule.Configuration:
    return ABIModule.Configuration(
        global_config=GlobalConfig(ai_mode="cloud"), **settings
    )


def test_the_removed_setting_is_accepted_ignored_and_warned_about_once(
    warnings,
) -> None:
    first = _configuration(opencode_coding_agent=True)
    _configuration(opencode_coding_agent=False)

    assert "opencode_coding_agent" not in ABIModule.Configuration.model_fields
    assert not hasattr(first, "opencode_coding_agent")
    found = [m for m in warnings if "opencode_coding_agent" in m]
    assert len(found) == 1
    assert "does nothing and can be removed" in found[0]


def test_a_configuration_without_it_is_not_warned(warnings) -> None:
    _configuration()
    assert not [m for m in warnings if "opencode_coding_agent" in m]


def test_another_unknown_key_is_still_refused() -> None:
    with pytest.raises(ValueError, match="opencode_harness"):
        _configuration(opencode_harness=True)
