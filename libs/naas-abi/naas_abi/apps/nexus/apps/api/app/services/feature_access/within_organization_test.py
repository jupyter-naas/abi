"""A workspace never offers what its organization refuses, and what the organization
refuses can always be taken back (issue #2052).

Acme's access ("Acme access") offers Chat, Files, Documents and the module acme.sales, and
caps Documents to none: a Deny of ``nexus:UseFeature`` on it, as an organization's access
levels write it. Olivia owns Acme and Alpha (``service_test``); root is a platform admin.

Before the fix, a new workspace offered every enabled feature of the deployment, Documents
included; a workspace written so whose access is not under its organization's (as the one
seen in production) could then not be saved by anyone holding Acme's access: IAM refused
every write ("a Deny of policy Acme access refuses ..."), and Features refused Nobody on
Documents ("You do not hold Documents here")."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access import runtime
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.primary.feature_access__primary_adapter__FastAPI import (  # noqa: E501
    router,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.secondary.postgres import (  # noqa: E501
    SqlFeaturePolicyStore,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.default_org_offer_test import (
    _by_header,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.port import FeatureChange
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    FeatureAccessService,
    OfferChange,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service_test import ALPHA
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels, organization_refusals
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_document,
    offer_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (  # noqa: E501
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceCreateInput
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam.IAMPorts import GrantNotHeldError

FEATURES = ["chat", "files", "marketplace", "documents"]
OLIVIA, ROOT = {"x-user": "olivia"}, {"x-user": "root"}
SALES_AGENT = {"kind": "agents", "module": "acme.sales", "name": "SalesAgent", "offered": True}


@pytest.fixture
def enabled_features() -> list[str]:
    return FEATURES


def _policy(nexus: NexusIam, policy_id: str):
    with as_service_account("api"):
        return nexus.iam.get_policy(policy_id)


def _write(nexus: NexusIam, who: str, policy_id: str, document: dict, **kwargs) -> None:
    current = _policy(nexus, policy_id)
    context = NexusIam.context(who) if who != "api" else None
    if context is None:
        with as_service_account("api"):
            nexus.iam.update_policy(
                policy_id, expected_revision=current.revision, document=document, **kwargs
            )
        return
    with use_call_context(context):
        nexus.iam.update_policy(
            policy_id, expected_revision=current.revision, document=document, **kwargs
        )


@pytest.fixture
async def acme_denies_documents(nexus, acme, nexus_db):
    """Acme's access offers Documents and caps it to none: it denies it."""
    async with nexus_db() as db:
        org = await SqlDefaultsStore(db).get(org_container("acme"))
    document = offer_document(
        Offer.of(modules=["acme.sales"], features=["chat", "files", "documents"])
    )
    document = access_levels.with_levels(document, "cap", {"feature:documents": "none"})
    _write(nexus, "root", org.access_policy_id, document)
    return org


@pytest.fixture
async def stuck(nexus, acme, acme_denies_documents):
    """Alpha as the old code wrote it (every enabled feature it had), its access not under
    Acme's, as the workspace seen in production: every write of it was refused."""
    _write(
        nexus,
        "api",
        acme.access_policy_id,
        offer_document(Offer.of(features=["chat", "files", "documents"])),
        parent="",
    )
    return acme


@pytest.fixture
def service(nexus_db, audit) -> FeatureAccessService:
    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
    )


@pytest.fixture
def api(nexus, acme, service):
    """``/api/workspaces``'s feature access and offer routes, as the API mounts them."""
    previous = runtime.configure(lambda: service)
    app = FastAPI()
    app.include_router(router, prefix="/api/workspaces")
    app.dependency_overrides[get_current_user_required] = _by_header
    yield TestClient(app)
    runtime.configure(previous)


