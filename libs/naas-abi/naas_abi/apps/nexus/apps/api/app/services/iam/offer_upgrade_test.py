"""Offers written before Orchestrations get its actions and its jobs, once."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.offer_upgrade import upgrade_offers, upgraded
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    offer_statements,
    with_offer,
)

OLD_WORKFLOWS = {
    "sid": "OfferWorkflows",
    "effect": "Allow",
    "actions": ["module:RunWorkflow", "module:ReadWorkflowRuns"],
    "resources": ["${scope}/module:workflow/acme.flows/*"],
}
OLD_AGENTS = {
    "sid": "OfferAgents",
    "effect": "Allow",
    "actions": ["module:UseAgent"],
    "resources": ["${scope}/module:agent/acme.flows/*"],
}


def _doc(*statements: dict[str, Any]) -> dict[str, Any]:
    return {"version": "2026-10-13", "statements": list(statements)}


def test_an_offer_of_this_version_is_left_as_it_is() -> None:
    offer = Offer.of(modules=["acme.flows"], features=["chat"])
    assert upgraded(with_offer(_doc(), offer)) is None


def test_an_older_offer_gets_the_every_run_action_and_its_whole_modules_jobs() -> None:
    wanted = upgraded(_doc(OLD_AGENTS, OLD_WORKFLOWS))
    assert wanted is not None
    assert wanted.jobs == frozenset({("acme.flows", "*")})
    assert wanted.workflows == frozenset({("acme.flows", "*")})
    written = with_offer(_doc(OLD_AGENTS, OLD_WORKFLOWS), wanted)
    by_sid = {s["sid"]: s for s in written["statements"]}
    assert "module:ReadAllWorkflowRuns" in by_sid["OfferWorkflows"]["actions"]
    assert by_sid["OfferJobs"]["actions"] == ["module:RunJob", "module:ReadJobRuns"]
    assert by_sid["OfferJobs"]["resources"] == ["${scope}/module:job/acme.flows/*"]
    # What it offered is kept, and it is up to date after.
    assert offer_of(written).agents == frozenset({("acme.flows", "*")})
    assert upgraded(written) is None


def test_one_workflow_offered_by_name_offers_no_job() -> None:
    named = {**OLD_WORKFLOWS, "resources": ["${scope}/module:workflow/acme.flows/ingest"]}
    wanted = upgraded(_doc(named))
    assert wanted is not None and wanted.jobs == frozenset()


def test_a_ceiling_of_an_older_form_is_the_access_migration_s() -> None:
    legacy = _doc({"effect": "Allow", "actions": ["module:*"], "resources": ["${scope}/module:*"]})
    assert upgraded(legacy) is None


class _Iam:
    def __init__(self, policies: list[Any]) -> None:
        self.policies = policies
        self.updates: list[tuple[str, dict[str, Any]]] = []

    def list_policies(self, **_: Any) -> Any:
        return SimpleNamespace(items=self.policies, next_after=None)

    def update_policy(self, policy_id: str, *, expected_revision: int, document: Any) -> None:
        self.updates.append((policy_id, document))


def _policy(policy_id: str, document: dict[str, Any]) -> Any:
    return SimpleNamespace(
        id=policy_id,
        name=policy_id,
        revision=1,
        document=document,
    )


def test_upgrade_offers_writes_the_stale_ones_alone() -> None:
    fresh = {"version": "2026-10-13", "statements": offer_statements(Offer.of(modules=["m"]))}
    iam = _Iam([_policy("old", _doc(OLD_AGENTS, OLD_WORKFLOWS)), _policy("new", fresh)])
    assert upgrade_offers(iam) == 1
    assert [policy_id for policy_id, _ in iam.updates] == ["old"]
