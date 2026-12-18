"""A save answers no state before the caller is checked (#1342).

Each PUT of feature access and offers asks the read guard of its GET first, then IAM
decides the write as the caller. A signed-in user who may not read a target (a workspace,
an organization, the platform, the default organization) gets 403 or 404 from every PUT,
with a body that changes nothing (a no-op) and with one the service refuses before IAM is
asked: no policy, no name, no offer in the answer, no revision changed, no audit record.

Globex is Gina's organization and Gamma its workspace; Acme is Olivia's (``service_test``).
Mallory is signed in and in no organization. Root is the platform administrator.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access import runtime
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.primary.feature_access__primary_adapter__FastAPI import (  # noqa: E501
    org_router,
    platform_router,
    router,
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
    DATASET_TABLES,
    FEATURES,
    NOW,
    ontology_catalog,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import default_org_offer, platform_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam, widen_org
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import OrganizationService
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (  # noqa: E501
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceCreateInput
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.call_context import as_service_account, use_call_context

GAMMA = workspace_container("globex", "gamma")
ROOT = {"x-user": "root"}
STRANGERS = ("mallory", "olivia")

# Words of a target's state: none is in a refusal.
STATE_KEYS = {"features", "offered", "ceiling", "policies", "can", "rows", "members_group"}

# No-op bodies, and bodies the service refused before IAM was asked.
FEATURES_BODIES = [
    {"changes": [{"feature": "marketplace", "choice": "nobody"}]},
    {"changes": [{"feature": "chat", "choice": "only", "principals": ["usr_x"]}]},
]
OFFER_BODIES = [
    {"changes": [{"kind": "agents", "module": "globex.mod", "name": "*", "offered": False}]},
]
SOURCES_BODIES = [{"changes": {"chat": False}}]
MODELS_BODIES = [{"models": ["model-a"], "default": "model-a"}]
ONTOLOGIES_BODIES = [{"changes": {"nope": False}}, {"changes": {"nope": True}}]
# "hr" and "docs" are closed in "Globex access": reopening them below it is refused (422).
DATASETS_BODIES = [{"changes": {"hr": True}}, {"changes": {"hr": False}}]
VECTORS_BODIES = [{"changes": {"docs": True}}, {"changes": {"docs": False}}]
FILES_BODIES = [{"org_files": "off"}]
# The access-levels body is made from the page as root reads it (``_levels_body``).
LEVELS = None

WORKSPACE_PUTS: list[tuple[str, list[dict[str, Any]] | None]] = [
    ("feature-access", FEATURES_BODIES),
    ("access-levels?kind=service", LEVELS),
    ("offer", OFFER_BODIES),
    ("offer/search-sources", SOURCES_BODIES),
    ("offer/models", MODELS_BODIES),
    ("offer/files", FILES_BODIES),
    ("offer/ontologies", ONTOLOGIES_BODIES),
    ("offer/datasets", DATASETS_BODIES),
    ("offer/vectors", VECTORS_BODIES),
]
ORG_PUTS: list[tuple[str, list[dict[str, Any]] | None]] = [
    ("feature-access", FEATURES_BODIES),
    ("access-levels?kind=service", LEVELS),
    ("offer", OFFER_BODIES),
    ("offer/datasets", DATASETS_BODIES),
    ("offer/vectors", VECTORS_BODIES),
    ("offer/search-sources", SOURCES_BODIES),
    ("offer/models", MODELS_BODIES),
    ("offer/ontologies", ONTOLOGIES_BODIES),
]
PLATFORM_PUTS: list[tuple[str, list[dict[str, Any]] | None]] = [
    ("feature-access", FEATURES_BODIES),
    ("default-organization/feature-access", FEATURES_BODIES),
    ("default-organization/offer", OFFER_BODIES),
    ("default-organization/offer/datasets", DATASETS_BODIES),
    ("default-organization/offer/vectors", VECTORS_BODIES),
    ("default-organization/offer/search-sources", SOURCES_BODIES),
    ("default-organization/offer/models", MODELS_BODIES),
    ("default-organization/offer/ontologies", ONTOLOGIES_BODIES),
]
# The workspace router given the platform's ids (``PLATFORM``, ``DEFAULT_ORGANIZATION``).
SPECIAL_PUTS: list[tuple[str, list[dict[str, Any]] | None]] = [
    ("feature-access", FEATURES_BODIES),
    ("offer", OFFER_BODIES),
    ("offer/ontologies", ONTOLOGIES_BODIES),
]

TARGETS = {
    "workspace": [("/api/workspaces/gamma", WORKSPACE_PUTS)],
    "organization": [("/api/organizations/globex", ORG_PUTS)],
    "platform": [("/api/platform", PLATFORM_PUTS)],
    "special": [
        ("/api/workspaces/abi:", SPECIAL_PUTS),
        ("/api/workspaces/default-organization", SPECIAL_PUTS),
    ],
}


def test_every_put_route_is_sent():
    """The 25 PUTs of feature access and offers, each sent by the test below."""
    paths = {f"/api/workspaces/{{workspace_id}}/{p.split('?')[0]}" for p, _ in WORKSPACE_PUTS} | {
        f"/api/organizations/{{org_id}}/{p.split('?')[0]}" for p, _ in ORG_PUTS
    }
    paths |= {f"/api/platform/{p}" for p, _ in PLATFORM_PUTS}
    app = FastAPI()
    app.include_router(router, prefix="/api/workspaces")
    app.include_router(org_router, prefix="/api/organizations")
    app.include_router(platform_router, prefix="/api/platform")
    puts = {r.path for r in app.routes if "PUT" in getattr(r, "methods", set())}
    assert len(paths) == 25
    assert paths == puts


@pytest.fixture
async def globex(nexus, acme, nexus_db):
    """Gina's organization Globex and its workspace Gamma, Globex widened by root."""
    async with nexus_db() as db:
        db.add(
            UserModel(
                id="gina", email="gina@example.com", name="Gina", created_at=NOW, updated_at=NOW
            )
        )
        await db.flush()
        await OrganizationService(
            adapter=OrganizationSecondaryAdapterPostgres(db=db)
        ).create_organization(
            name="Globex", slug="globex", owner_id="gina", now=NOW, org_id="globex"
        )
        await WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db)).create_workspace(
            WorkspaceCreateInput(
                name="Gamma", slug="gamma", owner_id="gina", organization_id="globex", id="gamma"
            )
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        org = await store.get(org_container("globex"))
        ws = await store.get(GAMMA)
    with use_call_context(NexusIam.context("root")):
        widen_org(
            nexus.iam,
            org,
            Offer.of(
                modules=["globex.mod"],
                features=["chat", "files", "marketplace"],
                search_sources=["chat", "files", "web.wikipedia"],
                models=["*"],
                default_model="model-a",
            ),
        )
    nexus.user("mallory")
    return org, ws


@pytest.fixture
def api(nexus, acme, globex, nexus_db, audit):
    async def dataset_catalog() -> list[tuple[str, str]]:
        return list(DATASET_TABLES)

    async def vector_catalog() -> list[str]:
        return ["docs", "archive"]

    service = FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        ontology_catalog=ontology_catalog,
        dataset_catalog=dataset_catalog,
        vector_catalog=vector_catalog,
    )
    _make(nexus)
    previous = runtime.configure(lambda: service)
    app = FastAPI()
    app.include_router(router, prefix="/api/workspaces")
    app.include_router(org_router, prefix="/api/organizations")
    app.include_router(platform_router, prefix="/api/platform")
    app.dependency_overrides[get_current_user_required] = _by_header
    client = TestClient(app)
    # Globex closes "hr" and "docs": Gamma does not reopen them (422 before IAM, until now).
    base = "/api/organizations/globex/offer"
    for path, body in (("datasets", {"hr": False}), ("vectors", {"docs": False})):
        closed = client.put(f"{base}/{path}", json={"changes": body}, headers=ROOT)
        assert closed.status_code == 200, closed.text
    yield client
    runtime.configure(previous)


