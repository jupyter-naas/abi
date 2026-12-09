"""A feature added since is offered once by every offer that offers features."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.feature_introductions import (
    INTRODUCED,
    offer_everywhere,
    offers_features,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import (
    MEMBER_FEATURES,
    VIEWER_FEATURES,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    offer_statements,
)


def _offer(**kwargs: Any) -> dict[str, Any]:
    return {"version": "2026-10-13", "statements": offer_statements(Offer.of(**kwargs))}


def _policy(policy_id: str, document: dict[str, Any]) -> Any:
    return SimpleNamespace(id=policy_id, name=policy_id, revision=1, document=document)


class _Iam:
    def __init__(self, policies: list[Any]) -> None:
        self.policies = {p.id: p for p in policies}

    def list_policies(self, **_: Any) -> Any:
        return SimpleNamespace(items=list(self.policies.values()), next_after=None)

    def update_policy(self, policy_id: str, *, expected_revision: int, document: Any) -> None:
        self.policies[policy_id] = _policy(policy_id, document)


def test_orchestrations_is_introduced_and_no_member_or_viewer_uses_it_by_default() -> None:
    assert "orchestrations" in INTRODUCED
    assert "orchestrations" not in MEMBER_FEATURES
    assert "orchestrations" not in VIEWER_FEATURES


def test_vectors_is_introduced_and_a_member_reads_it_not_a_viewer() -> None:
    assert INTRODUCED["vectors"] == "feature_vectors_offered_v1"
    assert "vectors" in MEMBER_FEATURES
    assert "vectors" not in VIEWER_FEATURES


def test_every_offer_with_features_offers_it_and_the_others_are_left_alone() -> None:
    level = {
        "version": "2026-10-13",
        "statements": [
            {
                "sid": "Features",
                "effect": "Allow",
                "actions": ["nexus:UseFeature"],
                "resources": ["${scope}/nexus:feature/chat"],
            }
        ],
    }
    iam = _Iam(
        [
            _policy("platform", _offer(features=["chat", "files"])),
            _policy("workspace", _offer(features=["chat"], agents=[("m", "A")])),
            _policy("agents-only", _offer(agents=[("m", "A")])),
            _policy("member-level", level),
        ]
    )
    assert offer_everywhere(iam, "orchestrations") == 2
    assert offer_of(iam.policies["platform"].document).features == {
        "chat",
        "files",
        "orchestrations",
    }
    workspace = offer_of(iam.policies["workspace"].document)
    assert "orchestrations" in workspace.features and workspace.agents == {("m", "A")}
    assert offer_of(iam.policies["agents-only"].document).features == frozenset()
    assert iam.policies["member-level"].document is level
    # Again: nothing more to do.
    assert offer_everywhere(iam, "orchestrations") == 0


def test_an_offer_of_features_is_told_apart() -> None:
    assert offers_features(_offer(features=["chat"]))
    assert not offers_features(_offer(agents=[("m", "A")]))
