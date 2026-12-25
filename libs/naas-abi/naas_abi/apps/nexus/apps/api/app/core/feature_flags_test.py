import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import (
    KNOWN_FEATURE_KEYS,
    enabled_feature_catalog,
    feature_enabled,
    new_workspace_features,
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


class TestNewWorkspaceFeatures:
    def test_unset_says_nothing(self) -> None:
        assert new_workspace_features(FeatureFlagsConfig()) is None

    def test_the_features_named_in_catalog_order_with_the_pinned_ones(self) -> None:
        config = FeatureFlagsConfig(new_workspace_features=["files", "chat"])

        assert new_workspace_features(config) == ["chat", "files", "settings"]

    def test_only_what_the_platform_offers(self) -> None:
        config = FeatureFlagsConfig(
            enabled_features=["chat", "files"], new_workspace_features=["chat", "graph"]
        )

        assert new_workspace_features(config) == ["chat"]

    def test_an_empty_list_is_no_feature_but_the_pinned_ones(self) -> None:
        assert new_workspace_features(FeatureFlagsConfig(new_workspace_features=[])) == ["settings"]

    def test_an_unknown_feature_is_refused_as_in_enabled_features(self) -> None:
        for field in ("enabled_features", "new_workspace_features"):
            with pytest.raises(ValidationError):
                FeatureFlagsConfig(**{field: ["chat", "nope"]})