def _policies(nexus, globex) -> dict[str, tuple[str, int]]:
    """Each target's policy: its name and revision, read as Nexus."""
    org, ws = globex
    ids = [
        org.access_policy_id,
        ws.access_policy_id,
        platform_offer.policy_id(),
    ]
    with as_service_account("api"):
        ids.append(default_org_offer.policy_id(nexus.iam))
        found = {}
        for policy_id in ids:
            assert policy_id
            policy = nexus.iam.get_policy(policy_id)
            found[policy_id] = (policy.name, policy.revision)
    return found


def _group_names(nexus, globex) -> list[str]:
    org, ws = globex
    names = []
    with as_service_account("api"):
        for record in (org, ws):
            for group_id in (record.members_group_id, record.admins_group_id):
                if group_id:
                    group = nexus.iam.get_principal(group_id)
                    names += [word for word in (group_id, group.name) if word]
    return names


def _levels_body(api: TestClient, base: str) -> dict[str, Any]:
    rows = api.get(f"{base}/access-levels?kind=service", headers=ROOT).json()["rows"]
    return {"changes": {rows[0]["key"]: "read"}}


def _leaks(response, words: list[str]) -> list[str]:
    """What of a target's state the answer gives: a status that is no refusal, a key of
    its state, a word naming it."""
    found = []
    if response.status_code not in (403, 404):
        found.append(f"status {response.status_code}")
    try:
        body = response.json()
    except ValueError:
        body = {}
    if isinstance(body, dict):
        found += sorted(STATE_KEYS & set(body))
    found += [word for word in words if word in response.text]
    return found


