"""Organization settings › Features › Models, Search, Files and Ontologies, and Platform
settings' (#1913): what "<O> offer" lets every workspace of the organization use, at
``/api/organizations/{id}/offer/models|search-sources|ontologies``; the platform's limit
on the organization, "<O> access", at ``/api/platform/organizations/{id}/offer/...``; and the
offer a new organization copies, at ``/api/platform/default-organization/offer/...`` (ADR
``20261208_organization_offer_layer``). They read with the offer (``GET .../offer``).

The organization only narrows: what the platform's limit leaves out shows closed above, and
the organization's admins never reopen it; the limit and the default are the platform
admin's alone; a member of one of its workspaces reads and changes none of them."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access import runtime
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.primary.feature_access__primary_adapter__FastAPI import (  # noqa: E501
    org_router,
    platform_router,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.secondary.postgres import (  # noqa: E501
    SqlFeaturePolicyStore,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.default_org_offer_test import (
    _by_header,
    _make,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    FeatureAccessService,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service_test import (
    FEATURES,
    ontology_catalog,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import ontologies_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam, widen_org
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer, offer_of
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context

OLIVIA, ROOT, BOB = {"x-user": "olivia"}, {"x-user": "root"}, {"x-user": "bob"}
ORG = "/api/organizations/acme"
LIMIT = "/api/platform/organizations/acme"
DEFAULT = "/api/platform/default-organization"
# Each page's write: its path under ``/offer``, and a body that narrows. (Files: the
# ``files`` feature, Access › Features' route; the files given outside a workspace are each
# workspace's.)
WRITES = [
    ("search-sources", {"changes": {"chat": False}}),
    ("models", {"models": ["model-a"], "default": "model-a"}),
    ("ontologies", {"changes": {"core:agent.ttl": False}}),
]
FILES = ["core:bfo.ttl", "core:agent.ttl", "acme.sales:sales.ttl"]


@pytest.fixture
def enabled_features() -> list[str]:
    return [*FEATURES, "ontology"]


@pytest.fixture
async def service(nexus, acme, nexus_db, audit) -> FeatureAccessService:
    """The service over the deployment's ontology files; Acme's limit and offer let its
    workspaces use two search sources, two models and every ontology file (as ``ontologies_offer_v1`` writes it)."""
    widened = Offer.of(
        search_sources=["chat", "files"],
        models=["model-a", "model-b"],
        default_model="model-a",
    )
    record = await CONTAINER_DEFAULTS.record_of(org_container("acme"))
    with use_call_context(NexusIam.context("root")):
        widen_org(nexus.iam, record, widened)
        for policy_id in (record.access_policy_id, record.offer_policy_id):
            policy = nexus.iam.get_policy(policy_id)
            nexus.iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=ontologies_offer.with_ontologies(
                    policy.document, org_container("acme"), []
                ),
            )
    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        ontology_catalog=ontology_catalog,
    )


@pytest.fixture
def api(nexus, service):
    """``/api/organizations`` and ``/api/platform``, as the API mounts them."""
    _make(nexus)
    previous = runtime.configure(lambda: service)
    app = FastAPI()
    app.include_router(org_router, prefix="/api/organizations")
    app.include_router(platform_router, prefix="/api/platform")
    app.dependency_overrides[get_current_user_required] = _by_header
    yield TestClient(app)
    runtime.configure(previous)


def _ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
async def acme_org(acme):
    """Acme's record: its "<O> access" and "<O> offer"."""
    return await CONTAINER_DEFAULTS.record_of(org_container("acme"))


def _offer_document(nexus, record):
    """The document of "Acme offer"."""
    with as_service_account("api"):
        return nexus.iam.get_policy(record.offer_policy_id).document


@pytest.mark.parametrize(("section", "body"), WRITES)
def test_an_organizations_owner_narrows_its_offer_not_the_platforms_limit(api, section, body):
    state = _ok(api.put(f"{ORG}/offer/{section}", json=body, headers=OLIVIA))
    assert state["policy"]["name"] == "Acme offer"
    assert state["editable"] is True
    limit = _ok(api.get(f"{LIMIT}/offer", headers=ROOT))
    assert limit["policy"]["name"] == "Acme access"
    assert limit["offered"]["search_sources"] == ["chat", "files"]
    assert limit["models"]["offered"] == ["model-a", "model-b"]


@pytest.mark.parametrize(("section", "body"), WRITES)
def test_the_platforms_limit_and_the_default_are_the_platform_admins(api, section, body):
    for base in (LIMIT, DEFAULT):
        assert api.put(f"{base}/offer/{section}", json=body, headers=OLIVIA).status_code in (
            403,
            404,
        )
    assert _ok(api.put(f"{LIMIT}/offer/{section}", json=body, headers=ROOT))["policy"]["name"] == (
        "Acme access"
    )


@pytest.mark.parametrize(("section", "body"), WRITES)
def test_a_member_of_a_workspace_changes_none_of_them(api, section, body):
    for base in (ORG, LIMIT, DEFAULT):
        path = f"{base}/offer/{section}"
        assert api.put(path, json=body, headers=BOB).status_code in (403, 404)
        assert api.put(path, json=body).status_code == 401


def test_search_sources_the_platform_closes_show_closed_and_never_reopen(api):
    _ok(api.put(f"{LIMIT}/offer/search-sources", json={"changes": {"files": False}}, headers=ROOT))
    state = _ok(api.get(f"{ORG}/offer", headers=OLIVIA))
    # Still in "<O> offer", but closed above it: no workspace uses it.
    assert state["search_sources_closed"]["files"] == "Acme access"
    assert "chat" not in state["search_sources_closed"]
    refused = api.put(
        f"{ORG}/offer/search-sources", json={"changes": {"web.wikipedia": True}}, headers=OLIVIA
    )
    assert refused.status_code in (403, 422), refused.text
    # The limit itself has nothing above it.
    assert _ok(api.get(f"{LIMIT}/offer", headers=ROOT))["search_sources_closed"] == {}


