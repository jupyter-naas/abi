"""Organization settings › Features › Models, Search, Files and Ontologies, and Platform
settings' (#1913): what "<O> access" lets every workspace of the organization use, at
``/api/organizations/{id}/offer/models|search-sources|ontologies``, which Platform settings
edit too (the organization picked atop); and the offer a new organization copies, at
``/api/platform/default-organization/offer/...`` (ADR ``20261211_single_organization_access``).
They read with the offer (``GET .../offer``).

The organization's admins only narrow; the platform admin widens and reopens; what "<O>
access" leaves out shows closed above in its workspaces; the default is the platform admin's
alone; a member of one of its workspaces changes none of them."""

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
from naas_abi_core.services.iam.policy import POLICY_VERSION

OLIVIA, ROOT, BOB = {"x-user": "olivia"}, {"x-user": "root"}, {"x-user": "bob"}
ORG = "/api/organizations/acme"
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
    """The service over the deployment's ontology files; Acme's access lets its workspaces
    use two search sources, two models and every ontology file (as ``ontologies_offer_v1``
    writes it)."""
    widened = Offer.of(
        search_sources=["chat", "files"],
        models=["model-a", "model-b"],
        default_model="model-a",
    )
    record = await CONTAINER_DEFAULTS.record_of(org_container("acme"))
    with use_call_context(NexusIam.context("root")):
        widen_org(nexus.iam, record, widened)
        policy = nexus.iam.get_policy(record.access_policy_id)
        nexus.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=ontologies_offer.with_ontologies(policy.document, org_container("acme"), []),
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
    """Acme's record: its "<O> access"."""
    return await CONTAINER_DEFAULTS.record_of(org_container("acme"))


def _access_document(nexus, record):
    """The document of "Acme access"."""
    with as_service_account("api"):
        return nexus.iam.get_policy(record.access_policy_id).document


@pytest.mark.parametrize(("section", "body"), WRITES)
def test_an_organizations_owner_narrows_its_access_the_platform_reads_the_same(api, section, body):
    state = _ok(api.put(f"{ORG}/offer/{section}", json=body, headers=OLIVIA))
    assert state["policy"]["name"] == "Acme access"
    assert state["editable"] is True
    # Platform settings, Acme picked atop: the same policy, as narrowed.
    platform = _ok(api.get(f"{ORG}/offer", headers=ROOT))
    assert platform["policy"] == state["policy"] and platform["editable"] is True
    assert platform["offered"] == state["offered"]


@pytest.mark.parametrize(("section", "body"), WRITES)
def test_the_platform_admin_writes_it_too_and_the_default_alone(api, section, body):
    assert api.put(f"{DEFAULT}/offer/{section}", json=body, headers=OLIVIA).status_code in (
        403,
        404,
    )
    assert _ok(api.put(f"{ORG}/offer/{section}", json=body, headers=ROOT))["policy"]["name"] == (
        "Acme access"
    )


@pytest.mark.parametrize(("section", "body"), WRITES)
def test_a_member_of_a_workspace_changes_none_of_them(api, section, body):
    for base in (ORG, DEFAULT):
        path = f"{base}/offer/{section}"
        assert api.put(path, json=body, headers=BOB).status_code in (403, 404)
        assert api.put(path, json=body).status_code == 401


@pytest.mark.asyncio
async def test_search_sources_the_platform_closes_show_closed_below_and_never_reopen(api, service):
    _ok(api.put(f"{ORG}/offer/search-sources", json={"changes": {"files": False}}, headers=ROOT))
    # "<O> access" has nothing above it; its workspaces find the source closed above them.
    assert _ok(api.get(f"{ORG}/offer", headers=OLIVIA))["search_sources_closed"] == {}
    alpha = await service.read_offer("olivia", "alpha")
    assert alpha["search_sources_closed"]["files"] == "Acme access"
    assert "chat" not in alpha["search_sources_closed"]
    # Its admins never reopen it, nor widen: the platform admin's alone (IAM).
    for source in ("files", "web.wikipedia"):
        refused = api.put(
            f"{ORG}/offer/search-sources", json={"changes": {source: True}}, headers=OLIVIA
        )
        assert refused.status_code in (403, 422), refused.text
    reopened = _ok(
        api.put(f"{ORG}/offer/search-sources", json={"changes": {"files": True}}, headers=ROOT)
    )
    assert reopened["offered"]["search_sources"] == ["chat", "files"]


@pytest.mark.asyncio
async def test_models_beyond_the_organizations_access_show_closed_and_are_refused(api, service):
    state = _ok(api.get(f"{ORG}/offer", headers=OLIVIA))
    assert state["models"]["ceiling"] is None  # nothing above "<O> access"
    alpha = await service.read_offer("olivia", "alpha")
    assert alpha["models"]["ceiling"] == ["model-a", "model-b"]
    # Every model is beyond an organization's access that names two.
    assert alpha["models"]["every_closed_by"] == "Acme access"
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


