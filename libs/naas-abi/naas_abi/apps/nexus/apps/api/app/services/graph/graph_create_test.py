"""Creating a graph (#1716): ``<namespace>graph/<slug>``, no uuid suffix, a taken slug
refused (409), a label with no letter or digit refused (400), the description kept as
typed; and given at creation (the form's Access section) to other workspaces the
creator administers, or to the organization by its admins
(``workspaces/access_targets``, ``graph/sharing``; ADR
``20261202_graph_shared_with_organization``).

``graph_offer_test``'s world: a real IAM with an organization (``org-1``: ``ws-1``,
``ws-2``) and another (``org-2``: ``ws-9``), the real kernel triple store, the real
graph service and offers. ``oadmin`` is an admin of ``org-1``; ``admin`` of ``ws-1``,
``admin2`` of ``ws-2``. Nothing is mocked but the database session."""

# The fixtures ``team`` and ``world`` are graph_offer_test's, imported by name.
# ruff: noqa: F811
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi import FastAPI
from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphNameInvalidError,
    GraphNameTakenError,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph_offer_test import (  # noqa: F401
    _CONFIG,
    CLOSED,
    GraphService,
    World,
    team,
    world,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.sharing import share_new_graph
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import acting_as_header, client
from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import (
    AccessTarget,
    AccessTargetInvalidError,
    AccessTargetRefusedError,
    Candidate,
    authorize_targets,
    offered_targets,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
    resource_access,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

with patch.object(ABIModule, "get_instance", return_value=_CONFIG):
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
        graph__primary_adapter__FastAPI as api,
    )
    from naas_abi.apps.nexus.apps.api.app.services.graph.service import GRAPH_BASE_URI

BASE = str(GRAPH_BASE_URI)


def _user(user: str) -> SimpleNamespace:
    return SimpleNamespace(id=user, is_superadmin=False)


async def _created(world: World, user: str, workspace: str, label: str, *targets: AccessTarget):
    """What the create route does: decide the targets, create, give."""
    decided = await authorize_targets(_user(user), workspace, "graphs", list(targets))
    graph = await world.create(user, workspace, label)
    await share_new_graph(_user(user), graph.uri, decided)
    return graph


# -- the IRI ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_graph_is_named_by_its_slug_under_the_namespace_with_no_suffix(world):
    graph = await world.create("member", "ws-1", "Sales Pipeline")
    assert graph.uri == f"{BASE}sales-pipeline"
    assert graph.id == "sales-pipeline"
    assert graph_iam.owned_by("ws-1") == {graph.uri}


@pytest.mark.asyncio
async def test_a_taken_slug_is_refused_in_any_workspace_even_one_the_caller_cannot_see(world):
    await world.create("member", "ws-1", "Sales")
    for user, workspace, label in (
        ("member", "ws-1", "Sales"),
        ("member", "ws-1", "  SALES! "),  # the same slug
        ("other", "ws-9", "Sales"),  # another tenant's: still taken
    ):
        with pytest.raises(GraphNameTakenError):
            await world.create(user, workspace, label)
    assert graph_iam.owned_by("ws-9") == set()
    # The system graphs' slugs are taken too.
    service = await world.service("member", "ws-1")
    assert service._graph_taken(world.store, "http://ontology.naas.ai/graph/nexus")


@pytest.mark.asyncio
async def test_a_label_with_no_letter_or_digit_gives_no_graph(world):
    with pytest.raises(GraphNameInvalidError):
        await world.create("member", "ws-1", "!!! ---")
    assert graph_iam.owned_by("ws-1") == set()


@pytest.mark.asyncio
async def test_the_description_is_stored_as_typed(world):
    typed = "Données de l'équipe : ventes 2026, régions Île-de-France"
    service = await world.service("member", "ws-1")
    with world.acting("member"):
        graph = await service.create_graph("ws-1", "Ventes", typed, "member")
    service = await world.service("member", "ws-1")
    with world.acting("member"):
        detail = await service.get_graph("ws-1", graph.uri)
    assert detail.description == typed


@pytest.mark.asyncio
async def test_the_record_says_when_it_was_made_and_last_changed(world):
    """The graphs' list says "Updated": ``dcterms:modified``, else ``dcterms:created``
    (``explorer.catalog_update_dates``)."""
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.nexus_catalog import (  # noqa: E501
        NexusCatalogStore,
    )
    from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import catalog_update_dates
    from naas_abi.ontologies.modules.NexusPlatformOntology import KnowledgeGraph

    catalog = NexusCatalogStore(world.store)

    def dates() -> dict[str, str]:
        return catalog_update_dates(
            catalog, "http://ontology.naas.ai/graph/nexus", KnowledgeGraph._class_uri
        )

    graph = await world.create("admin", "ws-1", "Dated")
    created = dates()[graph.uri]
    assert created
    # Renamed by whoever may delete it: the workspace's admin (#904, B7).
    service = await world.service("admin", "ws-1")
    with world.acting("admin"):
        await service.update_graph("ws-1", graph.uri, "Dated again", None)
        await service.update_graph("ws-1", graph.uri, "Dated thrice", None)
    modified = dates()[graph.uri]
    assert modified >= created
    rows = catalog.query(
        f"SELECT ?m WHERE {{ GRAPH <http://ontology.naas.ai/graph/nexus> {{ "
        f"<{graph.uri}> <http://purl.org/dc/terms/modified> ?m }} }}"
    )
    assert len(list(rows)) == 1  # replaced at each change, never piled up


# -- given to other workspaces ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_creator_gives_a_workspace_they_administer_read_or_write(world):
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    graph = await _created(
        world, "admin", "ws-1", "Shared", AccessTarget("workspace", "ws-2", "write")
    )
    world.put(graph.uri)
    assert world.offer("ws-2").graphs_write == {
        given_graphs.name_in(world.nexus.containers["ws-1"], graph.uri)
    }
    for user in ("viewer2", "member2"):
        assert graph.uri in (await world.view(user, "ws-2")).readable, user
        assert world.select(user, graph.uri), user
    world.insert("member2", graph.uri)
    with pytest.raises(PermissionDeniedError):
        world.insert("viewer2", graph.uri)
    # Still the creating workspace's own.
    assert graph_iam.owned_by("ws-1") == {graph.uri}


@pytest.mark.asyncio
async def test_a_workspace_the_creator_does_not_administer_is_refused_before_anything(world):
    # A member of ws-2 does not administer it; nobody here administers ws-9.
    await MEMBERSHIPS.grant("admin", "member", world.nexus.containers["ws-2"])
    for target in (AccessTarget("workspace", "ws-2"), AccessTarget("workspace", "ws-9")):
        with pytest.raises(AccessTargetRefusedError):
            await _created(world, "admin", "ws-1", "Refused", target)
    assert graph_iam.owned_by("ws-1") == set()
    assert world.offer("ws-2").graphs_read == frozenset()


@pytest.mark.asyncio
async def test_the_creating_workspace_is_always_included_and_never_a_target(world):
    decided = await authorize_targets(
        _user("member"), "ws-1", "graphs", [AccessTarget("workspace", "ws-1", "write")]
    )
    assert decided == []


# -- given to the organization ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_org_admin_shares_with_every_workspace_of_the_organization(world):
    graph = await _created(
        world, "oadmin", "ws-1", "Org wide", AccessTarget("organization", "org-1")
    )
    world.put(graph.uri)
    name = given_graphs.name_in(world.nexus.containers["ws-1"], graph.uri)
    assert world.offer("ws-1").graphs_org == {name}
    assert world.offer("ws-2").graphs_org == {name}
    # Read in every workspace of the organization, within each level: never written there.
    for user in ("viewer2", "member2", "admin2"):
        assert graph.uri in (await world.view(user, "ws-2")).readable, user
        assert world.select(user, graph.uri), user
    assert graph.uri not in (await world.view("member2", "ws-2")).writable
    with pytest.raises(PermissionDeniedError):
        world.insert("member2", graph.uri)
    # Another organization's people do not read it.
    assert graph.uri not in (await world.view("other", "ws-9")).readable
    with pytest.raises(CLOSED):
        world.select("other", graph.uri)


@pytest.mark.asyncio
async def test_a_workspace_made_later_in_the_organization_reads_what_it_shares(world):
    graph = await _created(
        world, "oadmin", "ws-1", "Org wide", AccessTarget("organization", "org-1")
    )
    world.put(graph.uri)
    world.nexus.workspace("org-1", "ws-3")
    record = await CONTAINER_DEFAULTS.workspace_created(_Store(), "org-1", "ws-3", "Ws-3")
    assert record is not None
    world.nexus.containers["ws-3"] = record.container
    await MEMBERSHIPS.grant("late", "viewer", record.container)
    assert world.offer("ws-3").graphs_org == world.offer("ws-1").graphs_org
    assert world.select("late", graph.uri)


class _Store:
    """``container_defaults``' table, as the records IAM's test world remembers."""

    async def get(self, container: str):
        return CONTAINER_DEFAULTS._known.get(container)

    async def put(self, record) -> None:  # noqa: ANN001 - remembered by the caller
        return None


@pytest.mark.asyncio
async def test_a_member_of_the_organization_may_not_share_with_it(world):
    for user in ("member", "admin"):  # a workspace admin is no org admin
        with pytest.raises(AccessTargetRefusedError):
            await _created(
                world, user, "ws-1", f"Not {user}", AccessTarget("organization", "org-1")
            )
    assert graph_iam.owned_by("ws-1") == set()
    assert world.offer("ws-2").graphs_org == frozenset()


@pytest.mark.asyncio
async def test_only_the_own_organization_and_only_to_read(world):
    for target in (
        AccessTarget("organization", "org-2"),
        AccessTarget("organization", "org-1", "write"),
    ):
        with pytest.raises(AccessTargetInvalidError):
            await authorize_targets(_user("oadmin"), "ws-1", "graphs", [target])
    # A workspace in no organization has none to share with.
    with pytest.raises(AccessTargetInvalidError):
        await authorize_targets(
            _user("solo1"), "solo-1", "graphs", [AccessTarget("organization", "org-1")]
        )


@pytest.mark.asyncio
async def test_settings_graphs_shows_the_organizations_grant_and_keeps_it(world):
    from naas_abi.apps.nexus.apps.api.app.services.graph.graph_offer_test import _editor

    graph = await _created(
        world, "oadmin", "ws-1", "Org wide", AccessTarget("organization", "org-1")
    )
    world.put(graph.uri)
    uri = "/api/workspaces/ws-2/resource-access/graphs"
    async with client(_editor(world), "admin2") as http:
        found = (await http.get(uri)).json()
        assert found["data"]["organization"] == [graph.uri]
        assert graph.uri in {item["id"] for item in found["catalog"]}
        # The workspace's own editor neither drops nor adds an organization grant.
        saved = await http.put(
            uri, json={"revision": 1, "policy": {**found["data"], "organization": []}}
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["data"]["organization"] == [graph.uri]
    assert world.select("viewer2", graph.uri)


# -- what the form offers ---------------------------------------------------------------------


CANDIDATES = [
    Candidate("ws-1", "Ws-1", "org-1", "Acme"),
    Candidate("ws-2", "Ws-2", "org-1", "Acme"),
    Candidate("ws-9", "Ws-9", "org-2", "Other"),
]


@pytest.mark.asyncio
async def test_the_form_offers_what_the_caller_may_give(world):
    member = await offered_targets(_user("member"), "ws-1", "graphs", CANDIDATES)
    assert member == {
        "workspace": {"id": "ws-1", "name": "Ws-1"},
        "workspaces": [],
        "organization": None,
    }
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    admin = await offered_targets(_user("admin"), "ws-1", "graphs", CANDIDATES)
    assert [w["id"] for w in admin["workspaces"]] == ["ws-2"]
    assert admin["organization"] is None
    org_admin = await offered_targets(_user("oadmin"), "ws-1", "graphs", CANDIDATES)
    assert [w["id"] for w in org_admin["workspaces"]] == ["ws-2"]
    assert org_admin["organization"] == {"id": "org-1", "name": "Acme"}


# -- the route -------------------------------------------------------------------------------


class _Session:
    def __call__(self):
        return self

    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return False


@pytest_asyncio.fixture
async def app(world, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__dependencies import (  # noqa: E501
        workspace_graph_service,
    )

    monkeypatch.setattr(database, "AsyncSessionLocal", _Session())
    # The section's feature switch is not what is tested (this world grants features to
    # nobody but the platform admin): the workspace's view and the kernel still decide.
    monkeypatch.setattr(api, "graph_section_service", workspace_graph_service)
    found = FastAPI()
    found.include_router(api.router, prefix="/api/graph")
    found.dependency_overrides[api.get_graph_service] = lambda: GraphService(lambda: world.store)
    return acting_as_header(found)


@pytest.mark.asyncio
async def test_the_route_answers_409_400_and_403_and_shares(world, app):
    url = "/api/graph/create"
    async with client(app, "oadmin") as http:
        made = await http.post(url, json={"workspace_id": "ws-1", "label": "Sales"})
        assert made.status_code == 200, made.text
        assert made.json()["uri"] == f"{BASE}sales"
        taken = await http.post(url, json={"workspace_id": "ws-1", "label": "sales"})
        assert taken.status_code == 409
        assert "exists" in taken.json()["detail"]
        empty = await http.post(url, json={"workspace_id": "ws-1", "label": "?!"})
        assert empty.status_code == 400
        shared = await http.post(
            url,
            json={
                "workspace_id": "ws-1",
                "label": "Org wide",
                "access": [
                    {"kind": "organization", "id": "org-1"},
                    {"kind": "workspace", "id": "ws-2", "access": "write"},
                ],
            },
        )
        assert shared.status_code == 200, shared.text
    name = given_graphs.name_in(world.nexus.containers["ws-1"], f"{BASE}org-wide")
    assert world.offer("ws-2").graphs_org == {name}
    assert world.offer("ws-2").graphs_write == {name}
    async with client(app, "member") as http:
        refused = await http.post(
            url,
            json={
                "workspace_id": "ws-1",
                "label": "Mine",
                "access": [{"kind": "workspace", "id": "ws-2"}],
            },
        )
        assert refused.status_code == 403
    assert f"{BASE}mine" not in graph_iam.owned_by("ws-1")


@pytest.mark.asyncio
async def test_a_share_that_fails_leaves_no_graph_and_no_grant(world, app, monkeypatch):
    """IAM refuses a grant after the graph is made (here: the caller holds the graph,
    then a write fails): what was given is taken back and the graph discarded."""
    from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
        FeatureAccessService,
    )

    async def refused(self, *_args, **_kwargs):
        raise PermissionDeniedError("refused")

    monkeypatch.setattr(FeatureAccessService, "share_graph_with_organization", refused)
    async with client(app, "oadmin") as http:
        answer = await http.post(
            "/api/graph/create",
            json={
                "workspace_id": "ws-1",
                "label": "Half",
                "access": [
                    {"kind": "workspace", "id": "ws-2"},
                    {"kind": "organization", "id": "org-1"},
                ],
            },
        )
    assert answer.status_code == 403
    assert graph_iam.owned_by("ws-1") == set()
    assert world.offer("ws-2").graphs_read == frozenset()
    service = await world.service("oadmin", "ws-1")
    assert not service._graph_taken(world.store, f"{BASE}half")


@pytest.mark.asyncio
async def test_the_targets_route_answers_the_form(world):
    from naas_abi.apps.nexus.apps.api.app.services.graph.graph_offer_test import _editor

    editor = _editor(world)

    class _Workspaces:
        async def list_workspaces(self, _user_id):
            return [
                SimpleNamespace(
                    id=c.id,
                    name=c.name,
                    organization_id=c.organization_id,
                    organization_name=c.organization_name,
                )
                for c in CANDIDATES
            ]

    editor.dependency_overrides[resource_access.get_service_registry] = lambda: SimpleNamespace(
        workspaces=_Workspaces()
    )
    async with client(editor, "oadmin") as http:
        found = await http.get("/api/workspaces/ws-1/resource-access/graphs/targets")
        assert found.status_code == 200, found.text
        assert found.json()["organization"] == {"id": "org-1", "name": "Acme"}
    async with client(editor, "stranger") as http:
        assert (
            await http.get("/api/workspaces/ws-1/resource-access/graphs/targets")
        ).status_code in (403, 404)
