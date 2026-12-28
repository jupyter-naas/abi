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

from dataclasses import replace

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
    WildcardNotNamedError,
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
    scoped_resource,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Known,
    Offer,
    item_pattern,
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
# The namespaces the deployment shares: a workspace closes only what it uses (#1935).
SHARED_DATASETS = frozenset({"people", "proposal_intelligence"})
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
def known() -> Known | None:
    """What the deployment has, as the service reads it; None: what the engine lists."""
    return None


@pytest.fixture
def service(nexus_db, audit, known) -> FeatureAccessService:
    async def deployment() -> Known:
        return known

    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        shared_datasets=lambda: SHARED_DATASETS,
        known=deployment if known is not None else None,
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


@pytest.mark.asyncio
async def test_settings_features_shows_what_the_deployment_starts_a_workspace_with(
    nexus, acme, nexus_db, service
):
    """``feature_flags.new_workspace_features`` (issue #1936): of Chat and Files, which Acme
    allows, Beta starts with Chat; Alpha, made before, keeps both."""
    nexus.flags.new_workspace_features = ["chat"]
    await _create(nexus_db, "beta")

    async def shown(workspace_id: str) -> set[str]:
        rows = (await service.read("olivia", workspace_id))["features"]
        return {row["key"] for row in rows if row["choice"] != "nobody"}

    assert await shown("beta") == {"chat"}
    assert await shown("alpha") == {"chat", "files"}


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


# -- (f) a wildcard its organization denies in part (review of #2054) ----------------------

KNOWN = Known(
    models=frozenset({"gpt-a", "gpt-x"}),
    items={
        "agents": frozenset({("acme.sales", "SalesAgent"), ("acme.sales", "Other")}),
        "apps": frozenset(),
        "workflows": frozenset(),
        "pipelines": frozenset(),
        "jobs": frozenset(),
    },
)
DENY_MODEL = {
    "sid": "DenyModel",
    "effect": "Deny",
    "actions": ["nexus:UseModel"],
    "resources": [scoped_resource("model", "gpt-x")],
}
DENY_AGENT = {
    "sid": "DenyAgent",
    "effect": "Deny",
    "actions": ["module:UseAgent"],
    "resources": [item_pattern("agents", "acme.sales", "SalesAgent")],
}
# Acme's access and Alpha's as the old code wrote it (not under Acme's), by case: every
# model with one denied, the whole module acme.sales with one of its agents denied.
WILDCARDS = {
    "models": (Offer.of(features=["chat", "files"], models=["*"]), DENY_MODEL),
    "module": (Offer.of(features=["chat", "files"], modules=["acme.sales"]), DENY_AGENT),
}


async def _partly_denied(nexus, acme, nexus_db, case: str, *, under: bool = False) -> None:
    """Acme denies part of the case's wildcard; Alpha offers it, its access not under
    Acme's (as the old code left it) or under it (``under``, as the code makes it)."""
    offer, deny = WILDCARDS[case]
    async with nexus_db() as db:
        org = await SqlDefaultsStore(db).get(org_container("acme"))
    document = offer_document(offer)
    _write(
        nexus,
        "root",
        org.access_policy_id,
        {**document, "statements": [*document["statements"], deny]},
    )
    _write(
        nexus,
        "api",
        acme.access_policy_id,
        offer_document(offer),
        **({} if under else {"parent": ""}),
    )


def _service(nexus_db, audit, known: Known | None, calls: list[str] | None = None):
    """The service reading ``known`` as what the deployment has, each read in ``calls``."""

    async def deployment() -> Known:
        if calls is not None:
            calls.append("read")
        return known

    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        shared_datasets=lambda: SHARED_DATASETS,
        known=deployment,
    )


def _named(nexus, acme, case: str) -> None:
    after = offer_of(_policy(nexus, acme.access_policy_id).document)
    if case == "models":
        assert after.models == {"gpt-a"}
    else:
        assert after.agents == {("acme.sales", "Other")}
        assert after.apps == {("acme.sales", "*")}


