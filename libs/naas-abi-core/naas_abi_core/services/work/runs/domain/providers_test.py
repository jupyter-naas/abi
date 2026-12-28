import pytest

from naas_abi_core.services.work.runs.domain.providers import (
    MODEL,
    PROVIDERS,
    AgentPreset,
    InvalidPreset,
    provider_label,
    usable_session_id,
    validate_preset,
)

SESSION = "5b1c0a4e-1111-4222-8333-944445555666"


def test_the_four_providers_and_their_executables():
    assert {p.id: p.executable for p in PROVIDERS.values()} == {
        "claude": "claude",
        "codex": "codex",
        "cursor": "cursor-agent",
        "opencode": "opencode",
    }


def test_presets_are_validated_against_what_each_agent_supports():
    assert validate_preset("claude", " opus ", "max") == AgentPreset(
        "claude", "opus", "max"
    )
    assert validate_preset("codex", "", None) == AgentPreset("codex", None, None)
    assert validate_preset("codex", "", "ultra").effort == "ultra"
    assert validate_preset("opencode", "x/y", "xhigh").effort == "xhigh"
    for provider, model, effort, reason in [
        ("gemini", None, None, "provider"),
        ("claude", None, "extreme", "effort"),
        ("opencode", "x/y", "ultra", "effort"),
        ("codex", None, "minimal", "effort"),
        ("cursor", None, "high", "model"),
        ("claude", "opus; rm -rf /", None, "model"),
    ]:
        with pytest.raises(InvalidPreset, match=reason):
            validate_preset(provider, model, effort)


@pytest.mark.parametrize(
    "session_id",
    [
        "",
        None,
        "--dangerously-skip-permissions",
        "a b",
        "x" * 200,
        "id;rm",
        SESSION + "\n",
    ],
)
def test_only_plain_session_ids_are_used(session_id):
    """Session IDs come from the agents and can end up as arguments: never a flag, never anything odd."""
    assert not usable_session_id(session_id)


def test_model_names_are_matched_whole():
    assert MODEL.fullmatch("anthropic/claude-sonnet")
    assert not MODEL.fullmatch("opus\n")


def test_real_session_ids_are_usable():
    assert usable_session_id(SESSION)
    assert usable_session_id("01a13095-835c-79d3-b334-e2b6308be846")
    assert usable_session_id("ses_2b3f1c9a8ffeY6Q7gL0wq1M2Zt")


def test_providers_are_named_by_their_label_or_their_id():
    assert provider_label("opencode") == "OpenCode"
    assert provider_label("gemini") == "gemini"
