"""Platform settings › Access › New organizations: the offer a new organization starts
with (ADR ``20261208_default_organization_offer``). The platform keeps one policy, "Default
organization access", attached to nobody and the parent of nothing; a new organization's
"<O> access" is a copy of it (or of another organization's, ``offer_from``), made once,
never linked to it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import (
    KNOWN_FEATURE_KEYS,
    PINNED_FEATURES,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.secondary.postgres import (  # noqa: E501
    SqlFeaturePolicyStore,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.port import (
    FeatureChange,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.runtime import _features
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    DEFAULT_ORGANIZATION,
    FeatureAccessService,
    OfferChange,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service_test import NOW
from naas_abi.apps.nexus.apps.api.app.services.iam import default_org_offer, platform_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
    ensure_default_org_offer,
    ensure_platform_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_document,
    offer_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import (
    OrganizationOfferSourceNotFoundError,
    OrganizationService,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError

EVERY = [key for key in KNOWN_FEATURE_KEYS if key not in PINNED_FEATURES]


@pytest.fixture
def service(nexus_db, audit) -> FeatureAccessService:
    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=_features,
    )


def _make(nexus) -> str:
    with as_service_account("api"):
        ensure_platform_offer(nexus.iam)
        made = ensure_default_org_offer(nexus.iam)
    platform_offer.forget()
    return made


async def _create(nexus_db, org_id: str, offer_from: str | None = None):
    async with nexus_db() as db:
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name=org_id.title(),
            slug=org_id,
            owner_id="olivia",
            now=NOW,
            org_id=org_id,
            offer_from=offer_from,
        )
        await db.commit()
        return await SqlDefaultsStore(db).get(org_container(org_id))


def _policy(nexus, policy_id: str):
    with as_service_account("api"):
        return nexus.iam.get_policy(policy_id)


@pytest.mark.asyncio
async def test_it_is_made_once_and_offers_nothing(nexus, acme):
    first = _make(nexus)
    assert _make(nexus) == first
    policy = _policy(nexus, first)
    assert policy.name == default_org_offer.NAME
    assert policy.parent_id is None
    assert offer_of(policy.document).is_empty()
    with as_service_account("api"):
        assert not nexus.iam.list_attachments(policy_id=first)


@pytest.mark.asyncio
async def test_a_new_organization_starts_from_a_copy_of_the_default(nexus, acme, service, nexus_db):
    default_id = _make(nexus)
    state = await service.save(
        "root", DEFAULT_ORGANIZATION, [FeatureChange("chat", "everyone", ())]
    )
    assert not state["errors"]
    await service.save_offer(
        "root", DEFAULT_ORGANIZATION, [OfferChange("agents", "acme.sales", "*", True)]
    )

    beta = await _create(nexus_db, "beta")

    copied = _policy(nexus, beta.access_policy_id)
    assert copied.id != default_id
    # A copy, not a child: the default bounds nothing below it.
    assert copied.parent_id is None
    assert offer_of(copied.document).features == {"chat"}
    assert ("acme.sales", "*") in offer_of(copied.document).agents
    # Changed afterwards, the default changes no organization made before.
    await service.save("root", DEFAULT_ORGANIZATION, [FeatureChange("files", "everyone", ())])
    assert offer_of(_policy(nexus, beta.access_policy_id).document).features == {"chat"}


@pytest.mark.asyncio
async def test_without_a_default_a_new_organization_offers_nothing(nexus, acme, nexus_db):
    beta = await _create(nexus_db, "beta")
    assert offer_of(_policy(nexus, beta.access_policy_id).document).is_empty()


@pytest.mark.asyncio
async def test_a_new_organization_may_start_from_another_organizations_offer(nexus, acme, nexus_db):
    _make(nexus)
    acme_record = await CONTAINER_DEFAULTS.record_of(org_container("acme"))
    with use_call_context(NexusIam.context("root")):
        policy = nexus.iam.get_policy(acme_record.access_policy_id)
        nexus.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=offer_document(
                Offer.of(
                    modules=["acme.sales"],
                    features=["chat", "files"],
                    datasets_closed=["finance"],
                )
            ),
        )

    beta = await _create(nexus_db, "beta", offer_from="acme")

    copied = _policy(nexus, beta.access_policy_id)
    offer = offer_of(copied.document)
    assert offer.features == {"chat", "files"}
    assert ("acme.sales", "*") in offer.agents
    assert offer.datasets_closed == {"finance"}
    assert copied.parent_id is None


def test_a_copy_names_the_new_organization_where_the_source_named_its_own():
    """Re-scoped: what named the source organization names the new one, never a door
    into the source."""
    acme, beta = org_container("acme"), org_container("beta")
    source = {
        "version": "2026-10-13",
        "statements": [
            {
                "effect": "Allow",
                "actions": ["nexus:UseFeature"],
                "resources": ["${scope}/nexus:feature/chat", f"{acme}/nexus:feature/files"],
            }
        ],
    }
    iam = SimpleNamespace(
        get_policy=lambda _id: SimpleNamespace(document=SimpleNamespace(to_dict=lambda: source))
    )

    copied = default_org_offer.document_for(iam, beta, source=(acme, "pol-acme"))

    assert copied["statements"][0]["resources"] == [
        "${scope}/nexus:feature/chat",
        f"{beta}/nexus:feature/files",
    ]


@pytest.mark.asyncio
async def test_copying_from_an_unknown_organization_makes_nothing(nexus, acme, nexus_db):
    with pytest.raises(OrganizationOfferSourceNotFoundError):
        await _create(nexus_db, "beta", offer_from="nowhere")
    async with nexus_db() as db:
        assert await SqlDefaultsStore(db).get(org_container("beta")) is None
        adapter = OrganizationSecondaryAdapterPostgres(db=db)
        assert not await adapter.organization_slug_exists(slug="beta")


@pytest.mark.asyncio
async def test_the_platform_admin_edits_the_default_within_what_the_platform_offers(
    nexus, acme, service
):
    _make(nexus)
    state = await service.read("root", DEFAULT_ORGANIZATION)
    assert [row["key"] for row in state["features"]] == EVERY
    assert state["policy"]["name"] == default_org_offer.NAME
    assert state["policies"] == [state["access_policy"]]
    offered = {row["key"]: row["offered"] for row in state["features"]}
    # The platform's ceiling: what it does not offer, no organization uses anyway.
    assert offered["chat"] and not offered["sheets"]

    offer = await service.read_offer("root", DEFAULT_ORGANIZATION)
    assert offer["policies"] == [offer["access_policy"]]
    assert offer["editable"]


@pytest.mark.asyncio
async def test_an_organization_admin_does_not_change_the_default(nexus, acme, service):
    _make(nexus)
    state = await service.save(
        "olivia", DEFAULT_ORGANIZATION, [FeatureChange("chat", "everyone", ())]
    )
    assert state["errors"].get("chat")


@pytest.mark.asyncio
async def test_until_it_is_made_its_page_says_so(nexus, acme, service):
    with pytest.raises(IAMNotFoundError):
        await service.read("root", DEFAULT_ORGANIZATION)