def test_models_beyond_the_limit_show_closed_and_are_refused(api):
    state = _ok(api.get(f"{ORG}/offer", headers=OLIVIA))
    assert state["models"]["ceiling"] == ["model-a", "model-b"]
    saved = _ok(
        api.put(
            f"{ORG}/offer/models",
            json={"models": ["model-b"], "default": "model-b"},
            headers=OLIVIA,
        )
    )
    assert saved["models"]["offered"] == ["model-b"] and saved["models"]["default"] == "model-b"
    refused = api.put(
        f"{ORG}/offer/models", json={"models": ["model-c"], "default": "model-c"}, headers=OLIVIA
    )
    assert refused.status_code in (403, 422), refused.text
    # Every model is beyond a limit that names two.
    assert state["models"]["every_closed_by"] == "Acme access"
    assert _ok(api.get(f"{LIMIT}/offer", headers=ROOT))["models"]["ceiling"] is None


def test_files_given_outside_a_workspace_are_each_workspaces_to_give(api):
    """Organization, Platform and System Files are given by each workspace's "<W> access",
    within what the caller holds, bounded by no policy above it (IAM's given statements):
    an organization's offer, attached to its admins, holds none. No route changes them at the
    organization or the platform; the offer still reads them."""
    assert api.put(
        f"{ORG}/offer/files", json={"platform_files": "read"}, headers=OLIVIA
    ).status_code in (
        404,
        405,
    )
    rows = _ok(api.get(f"{ORG}/offer", headers=OLIVIA))["files"]
    assert {r["key"] for r in rows} >= {"org_files", "platform_files", "system_files"}


def test_an_organization_offers_every_ontology_file_or_some(api, nexus, acme_org):
    rows = {r["id"]: r for r in _ok(api.get(f"{ORG}/offer", headers=OLIVIA))["ontologies"]["rows"]}
    assert set(rows) == set(FILES)
    assert all(r["offered"] and r["editable"] for r in rows.values())
    # One taken back: the others are named, no longer every file.
    state = _ok(
        api.put(
            f"{ORG}/offer/ontologies", json={"changes": {"core:agent.ttl": False}}, headers=OLIVIA
        )
    )
    rows = {r["id"]: r for r in state["ontologies"]["rows"]}
    assert not rows["core:agent.ttl"]["offered"] and rows["core:bfo.ttl"]["offered"]
    assert not ontologies_offer.has_every_file(_offer_document(nexus, acme_org))
    assert offer_of(_offer_document(nexus, acme_org)).ontologies == {
        "core:bfo.ttl",
        "acme.sales:sales.ttl",
    }
    # Giving it back widens the offer: the platform admin's alone (IAM), as reopening a
    # dataset. Given back, every file again (the ones added later too).
    back = {"changes": {"core:agent.ttl": True}}
    assert api.put(f"{ORG}/offer/ontologies", json=back, headers=OLIVIA).status_code == 403
    _ok(api.put(f"{ORG}/offer/ontologies", json=back, headers=ROOT))
    assert ontologies_offer.has_every_file(_offer_document(nexus, acme_org))
    assert offer_of(_offer_document(nexus, acme_org)).ontologies == frozenset()


def test_an_ontology_file_the_platform_closes_shows_closed_above(api):
    _ok(
        api.put(
            f"{LIMIT}/offer/ontologies", json={"changes": {"core:bfo.ttl": False}}, headers=ROOT
        )
    )
    rows = {r["id"]: r for r in _ok(api.get(f"{ORG}/offer", headers=OLIVIA))["ontologies"]["rows"]}
    assert rows["core:bfo.ttl"]["closed_above"] is True
    assert "Acme access" in rows["core:bfo.ttl"]["reason"]
    assert rows["core:agent.ttl"]["closed_above"] is False
    # Taking it back from the offer is still the organization's.
    state = _ok(
        api.put(
            f"{ORG}/offer/ontologies", json={"changes": {"core:bfo.ttl": False}}, headers=OLIVIA
        )
    )
    rows = {r["id"]: r for r in state["ontologies"]["rows"]}
    assert not rows["core:bfo.ttl"]["offered"] and not rows["core:bfo.ttl"]["editable"]


def test_the_default_offer_is_set_by_the_platform_admin(api):
    sources = _ok(
        api.put(f"{DEFAULT}/offer/search-sources", json={"changes": {"chat": True}}, headers=ROOT)
    )
    assert sources["offered"]["search_sources"] == ["chat"]
    assert sources["search_sources_closed"] == {}
    models = _ok(
        api.put(
            f"{DEFAULT}/offer/models",
            json={"models": ["model-a"], "default": "model-a"},
            headers=ROOT,
        )
    )
    assert models["models"]["offered"] == ["model-a"] and models["models"]["ceiling"] is None
    rows = _ok(api.get(f"{DEFAULT}/offer", headers=ROOT))["ontologies"]["rows"]
    assert {r["id"] for r in rows} == set(FILES)
    # The default offers nothing yet: no ontology file until one is turned on.
    assert not any(r["offered"] for r in rows)
    state = _ok(
        api.put(
            f"{DEFAULT}/offer/ontologies", json={"changes": {"core:bfo.ttl": True}}, headers=ROOT
        )
    )
    assert [r["id"] for r in state["ontologies"]["rows"] if r["offered"]] == ["core:bfo.ttl"]