async def _create(nexus_db, workspace_id: str, catalog_seed: dict | None = None):
    """A workspace of Acme made as ``POST /api/workspaces`` makes it; its record."""
    async with nexus_db() as db:
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        await workspaces.create_workspace(
            WorkspaceCreateInput(
                name=workspace_id.title(),
                slug=workspace_id,
                owner_id="olivia",
                organization_id="acme",
                id=workspace_id,
                catalog_seed=catalog_seed,
            )
        )
        await db.commit()
        return await SqlDefaultsStore(db).get(workspace_container("acme", workspace_id))


def _features(nexus: NexusIam, record) -> frozenset[str]:
    return offer_of(_policy(nexus, record.access_policy_id).document).features


# -- (a) at creation ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_workspace_offers_nothing_its_organization_refuses(
    nexus, acme_denies_documents, nexus_db
):
    beta = await _create(nexus_db, "beta")
    # Documents is denied, Marketplace beyond Acme's allow-list: neither is named.
    assert _features(nexus, beta) == {"chat", "files"}
    # From a catalog seed too: its shared modules within Acme's.
    gamma = await _create(
        nexus_db, "gamma", catalog_seed={"agents": [], "modules": ["acme.sales", "other.mod"]}
    )
    offer = offer_of(_policy(nexus, gamma.access_policy_id).document)
    assert offer.features == {"chat", "files"}
    assert offer.agents == {("acme.sales", "*")}
    # Its admins write it again at once: nothing in it is refused.
    with use_call_context(NexusIam.context("olivia")):
        current = nexus.iam.get_policy(beta.access_policy_id)
        nexus.iam.update_policy(
            beta.access_policy_id,
            expected_revision=current.revision,
            document=offer_document(Offer.of(features=["chat"])),
        )


# -- (b) its offer is saved ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_workspaces_offer_and_datasets_are_saved(
    nexus, acme_denies_documents, nexus_db, api
):
    await _create(nexus_db, "beta")
    for who in (OLIVIA, ROOT):
        added = api.put("/api/workspaces/beta/offer", json={"changes": [SALES_AGENT]}, headers=who)
        assert added.status_code == 200, added.text
        closed = api.put(
            "/api/workspaces/beta/offer/datasets",
            json={"changes": {"people": False, "proposal_intelligence": False}},
            headers=who,
        )
        assert closed.status_code == 200, closed.text
    async with nexus_db() as db:
        beta = await SqlDefaultsStore(db).get(workspace_container("acme", "beta"))
    offer = offer_of(_policy(nexus, beta.access_policy_id).document)
    assert ("acme.sales", "SalesAgent") in offer.agents
    assert offer.datasets_closed == {"people", "proposal_intelligence"}
    assert "documents" not in offer.features


# -- (c) a workspace the old code wrote -----------------------------------------------------


@pytest.mark.asyncio
async def test_a_stuck_workspace_is_refused_by_iam_until_it_drops_what_acme_refuses(nexus, stuck):
    """The world of the issue: IAM refuses the write as written by the old code."""
    document = offer_document(
        Offer.of(features=["chat", "files", "documents"], agents=[("acme.sales", "SalesAgent")])
    )
    with pytest.raises(GrantNotHeldError, match="nexus:feature/documents"):
        _write(nexus, "olivia", stuck.access_policy_id, document)


@pytest.mark.asyncio
async def test_a_stuck_workspace_is_saved_again_and_drops_what_acme_refuses(nexus, stuck, api):
    added = api.put("/api/workspaces/alpha/offer", json={"changes": [SALES_AGENT]}, headers=OLIVIA)
    assert added.status_code == 200, added.text
    offer = offer_of(_policy(nexus, stuck.access_policy_id).document)
    assert offer.features == {"chat", "files"}
    assert ("acme.sales", "SalesAgent") in offer.agents
    closed = api.put(
        "/api/workspaces/alpha/offer/datasets",
        json={"changes": {"people": False}},
        headers=OLIVIA,
    )
    assert closed.status_code == 200, closed.text
    assert offer_of(_policy(nexus, stuck.access_policy_id).document).datasets_closed == {"people"}