def test_files_given_outside_a_workspace_are_each_workspaces_to_give(api):
    """Organization, Platform and System Files are given by each workspace's "<W> access",
    within what the caller holds, bounded by no policy above it (IAM's given statements):
    an organization's access, attached to its admins, holds none. No route changes them at the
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
    assert not ontologies_offer.has_every_file(_access_document(nexus, acme_org))
    assert offer_of(_access_document(nexus, acme_org)).ontologies == {
        "core:bfo.ttl",
        "acme.sales:sales.ttl",
    }
    # Giving it back widens "<O> access": the platform admin's alone (IAM), as reopening a
    # dataset. Given back, every file again (the ones added later too).
    back = {"changes": {"core:agent.ttl": True}}
    assert api.put(f"{ORG}/offer/ontologies", json=back, headers=OLIVIA).status_code == 403
    _ok(api.put(f"{ORG}/offer/ontologies", json=back, headers=ROOT))
    assert ontologies_offer.has_every_file(_access_document(nexus, acme_org))
    assert offer_of(_access_document(nexus, acme_org)).ontologies == frozenset()
    # ``*``, as a workspace's page names every file (#2016): off names each, on is every.
    _ok(api.put(f"{ORG}/offer/ontologies", json={"changes": {"*": False}}, headers=OLIVIA))
    assert not ontologies_offer.has_every_file(_access_document(nexus, acme_org))
    assert offer_of(_access_document(nexus, acme_org)).ontologies == set(FILES)
    _ok(api.put(f"{ORG}/offer/ontologies", json={"changes": {"*": True}}, headers=ROOT))
    assert ontologies_offer.has_every_file(_access_document(nexus, acme_org))


@pytest.mark.asyncio
async def test_an_ontology_file_the_platform_closes_shows_closed_above_in_a_workspace(api, service):
    _ok(api.put(f"{ORG}/offer/ontologies", json={"changes": {"core:bfo.ttl": False}}, headers=ROOT))
    alpha = await service.read_offer("olivia", "alpha")
    rows = {r["id"]: r for r in alpha["ontologies"]["rows"]}
    assert rows["core:bfo.ttl"]["closed_above"] is True
    assert "Acme access" in rows["core:bfo.ttl"]["reason"]
    assert rows["core:agent.ttl"]["closed_above"] is False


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


def test_an_organizations_admins_see_no_module_beyond_its_access_the_platform_admin_every_one(
    api, nexus, acme_org
):
    """Module names may be the deployment's own: an organization's owners and admins, who
    only narrow "<O> access", get it as their ceiling (as a workspace's admins get their
    organization's); the platform admin, who widens it, gets none (every module listed)."""
    olivia = _ok(api.get(f"{ORG}/offer", headers=OLIVIA))
    assert olivia["editable"] is True  # she narrows it
    allowed = offer_of(_access_document(nexus, acme_org))
    for kind in ("agents", "apps", "workflows"):
        assert {(i["module"], i["name"]) for i in olivia["ceiling"][kind]} == set(
            allowed.items(kind)
        )
    # Acme allows its module acme.sales whole: that alone, no other module of the platform.
    assert olivia["ceiling"]["agents"] == [{"module": "acme.sales", "name": "*"}]
    root = _ok(api.get(f"{ORG}/offer", headers=ROOT))
    assert root["ceiling"] is None and root["offered"] == olivia["offered"]


def test_an_organizations_admins_offer_no_level_above_its_access_the_platform_admin_any(api):
    path = f"{ORG}/access-levels?kind=service"
    key = _ok(api.get(path, headers=ROOT))["rows"][0]["key"]
    _ok(api.put(path, json={"changes": {key: "read"}}, headers=ROOT))
    rows = {r["key"]: r for r in _ok(api.get(path, headers=OLIVIA))["rows"]}
    assert rows[key]["ceiling"] == "read"
    assert all(r["ceiling"] is not None for r in rows.values())
    assert all(r["ceiling"] is None for r in _ok(api.get(path, headers=ROOT))["rows"])


# -- an access policy in an older form (no allow-list yet) -----------------------------

# A ceiling of an older version: a wildcard and its Denies, which the access migration
# converts. It narrows nothing: everything it does not deny is allowed.
OLDER = {
    "version": POLICY_VERSION,
    "statements": [
        {
            "sid": "Older",
            "effect": "Allow",
            "actions": ["module:*", "nexus:*"],
            "resources": ["${scope}/*"],
        },
        {
            "sid": "TurnedOff",
            "effect": "Deny",
            "actions": ["module:UseAgent"],
            "resources": ["${scope}/module:agent/other/X"],
        },
    ],
}
AGENT = {"kind": "agents", "module": "acme.sales", "name": "Helper", "offered": False}


@pytest.fixture
def older(nexus, acme_org):
    """ "Acme access" put back in an older form: its document as it is now."""
    with use_call_context(NexusIam.context("root")):
        policy = nexus.iam.get_policy(acme_org.access_policy_id)
        nexus.iam.update_policy(policy.id, expected_revision=policy.revision, document=OLDER)
    AUTHZ.forget_offers()
    return _access_document(nexus, acme_org)


def test_an_allow_list_reads_so_its_levels_and_every_file_statement_aside():
    from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import is_allow_list
    from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import offer_document

    document = offer_document(Offer.of(agents=[("acme.sales", "Helper")]))
    assert is_allow_list(document)
    key = access_levels.groups("service")[0].key
    capped = access_levels.with_levels(document, "cap", {key: "none"})
    assert is_allow_list(capped)
    assert is_allow_list(ontologies_offer.with_every_file(capped, True))
    # Nothing but a cap allows nothing: an allow-list too.
    assert is_allow_list(access_levels.with_levels({"statements": []}, "cap", {key: "none"}))
    assert not is_allow_list(OLDER)
    assert not is_allow_list(access_levels.with_levels(OLDER, "cap", {key: "none"}))


@pytest.mark.parametrize("headers", [OLIVIA, ROOT])
def test_an_allow_list_access_says_so(api, headers):
    """Acme's access names its sections (with an every-file statement): an allow-list."""
    assert _ok(api.get(f"{ORG}/offer", headers=headers))["allow_list"] is True
    levels = _ok(api.get(f"{ORG}/access-levels?kind=service", headers=headers))
    assert levels["allow_list"] is True
    assert _ok(api.get(f"{ORG}/feature-access", headers=headers))["allow_list"] is True


@pytest.mark.parametrize("headers", [OLIVIA, ROOT])
def test_an_access_in_an_older_form_reads_as_no_allow_list(api, older, headers):
    state = _ok(api.get(f"{ORG}/offer", headers=headers))
    assert state["allow_list"] is False
    assert state["policy"]["name"] == "Acme access"
    # It bounds nothing: no ceiling, its owners and admins included.
    assert state["ceiling"] is None
    levels = _ok(api.get(f"{ORG}/access-levels?kind=service", headers=headers))
    assert levels["allow_list"] is False and levels["editable"] is False
    assert "does not narrow anything yet" in levels["reason"]
    assert _ok(api.get(f"{ORG}/feature-access", headers=headers))["allow_list"] is False


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("offer", {"changes": [AGENT]}),
        ("offer", {"changes": [{**AGENT, "offered": True}]}),
        ("offer/search-sources", {"changes": {"chat": False}}),
        ("offer/models", {"models": ["model-a"], "default": "model-a"}),
        ("offer/vectors", {"changes": {"acme_docs": False}}),
        ("access-levels?kind=service", None),
    ],
)
def test_a_write_to_an_access_in_an_older_form_is_refused_and_changes_nothing(
    api, nexus, acme_org, older, path, body
):
    if body is None:
        key = _ok(api.get(f"{ORG}/{path}", headers=ROOT))["rows"][0]["key"]
        body = {"changes": {key: "read"}}
    refused = api.put(f"{ORG}/{path}", json=body, headers=ROOT)
    assert refused.status_code == 409, refused.text
    assert "older form" in refused.json()["detail"]
    assert _access_document(nexus, acme_org) == older