@pytest.mark.asyncio
@pytest.mark.parametrize("known", [KNOWN])
@pytest.mark.parametrize("case", ["models", "module"])
async def test_a_wildcard_the_organization_denies_in_part_is_named_and_saved(
    nexus, acme, nexus_db, api, audit, case
):
    """IAM refuses a wildcard a Deny reaches even in part: a write names it item by item
    first, and says so in the activity's detail."""
    await _partly_denied(nexus, acme, nexus_db, case)
    closed = api.put(
        "/api/workspaces/alpha/offer/datasets", json={"changes": {"people": False}}, headers=OLIVIA
    )
    assert closed.status_code == 200, closed.text
    _named(nexus, acme, case)
    assert offer_of(_policy(nexus, acme.access_policy_id).document).datasets_closed == {"people"}
    detail = audit.records[-1].action.detail
    assert (
        "healed=" in detail
        and ("models:-*" if case == "models" else "agents:-acme.sales/*") in detail
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["models", "module"])
async def test_the_migration_names_a_wildcard_the_organization_denies_in_part(
    nexus, acme, nexus_db, case
):
    await _partly_denied(nexus, acme, nexus_db, case)
    # What the deployment has is not known: not recorded, retried at the next start.
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam, Known())
    assert report is not None and ALPHA in report.failed
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam, KNOWN)
    assert report is not None and not report.failed
    assert report.cleaned == {
        ALPHA: (
            {"models": ["*"], "models+": ["gpt-a"]}
            if case == "models"
            else {"agents": ["acme.sales/*"], "agents+": ["acme.sales/Other"]}
        )
    }
    _named(nexus, acme, case)
    async with nexus_db() as db:
        assert await organization_refusals.migrate(db, nexus.iam, KNOWN) is None


# -- (g) a wildcard that cannot be named is never taken out whole (#2055) -----------------

# What the deployment lists when it cannot name the wildcard: no model (a registry that
# answered nothing), or the modules without acme.sales (its worker not seen yet).
UNNAMED = {
    "models": Known(models=frozenset(), items=KNOWN.items),
    "module": Known(
        models=KNOWN.models,
        items={**dict(KNOWN.items or {}), "agents": frozenset({("other.mod", "Agent")})},
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["models", "module"])
async def test_a_write_that_cannot_name_the_wildcard_keeps_it_and_is_refused(
    nexus, acme, nexus_db, audit, case
):
    await _partly_denied(nexus, acme, nexus_db, case)
    before = _policy(nexus, acme.access_policy_id)

    service = _service(nexus_db, audit, UNNAMED[case])
    with pytest.raises(WildcardNotNamedError, match="names none of the rest") as refused:
        await service.set_datasets("olivia", "alpha", {"people": False})
    assert "denies part of" in str(refused.value)
    after = _policy(nexus, acme.access_policy_id)
    assert after.revision == before.revision
    offer, _deny = WILDCARDS[case]
    assert offer_of(after.document) == offer
    if case == "models":
        # A change that takes the wildcard out itself goes: nothing is left to name.
        await service.set_models("olivia", "alpha", ["gpt-a"], "gpt-a")
        assert offer_of(_policy(nexus, acme.access_policy_id).document).models == {"gpt-a"}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["models", "module"])
async def test_the_migration_keeps_a_wildcard_it_cannot_name_until_a_start_that_can(
    nexus, acme, nexus_db, case
):
    """At a start where the module's worker is not seen yet (or the registry lists no
    model), the wildcard is kept and the move not recorded; the next start, which lists
    them, names it and records the move, though nothing else was removed."""
    await _partly_denied(nexus, acme, nexus_db, case)
    offer, _deny = WILDCARDS[case]
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam, UNNAMED[case])
    assert report is not None and ALPHA in report.failed and report.cleaned == {}
    assert offer_of(_policy(nexus, acme.access_policy_id).document) == offer
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam, KNOWN)
    assert report is not None and not report.failed and ALPHA in report.cleaned
    _named(nexus, acme, case)
    async with nexus_db() as db:
        assert await organization_refusals.migrate(db, nexus.iam, KNOWN) is None


