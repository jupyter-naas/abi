"""What a new workspace starts with when the deployment says it
(``feature_flags.new_workspace_features``, issue #1936): those features and no map of the
platform, on each path that makes one; every enabled feature and every map without it."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import (
    FeatureFlagsConfig,
    OrganizationSeedConfig,
)
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults, workspace_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
    platform_maps,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults_test import (
    ALPHA,
    _acme,
    _fresh_defaults,  # noqa: F401 - autouse
    _moves_recorded,
    _unrecorded_org,
    _widen_org,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_document,
    offer_of,
)
from naas_abi_core.engine.call_context import as_service_account

ENABLED = ["chat", "files", "maps", "graph", "settings"]
MINIMUM = {"chat", "files", "settings"}


@pytest.fixture
def minimum() -> list[str] | None:
    return ["chat", "files"]


@pytest.fixture
def world(minimum):
    flags = FeatureFlagsConfig(enabled_features=ENABLED, new_workspace_features=minimum)
    nexus = NexusIam(flags, features_with_roles=False)
    with nexus.installed():
        yield nexus


@pytest.fixture
def configured(monkeypatch):
    """Alpha, a workspace of the configuration: its seed names an agent."""
    seeds = [
        OrganizationSeedConfig.model_validate(
            {
                "name": "Acme",
                "slug": "acme",
                "workspaces": [{"slug": "alpha", "agents": ["acme.sales SalesAgent"]}],
            }
        )
    ]
    monkeypatch.setattr(live_settings(), "organizations", seeds)
    monkeypatch.setattr(
        workspace_offer,
        "engine_agent_resolver",
        lambda: lambda ref: ("acme.sales", "SalesAgent") if "SalesAgent" in ref else None,
    )
    monkeypatch.setattr(workspace_offer, "engine_default_agent", lambda: None)


def _offer(nexus: NexusIam, policy_id: str) -> Offer:
    with as_service_account("api"):
        return offer_of(nexus.iam.get_policy(policy_id).document)


async def _beta(nexus_db, org_id: str | None = "acme"):
    async with nexus_db() as db:
        record = await CONTAINER_DEFAULTS.workspace_created(
            SqlDefaultsStore(db), org_id, "beta", "Beta"
        )
        await db.commit()
    return record


# -- the offer ----------------------------------------------------------------------------


def test_a_new_workspace_offers_the_minimum_and_no_map(world):
    offer = container_defaults.new_workspace_offer(None, None)
    assert offer.features == MINIMUM
    assert offer.maps == frozenset()
    # The rest of a new workspace's offer is not the setting's.
    assert offer.models == {"*"} and offer.search_sources


def test_a_seed_keeps_its_agents_and_modules_within_the_minimum(world, configured):
    offer = container_defaults.new_workspace_offer(
        "gamma", {"agents": ["acme.sales SalesAgent"], "modules": ["acme.hr"]}
    )
    assert ("acme.sales", "SalesAgent") in offer.agents and ("acme.hr", "*") in offer.agents
    assert offer.features == MINIMUM and offer.maps == frozenset()


@pytest.mark.parametrize("minimum", [["chat", "vectors"], []])
def test_a_feature_the_platform_does_not_offer_gives_nothing_and_settings_stays(world, minimum):
    offer = container_defaults.new_workspace_offer(None, None)
    assert offer.features == {"settings", *minimum} - {"vectors"}
    assert offer.maps == frozenset()


@pytest.mark.parametrize("minimum", [None])
def test_without_the_setting_it_offers_every_enabled_feature_and_map(world):
    offer = container_defaults.new_workspace_offer(None, None)
    assert offer.features == set(ENABLED)
    assert offer.maps == platform_maps().maps != frozenset()


# -- a workspace made by a route ------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_workspace_created_starts_with_the_minimum_within_its_organization(world, nexus_db):
    _org, _ws, org_record, _record = await _acme(nexus_db)
    world.workspace("acme", "beta")
    with as_service_account("api"):
        _widen_org(world, org_record, offer_document(Offer.of(features=ENABLED)))
    assert _offer(world, (await _beta(nexus_db)).access_policy_id).features == MINIMUM


@pytest.mark.asyncio
async def test_the_minimum_stays_within_what_the_organization_allows(world, nexus_db):
    _org, _ws, org_record, _record = await _acme(nexus_db)
    world.workspace("acme", "beta")
    with as_service_account("api"):
        _widen_org(world, org_record, offer_document(Offer.of(features=["chat", "graph"])))
    offer = _offer(world, (await _beta(nexus_db)).access_policy_id)
    assert offer.features == {"chat"} and offer.maps == frozenset()


@pytest.mark.asyncio
@pytest.mark.parametrize("minimum", [["chat"], None])
async def test_a_workspace_in_no_organization_is_given_maps_only_without_the_setting(
    world, nexus_db, minimum
):
    world.workspace(None, "beta")
    offer = _offer(world, (await _beta(nexus_db, None)).access_policy_id)
    assert offer.features == frozenset()
    assert offer.maps == (platform_maps().maps if minimum is None else frozenset())


# -- a configured workspace, made at start ----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("minimum", [["chat", "files"], None])
async def test_a_configured_workspace_starts_with_the_minimum_its_organization_with_every_feature(
    world, nexus_db, configured, minimum
):
    await _unrecorded_org(world, nexus_db)
    await _moves_recorded(nexus_db, *container_defaults.MOVES)
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
        store = SqlDefaultsStore(db)
        org, alpha = await store.get(org_container("acme")), await store.get(ALPHA)
    assert not report.failed
    offer = _offer(world, alpha.access_policy_id)
    assert ("acme.sales", "SalesAgent") in offer.agents
    if minimum is None:
        assert offer.features == set(ENABLED) and offer.maps == platform_maps().maps
    else:
        assert offer.features == MINIMUM and offer.maps == frozenset()
    # The setting is the workspace's: its organization may still open the others there.
    organization = _offer(world, org.access_policy_id)
    assert organization.features == set(ENABLED) and organization.maps == frozenset()


@pytest.mark.asyncio
@pytest.mark.parametrize("minimum", [None])
async def test_the_next_start_leaves_the_workspaces_already_made(world, nexus_db, configured):
    """Set later, the setting changes no workspace that has its access."""
    await _unrecorded_org(world, nexus_db)
    await _moves_recorded(nexus_db, *container_defaults.MOVES)
    async with nexus_db() as db:
        await container_defaults.migrate(db)
        alpha = await SqlDefaultsStore(db).get(ALPHA)
    before = _offer(world, alpha.access_policy_id)
    world.flags.new_workspace_features = ["chat"]
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
    assert not report.failed and not report.made
    assert _offer(world, alpha.access_policy_id) == before
