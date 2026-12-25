"""The graph service with the read model (#1737), on the real IAM and the real triple
store (``graph_offer_test``'s world): what a write projects, that the list, the overview
and search read the read model, that search finds only what the caller reads, and that a
broken read model never fails a write. The read model is the in-memory one; its source
is the triple store adapter Nexus runs."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.read_model_source import (  # noqa: E501
    TripleStoreGraphSource,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
    GraphConflictError,
    IndividualValue,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph_offer_test import (  # noqa: F401
    _CONFIG,
    team,
    world,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
    build_graph_read_model,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import CatalogQuery
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.service import (
    GraphReadModelService,
)

with patch.object(ABIModule, "get_instance", return_value=_CONFIG):
    from naas_abi.apps.nexus.apps.api.app.services.graph.service import GraphService

PERSON = "http://example.org/Person"


class Wired:
    """The world's graph service, given a read model over the world's triple store."""

    def __init__(self, graph_world, read_model: GraphReadModelService) -> None:
        self.world = graph_world
        self.read_model = read_model

    async def service(self, user: str, workspace: str) -> GraphService:
        scope = await self.world.view(user, workspace)
        return GraphService(
            lambda: self.world.store, access_scope=scope, read_model=self.read_model
        )

    async def create(self, user: str, workspace: str, label: str):
        service = await self.service(user, workspace)
        with self.world.acting(user):
            return await service.create_graph(workspace, label, None, user)

    async def person(self, user: str, workspace: str, graph: str, name: str) -> None:
        service = await self.service(user, workspace)
        with self.world.acting(user):
            await service.create_individual(workspace, graph, name, PERSON)

    async def settle(self) -> None:
        await asyncio.sleep(0.05)
        await self.read_model.debouncer.drain()


@pytest.fixture
def wired(world):  # noqa: F811 - graph_offer_test's fixture
    read_model = build_graph_read_model("memory")
    read_model.debouncer.delay = 0.01
    read_model.missing_delay_seconds = 0.01
    read_model.bind_sources(TripleStoreGraphSource(lambda: world.store, graph_iam.owners))
    return Wired(world, read_model)


@pytest.mark.asyncio
async def test_create_update_and_delete_are_projected_with_the_owner_workspace(wired):
    created = await wired.create("member", "ws-1", "Sales")

    row = await wired.read_model.catalog.get_graph(created.uri)
    assert row is not None and (row.label, row.owner_workspace_id) == ("Sales", "ws-1")
    assert row.created_at is not None

    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        await service.update_graph("ws-1", created.uri, "Sales EMEA", "Pipeline")
    row = await wired.read_model.catalog.get_graph(created.uri)
    assert row is not None and (row.label, row.description) == ("Sales EMEA", "Pipeline")

    admin = await wired.service("admin", "ws-1")
    with wired.world.acting("admin"):
        await admin.delete_graph("ws-1", created.uri)
    assert await wired.read_model.catalog.get_graph(created.uri) is None


@pytest.mark.asyncio
async def test_a_data_write_is_counted_and_indexed_in_the_background(wired):
    created = await wired.create("member", "ws-1", "Sales")
    await wired.person("member", "ws-1", created.uri, "Alice Martin")
    await wired.person("member", "ws-1", created.uri, "Bob Durand")
    await wired.settle()

    stats = (await wired.read_model.stats_store.read([created.uri]))[created.uri]
    assert stats.instances == 2
    assert stats.data["graph_uri"] == created.uri
    assert await wired.read_model.terms.graphs() == {created.uri}


@pytest.mark.asyncio
async def test_the_list_reads_the_read_model_once_built_and_stays_scoped(wired):
    mine = await wired.create("member", "ws-1", "Sales")
    theirs = await wired.create("member2", "ws-2", "Payroll")
    await wired.read_model.rebuild()
    assert (await wired.read_model.catalog.list_graphs(CatalogQuery())).total == 2

    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        packs = await service.list_graphs("ws-1")
    listed = {g.uri: g for pack in packs for g in pack.graphs}

    assert mine.uri in listed and theirs.uri not in listed
    assert listed[mine.uri].label == "Sales"
    assert listed[mine.uri].updated_at is not None


@pytest.mark.asyncio
async def test_the_list_carries_each_graphs_description_from_the_catalog_and_the_read_model(wired):
    created = await wired.create("member", "ws-1", "Sales")
    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        await service.update_graph("ws-1", created.uri, "Sales", "Orders and invoices")
    scope = await wired.world.view("member", "ws-1")
    from_catalog = GraphService(lambda: wired.world.store, access_scope=scope)
    await wired.read_model.rebuild()
    for reader in (from_catalog, await wired.service("member", "ws-1")):
        with wired.world.acting("member"):
            packs = await reader.list_graphs("ws-1")
        listed = {g.uri: g for pack in packs for g in pack.graphs}
        assert listed[created.uri].description == "Orders and invoices"


@pytest.mark.asyncio
async def test_the_overview_never_counts_while_the_page_waits(wired):
    created = await wired.create("member", "ws-1", "Sales")
    await wired.person("member", "ws-1", created.uri, "Alice Martin")
    wired.read_model.debouncer.cancel(f"graph:{created.uri}")

    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        first = await service.explorer_overview("ws-1", [])
    assert first["computed_at"] is None  # pending: counted behind the page
    assert first["read_model"] is True
    assert first["pending"] == [created.uri]

    await wired.settle()
    with wired.world.acting("member"):
        second = await service.explorer_overview("ws-1", [])
    assert second["computed_at"] is not None
    assert second["pending"] == []
    (metrics,) = second["graph_metrics"]
    assert metrics["computed_at"] == second["computed_at"]
    assert second["kpis"]["instances"] >= 1


@pytest.mark.asyncio
async def test_search_finds_only_what_the_caller_reads(wired):
    mine = await wired.create("member", "ws-1", "Sales")
    theirs = await wired.create("member2", "ws-2", "Payroll")
    await wired.person("member", "ws-1", mine.uri, "Alice Martin")
    await wired.person("member2", "ws-2", theirs.uri, "Alice Durand")
    await wired.settle()

    member = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        hits = await member.search_terms("ws-1", [], [], "alice", 30)
    assert hits is not None
    assert {h["label"] for h in hits if h["kind"] == "individual"} == {"Alice Martin"}
    assert {h["graph_uri"] for h in hits} == {mine.uri}

    other = await wired.service("member2", "ws-2")
    with wired.world.acting("member2"):
        hits = await other.search_terms("ws-2", [], [PERSON], "alice", 30)
    assert hits is not None
    assert [h["label"] for h in hits] == ["Alice Durand"]


@pytest.mark.asyncio
async def test_lists_individuals_a_to_z_by_page(wired):
    mine = await wired.create("member", "ws-1", "Sales")
    for name in ("Carol Petit", "alice Martin", "Bob Durand"):
        await wired.person("member", "ws-1", mine.uri, name)
    await wired.settle()

    member = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        first = await member.search_terms("ws-1", [], [], "", 2, kinds=["individual"])
        rest = await member.search_terms("ws-1", [], [], "", 2, kinds=["individual"], offset=2)
        nothing = await member.search_terms("ws-1", [], [], "", 2)
    assert [h["label"] for h in first or []] == ["alice Martin", "Bob Durand"]
    assert [h["label"] for h in rest or []] == ["Carol Petit"]
    assert all(h["kind"] == "individual" for h in (first or []) + (rest or []))
    # No text and no kind: no listing of every term.
    assert nothing == []


@pytest.mark.asyncio
async def test_several_graphs_page_their_individuals_from_the_index(wired):
    sales = await wired.create("member", "ws-1", "Sales")
    hr = await wired.create("member", "ws-1", "HR")
    for graph, name in (
        (sales.uri, "Carol Petit"),
        (hr.uri, "alice Martin"),
        (sales.uri, "Bob Durand"),
    ):
        await wired.person("member", "ws-1", graph, name)
    await wired.settle()

    member = await wired.service("member", "ws-1")
    with (
        wired.world.acting("member"),
        patch(
            "naas_abi.apps.nexus.apps.api.app.services.graph.explorer._instance_page_pairs",
            side_effect=AssertionError("the store pages nothing"),
        ),
    ):
        first = await member.explorer_instances("ws-1", [sales.uri, hr.uri], [], "", 0, 2)
        rest = await member.explorer_instances("ws-1", [sales.uri, hr.uri], [], "", 2, 2)
    assert [i["label"] for i in first["items"]] == ["alice Martin", "Bob Durand"]
    assert first["has_more"] is True
    assert [(i["label"], i["graph_uri"]) for i in rest["items"]] == [("Carol Petit", sales.uri)]
    assert rest["has_more"] is False


@pytest.mark.asyncio
async def test_search_says_when_a_graph_is_not_indexed_yet(wired):
    created = await wired.create("member", "ws-1", "Sales")
    wired.read_model.debouncer.cancel(f"graph:{created.uri}")

    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        assert await service.search_terms("ws-1", [], [], "alice", 30) is None


@pytest.mark.asyncio
async def test_the_knowledge_graph_page_never_lists_the_technical_graphs():
    from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
        GraphInfoData,
        GraphPackData,
    )

    service = GraphService.__new__(GraphService)

    async def list_graphs(_workspace_id: str) -> list[GraphPackData]:
        technical = ["http://ontology.naas.ai/graph/schema", "http://ontology.naas.ai/graph/nexus"]
        return [
            GraphPackData(
                role_label="unknown",
                graphs=[GraphInfoData(id=uri, uri=uri, label=uri) for uri in technical],
            ),
            GraphPackData(
                role_label="market",
                graphs=[
                    GraphInfoData(id="acme", uri="http://example.org/graph/acme", label="Acme")
                ],
            ),
        ]

    service.list_graphs = list_graphs  # type: ignore[method-assign]
    packs = await service._explorer_packs("ws-1")
    assert [(p.role_label, [g.label for g in p.graphs]) for p in packs] == [("market", ["Acme"])]


class Broken(GraphReadModelService):
    async def graph_written(self, iri: str) -> None:
        raise ConnectionError("read model down")

    async def graph_data_changed(self, iri: str) -> None:
        raise ConnectionError("read model down")


@pytest.mark.asyncio
async def test_a_broken_read_model_never_fails_a_write_and_the_rebuild_repairs_it(wired):
    healthy = wired.read_model
    broken = Broken(healthy.catalog, healthy.stats_store, healthy.terms)
    broken.bind_sources(healthy.graph_source)
    wired.read_model = broken

    created = await wired.create("member", "ws-1", "Sales")  # the write stands
    await wired.person("member", "ws-1", created.uri, "Alice Martin")
    assert await healthy.catalog.get_graph(created.uri) is None

    await healthy.rebuild()
    assert (await healthy.catalog.get_graph(created.uri)).label == "Sales"  # type: ignore[union-attr]
    assert (await healthy.stats_store.read([created.uri]))[created.uri].instances == 1


@pytest.mark.asyncio
async def test_the_catalog_reads_its_classes_labels_once_until_a_graph_changes(wired):
    from uuid import uuid4

    from naas_abi.apps.nexus.apps.api.app.services.graph import explorer

    # The classes are kept on disk: a graph of its own keeps an earlier run's out.
    created = await wired.create("member", "ws-1", f"Sales {uuid4().hex[:8]}")
    await wired.person("member", "ws-1", created.uri, "Alice Martin")
    await wired.settle()
    service = await wired.service("member", "ws-1")
    enrich = explorer._enrich_catalog_classes

    async def listed() -> dict:
        with wired.world.acting("member"):
            return await service.explorer_catalog("ws-1", [created.uri])

    with patch.object(explorer, "_enrich_catalog_classes", side_effect=enrich) as reads:
        first = await listed()
        second = await listed()
        assert reads.call_count == 1  # the second answer is the kept one
        assert second["classes"] == first["classes"]
        assert {c["uri"] for c in first["classes"]} >= {PERSON}
        # The graphs stay the caller's, read on every call.
        assert [g["uri"] for g in second["graphs"]] == [g["uri"] for g in first["graphs"]]

        await wired.person("member", "ws-1", created.uri, "Bob Durand")
        await wired.settle()
        await listed()
        assert reads.call_count == 2  # a write to the graph reads its classes again


@pytest.mark.asyncio
async def test_several_graphs_filtered_by_a_class_list_individuals_of_several_classes(wired):
    from rdflib import RDF, Graph, URIRef

    sales = await wired.create("member", "ws-1", "Sales")
    ops = await wired.create("member", "ws-1", "Ops")
    await wired.person("member", "ws-1", sales.uri, "Alice Martin")
    await wired.person("member", "ws-1", ops.uri, "Bob Durand")
    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        alice = (await service.explorer_instances("ws-1", [sales.uri], [PERSON], "", 0, 50))[
            "items"
        ][0]["uri"]
        # Alice is an Agent too: the index keeps one class of hers, "Agent" < "Person".
        extra = Graph()
        extra.add((URIRef(alice), RDF.type, URIRef("http://example.org/Agent")))
        wired.world.store.insert(extra, URIRef(sales.uri))
    await wired.read_model.graph_data_changed(sales.uri)
    await wired.settle()

    with wired.world.acting("member"):
        both = await service.explorer_instances("ws-1", [sales.uri, ops.uri], [PERSON], "", 0, 50)

    assert alice in {item["uri"] for item in both["items"]}
    assert len(both["items"]) == 2


@pytest.mark.asyncio
async def test_a_graph_is_recounted_by_hand_only_by_someone_who_reads_it(wired):
    from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import GraphAccessError

    mine = await wired.create("member", "ws-1", "Sales")
    theirs = await wired.create("member2", "ws-2", "Payroll")
    await wired.person("member", "ws-1", mine.uri, "Alice Martin")
    await wired.settle()

    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        counted = await service.explorer_recount("ws-1", mine.uri)
        with pytest.raises(GraphAccessError):
            await service.explorer_recount("ws-1", theirs.uri)

    assert counted["graph_uri"] == mine.uri
    assert counted["computed_at"] is not None and counted["triples"]


# -- an instance's page: save and remove ---------------------------------------------------


@pytest.mark.asyncio
async def test_saving_an_instance_removes_its_old_triples_and_inserts_the_new_in_its_graph(wired):
    from rdflib import RDF, RDFS, XSD, Graph, Literal, URIRef

    sales = await wired.create("member", "ws-1", "Sales")
    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        ada = (await service.create_individual("ws-1", sales.uri, "Ada", PERSON)).id
        typed = Graph()
        typed.add(
            (URIRef(ada), URIRef("http://example.org/age"), Literal("36", datatype=XSD.integer))
        )
        wired.world.store.insert(typed, URIRef(sales.uri))

        counts = await service.save_individual(
            "ws-1",
            sales.uri,
            ada,
            remove=[
                IndividualValue(str(RDFS.label), "Ada"),
                IndividualValue("http://example.org/age", "36"),
                IndividualValue(str(RDF.type), PERSON, "iri"),
            ],
            add=[
                IndividualValue(str(RDFS.label), "Ada Lovelace"),
                IndividualValue("http://example.org/age", "37"),
                IndividualValue(str(RDF.type), "http://example.org/Agent", "iri"),
            ],
        )
        triples = await service.individual_triples("ws-1", sales.uri, ada)

    assert counts == {"removed": 3, "added": 3}
    found = {(t.predicate, t.object) for t in triples}
    assert (str(RDFS.label), "Ada Lovelace") in found
    assert (str(RDFS.label), "Ada") not in found
    assert (str(RDF.type), "http://example.org/Agent") in found
    assert (str(RDF.type), PERSON) not in found
    ages = list(
        wired.world.store.query(
            f"SELECT ?o WHERE {{ GRAPH <{sales.uri}> {{ <{ada}> <http://example.org/age> ?o }} }}"
        )
    )
    assert [row.o for row in ages] == [Literal("37", datatype=XSD.integer)]  # its datatype kept


@pytest.mark.asyncio
async def test_saving_an_instance_edits_its_outgoing_and_incoming_relations(wired):
    sales = await wired.create("member", "ws-1", "Sales")
    knows = "http://example.org/knows"
    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        ada = (await service.create_individual("ws-1", sales.uri, "Ada", PERSON)).id
        bob = (await service.create_individual("ws-1", sales.uri, "Bob", PERSON)).id
        cy = (await service.create_individual("ws-1", sales.uri, "Cy", PERSON)).id
        await service.save_individual(
            "ws-1",
            sales.uri,
            ada,
            remove=[],
            add=[
                IndividualValue(knows, bob, "iri"),
                IndividualValue(knows, bob, "iri", "in"),
            ],
        )
        # Ada knows Cy instead of Bob; Cy, not Bob, knows Ada.
        counts = await service.save_individual(
            "ws-1",
            sales.uri,
            ada,
            remove=[
                IndividualValue(knows, bob, "iri"),
                IndividualValue(knows, bob, "iri", "in"),
            ],
            add=[
                IndividualValue(knows, cy, "iri"),
                IndividualValue(knows, cy, "iri", "in"),
            ],
        )
        triples = await service.individual_triples("ws-1", sales.uri, ada)
        # An incoming relation no longer there is a conflict; a literal one is refused.
        with pytest.raises(GraphConflictError):
            await service.save_individual(
                "ws-1", sales.uri, ada, remove=[IndividualValue(knows, bob, "iri", "in")], add=[]
            )
        with pytest.raises(ValueError):
            await service.save_individual(
                "ws-1",
                sales.uri,
                ada,
                remove=[],
                add=[IndividualValue(knows, "Bob", "literal", "in")],
            )

    assert counts == {"removed": 2, "added": 2}
    found = {(t.subject, t.predicate, t.object) for t in triples}
    assert (ada, knows, cy) in found and (cy, knows, ada) in found
    assert (ada, knows, bob) not in found and (bob, knows, ada) not in found


@pytest.mark.asyncio
async def test_saving_a_value_changed_elsewhere_since_is_refused(wired):
    from rdflib import RDFS

    sales = await wired.create("member", "ws-1", "Sales")
    service = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        ada = (await service.create_individual("ws-1", sales.uri, "Ada", PERSON)).id
        with pytest.raises(GraphConflictError):
            await service.save_individual(
                "ws-1",
                sales.uri,
                ada,
                remove=[IndividualValue(str(RDFS.label), "Not her label")],
                add=[IndividualValue(str(RDFS.label), "Ada L.")],
            )
        triples = await service.individual_triples("ws-1", sales.uri, ada)
    assert (str(RDFS.label), "Ada") in {(t.predicate, t.object) for t in triples}


@pytest.mark.asyncio
async def test_an_instance_is_removed_with_its_mentions_only_at_the_count_typed(wired):
    sales = await wired.create("member", "ws-1", "Sales")
    service = await wired.service("member", "ws-1")
    knows = "http://example.org/knows"
    with wired.world.acting("member"):
        ada = (await service.create_individual("ws-1", sales.uri, "Ada", PERSON)).id
        await service.create_individual(
            "ws-1", sales.uri, "Charles", PERSON, relations=[(knows, ada)]
        )
        triples = await service.individual_triples("ws-1", sales.uri, ada)
        # Hers (named individual, Person, label) and Charles's link to her.
        assert len(triples) == 4
        assert any(t.predicate == knows and t.object == ada for t in triples)

        with pytest.raises(GraphConflictError):
            await service.delete_individual("ws-1", sales.uri, ada, expected_triples=3)
        assert len(await service.individual_triples("ws-1", sales.uri, ada)) == 4

        await service.delete_individual("ws-1", sales.uri, ada, expected_triples=4)
        assert await service.individual_triples("ws-1", sales.uri, ada) == []


@pytest.mark.asyncio
async def test_a_viewer_cannot_save_an_instance(wired):
    from rdflib import RDFS

    sales = await wired.create("member", "ws-1", "Sales")
    member = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        ada = (await member.create_individual("ws-1", sales.uri, "Ada", PERSON)).id
    viewer = await wired.service("viewer", "ws-1")
    with wired.world.acting("viewer"), pytest.raises(GraphAccessError):
        await viewer.save_individual(
            "ws-1", sales.uri, ada, remove=[], add=[IndividualValue(str(RDFS.label), "x")]
        )


@pytest.mark.asyncio
async def test_an_instance_shows_only_the_storage_paths_it_holds(wired):
    sales = await wired.create("member", "ws-1", "Sales")
    service = await wired.service("member", "ws-1")
    logo_path = "http://example.org/logo_path"
    with wired.world.acting("member"):
        ada = (
            await service.create_individual(
                "ws-1", sales.uri, "Ada", PERSON, properties={logo_path: "naas_abi/logos/ada.png"}
            )
        ).id
        assert await service.individual_holds_path("ws-1", sales.uri, ada, "naas_abi/logos/ada.png")
        # Another path, or her label (not a path property), is no file of hers.
        assert not await service.individual_holds_path(
            "ws-1", sales.uri, ada, "naas_abi/secret.png"
        )
        assert not await service.individual_holds_path("ws-1", sales.uri, ada, "Ada")
    outsider = await wired.service("member2", "ws-2")
    with wired.world.acting("member2"), pytest.raises(GraphAccessError):
        await outsider.individual_holds_path("ws-2", sales.uri, ada, "naas_abi/logos/ada.png")


def test_a_logo_url_is_given_as_a_browser_loads_it(monkeypatch):
    """A workspace's module asset is served by the API's /modules/, an upload by the API
    host; any other URL is shown as it is."""
    from naas_abi.apps.nexus.apps.api.app.services.graph import service as graph_service
    from naas_abi.apps.nexus.apps.api.app.utils import public_urls

    monkeypatch.setattr(public_urls, "public_api_host", lambda: "https://api.example.org")
    assert graph_service._logo_src(None) is None
    assert graph_service._logo_src("/uploads/object-images/a.png") == (
        "https://api.example.org/uploads/object-images/a.png"
    )
    assert graph_service._logo_src("src/external/acme/assets/public/acme.png") == (
        "https://api.example.org/modules/external/acme/assets/public/acme.png"
    )
    assert graph_service._logo_src("/api/workspaces/ws-1/logo") == "/api/workspaces/ws-1/logo"
    assert graph_service._logo_src("https://example.org/a.png") == "https://example.org/a.png"


@pytest.mark.asyncio
async def test_a_graph_holds_one_logo_a_url_or_a_path_set_only_by_its_writers(wired):
    sales = await wired.create("member", "ws-1", "Sales")
    member = await wired.service("member", "ws-1")
    with wired.world.acting("member"):
        assert await member.graph_logo("ws-1", sales.uri) == {
            "logo": None,
            "logo_path": None,
            "logo_src": None,
        }
        await member.set_graph_logo("ws-1", sales.uri, "url", "https://example.org/sales.png")
        assert (await member.graph_logo("ws-1", sales.uri))[
            "logo"
        ] == "https://example.org/sales.png"
        # A path replaces the URL: a graph has one logo.
        await member.set_graph_logo("ws-1", sales.uri, "path", "naas_abi/logos/sales.png")
        assert await member.graph_logo("ws-1", sales.uri) == {
            "logo": None,
            "logo_path": "naas_abi/logos/sales.png",
            "logo_src": None,
        }
        assert await member.graph_holds_logo_path("ws-1", sales.uri, "naas_abi/logos/sales.png")
        assert not await member.graph_holds_logo_path("ws-1", sales.uri, "naas_abi/secret.png")
        # The graphs' list (their gallery) carries each graph's logo.
        listed = await member.explorer_overview("ws-1", [])
        shown = {g["uri"]: g for g in listed["graph_metrics"]}
        assert shown[sales.uri]["logo_path"] == "naas_abi/logos/sales.png"
        assert shown[sales.uri]["logo"] is None
        with pytest.raises(ValueError):
            await member.set_graph_logo("ws-1", sales.uri, "path", "../etc/passwd.png")
        await member.set_graph_logo("ws-1", sales.uri, None, "")
        assert await member.graph_logo("ws-1", sales.uri) == {
            "logo": None,
            "logo_path": None,
            "logo_src": None,
        }
    viewer = await wired.service("viewer", "ws-1")
    with wired.world.acting("viewer"), pytest.raises(GraphAccessError):
        await viewer.set_graph_logo("ws-1", sales.uri, "url", "https://example.org/x.png")


@pytest.mark.asyncio
async def test_a_catalog_whose_hierarchy_was_not_read_is_not_kept(wired):
    """A store that timed out once left the classes without a bucket for an hour."""
    from uuid import uuid4

    from naas_abi.apps.nexus.apps.api.app.services.graph import explorer

    created = await wired.create("member", "ws-1", f"Sales {uuid4().hex[:8]}")
    await wired.person("member", "ws-1", created.uri, "Alice Martin")
    await wired.settle()
    service = await wired.service("member", "ws-1")
    read = explorer.rows

    def failing(store, query):
        if "?child ?kind ?parent" in query:
            raise TimeoutError("the store is busy")
        return read(store, query)

    async def listed() -> dict:
        with wired.world.acting("member"):
            return await service.explorer_catalog("ws-1", [created.uri])

    with patch.object(explorer, "rows", side_effect=failing):
        assert {c["uri"] for c in (await listed())["classes"]} >= {PERSON}
    enrich = explorer._enrich_catalog_classes
    with patch.object(explorer, "_enrich_catalog_classes", side_effect=enrich) as reads:
        await listed()
        await listed()
    assert reads.call_count == 1