@pytest.mark.parametrize("target", sorted(TARGETS))
@pytest.mark.parametrize("who", STRANGERS)
def test_a_put_gives_no_state_of_a_target_the_caller_may_not_read(
    api, nexus, globex, audit, who, target
):
    before = _policies(nexus, globex)
    words = [word for policy_id, (name, _) in before.items() for word in (policy_id, name)]
    words += _group_names(nexus, globex)
    records = len(audit.records)
    leaks = []
    for base, puts in TARGETS[target]:
        for path, bodies in puts:
            if bodies is None:
                bodies = [_levels_body(api, base)]
            for body in bodies:
                found = api.put(f"{base}/{path}", json=body, headers={"x-user": who})
                leak = _leaks(found, words)
                if leak:
                    leaks.append((path, body, leak, found.text[:200]))
    assert leaks == []
    assert _policies(nexus, globex) == before
    assert len(audit.records) == records


def test_the_target_reads_and_saves_as_before_for_its_admins(api, globex):
    """Gina, Globex's owner, and root save as before: a no-op answers the state."""
    org, ws = globex
    for who, base, policy_id in (
        ("gina", "/api/workspaces/gamma", ws.access_policy_id),
        ("gina", "/api/organizations/globex", org.access_policy_id),
        ("root", "/api/organizations/globex", org.access_policy_id),
    ):
        saved = api.put(f"{base}/feature-access", json=FEATURES_BODIES[0], headers={"x-user": who})
        assert saved.status_code == 200, (who, base, saved.text)
        assert saved.json()["access_policy"]["id"] == policy_id
        refused = api.put(
            f"{base}/feature-access", json=FEATURES_BODIES[1], headers={"x-user": who}
        )
        assert refused.status_code == 200 and "chat" in refused.json()["errors"], refused.text
        offer = api.put(
            f"{base}/offer/ontologies", json=ONTOLOGIES_BODIES[0], headers={"x-user": who}
        )
        assert offer.status_code == 200, (who, base, offer.text)
        assert "offered" in offer.json()
