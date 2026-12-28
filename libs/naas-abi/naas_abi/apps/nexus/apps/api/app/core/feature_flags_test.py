from typing import get_args

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import (
    KNOWN_FEATURE_KEYS,
    enabled_feature_catalog,
    feature_enabled,
    offer_choices,
    offered_features,
    parse_feature_overrides,
)
from pydantic import ValidationError


class TestEnabledFeatures:
    def test_code_is_opt_in(self) -> None:
        config = FeatureFlagsConfig()

        assert not feature_enabled(config, "code")
        assert feature_enabled(config, "chat")
        assert "code" not in enabled_feature_catalog(config)

    def test_code_is_enabled_by_the_catalog_alone(self) -> None:
        # No role brings a feature: enabling one is the catalog's, using it a policy's.
        config = FeatureFlagsConfig(enabled_features=["chat", "code"])

        assert enabled_feature_catalog(config) == ["chat", "code"]
        assert feature_enabled(config, "code")
        assert not feature_enabled(config, "files")

    def test_an_empty_catalog_is_every_known_feature(self) -> None:
        assert enabled_feature_catalog(FeatureFlagsConfig(enabled_features=[])) == list(
            KNOWN_FEATURE_KEYS
        )


class TestOfferedFeatures:
    def test_a_workspace_offers_the_deployment_s_enabled_features(self) -> None:
        config = FeatureFlagsConfig(enabled_features=["chat", "graph"])

        assert offered_features(config) == enabled_feature_catalog(config) == ["chat", "graph"]

    def test_a_pinned_feature_is_no_choice_of_an_offer(self) -> None:
        # Settings stays with whoever administers the workspace: an offer never switches it.
        config = FeatureFlagsConfig(enabled_features=["chat", "settings", "graph"])

        assert offer_choices(config) == ["chat", "graph"]
        assert "settings" in offered_features(config)

    def test_saved_overrides_parse_for_the_move_and_drop_unknown_keys(self) -> None:
        assert parse_feature_overrides('{"maps": false, "graph": true}') == {
            "graph": True,
            "maps": False,
        }
        assert parse_feature_overrides('{"nope": true, "chat": "yes"}') == {}
        assert parse_feature_overrides(None) is None
        assert parse_feature_overrides("not json") is None


class TestEngineConfiguration:
    """The module's ``feature_flags`` (``naas_abi.FeatureFlagsConfig``) is what a
    deployment writes; Nexus reads it into its own model. Both take every key."""

    def test_the_two_feature_key_lists_agree(self) -> None:
        import naas_abi
        from naas_abi.apps.nexus.apps.api.app.core import config

        assert set(get_args(naas_abi.FeatureKey)) == set(get_args(config.FeatureKey))
        assert set(get_args(config.FeatureKey)) == set(KNOWN_FEATURE_KEYS)

    def test_the_engine_configuration_takes_every_known_key(self) -> None:
        from naas_abi import FeatureFlagsConfig as EngineFeatureFlags

        every = list(KNOWN_FEATURE_KEYS)
        config = EngineFeatureFlags(
            enabled_features=every,
            level_features={"member": every, "viewer": every},
            workspace_overrides={"ws-1": dict.fromkeys(every, True)},
        )

        assert config.enabled_features == every

    def test_agent_session_is_off_by_default(self) -> None:
        from naas_abi import FeatureFlagsConfig as EngineFeatureFlags

        assert "agent_session" not in EngineFeatureFlags().enabled_features
        assert not feature_enabled(FeatureFlagsConfig(), "agent_session")

    def test_work_is_known_and_off_by_default(self) -> None:
        from naas_abi import FeatureFlagsConfig as EngineFeatureFlags

        assert "work" in KNOWN_FEATURE_KEYS
        assert "work" not in EngineFeatureFlags().enabled_features
        assert not feature_enabled(FeatureFlagsConfig(), "work")
        # Workspace Tasks was removed: its key is gone.
        assert "tasks" not in KNOWN_FEATURE_KEYS
        assert "tasks" not in EngineFeatureFlags().enabled_features


def test_an_unknown_feature_is_refused_when_the_configuration_loads() -> None:
    for setting in ("enabled_features", "new_workspace_features"):
        with pytest.raises(ValidationError):
            FeatureFlagsConfig(**{setting: ["chat", "nope"]})
