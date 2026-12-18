"""Platform settings › Access › New organizations: the offer a new organization starts
with (ADR ``20261208_default_organization_offer``). The platform keeps one policy, "Default
organization access", attached to nobody and the parent of nothing; a new organization's
"<O> access" is a copy of it (or of another organization's, ``offer_from``), made once,
never linked to it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import (
    KNOWN_FEATURE_KEYS,
    PINNED_FEATURES,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access import runtime
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.primary.feature_access__primary_adapter__FastAPI import (  # noqa: E501
    platform_router,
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
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service_test import (
    DATASET_TABLES,
    FEATURES,
    NOW,
)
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
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, PermissionDeniedError

EVERY = [key for key in KNOWN_FEATURE_KEYS if key not in PINNED_FEATURES]
COLLECTIONS = ["docs", "archive"]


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


@pytest.fixture
def data(nexus_db, audit) -> FeatureAccessService:
    """The service over a deployment listing datasets and vector collections."""

    async def dataset_catalog() -> list[tuple[str, str]]:
        return list(DATASET_TABLES)

    async def vector_catalog() -> list[str]:
        return list(COLLECTIONS)

    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        dataset_catalog=dataset_catalog,
        vector_catalog=vector_catalog,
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
                    vectors_closed=["archive"],
                )
            ),
        )

    beta = await _create(nexus_db, "beta", offer_from="acme")

    copied = _policy(nexus, beta.access_policy_id)
    offer = offer_of(copied.document)
    assert offer.features == {"chat", "files"}
    assert ("acme.sales", "*") in offer.agents
    assert offer.datasets_closed == {"finance"}
    assert offer.vectors_closed == {"archive"}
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
async def test_an_organization_admin_does_not_change_the_default(nexus, acme, service, audit):
    """Olivia may not change "Default organization access": a save is refused before
    anything of it is read, a change that changes nothing too, and the refusal names no
    policy (#1342)."""
    made = _make(nexus)
    before = _policy(nexus, made)
    for change in (FeatureChange("chat", "everyone", ()), FeatureChange("chat", "nobody", ())):
        with pytest.raises(PermissionDeniedError) as refused:
            await service.save("olivia", DEFAULT_ORGANIZATION, [change])
        assert before.name not in str(refused.value) and made not in str(refused.value)
    assert _policy(nexus, made).revision == before.revision
    assert audit.records == []


@pytest.mark.asyncio
async def test_until_it_is_made_its_page_says_so(nexus, acme, service):
    with pytest.raises(IAMNotFoundError):
        await service.read("root", DEFAULT_ORGANIZATION)


# -- datasets and vectors: a new organization starts with what the default closes ---------


def _closed(state: dict, key: str) -> set[str]:
    return {row[key] for row in state["rows"] if not row["offered"]}


@pytest.mark.asyncio
async def test_a_new_organization_starts_without_the_datasets_and_vectors_the_default_closes(
    nexus, acme, data, nexus_db
):
    _make(nexus)
    state = await data.set_datasets("root", DEFAULT_ORGANIZATION, {"hr": False})
    # Edited at the platform, under no organization's offer: nothing above it.
    assert state["policy"]["name"] == default_org_offer.NAME
    assert state["editable"] and state["ceiling"] is None
    assert _closed(state, "namespace") == {"hr"}
    state = await data.set_vectors("root", DEFAULT_ORGANIZATION, {"docs": False})
    assert state["editable"] and state["ceiling"] is None
    assert _closed(state, "collection") == {"docs"}

    beta = await _create(nexus_db, "beta")

    offer = offer_of(_policy(nexus, beta.access_policy_id).document)
    assert (offer.datasets_closed, offer.vectors_closed) == ({"hr"}, {"docs"})
    # The new organization's page reads them as its own closures, for its workspaces.
    beta_org = org_container("beta")
    assert _closed(await data.read_datasets("root", beta_org), "namespace") == {"hr"}
    assert _closed(await data.read_vectors("root", beta_org), "collection") == {"docs"}
    # Reopened afterwards in the default, they stay closed in the organization made before.
    await data.set_datasets("root", DEFAULT_ORGANIZATION, {"hr": True})
    await data.set_vectors("root", DEFAULT_ORGANIZATION, {"docs": True})
    offer = offer_of(_policy(nexus, beta.access_policy_id).document)
    assert (offer.datasets_closed, offer.vectors_closed) == ({"hr"}, {"docs"})


@pytest.mark.asyncio
async def test_an_organization_admin_closes_no_dataset_or_vector_of_the_default(nexus, acme, data):
    _make(nexus)
    state = await data.read_datasets("olivia", DEFAULT_ORGANIZATION)
    assert not state["editable"]
    # IAM refuses the write: the platform's policy is not hers to see, nor to change.
    with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
        await data.set_datasets("olivia", DEFAULT_ORGANIZATION, {"hr": False})
    with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
        await data.set_vectors("olivia", DEFAULT_ORGANIZATION, {"docs": False})
    with as_service_account("api"):
        policy = nexus.iam.get_policy(default_org_offer.policy_id(nexus.iam))
    assert offer_of(policy.document).is_empty()


def _by_header(request: Request) -> SimpleNamespace:
    user = request.headers.get("x-user")
    if not user:
        raise HTTPException(401, "Not authenticated")
    return SimpleNamespace(id=user, email=f"{user}@example.com", name=user)


@pytest.fixture
def platform(nexus, acme, data):
    """``/api/platform``, as the API mounts it, over a made "Default organization access"."""
    _make(nexus)
    previous = runtime.configure(lambda: data)
    app = FastAPI()
    app.include_router(platform_router, prefix="/api/platform")
    app.dependency_overrides[get_current_user_required] = _by_header
    yield TestClient(app)
    runtime.configure(previous)


@pytest.mark.parametrize(
    ("section", "key", "name"),
    [("datasets", "namespace", "hr"), ("vectors", "collection", "docs")],
)
def test_the_default_offers_datasets_and_vectors_pages_are_the_platform_admins(
    platform, section, key, name
):
    path = f"/api/platform/default-organization/offer/{section}"
    root, olivia = {"x-user": "root"}, {"x-user": "olivia"}
    read = platform.get(path, headers=root)
    assert read.status_code == 200, read.text
    assert read.json()["policy"]["name"] == default_org_offer.NAME
    assert _closed(read.json(), key) == set()
    saved = platform.put(path, json={"changes": {name: False}}, headers=root)
    assert saved.status_code == 200, saved.text
    assert _closed(saved.json(), key) == {name}
    # An organization's admin neither reads nor changes it (IAM refuses the write, or does
    # not show her the platform's policy); a malformed change is 422.
    assert platform.get(path, headers=olivia).status_code == 403
    refused = platform.put(path, json={"changes": {name: True}}, headers=olivia)
    assert refused.status_code in (403, 404)
    assert platform.put(path, json={"changes": {}}, headers=root).status_code == 422
    assert platform.get(path).status_code == 401
