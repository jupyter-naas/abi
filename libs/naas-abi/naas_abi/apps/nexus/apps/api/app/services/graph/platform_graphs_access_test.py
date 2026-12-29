"""The platform's graphs (#2235) from Nexus: who opens which, and that no one changes them.

The whole path is real: the sync writes the graphs, their records and their grants into an
embedded store under a real IAM, whose kernel then decides every request below."""

from __future__ import annotations

import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi import FastAPI
from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
    catalog_graphs,
    load_workspace_scope,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    ROLES,
    acting_as_header,
    client,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.given_graphs import read_all_names
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__access import (  # noqa: E501
    PersonAccessSecondaryAdapterIam,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__catalog import (  # noqa: E501
    PlatformGraphCatalogSecondaryAdapterTripleStore,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__iam import (  # noqa: E501
    PlatformGraphAccessSecondaryAdapterIam,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__triplestore import (  # noqa: E501
    IdentityGraphStoreSecondaryAdapterTripleStore,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import (
    person_iri,
    user_account_iri,
    workspace_iri,
    workspace_membership_iri,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs_service import (
    PlatformGraphsService,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityMembership,
    IdentityOrganization,
    IdentityOrganizationMembership,
    IdentitySnapshot,
    IdentityUser,
    IdentityWorkspace,
    PlatformSnapshot,
)
from naas_abi.apps.nexus.graph_policy_config import (
    PLATFORM_GRAPH,
    organization_graph,
    workspace_graph,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.cache.adapters.secondary.CacheFSAdapter import CacheFSAdapter
from naas_abi_core.services.cache.CacheService import TIER_COLD, CacheService
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError, ResourceNotFoundError
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (  # noqa: E501
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.iam_catalog import user_graph
from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from rdflib import Graph, URIRef

_CONFIG = SimpleNamespace(
    configuration=SimpleNamespace(
        nexus_config=SimpleNamespace(ontology_base_uri="http://ontology.naas.ai/nexus/")
    )
)
with patch.object(ABIModule, "get_instance", return_value=_CONFIG):
    from naas_abi.apps.nexus.apps.api.app.services.graph import service as graph_service
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
        graph__primary_adapter__FastAPI as api,
    )
    from naas_abi.apps.nexus.apps.api.app.services.graph.service import GraphService

T0 = datetime.datetime(2026, 5, 1, 9, 30)
ACME, GLOBEX = organization_graph("acme"), organization_graph("globex")
ACME_WS, GLOBEX_WS = workspace_graph("acme-ws"), workspace_graph("globex-ws")
OWN = (PLATFORM_GRAPH, ACME, GLOBEX, ACME_WS, GLOBEX_WS)
ORGANIZATION = "http://ontology.naas.ai/nexus/Organization"
MATERIAL_ENTITY = "http://purl.obolibrary.org/obo/BFO_0000040"
PEOPLE = ("root", "alice", "carol", "bob", "dora", "erin", "stranger")


class _Bus:
    def publish_many(self, *_args, **_kwargs) -> None:
        return None


class _Updates:
    """The store with the update the sync sends by ``query``, which the embedded Oxigraph
    takes as a call."""

    def __init__(self, store: TripleStoreService) -> None:
        self._store = store

    def __getattr__(self, name: str):
        return getattr(self._store, name)

    def query(self, sparql: str):
        if not sparql.startswith("DROP SILENT GRAPH <"):
            return self._store.query(sparql)
        graph = URIRef(sparql.removeprefix("DROP SILENT GRAPH <").rstrip(">"))
        if graph in set(self._store.list_graphs()):
            self._store.drop_graph(graph)


def _snapshot() -> IdentitySnapshot:
    return IdentitySnapshot(
        users=[
            IdentityUser(
                id=name,
                name=name.title(),
                email=f"{name}@example.org",
                created_at=T0,
                is_superadmin=name == "root",
            )
            for name in PEOPLE
        ],
        organizations=[
            IdentityOrganization(o, o.title(), o, "root", T0) for o in ("acme", "globex")
        ],
        workspaces=[
            IdentityWorkspace(
                id=f"{org}-ws",
                name=f"{org.title()} workspace",
                slug="ws",
                owner_id="root",
                organization_id=org,
                created_at=T0,
                settings={},
            )
            for org in ("acme", "globex")
        ],
        organization_memberships=[
            IdentityOrganizationMembership("om-alice", "acme", "alice", "admin", T0)
        ],
        memberships=[
            IdentityMembership(f"m-{name}", "acme-ws", name, role, T0)
            for name, role in (("dora", "member"), ("erin", "admin"))
        ],
        platform=PlatformSnapshot(
            host="nexus.example.org",
            applied_at=T0,
            enabled_features=list(KNOWN_FEATURE_KEYS),
            tenant={},
            settings={},
        ),
    )


class World:
    def __init__(self, nexus: NexusIam, store: TripleStoreService, app: FastAPI) -> None:
        self.nexus, self.store, self.app = nexus, store, app

    def add(self, user: str, group: str) -> None:
        # Past the service's check that the person belongs to the container already.
        self.nexus.iam.store.add_group_member(group, self.nexus.principal(user))
        self.nexus.iam._changed()

    def remove(self, user: str, group: str) -> None:
        self.nexus.iam.store.remove_group_member(group, self.nexus.principal(user))
        self.nexus.iam._changed()

    def graph_of(self, user: str) -> str:
        """The graph about ``user``."""
        return user_graph(user)

    async def sync(self, snapshot: IdentitySnapshot | None = None) -> None:
        with as_service_account("api"):
            await PlatformGraphsService(
                store=IdentityGraphStoreSecondaryAdapterTripleStore(lambda: _Updates(self.store)),
                access=PlatformGraphAccessSecondaryAdapterIam(),
                catalog=PlatformGraphCatalogSecondaryAdapterTripleStore(lambda: self.store),
                people=PersonAccessSecondaryAdapterIam(),
            ).sync(snapshot or _snapshot())

    async def post(self, user: str, path: str, body: dict):
        async with client(self.app, user) as http:
            return await http.post(f"/api/graph{path}", json=body)

    async def listed(self, user: str, prefix: str) -> set[str] | int:
        response = await self.post(user, f"{prefix}/explorer/overview", {"graph_uris": []})
        if response.status_code != 200:
            return response.status_code
        return {tile["uri"] for tile in response.json()["graph_metrics"]}


@pytest_asyncio.fixture
async def world(tmp_path, monkeypatch):
    """Acme (alice its admin, bob one of its people, dora a member and erin an admin of its
    workspace, which reads every graph of Acme) and Globex (carol its admin)."""
    from naas_abi.apps.nexus.apps.api.app.core import database

    class NoSession:
        def __call__(self):
            return self

        async def __aenter__(self):
            return None

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(database, "AsyncSessionLocal", NoSession())
    # Kept on disk: another run's answers are not this one's.
    kept = CacheService(adapters=[(TIER_COLD, CacheFSAdapter(str(tmp_path / "cache")))])
    monkeypatch.setattr(graph_service, "_cache", kept)
    everything = list(KNOWN_FEATURE_KEYS)
    nexus = NexusIam(
        FeatureFlagsConfig(
            enabled_features=everything, role_baseline=dict.fromkeys(ROLES, everything)
        )
    )
    path = str(tmp_path / "ox")
    store = TripleStoreService(OxigraphEmbedded(path))
    store.set_services(IEngine.Services(iam=nexus.iam, bus=_Bus()))
    app = FastAPI()
    app.include_router(api.router, prefix="/api/graph")
    app.dependency_overrides[api.get_graph_service] = lambda: GraphService(lambda: store)
    acting_as_header(app)
    with nexus.installed():
        acme, globex = nexus.grouped_org("acme"), nexus.grouped_org("globex")
        container = nexus.workspace("acme", "acme-ws")
        workspace = nexus.grouped_workspace(
            "acme",
            "acme-ws",
            offer=Offer.of(features=everything, graphs_all=read_all_names(container)),
        )
        found = World(nexus, store, app)
        nexus.platform_admin("root")
        nexus.user("stranger")
        found.add("alice", acme.admins_group_id)
        found.add("bob", acme.members_group_id)
        found.add("carol", globex.admins_group_id)
        found.add("dora", workspace.members_group_id)
        nexus.grant("dora", "member", container)
        found.add("erin", workspace.admins_group_id)
        found.acme, found.workspace = acme, workspace
        await found.sync()
        yield found
    OxigraphEmbedded._stores.pop(path, None)


@pytest.mark.asyncio
async def test_platform_settings_lists_the_platform_graph_to_the_platforms_admins(world) -> None:
    # Not the graphs below it: the platform graph holds what each of them says.
    for user in PEOPLE:
        listed = await world.listed(user, "/admin")
        if user == "root":
            assert PLATFORM_GRAPH in listed and not listed & set(OWN[1:])
        else:
            assert listed == 403, user


@pytest.mark.asyncio
async def test_an_organizations_settings_list_its_graph_to_its_admins(world) -> None:
    acme = {user: await world.listed(user, "/organizations/acme") for user in PEOPLE}
    globex = {user: await world.listed(user, "/organizations/globex") for user in PEOPLE}

    assert (acme.pop("root"), acme.pop("alice")) == ({ACME}, {ACME})
    assert (globex.pop("root"), globex.pop("carol")) == ({GLOBEX}, {GLOBEX})
    # Bob is one of Acme's people, Dora and Erin (its admin) of its workspace.
    assert set(acme.values()) | set(globex.values()) <= {403, 404}


@pytest.mark.asyncio
async def test_every_read_of_the_explorer_answers_over_the_organizations_graph(world) -> None:
    async def read(name: str, **body) -> dict:
        response = await world.post(
            "alice", f"/organizations/acme/explorer/{name}", {"graph_uris": [ACME], **body}
        )
        assert response.status_code == 200, (name, response.text)
        return response.json()

    catalog = await read("catalog")
    assert [(g["uri"], g["label"], g["can_write"]) for g in catalog["graphs"]] == [
        (ACME, "Acme", False)
    ]
    # Alice does not read the schema graph (every ontology of the deployment): the classes'
    # names and buckets come from the organization's graph.
    classes = {c["uri"]: c for c in catalog["classes"]}
    assert classes[ORGANIZATION]["label"] == "Nexus Organization"
    above, todo = set(), [ORGANIZATION]
    while todo:
        found = classes[todo.pop()]
        links = {*found["parents"], *found.get("equivalents", ())} - above
        above |= links
        todo += links
    assert MATERIAL_ENTITY in above
    found = await read("instances", class_uris=[ORGANIZATION])
    assert [row["label"] for row in found["items"]] == ["Acme"]
    await read("network")
    acme = found["items"][0]["uri"]
    linked = (await read("neighbors", instance_uri=acme))["items"][0]["uri"]
    paths = await read("paths", source_uri=acme, target_uri=linked)
    assert paths["paths"][0]["nodes"] == [acme, linked]
    ends = {end["uri"]: end["class_label"] for end in paths["individuals"]}
    assert ends[acme] == "Nexus Organization"
    undated = await read("timeline", undated=True, class_uris=[ORGANIZATION])
    assert [row["label"] for row in undated["items"]] == ["Acme"]
    await read("recount", graph_uri=ACME)
    # Another organization's graph, or the platform's, through one's own organization.
    ends = {"source_uri": acme, "target_uri": linked}
    for other in (GLOBEX, PLATFORM_GRAPH):
        for name, body in (("instances", {}), ("paths", ends), ("timeline", {})):
            response = await world.post(
                "alice", f"/organizations/acme/explorer/{name}", {"graph_uris": [other], **body}
            )
            assert response.status_code == 403, name


@pytest.mark.asyncio
async def test_an_admin_removed_loses_the_graph_before_the_next_sync(world) -> None:
    world.remove("alice", world.acme.admins_group_id)
    assert await world.listed("alice", "/organizations/acme") in (403, 404)


async def _of_workspace(world, user: str) -> tuple[set[str], set[str]]:
    """The platform's graphs the workspace shows ``user``: to read, to write."""
    with use_call_context(world.nexus.context(user)):
        scope = await load_workspace_scope(None, world.store, "acme-ws", user)
    return scope.readable & set(OWN), scope.writable & set(OWN)


@pytest.mark.asyncio
async def test_a_workspace_shows_its_graph_to_its_admins_alone(world) -> None:
    with as_service_account("api"):
        # None is the workspace's to be given or to share.
        assert not catalog_graphs(world.store) & set(OWN)
    # Erin administers the workspace, Alice its organization, Root the platform. None of
    # the graphs they read elsewhere is listed there.
    for user in ("erin", "alice", "root"):
        assert await _of_workspace(world, user) == ({ACME_WS}, set()), user
    # Dora belongs to the workspace, which reads every graph of Acme.
    for user in ("dora", "bob", "carol", "stranger"):
        assert await _of_workspace(world, user) == (set(), set()), user


@pytest.mark.asyncio
async def test_the_graph_page_of_a_workspace_reads_its_graph(world) -> None:
    async def read(user: str, name: str, **body):
        return await world.post(user, f"/explorer/{name}", {"workspace_id": "acme-ws", **body})

    for user, shown in (("erin", True), ("dora", False)):
        response = await read(user, "catalog")
        assert response.status_code == 200, response.text
        graphs = {g["uri"]: g for g in response.json()["graphs"]}
        assert (ACME_WS in graphs, not graphs.keys() & (set(OWN) - {ACME_WS})) == (shown, True)
        response = await read(user, "instances", graph_uris=[ACME_WS])
        assert (response.status_code == 200) is shown, response.text
    # Erin does not read the schema graph: the names come from the graph.
    catalog = (await read("erin", "catalog", graph_uris=[ACME_WS])).json()
    [record] = [g for g in catalog["graphs"] if g["uri"] == ACME_WS]
    assert (record["label"], record["can_write"]) == ("Acme workspace", False)
    assert "Nexus Organization" in {c["label"] for c in catalog["classes"]}


@pytest.mark.asyncio
async def test_a_workspace_admin_removed_loses_its_graph_before_the_next_sync(world) -> None:
    world.remove("erin", world.workspace.admins_group_id)
    world.add("erin", world.workspace.members_group_id)
    assert await _of_workspace(world, "erin") == (set(), set())


@pytest.mark.asyncio
async def test_a_deny_on_its_graph_wins_over_the_admins_grant(world) -> None:
    world.nexus.deny("erin", ["triple_store:*"], [graph_iam.graph_name(ACME_WS)], None)
    assert await _of_workspace(world, "erin") == (set(), set())


@pytest.mark.asyncio
async def test_no_one_writes_clears_or_drops_them(world) -> None:
    own = (*OWN, world.graph_of("dora"), world.graph_of("root"))
    size = {uri: _size(world.store, uri) for uri in own}
    assert all(size.values())
    triple = Graph().parse(data="<urn:a> <urn:b> <urn:c> .", format="turtle")
    for user in PEOPLE:
        for uri in own:
            for name in ("clear", "delete"):
                response = await world.post(
                    user, f"/{name}", {"workspace_id": "acme-ws", "uri": uri}
                )
                assert response.status_code in (403, 404), (user, name, response.text)
            # The store itself, as an app or an agent acting for the person reaches it.
            graph = URIRef(uri)
            for change in (
                lambda g=graph: world.store.insert(triple, g),
                lambda g=graph: world.store.remove(triple, g),
                lambda g=graph: world.store.clear_graph(g),
                lambda g=graph: world.store.drop_graph(g),
                lambda u=uri: world.store.query(f"DROP GRAPH <{u}>"),
            ):
                with use_call_context(world.nexus.context(user)):
                    with pytest.raises(
                        (
                            PermissionDeniedError,
                            ResourceNotFoundError,
                            Exceptions.GraphNotFoundError,
                        )
                    ):
                        change()
    assert {uri: _size(world.store, uri) for uri in own} == size


def _size(store: TripleStoreService, uri: str) -> int:
    with as_service_account("api"):
        [[count]] = store.query(f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{uri}> {{ ?s ?p ?o }} }}")
    return int(count)


# --- the graph about a person (#2236) ------------------------------------------------------


async def _people_shown(world, user: str) -> set[str]:
    """Whose graph the workspace shows ``user``."""
    with use_call_context(world.nexus.context(user)):
        scope = await load_workspace_scope(None, world.store, "acme-ws", user)
    names = {world.graph_of(name): name for name in PEOPLE}
    assert not scope.writable & names.keys()
    return {names[iri] for iri in scope.readable if iri in names}


@pytest.mark.asyncio
async def test_a_workspace_shows_each_person_their_own_graph_alone(world) -> None:
    for user in PEOPLE:
        assert await _people_shown(world, user) == {user}
    # What their graph is does not open the workspace's, nor the workspace theirs.
    assert await _of_workspace(world, "dora") == (set(), set())


@pytest.mark.asyncio
async def test_no_page_shows_a_persons_graph_to_anyone_else(world) -> None:
    dora = world.graph_of("dora")
    pages = {
        "/explorer": {"workspace_id": "acme-ws"},
        "/admin/explorer": {},
        "/organizations/acme/explorer": {},
    }
    for user in PEOPLE:
        for prefix, body in pages.items():
            shown = (user, prefix) == ("dora", "/explorer")
            listed = await world.post(user, f"{prefix}/catalog", body)
            graphs = listed.json().get("graphs", []) if listed.status_code == 200 else []
            assert (dora in {g["uri"] for g in graphs}) is shown, (user, prefix)
            for read in ("instances", "overview", "network"):
                found = await world.post(user, f"{prefix}/{read}", {**body, "graph_uris": [dora]})
                assert (found.status_code == 200) is shown, (user, prefix, read, found.text)


@pytest.mark.asyncio
async def test_no_query_reads_a_persons_graph_for_anyone_else(world) -> None:
    dora = world.graph_of("dora")
    asked = (
        f"SELECT ?s WHERE {{ GRAPH <{dora}> {{ ?s ?p ?o }} }}",
        f"SELECT ?s FROM <{dora}> WHERE {{ ?s ?p ?o }}",
        f'SELECT ?g WHERE {{ GRAPH ?g {{ ?s ?p ?o }} FILTER(STR(?g) = "{dora}") }}',
    )

    def rows(query: str) -> int:
        try:
            return len(list(world.store.query(query)))
        except (PermissionDeniedError, ResourceNotFoundError, Exceptions.GraphNotFoundError):
            return 0

    for user in PEOPLE:
        with use_call_context(world.nexus.context(user)):
            assert [rows(q) > 0 for q in asked] == [user == "dora"] * 3, user
            assert (URIRef(dora) in set(world.store.list_graphs())) is (user == "dora"), user


def _realized(store: TripleStoreService, graph: str) -> set[str]:
    with as_service_account("api"):
        rows = store.query(
            f"SELECT DISTINCT ?name WHERE {{ GRAPH <{graph}> {{ "
            "?role <http://ontology.naas.ai/abi/grantsPermission> ?permission . "
            "?permission <http://www.w3.org/2000/01/rdf-schema#label> ?name } }"
        )
        return {str(row[0]) for row in rows}


def _features(store: TripleStoreService, graph: str) -> set[str]:
    with as_service_account("api"):
        rows = store.query(
            f"SELECT ?key WHERE {{ GRAPH <{graph}> {{ "
            "?f a <http://ontology.naas.ai/nexus/Feature> ; "
            "<http://www.w3.org/2000/01/rdf-schema#label> ?key } }"
        )
        return {str(row[0]) for row in rows}


@pytest.mark.asyncio
async def test_a_persons_graph_says_what_iam_allows_them(world) -> None:
    dora, erin = world.graph_of("dora"), world.graph_of("erin")
    member, admin = _realized(world.store, dora), _realized(world.store, erin)

    assert "nexus:CreateConversation" in member and "nexus:UpdateWorkspace" not in member
    assert member < admin and "nexus:UpdateWorkspace" in admin
    assert "chat" in _features(world.store, dora)

    # A Deny of theirs, at the next sync, and of theirs alone.
    container = workspace_container("acme", "acme-ws")
    world.nexus.deny("dora", ["nexus:CreateConversation"], ["${scope}/*"], container)
    await world.sync()
    assert _realized(world.store, dora) == member - {"nexus:CreateConversation"}
    assert "chat" not in _features(world.store, dora)
    assert _realized(world.store, erin) == admin


@pytest.mark.asyncio
async def test_a_role_taken_away_leaves_the_persons_graph_at_the_next_sync(world) -> None:
    dora = world.graph_of("dora")
    snapshot = _snapshot()
    snapshot.memberships = [m for m in snapshot.memberships if m.user_id != "dora"]
    await world.sync(snapshot)

    assert _realized(world.store, dora) == set()
    with as_service_account("api"):
        assert "acme" not in " ".join(
            str(term)
            for row in world.store.query(
                f"SELECT ?s ?p ?o WHERE {{ GRAPH <{dora}> {{ ?s ?p ?o }} }}"
            )
            for term in row
        )
    # It is still theirs to read.
    assert await _people_shown(world, "dora") == {"dora"}


# --- My graphs: a person's graphs in one view (#2347) ---------------------------------------

MINE = "/me/explorer"


@pytest.mark.asyncio
async def test_my_graphs_is_the_callers_own_and_opens_on_them(world) -> None:
    for user in PEOPLE:
        catalog = (await world.post(user, f"{MINE}/catalog", {"graph_uris": []})).json()
        assert [(g["uri"], g["label"], g["can_write"]) for g in catalog["graphs"]] == [
            (world.graph_of(user), "My access", False)
        ]
        response = await world.post(user, f"{MINE}/opening", {})
        assert response.status_code == 200, response.text
        found = response.json()
        assert found["uri"] == found["items"][0]["uri"] == str(person_iri(user))
        assert found["items"][0]["label"] == user.title()
        assert found["graph_uris"] == [world.graph_of(user)]
        assert _apart(found) == set() and len(found["items"]) <= 50
    # Bob and the stranger belong to no workspace: their account at least.
    erin = {c["label"] for c in (await world.post("erin", f"{MINE}/opening", {})).json()["items"]}
    assert {"erin@example.org", "Acme", "Acme workspace"} < erin


@pytest.mark.asyncio
async def test_no_one_reads_another_persons_graph_through_my_graphs(world) -> None:
    dora = world.graph_of("dora")
    me = str(person_iri("dora"))
    reads: dict[str, dict] = {
        "catalog": {},
        "overview": {},
        "instances": {},
        "network": {"instance_uris": [me]},
        "neighbors": {"instance_uri": me},
        "paths": {"source_uri": me, "target_uri": str(user_account_iri("dora"))},
        "recount": {"graph_uri": dora},
    }
    for user in PEOPLE:
        for name, body in reads.items():
            found = await world.post(user, f"{MINE}/{name}", {"graph_uris": [dora], **body})
            assert found.status_code == (200 if user == "dora" else 403), (user, name, found.text)
        # Nothing the caller sends says whose graphs these are.
        sent = {"graph_uris": [dora], "uri": me, "instance_uri": me, "user_id": "dora"}
        found = (await world.post(user, f"{MINE}/opening", sent)).json()
        assert found["uri"] == str(person_iri(user))


@pytest.mark.asyncio
async def test_another_graph_of_the_person_joins_the_view(world, monkeypatch) -> None:
    """What the graph of their contents will do: added to the list, it shares the person and
    the workspace by their IRIs, and nothing else changes."""
    contents = "http://ontology.naas.ai/graph/contents-of-dora"
    me, space = person_iri("dora"), workspace_iri("acme-ws")
    talk = URIRef("http://ontology.naas.ai/nexus/conversation/budget")
    with as_service_account("api"):
        world.store.insert(
            Graph().parse(
                format="turtle",
                data=f"""
                @prefix nexus: <http://ontology.naas.ai/nexus/> .
                <{talk}> a nexus:Conversation ;
                    <http://www.w3.org/2000/01/rdf-schema#label> "Budget" ;
                    nexus:hasHost <{me}> ; nexus:occursInWorkspace <{space}> .
                """,
            ),
            URIRef(contents),
        )
    world.nexus.allow("dora", ["triple_store:*"], [graph_iam.graph_name(contents)], None)
    before = (await world.post("dora", f"{MINE}/opening", {})).json()
    listed = graph_iam.own_graphs
    monkeypatch.setattr(
        graph_iam, "own_graphs", lambda user: listed(user) + [contents] * (user == "dora")
    )

    after = (await world.post("dora", f"{MINE}/opening", {})).json()

    assert _apart(after) == set()
    uris = [card["uri"] for card in after["items"]]
    assert len(uris) == len(set(uris))
    assert set(uris) == {card["uri"] for card in before["items"]} | {str(talk)}
    # The next reads follow both graphs from either side.
    both = {"graph_uris": [world.graph_of("dora"), contents]}
    found = await world.post("dora", f"{MINE}/neighbors", {**both, "instance_uri": str(space)})
    around = {item["uri"] for item in found.json()["items"]}
    assert str(talk) in around and str(workspace_membership_iri("acme-ws", "dora")) in around
    # Read only here, whatever they may do to it elsewhere.
    catalog = (await world.post("dora", f"{MINE}/catalog", {"graph_uris": []})).json()
    assert {g["uri"]: g["can_write"] for g in catalog["graphs"]} == dict.fromkeys(
        both["graph_uris"], False
    )


def _apart(found: dict) -> set[str]:
    """The cards the links do not lead to from the person."""
    reached, todo = set(), [found["uri"]]
    while todo:
        uri = todo.pop()
        reached.add(uri)
        for link in found["relations"]:
            ends = {link["source"], link["target"]}
            if uri in ends:
                todo += ends - reached
    return {card["uri"] for card in found["items"]} - reached
