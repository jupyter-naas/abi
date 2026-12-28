"""The platform's graphs (#2235): what they hold, what an organization's never says, and
what a workspace's roles may do in it."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from dataclasses import replace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import platform_catalogs
from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import network
from naas_abi.apps.nexus.apps.api.app.services.iam import iam_ontology
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import FEATURE_OF
from naas_abi.apps.nexus.apps.api.app.services.identity_graph import iris
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.person_graphs import (
    PeopleSnapshots,
    PersonGraphBuilder,
    person_graph,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs import (
    build_platform_graph,
    platform_graphs,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs_service import (
    PlatformGraphsService,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_terms import (
    platform_ontologies,
    terms_of,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_vocabulary import (
    ALLOWED_ACTIONS,
    actions_of_roles,
    platform_vocabulary,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    AccessSource,
    HeldAccess,
    IdentityGraphStorePort,
    IdentityMembership,
    IdentityOffer,
    IdentityOrganization,
    IdentityOrganizationMembership,
    IdentitySnapshot,
    IdentityUser,
    IdentityWorkspace,
    PersonAccess,
    PersonAccessPort,
    PlatformGraph,
    PlatformGraphAccessPort,
    PlatformGraphCatalogPort,
    PlatformSnapshot,
)
from naas_abi_core.services.iam.action_types import is_permission
from naas_abi_core.utils.validate_bfo_ontology import BUCKET_ROOTS, _all_superclasses
from rdflib import OWL, RDF, RDFS, BNode, Dataset, Graph, Literal, Namespace, URIRef

ABI = Namespace("http://ontology.naas.ai/abi/")
NEXUS = Namespace("http://ontology.naas.ai/nexus/")
T0 = datetime.datetime(2026, 5, 1, 9, 30)
WALTER_GRAPH = "http://ontology.naas.ai/graph/walter"
CREATED_ONTOLOGY = "http://ontology.naas.ai/Fleet"


def _user(name: str, **fields) -> IdentityUser:
    return IdentityUser(
        id=f"usr-{name}", name=name.title(), email=f"{name}@example.org", created_at=T0, **fields
    )


def _org(name: str) -> IdentityOrganization:
    return IdentityOrganization(
        id=f"org-{name}", name=name.title(), slug=name, owner_id="usr-root", created_at=T0
    )


def _ws(name: str, org: str) -> IdentityWorkspace:
    return IdentityWorkspace(
        id=f"ws-{name}",
        name=name.title(),
        slug=name,
        owner_id="usr-root",
        organization_id=f"org-{org}",
        created_at=T0,
        settings={"primary_color": "#0057B8"},
    )


def _in_ws(ws: str, user: str, role: str) -> IdentityMembership:
    return IdentityMembership(f"m-{ws}-{user}", f"ws-{ws}", f"usr-{user}", role, T0)


def _in_org(org: str, user: str, role: str | None) -> IdentityOrganizationMembership:
    return IdentityOrganizationMembership(f"om-{org}-{user}", f"org-{org}", f"usr-{user}", role, T0)


ACME_OFFER = IdentityOffer(
    workspace_id="ws-sales",
    features=("chat", "files", "retired"),
    agents=(("naas_abi", "AbiAgent"), ("acme.crm", "*")),
    apps=(("acme.crm", "Pipeline"),),
    ontologies=("naas_abi:BFO7Buckets.ttl", CREATED_ONTOLOGY),
    models=("*",),
    graphs=(WALTER_GRAPH,),
    every_graph=True,
)


@pytest.fixture
def snapshot() -> IdentitySnapshot:
    """Acme (alice its admin, bob a member of Sales) and Globex (carol); root made both
    and belongs to neither."""
    return IdentitySnapshot(
        users=[
            _user("root", is_superadmin=True),
            _user("alice", is_superadmin=True),
            _user("bob"),
            _user("carol"),
        ],
        organizations=[_org("acme"), _org("globex")],
        workspaces=[_ws("sales", "acme"), _ws("ops", "acme"), _ws("lab", "globex")],
        organization_memberships=[
            _in_org("acme", "alice", "admin"),
            _in_org("acme", "bob", None),
            _in_org("globex", "carol", "owner"),
        ],
        memberships=[
            _in_ws("sales", "alice", "admin"),
            _in_ws("sales", "bob", "member"),
            _in_ws("ops", "bob", "viewer"),
            _in_ws("lab", "carol", "owner"),
        ],
        offers=[
            ACME_OFFER,
            IdentityOffer(workspace_id="ws-ops", features=("files",)),
            IdentityOffer(workspace_id="ws-lab", features=("chat",), agents=(("globex", "Bot"),)),
        ],
        platform=PlatformSnapshot(
            host="nexus.example.org",
            applied_at=T0,
            enabled_features=["chat", "files"],
            tenant={"tab_title": "Example"},
            settings={"abi_agent_model": "some-model"},
        ),
    )


def _platform(snapshot: IdentitySnapshot) -> Graph:
    return build_platform_graph(snapshot)


def _acme(snapshot: IdentitySnapshot) -> Graph:
    return build_platform_graph(snapshot, "org-acme")


def _sales(snapshot: IdentitySnapshot) -> Graph:
    return build_platform_graph(snapshot, "org-acme", "ws-sales")


def _labels(graph: Graph, cls: URIRef) -> set[str]:
    return {str(graph.value(s, RDFS.label)) for s in graph.subjects(RDF.type, cls)}


def _allowed(graph: Graph, workspace: str, user: str) -> set[str]:
    role = iris.workspace_role_iri(workspace, user)
    return {
        str(row.action).removeprefix(str(ABI.action) + "/").replace("/", ":")
        for row in graph.query(ALLOWED_ACTIONS)
        if row.role == role and row.workspace == iris.workspace_iri(workspace)
    }


def test_the_platform_graph_holds_every_organization_and_its_people(snapshot) -> None:
    graph = _platform(snapshot)

    assert _labels(graph, NEXUS.Organization) == {"Acme", "Globex"}
    assert _labels(graph, NEXUS.Workspace) == {"Sales", "Ops", "Lab"}
    assert _labels(graph, ABI.Person) == {"Root", "Alice", "Bob", "Carol"}
    assert len(set(graph.subjects(RDF.type, NEXUS.WorkspaceMembership))) == 4
    # Bob holds no role in Acme itself: one of its people, not one of its members.
    assert len(set(graph.subjects(RDF.type, NEXUS.OrganizationMembership))) == 2
    assert _labels(graph, NEXUS.PlatformSuperadminRole) == {
        "Root — platform superadmin",
        "Alice — platform superadmin",
    }


def test_a_workspace_links_to_what_it_offers(snapshot) -> None:
    graph = _platform(snapshot)
    parts = set(graph.objects(iris.workspace_iri("ws-sales"), NEXUS.hasPart))

    assert parts == {
        iris.feature_iri("chat"),
        iris.feature_iri("files"),
        iris.agent_iri("naas_abi", "AbiAgent"),
        iris.agent_iri("acme.crm", "*"),
        iris.ontology_module_iri("naas_abi:BFO7Buckets.ttl"),
        URIRef(CREATED_ONTOLOGY),
        iris.ai_model_iri("*"),
        URIRef(WALTER_GRAPH),
        iris.organization_graphs_iri("org-acme"),
    }
    assert set(graph.objects(iris.workspace_iri("ws-sales"), NEXUS.hasMarketplaceApps)) == {
        iris.app_iri("acme.crm", "Pipeline")
    }
    assert _labels(graph, NEXUS.Agent) == {"AbiAgent", "Every agent of acme.crm", "Bot"}
    assert _labels(graph, NEXUS.AIModel) == {"Every model"}
    assert (URIRef(CREATED_ONTOLOGY), RDF.type, NEXUS.Ontology) in graph
    assert _labels(graph, NEXUS.KnowledgeGraph) == {"walter", "Every graph of Acme"}


def test_a_workspace_with_no_known_offer_says_nothing_of_one(snapshot) -> None:
    snapshot.offers = []

    assert not list(_platform(snapshot).objects(iris.workspace_iri("ws-sales"), NEXUS.hasPart))


def test_a_role_allows_its_actions_less_those_of_the_features_not_offered(snapshot) -> None:
    """Role level and offered features, as IAM decides them: every (role, workspace)."""
    graph = _platform(snapshot)
    held = actions_of_roles(platform_catalogs())
    offered = {"ws-sales": {"chat", "files"}, "ws-ops": {"files"}, "ws-lab": {"chat"}}

    for membership in snapshot.memberships:
        expected = {
            action
            for action in held[f"builtin.{membership.role}"]
            if not action.startswith("nexus:")
            or FEATURE_OF.get(action.removeprefix("nexus:")) is None
            or FEATURE_OF[action.removeprefix("nexus:")] in offered[membership.workspace_id]
        }
        assert _allowed(graph, membership.workspace_id, membership.user_id) == expected


def test_no_role_is_given_what_its_level_alone_would_allow(snapshot) -> None:
    graph = _platform(snapshot)

    assert "nexus:DeleteWorkspace" in _allowed(graph, "ws-lab", "usr-carol")
    assert "nexus:DeleteWorkspace" not in _allowed(graph, "ws-sales", "usr-alice")
    assert "iam:ListPolicies" not in _allowed(graph, "ws-sales", "usr-bob")
    # The platform administrator's alone: no workspace role, not even an owner's.
    assert "nexus:ManageSystem" not in _allowed(graph, "ws-lab", "usr-carol")


def test_an_action_leads_to_the_event_types_it_records() -> None:
    vocabulary = platform_vocabulary()

    declared = {
        (URIRef(event), URIRef(f"{ABI}action/{catalog.service}/{spec.name}"))
        for catalog in platform_catalogs()
        for spec in catalog.actions
        for event in spec.events
        if (None, ABI.permitsAction, URIRef(f"{ABI}action/{catalog.service}/{spec.name}"))
        in vocabulary
    }
    assert declared
    assert set(vocabulary.subject_objects(ABI.realizesAction)) == declared


def test_no_event_and_no_configuration_is_in_the_graphs(snapshot) -> None:
    graph = _platform(snapshot)

    for cls in ("PlatformConfiguration", "ConfigurationSetting", "TenantBranding"):
        assert not list(graph.subjects(RDF.type, NEXUS[cls]))
    # The setup processes are facts of the platform; the log's events carry an actor id.
    assert not list(graph.subject_objects(ABI.actorUserId))
    event_types = set(graph.subjects(RDFS.subClassOf, ABI.LogProcess))
    instances = {str(s) for t in event_types for s in graph.subjects(RDF.type, t)}
    setup = ("create-user/", "create-organization/", "create-workspace/", "add-user-to-")
    assert event_types and instances
    assert all(i.removeprefix(str(NEXUS)).startswith(setup) for i in instances)


def test_an_organization_graph_holds_that_organization_only(snapshot) -> None:
    graph = _acme(snapshot)

    assert _labels(graph, NEXUS.Organization) == {"Acme"}
    assert _labels(graph, NEXUS.Workspace) == {"Sales", "Ops"}
    assert _labels(graph, ABI.Person) == {"Alice", "Bob"}
    assert _labels(graph, NEXUS.Agent) == {"AbiAgent", "Every agent of acme.crm"}
    text = graph.serialize(format="nt").lower()
    for other in ("globex", "carol", "ws-lab", "usr-root", "root@"):
        assert other not in text
    # Alice administers the platform: not her organization's to know.
    assert not list(graph.subjects(RDF.type, NEXUS.PlatformSuperadminRole))


def test_a_workspace_graph_holds_that_workspace_only(snapshot) -> None:
    snapshot.memberships.append(_in_ws("ops", "dan", "admin"))
    snapshot.users.append(_user("dan"))
    # Bob owns the organization: a member of Sales, whose admins may not know it.
    snapshot.organizations[0] = replace(snapshot.organizations[0], owner_id="usr-bob")
    graph = _sales(snapshot)

    assert _labels(graph, NEXUS.Workspace) == {"Sales"}
    assert _labels(graph, NEXUS.Organization) == {"Acme"}
    assert _labels(graph, ABI.Person) == {"Alice", "Bob"}
    assert set(graph.subjects(RDF.type, NEXUS.WorkspaceMembership)) == {
        iris.workspace_membership_iri("ws-sales", f"usr-{who}") for who in ("alice", "bob")
    }
    assert not list(
        graph.objects(iris.process_iri("create-organization", "org-acme"), NEXUS.createdBy)
    )
    # Who holds which role in the organization is not the workspace's to know.
    assert not list(graph.subjects(RDF.type, NEXUS.OrganizationMembership))
    assert not list(graph.subjects(RDF.type, NEXUS.PlatformSuperadminRole))
    text = graph.serialize(format="nt").lower()
    for other in ("ws-ops", "usr-dan", "globex", "carol", "usr-root", "root@"):
        assert other not in text
    assert _allowed(graph, "ws-sales", "usr-bob") == _allowed(
        _platform(snapshot), "ws-sales", "usr-bob"
    )


def test_a_workspace_in_no_organization_has_its_graph(snapshot) -> None:
    snapshot.workspaces[0] = replace(snapshot.workspaces[0], organization_id=None)
    graph = build_platform_graph(snapshot, None, "ws-sales")

    assert _labels(graph, NEXUS.Workspace) == {"Sales"}
    assert not _labels(graph, NEXUS.Organization)


@pytest.mark.parametrize("build", [_acme, _sales])
def test_every_link_of_a_graph_stays_in_it(snapshot, build) -> None:
    """No individual is named that the graph does not describe."""
    graph = build(snapshot)
    described = set(graph.subjects(RDF.type))

    dangling = {
        o
        for _, p, o in graph
        if isinstance(o, URIRef) and p != RDF.type and str(o).startswith(str(NEXUS))
    } - described
    assert dangling <= {NEXUS[c] for c in ("PlatformSuperadminRole",)}


@pytest.mark.parametrize(("part", "whole"), [(_acme, _platform), (_sales, _acme)])
def test_a_graph_is_part_of_the_one_above(snapshot, part, whole) -> None:
    missing = {
        triple
        for triple in set(part(snapshot)) - set(whole(snapshot))
        if not isinstance(triple[0], BNode)
    }
    assert not missing


# --- the seven buckets -------------------------------------------------------------

BUCKET_OF = {
    ABI.occupiesTemporalRegion: "WHEN (temporal region)",
    ABI.hasParticipant: "WHO (material entity)",
    ABI.occursIn: "WHERE (site)",
    ABI.concretizes: "HOW WE KNOW (gen. dep. continuant)",
    ABI.realizes: "WHY/role (role)",
}


@pytest.mark.parametrize("build", [_platform, _acme, _sales])
def test_every_process_fills_its_buckets(snapshot, build) -> None:
    graph = build(snapshot)
    # The graph defines its own terms: nothing else is needed to know their buckets.
    graph += terms_of(graph, platform_ontologies())
    process_root = BUCKET_ROOTS["WHAT (process)"]
    ancestors = {
        cls: _all_superclasses(cls, graph) | {cls}
        for cls in set(graph.objects(None, RDF.type))
        if cls not in (OWL.Class, OWL.NamedIndividual)
    }

    def buckets(node: URIRef) -> set[str]:
        above = set().union(*(ancestors.get(t, set()) for t in graph.objects(node, RDF.type)))
        return {name for name, root in BUCKET_ROOTS.items() if root in above}

    processes = {
        s for s, t in graph.subject_objects(RDF.type) if process_root in ancestors.get(t, set())
    }
    assert processes
    for process in processes:
        assert buckets(process) == {"WHAT (process)"}
        for prop, bucket in BUCKET_OF.items():
            targets = set(graph.objects(process, prop))
            assert all(bucket in buckets(t) for t in targets), (process, prop, targets)
            if prop != ABI.realizes:
                assert targets, f"{process} has no {bucket}"
        kinds = set(graph.objects(process, RDF.type))
        if kinds & {NEXUS.AddUserToWorkspace, NEXUS.AddUserToOrganization}:
            assert set(graph.objects(process, ABI.realizes))


# --- the graphs of an install ---------------------------------------------------------


def test_one_graph_for_the_platform_each_organization_and_each_workspace(snapshot) -> None:
    graphs = platform_graphs(snapshot)

    assert [
        (g.uri.removeprefix(PLATFORM), g.label, g.organization_id, g.workspace_id) for g in graphs
    ] == [
        ("", "Platform", None, None),
        ("/organization/org-acme", "Acme", "org-acme", None),
        ("/organization/org-globex", "Globex", "org-globex", None),
        ("/workspace/ws-sales", "Sales", "org-acme", "ws-sales"),
        ("/workspace/ws-ops", "Ops", "org-acme", "ws-ops"),
        ("/workspace/ws-lab", "Lab", "org-globex", "ws-lab"),
    ]


def test_a_large_install_stays_small() -> None:
    """100 workspaces, each offering 200 agents by name, 10 people each: one triple per
    thing offered, never a node per agent per workspace (#1494: 100k+ triples)."""
    organizations = [_org(f"o{i}") for i in range(5)]
    workspaces = [_ws(f"w{i}", f"o{i % 5}") for i in range(100)]
    users = [_user(f"u{i}") for i in range(200)]
    snapshot = IdentitySnapshot(
        users=users,
        organizations=organizations,
        workspaces=workspaces,
        memberships=[
            _in_ws(f"w{i}", f"u{(i * 7 + j) % 200}", "member")
            for i in range(100)
            for j in range(10)
        ],
        offers=[
            IdentityOffer(
                workspace_id=w.id,
                features=("chat", "files"),
                agents=tuple(("naas_abi", f"Agent{i}") for i in range(200)),
                models=("*",),
            )
            for w in workspaces
        ],
        platform=PlatformSnapshot(host="h", applied_at=T0, enabled_features=["chat", "files"]),
    )
    whole = _platform(snapshot)
    of_agents = [t for t in whole.triples((None, NEXUS.hasPart, None)) if "/agent/" in str(t[2])]

    assert len(of_agents) == 100 * 200
    assert len(whole) < 70_000
    assert len(build_platform_graph(snapshot, "org-o0")) < 20_000
    # Mostly the permissions the roles hold, some 300, each an individual (#2236).
    assert len(build_platform_graph(snapshot, "org-o0", "ws-w0")) < 6_000


def test_the_vocabulary_names_no_person_and_no_event() -> None:
    vocabulary = platform_vocabulary()

    assert len(vocabulary) < 5_000
    assert set(vocabulary.objects(None, RDF.type)) <= {
        OWL.Class,
        OWL.NamedIndividual,
        ABI.Service,
        ABI.Permission,
        ABI.IAMPolicy,
        NEXUS.Feature,
    }
    assert "builtin.member" in _labels(vocabulary, ABI.IAMPolicy)


# --- the sync -------------------------------------------------------------------------

PLATFORM = URIRef("http://ontology.naas.ai/graph/platform")
ACME = URIRef(f"{PLATFORM}/organization/org-acme")
GLOBEX = URIRef(f"{PLATFORM}/organization/org-globex")
SALES, OPS, LAB = (URIRef(f"{PLATFORM}/workspace/ws-{name}") for name in ("sales", "ops", "lab"))
EVERY_GRAPH = {PLATFORM, ACME, GLOBEX, SALES, OPS, LAB}


class _Store(IdentityGraphStorePort):
    def __init__(self) -> None:
        self.graphs: dict[URIRef, tuple[Graph, str | None]] = {}
        self.written: list[URIRef] = []

    def replace_graph(self, graph_uri: URIRef, graph: Graph, signature: str | None = None) -> None:
        self.graphs[graph_uri] = (graph, signature)
        self.written.append(graph_uri)

    def signatures(self, prefix: str) -> dict[URIRef, str | None]:
        return {uri: said for uri, (_, said) in self.graphs.items() if uri.startswith(prefix)}

    def drop_graph(self, graph_uri: URIRef) -> None:
        del self.graphs[graph_uri]


class _Access(PlatformGraphAccessPort):
    def __init__(self) -> None:
        self.taken: set[URIRef] = set()
        self.allowed: list[PlatformGraph] = []

    async def foreign(self, graph_uris) -> set[URIRef]:
        return self.taken & set(graph_uris)

    async def allow(self, graphs) -> None:
        self.allowed = list(graphs)


class _Catalog(PlatformGraphCatalogPort):
    def __init__(self) -> None:
        self.recorded: list[PlatformGraph] = []
        self.rewritten: set[str] = set()

    async def record(self, graphs, rewritten=()) -> None:
        self.recorded, self.rewritten = list(graphs), set(rewritten)


class _World:
    def __init__(self, people: PersonAccessPort | None = None) -> None:
        self.store, self.access, self.catalog = _Store(), _Access(), _Catalog()
        self.service = PlatformGraphsService(self.store, self.access, self.catalog, people)

    async def sync(self, snapshot: IdentitySnapshot) -> set[URIRef]:
        """The graphs a sync wrote."""
        self.store.written = []
        await self.service.sync(snapshot)
        # The pages are told of the ones written, no more.
        assert self.catalog.rewritten == {str(uri) for uri in self.store.written}
        return set(self.store.written)


@pytest.mark.asyncio
async def test_a_sync_writes_the_graphs_then_only_those_that_change(snapshot) -> None:
    world = _World()

    assert await world.sync(snapshot) == EVERY_GRAPH
    assert {g.uri for g in world.access.allowed} == EVERY_GRAPH
    assert {g.uri for g in world.catalog.recorded} == EVERY_GRAPH
    assert await world.sync(snapshot) == set()

    # Nor the same rows in another order, or what the graphs do not say.
    snapshot.memberships.reverse()
    platform = replace(snapshot.platform, settings={"a": "b"}, applied_at=T0.replace(year=2027))
    snapshot.platform = platform
    assert await world.sync(snapshot) == set()

    # An agent taken from one of Globex's workspaces.
    snapshot.offers[2] = replace(snapshot.offers[2], agents=())
    assert await world.sync(snapshot) == {PLATFORM, GLOBEX, LAB}
    # A role changed in one of Acme's workspaces.
    [i] = [i for i, m in enumerate(snapshot.memberships) if m.id == "m-sales-bob"]
    snapshot.memberships[i] = replace(snapshot.memberships[i], role="viewer")
    assert await world.sync(snapshot) == {PLATFORM, ACME, SALES}
    graph, _ = world.store.graphs[ACME]
    role = iris.workspace_role_iri("ws-sales", "usr-bob")
    assert (role, RDF.type, NEXUS.WorkspaceViewerRole) in graph


@pytest.mark.asyncio
async def test_a_graph_cut_short_is_written_again(snapshot) -> None:
    world = _World()
    await world.sync(snapshot)
    world.store.graphs[ACME] = (Graph(), None)

    assert await world.sync(snapshot) == {ACME}


@pytest.mark.asyncio
async def test_the_graph_of_a_deleted_organization_goes(snapshot) -> None:
    world = _World()
    await world.sync(snapshot)
    snapshot.organizations = snapshot.organizations[:1]
    snapshot.workspaces = snapshot.workspaces[:2]

    await world.sync(snapshot)

    assert set(world.store.graphs) == {PLATFORM, ACME, SALES, OPS}
    assert not {GLOBEX, LAB} & {g.uri for g in world.access.allowed}


@pytest.mark.asyncio
async def test_a_graph_a_workspace_owns_under_that_name_is_left_alone(snapshot) -> None:
    world = _World()
    theirs = Graph().add((PLATFORM, RDFS.label, Literal("Our platform team")))
    old = URIRef(f"{PLATFORM}/organization/org-gone")
    world.store.graphs |= {PLATFORM: (theirs, None), old: (theirs, None)}
    world.access.taken = {PLATFORM, old}

    assert await world.sync(snapshot) == EVERY_GRAPH - {PLATFORM}

    assert world.store.graphs[PLATFORM][0] is theirs and old in world.store.graphs
    assert PLATFORM not in {g.uri for g in (*world.access.allowed, *world.catalog.recorded)}


@pytest.mark.parametrize("build", [_platform, _acme, _sales])
def test_every_thing_is_a_named_individual(snapshot, build) -> None:
    """The pages count the instances of a graph by it."""
    graph = build(snapshot)
    types = {s: set(graph.objects(s, RDF.type)) for s in set(graph.subjects(RDF.type))}
    assert not [s for s, t in types.items() if OWL.Class not in t and OWL.NamedIndividual not in t]


def test_a_graph_defines_the_terms_it_uses_and_no_others(snapshot) -> None:
    graph = _acme(snapshot)
    terms = terms_of(graph, platform_ontologies())

    used = set(graph.objects(None, RDF.type)) - {OWL.Class, OWL.NamedIndividual}
    assert {cls for cls in used if (cls, RDFS.label, None) not in terms} == set()
    # No configuration in these graphs, so no word of it.
    assert (NEXUS.PlatformConfiguration, None, None) not in terms
    # Definitions only: they make no one and nothing exist.
    assert set(terms.objects(None, RDF.type)) <= {
        OWL.Class,
        OWL.ObjectProperty,
        OWL.DatatypeProperty,
        OWL.AnnotationProperty,
    }


# --- one person's (#2236) ---------------------------------------------------------------

BOB = URIRef(f"{PLATFORM}/user/usr-bob")
ALICE = URIRef(f"{PLATFORM}/user/usr-alice")


def _bob() -> PersonAccess:
    """A member of Sales, where a Deny takes the files away and a policy of his own lets him
    export, and a viewer of Ops."""
    return PersonAccess(
        user_id="usr-bob",
        workspaces={
            "ws-sales": HeldAccess(
                everywhere=("acme_crm:Export", "nexus:ListFiles"),
                on_some=("nexus:CreateConversation", "nexus:UseFeature"),
                sources=(
                    AccessSource(
                        "builtin.member",
                        "builtin.member",
                        "grp_members",
                        "Members",
                        ("nexus:CreateConversation", "nexus:ListFiles"),
                    ),
                    AccessSource(
                        "pol_1", "Member access", "grp_members", "Members", ("nexus:UseFeature",)
                    ),
                    AccessSource("pol_2", "Exports", actions=("acme_crm:Export",)),
                ),
            ),
            "ws-ops": HeldAccess(on_some=("nexus:UseFeature",)),
        },
        usable=(
            IdentityOffer(
                workspace_id="ws-sales",
                features=("chat",),
                agents=(("naas_abi", "AbiAgent"),),
                models=("acme-large",),
                own_graphs=True,
            ),
            IdentityOffer(workspace_id="ws-ops"),
        ),
    )


def _alice() -> PersonAccess:
    return PersonAccess(
        user_id="usr-alice",
        workspaces={"ws-sales": HeldAccess(everywhere=("nexus:UpdateWorkspace",))},
        organizations={"org-acme": HeldAccess(everywhere=("nexus:UpdateOrganization",))},
        platform=HeldAccess(everywhere=("nexus:ReadSystem",)),
        usable=(replace(ACME_OFFER, features=("chat", "files", "settings")),),
    )


def _of(snapshot: IdentitySnapshot, person: PersonAccess) -> Graph:
    return PersonGraphBuilder(PeopleSnapshots(snapshot).of(person), person).build()


def _granted(graph: Graph, role: URIRef, how: URIRef = ABI.grantsPermission) -> set[str]:
    return _named(graph, role, how)


def _named(graph: Graph, subject: URIRef, prop: URIRef) -> set[str]:
    return {str(graph.value(o, RDFS.label)) for o in graph.objects(subject, prop)}


def test_a_persons_graph_says_where_they_belong_and_what_they_may_do_there(snapshot) -> None:
    graph = _of(snapshot, _bob())

    # Across the platform, and nobody else: not even who made the workspaces.
    assert _labels(graph, NEXUS.Workspace) == {"Sales", "Ops"}
    assert _labels(graph, NEXUS.Organization) == {"Acme"}
    assert _labels(graph, ABI.Person) == {"Bob"}
    said = " ".join(map(str, graph.all_nodes()))
    assert not [n for n in ("usr-root", "usr-alice", "usr-carol", "Globex", "Lab") if n in said]

    sales = iris.workspace_role_iri("ws-sales", "usr-bob")
    ops = iris.workspace_role_iri("ws-ops", "usr-bob")
    assert (sales, RDF.type, NEXUS.WorkspaceMemberRole) in graph
    assert (ops, RDF.type, NEXUS.WorkspaceViewerRole) in graph
    # A module's own action too.
    assert _granted(graph, sales) == {"nexus:ListFiles", "acme_crm:Export"}
    # The features they can use there, not all the workspace offers.
    assert _labels(graph, NEXUS.Feature) == {"chat"}


def test_a_permission_on_some_things_only_is_told_apart(snapshot) -> None:
    graph = _of(snapshot, _bob())
    sales = iris.workspace_role_iri("ws-sales", "usr-bob")
    ops = iris.workspace_role_iri("ws-ops", "usr-bob")

    on_some = ABI.grantsPermissionOnSome
    assert _granted(graph, sales, on_some) == {"nexus:CreateConversation", "nexus:UseFeature"}
    assert (_granted(graph, ops), _granted(graph, ops, on_some)) == (set(), {"nexus:UseFeature"})


def test_a_persons_graph_says_where_each_right_comes_from(snapshot) -> None:
    """The role leads to the policies that give it something there, each to what it gives,
    and to the groups that bring them; a policy of one's own comes through none."""
    graph = _of(snapshot, _bob())
    sales = iris.workspace_role_iri("ws-sales", "usr-bob")
    group = URIRef(iam_ontology.group_iri("grp_members"))

    assert _named(graph, sales, ABI.isGrantedBy) == {"builtin.member", "Member access", "Exports"}
    assert _named(graph, sales, ABI.isGrantedThrough) == {"Members"}
    assert _named(graph, group, ABI.holdsPolicy) == {"builtin.member", "Member access"}
    gives = {
        str(graph.value(policy, RDFS.label)): _granted(graph, policy)
        for policy in graph.objects(sales, ABI.isGrantedBy)
    }
    assert gives == {
        "builtin.member": {"nexus:CreateConversation", "nexus:ListFiles"},
        "Member access": {"nexus:UseFeature"},
        "Exports": {"acme_crm:Export"},
    }


def test_a_persons_graph_says_what_they_can_use_of_what_a_workspace_offers(snapshot) -> None:
    graph = _of(snapshot, _bob())

    sales, ops = iris.workspace_iri("ws-sales"), iris.workspace_iri("ws-ops")
    assert _named(graph, sales, NEXUS.hasPart) == {
        "chat",
        "AbiAgent",
        "acme-large",
        "Every graph of Sales",
    }
    assert not list(graph.objects(sales, NEXUS.hasMarketplaceApps))
    assert not list(graph.objects(ops, NEXUS.hasPart))


def test_an_admins_graph_says_what_they_may_do_at_each_level(snapshot) -> None:
    graph = _of(snapshot, _alice())

    assert _granted(graph, iris.workspace_role_iri("ws-sales", "usr-alice")) == {
        "nexus:UpdateWorkspace"
    }
    assert _granted(graph, iris.organization_role_iri("org-acme", "usr-alice")) == {
        "nexus:UpdateOrganization"
    }
    assert _granted(graph, iris.superadmin_role_iri("usr-alice")) == {"nexus:ReadSystem"}


@pytest.mark.parametrize("person", [_bob, _alice])
def test_a_persons_graph_describes_only_what_it_names(snapshot, person) -> None:
    graph = _of(snapshot, person())
    permissions = {
        *graph.objects(None, ABI.grantsPermission),
        *graph.objects(None, ABI.grantsPermissionOnSome),
    }
    actions = set(graph.objects(None, ABI.permitsAction))

    assert set(graph.subjects(RDF.type, ABI.Permission)) == permissions
    assert set(graph.subjects(RDFS.subClassOf, ABI.ActionType)) == actions
    assert len(actions) == len(permissions)
    links = {o for s, p, o in graph if isinstance(o, URIRef) and p != RDF.type}
    said = set(graph.subjects())
    classes = {o for o in links if str(o).startswith((str(ABI), str(NEXUS)))}
    assert {o for o in links - classes if o not in said} == set()


# --- no node stands alone (#2236) ---------------------------------------------------------


def _apart(nodes: Iterable[str], links: Iterable[tuple[str, str]]) -> set[str]:
    """The nodes that no chain of links joins to the most of them."""
    beside: dict[str, set[str]] = {node: set() for node in nodes}
    for source, target in links:
        beside[source].add(target)
        beside[target].add(source)
    pieces: list[set[str]] = []
    while beside:
        piece, todo = set(), {next(iter(beside))}
        while todo:
            node = todo.pop()
            piece.add(node)
            todo |= beside.pop(node) & beside.keys()
        pieces.append(piece)
    return set().union(*sorted(pieces, key=len)[:-1])


def _alone(snapshot: IdentitySnapshot) -> IdentitySnapshot:
    """A first start: the platform's administrator, and no organization yet."""
    return replace(
        snapshot,
        users=[u for u in snapshot.users if u.is_superadmin],
        organizations=[],
        workspaces=[],
        organization_memberships=[],
        memberships=[],
        offers=[],
    )


@pytest.mark.parametrize(
    "build",
    [
        _platform,
        lambda s: _platform(_alone(s)),
        _acme,
        _sales,
        lambda s: _of(s, _bob()),
        lambda s: _of(s, _alice()),
    ],
    ids=["platform", "administrator-alone", "organization", "workspace", "member", "admin"],
)
def test_every_individual_is_linked_to_the_others(snapshot, build) -> None:
    """A page draws individuals and what links them, never classes: a service, a feature, a
    policy or a permission that nothing leads to says nothing to who reads it."""
    graph = build(snapshot)
    individuals = set(graph.subjects(RDF.type, OWL.NamedIndividual))

    links = {(s, o) for s, _p, o in graph if s in individuals and o in individuals}
    assert _apart(individuals, links) == set()
    assert set(graph.subjects(RDF.type, ABI.Service)) <= individuals


@pytest.mark.parametrize("people", [3, 60])
def test_explore_opens_on_one_network_however_many_people(people) -> None:
    """The page itself: its fifty first individuals, the links it has room for, and the
    permissions left to who expands a policy or a service."""
    ids = [f"u{i:02}" for i in range(people)]
    snapshot = IdentitySnapshot(
        users=[_user(i) for i in ids],
        organizations=[_org("acme")],
        workspaces=[_ws("sales", "acme")],
        memberships=[_in_ws("sales", i, "member" if i != "u00" else "owner") for i in ids],
        offers=[ACME_OFFER],
        platform=PlatformSnapshot(host="h", applied_at=T0, enabled_features=["chat", "files"]),
    )
    store = Dataset()
    opened = store.graph(SALES)
    opened += _sales(snapshot)

    page = network(store, [str(SALES)], [], "", 0, 50, "urn:schema")
    drawn = [item["uri"] for item in (*page["items"], *page["neighbors"])]
    links = [(link["source"], link["target"]) for link in page["relations"]]
    assert _apart(drawn, links) == set()
    assert not any(is_permission(uri) for uri in drawn)
    assert page["relations_truncated"] == (people == 60)


@pytest.mark.parametrize("workspaces", [1, 10, 30])
def test_explore_opens_a_persons_graph_on_one_network(workspaces) -> None:
    """Theirs too, with what they can use in each and where each right comes from."""
    ids = [f"w{i:02}" for i in range(workspaces)]
    held = tuple(
        sorted(platform_catalogs()[0].qualified(a.name) for a in platform_catalogs()[0].actions)
    )
    person = PersonAccess(
        user_id="usr-bob",
        workspaces={
            f"ws-{w}": HeldAccess(
                everywhere=held,
                on_some=("module:UseAgent",),
                sources=(
                    AccessSource("builtin.member", "builtin.member", "grp", "Members", held),
                    AccessSource(f"pol_{w}", f"{w} access", f"grp_{w}", w, ("module:UseAgent",)),
                ),
            )
            for w in ids
        },
        usable=tuple(replace(ACME_OFFER, workspace_id=f"ws-{w}", own_graphs=True) for w in ids),
    )
    snapshot = IdentitySnapshot(
        users=[_user("bob")],
        organizations=[_org("acme")],
        workspaces=[_ws(w, "acme") for w in ids],
        memberships=[_in_ws(w, "bob", "member") for w in ids],
    )
    store = Dataset()
    opened = store.graph(BOB)
    opened += _of(snapshot, person)

    page = network(store, [str(BOB)], [], "", 0, 50, "urn:schema")
    drawn = [item["uri"] for item in (*page["items"], *page["neighbors"])]
    links = [(link["source"], link["target"]) for link in page["relations"]]
    assert _apart(drawn, links) == set()
    assert not any(is_permission(uri) for uri in drawn)
    assert str(iris.person_iri("usr-bob")) in drawn


def test_what_nobody_offers_and_nothing_needs_is_not_said(snapshot) -> None:
    gating = set(FEATURE_OF.values())
    offered = {"chat", "files"}
    assert _labels(_platform(snapshot), NEXUS.Feature) == gating | offered


@pytest.mark.asyncio
async def test_each_persons_graph_follows_their_access_alone(snapshot) -> None:
    class People(PersonAccessPort):
        found = [_alice(), _bob()]

        async def access(self, _snapshot) -> list[PersonAccess]:
            return self.found

    people = People()
    world = _World(people)
    assert await world.sync(snapshot) == {*EVERY_GRAPH, ALICE, BOB}
    assert await world.sync(snapshot) == set()

    # An action taken from Bob by a policy: no other graph says it.
    people.found = [_alice(), replace(_bob(), workspaces={"ws-sales": HeldAccess()})]
    assert await world.sync(snapshot) == {BOB}

    # Bob leaves Ops: the graphs it is in, not Alice's.
    snapshot.memberships = [m for m in snapshot.memberships if m.id != "m-ops-bob"]
    people.found = [_alice(), replace(_bob(), workspaces={"ws-sales": HeldAccess()}, usable=())]
    assert await world.sync(snapshot) == {PLATFORM, ACME, OPS, BOB}
    assert _labels(world.store.graphs[BOB][0], NEXUS.Workspace) == {"Sales"}

    # An account that is gone.
    people.found = [_alice()]
    await world.sync(snapshot)
    assert BOB not in world.store.graphs
    assert BOB not in {g.uri for g in world.catalog.recorded}


def test_the_record_of_a_persons_graph_does_not_name_them() -> None:
    """It is in the catalog, with everyone's."""
    record = person_graph(_bob())
    assert record.uri == BOB
    assert "bob" not in f"{record.label} {record.description}".lower()