@pytest.mark.asyncio
async def test_what_the_deployment_has_is_read_only_for_a_wildcard_denied_in_part(
    nexus, acme, acme_denies_documents, nexus_db, monkeypatch
):
    """Reading it lists the modules over NATS and asks the model registry: the migration
    and a new workspace do it only when a wildcard needs naming (#2055)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults

    calls: list[str] = []

    async def deployment_known() -> Known:
        calls.append("read")
        return KNOWN

    monkeypatch.setattr(organization_refusals, "deployment_known", deployment_known)
    monkeypatch.setattr(container_defaults, "deployment_known", deployment_known)
    # Acme denies Documents only: nothing to name.
    _write(
        nexus,
        "api",
        acme.access_policy_id,
        offer_document(Offer.of(features=["chat", "files", "documents"], models=["*"])),
        parent="",
    )
    await _create(nexus_db, "beta")
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam)
    assert report is not None and not report.failed
    assert calls == []


@pytest.mark.asyncio
async def test_a_new_workspace_keeps_every_model_its_organization_denies_one_of(
    nexus, acme, nexus_db, audit, monkeypatch
):
    """A new workspace's access is under its organization's: IAM takes the denied model
    back through the chain and accepts ``*``, so it is kept, never named (a frozen list),
    and what the deployment has is never read (#2055); its admins save it as ever."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults

    calls: list[str] = []

    async def deployment_known() -> Known:
        calls.append("read")
        return KNOWN

    monkeypatch.setattr(container_defaults, "deployment_known", deployment_known)
    await _partly_denied(nexus, acme, nexus_db, "models")
    beta = await _create(nexus_db, "beta")
    assert offer_of(_policy(nexus, beta.access_policy_id).document).models == {"*"}
    service = _service(nexus_db, audit, UNNAMED["models"], calls)
    await service.set_datasets("olivia", "beta", {"people": False})
    await service.set_models("olivia", "beta", ["*"], None)
    assert offer_of(_policy(nexus, beta.access_policy_id).document).models == {"*"}
    assert calls == []


# -- (h) under its organization's access, IAM decides the wildcard (#2056 review) ----------


@pytest.mark.asyncio
@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize("case", ["models", "module"])
async def test_a_workspace_under_its_organization_keeps_and_saves_its_wildcard(
    nexus, acme, nexus_db, audit, case, listed
):
    """Alpha's access under Acme's: whatever the deployment's list, a save names nothing
    and refuses nothing (IAM accepts the wildcard), and offering every model again goes."""
    await _partly_denied(nexus, acme, nexus_db, case, under=True)
    calls: list[str] = []
    service = _service(nexus_db, audit, KNOWN if listed else UNNAMED[case], calls)
    await service.set_datasets("olivia", "alpha", {"people": False})
    offer, _deny = WILDCARDS[case]
    after = offer_of(_policy(nexus, acme.access_policy_id).document)
    assert after == replace(offer, datasets_closed=frozenset({"people"}))
    if case == "models":
        await service.set_models("olivia", "alpha", ["gpt-a"], "gpt-a")
        await service.set_models("olivia", "alpha", ["*"], None)
        assert offer_of(_policy(nexus, acme.access_policy_id).document).models == {"*"}
    assert calls == []


@pytest.mark.asyncio
async def test_every_model_added_back_where_iam_refuses_it_is_iams_to_refuse(
    nexus, acme, nexus_db, audit
):
    """Alpha's access not under Acme's, offering one model: offering every model again is an
    addition, IAM's to decide (it refuses ``*`` there, a Deny reaching part of it), never
    refused here as a wildcard that could not be named."""
    await _partly_denied(nexus, acme, nexus_db, "models")
    service = _service(nexus_db, audit, KNOWN)
    await service.set_datasets("olivia", "alpha", {"people": False})
    _named(nexus, acme, "models")
    with pytest.raises(GrantNotHeldError, match="nexus:model"):
        await service.set_models("olivia", "alpha", ["*"], None)
    assert offer_of(_policy(nexus, acme.access_policy_id).document).models == {"gpt-a"}


@pytest.mark.asyncio
async def test_the_migration_keeps_the_wildcard_of_a_workspace_under_its_organization(
    nexus, acme, nexus_db, monkeypatch
):
    calls: list[str] = []

    async def deployment_known() -> Known:
        calls.append("read")
        return KNOWN

    monkeypatch.setattr(organization_refusals, "deployment_known", deployment_known)
    await _partly_denied(nexus, acme, nexus_db, "models", under=True)
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam)
    assert report is not None and not report.failed and ALPHA in report.kept
    assert offer_of(_policy(nexus, acme.access_policy_id).document).models == {"*"}
    assert calls == []


@pytest.mark.asyncio
async def test_the_migration_is_recorded_after_its_last_attempt_with_what_is_pending(
    nexus, acme, nexus_db
):
    """A module whose worker never shows: the move is retried ``MAX_ATTEMPTS`` starts, then
    recorded with Alpha pending, its wildcard kept, rather than costing every start."""
    await _partly_denied(nexus, acme, nexus_db, "module")
    for _attempt in range(organization_refusals.MAX_ATTEMPTS - 1):
        async with nexus_db() as db:
            report = await organization_refusals.migrate(db, nexus.iam, UNNAMED["module"])
        assert report is not None and ALPHA in report.failed and not report.pending
    async with nexus_db() as db:
        report = await organization_refusals.migrate(db, nexus.iam, UNNAMED["module"])
    assert report is not None and ALPHA in report.pending
    assert "pending" in report.to_dict()
    offer, _deny = WILDCARDS["module"]
    assert offer_of(_policy(nexus, acme.access_policy_id).document) == offer
    async with nexus_db() as db:
        assert await organization_refusals.migrate(db, nexus.iam, KNOWN) is None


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