def test_an_item_write_to_an_allow_list_access_still_applies(api, nexus, acme_org):
    state = _ok(
        api.put(f"{ORG}/offer", json={"changes": [{**AGENT, "offered": True}]}, headers=ROOT)
    )
    assert state["allow_list"] is True
    assert offer_of(_access_document(nexus, acme_org)).offers("agents", "acme.sales", "Helper")


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [OLIVIA, ROOT])
async def test_an_access_the_access_move_left_with_wildcards_is_editable_once_converted(
    api, nexus, nexus_db, acme_org, headers
):
    """Issue #2137: "Acme access" as the access move left it, the older ceiling's wildcards
    beside its sections, reads as no allow-list and says a start converts it; once the start's
    conversion ran (``organization_allow_lists``), its owner and the platform admin switch
    its features."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import organization_allow_lists
    from naas_abi.apps.nexus.apps.api.app.services.iam.access_model import Universe
    from naas_abi.apps.nexus.apps.api.app.services.iam.organization_allow_lists_test import (
        WILDCARDS,
    )

    current = _access_document(nexus, acme_org).to_dict()
    with use_call_context(NexusIam.context("root")):
        policy = nexus.iam.get_policy(acme_org.access_policy_id)
        nexus.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document={**current, "statements": [*WILDCARDS, *current["statements"]]},
        )
    AUTHZ.forget_offers()
    path = f"{ORG}/access-levels?kind=feature"
    levels = _ok(api.get(path, headers=headers))
    assert levels["editable"] is False
    assert "converts into an allow-list when it starts" in levels["reason"]
    assert "access migration" not in levels["reason"]
    async with nexus_db() as db:
        report = await organization_allow_lists.migrate(
            db,
            nexus.iam,
            universe=Universe(agents=frozenset({("acme.sales", "Helper")})),
            features=FEATURES,
        )
    assert report is not None and list(report.converted) == [org_container("acme")]
    levels = _ok(api.get(path, headers=headers))
    assert levels["allow_list"] is True and levels["editable"] is True
    key = levels["rows"][0]["key"]
    written = api.put(path, json={"changes": {key: "none"}}, headers=headers)
    assert written.status_code == 200, written.text