@pytest.mark.asyncio
@pytest.mark.parametrize("under_acme", [True, False])
async def test_the_migration_cleans_a_workspace_the_old_code_wrote(
    nexus, acme, acme_denies_documents, nexus_db, under_acme
):
    _write(
        nexus,
        "api",
        acme.access_policy_id,
        offer_document(Offer.of(features=["chat", "files", "documents"], search_sources=["chat"])),
        **({} if under_acme else {"parent": ""}),
    )
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam)
    assert report is not None and not report.failed
    # Documents, which Acme denies; not a search source beyond its allow-list (bounded).
    assert report.cleaned == {ALPHA: {"features": ["documents"]}}
    after = _policy(nexus, acme.access_policy_id)
    assert offer_of(after.document) == Offer.of(features=["chat", "files"], search_sources=["chat"])
    # Recorded: a second start changes nothing, even what was written since.
    _write(
        nexus,
        "api",
        acme.access_policy_id,
        offer_document(Offer.of(features=["chat", "files", "documents"])),
    )
    async with nexus_db() as db:
        assert await organization_refusals.migrate(db, nexus.iam) is None
    assert "documents" in _features(nexus, acme)


@pytest.mark.asyncio
async def test_the_migration_keeps_what_its_organization_does_not_deny(nexus, acme, nexus_db):
    """Alpha offers Chat and Files, which Acme allows (``service_test``): unchanged."""
    before = _policy(nexus, acme.access_policy_id)
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam)
    assert report is not None and report.cleaned == {} and ALPHA in report.kept
    assert _policy(nexus, acme.access_policy_id).revision == before.revision


# -- (d) Nobody on a feature the organization denies ----------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stuck_too", [False, True])
async def test_nobody_takes_back_a_feature_the_organization_denies(
    nexus, acme, acme_denies_documents, service, stuck_too
):
    # Alpha as the old code wrote it; under Acme's access or not (``stuck``).
    _write(
        nexus,
        "api",
        acme.access_policy_id,
        offer_document(Offer.of(features=["chat", "files", "documents"])),
        **({"parent": ""} if stuck_too else {}),
    )
    rows = (await service.read("olivia", "alpha"))["features"]
    row = next(r for r in rows if r["key"] == "documents")
    assert row["choice"] == "everyone" and not row["held"] and not row["offered"]
    assert row["editable"], row["reason"]
    state = await service.save("olivia", "alpha", [FeatureChange("documents", "nobody")])
    assert state["errors"] == {}
    assert next(r for r in state["features"] if r["key"] == "documents")["choice"] == "nobody"
    assert _features(nexus, acme) == {"chat", "files"}
    # Giving it back is still refused: nobody holds it, the organization does not offer it.
    state = await service.save("olivia", "alpha", [FeatureChange("documents", "everyone")])
    assert set(state["errors"]) == {"documents"}
    assert "documents" not in _features(nexus, acme)


# -- (e) what the caller does not hold is still refused --------------------------------------


@pytest.mark.asyncio
async def test_adding_what_the_caller_does_not_hold_is_still_refused(
    nexus, acme, acme_denies_documents, service
):
    """Carol, an admin of Alpha only, holds no agent of acme.sales: IAM refuses her adding
    one, self-heal or not; the offer is left as it was."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

    await MEMBERSHIPS.grant("carol", "admin", ALPHA)
    before = _policy(nexus, acme.access_policy_id)
    with pytest.raises(GrantNotHeldError):
        await service.save_offer(
            "carol", "alpha", [OfferChange("agents", "acme.sales", "SalesAgent", True)]
        )
    assert _policy(nexus, acme.access_policy_id).revision == before.revision
    # And a feature Alpha's admins do not hold (beyond Acme's): Features refuses it.
    state = await service.save("carol", "alpha", [FeatureChange("marketplace", "everyone")])
    assert "marketplace" in state["errors"]
    assert "marketplace" not in _features(nexus, acme)
