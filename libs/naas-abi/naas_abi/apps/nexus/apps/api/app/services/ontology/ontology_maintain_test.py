"""Maintaining a workspace's ontologies (#2199): an imported file saved whole (blank nodes
too) at the IRI it declares and given to its workspace; terms changed or deleted, the
ontology renamed or deleted, by its workspace's writers only, each change touching what
it names and nothing else.

The world of ``ontology_create_test`` (``conftest``): a real IAM, the real kernel triple store (embedded
Oxigraph), the real ontology service and offers. ``member`` writes in ``ws-1``,
``viewer`` reads it, ``member2`` is in ``ws-2``, ``other`` in ``ws-9`` (another
organization)."""

from __future__ import annotations

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import client
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.ontology import service as ontology_service
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__FastAPI as http,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_graphs_triple_store import (  # noqa: E501
    SKOLEM_BASE,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyImportError,
    OntologyNameTakenError,
    OntologyParseError,
    OntologyQueryError,
    OntologyReadOnlyError,
    OntologyTermNotFoundError,
    OntologyTooLargeError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_create_test import (
    NS,
    World,
    _url,
    _user,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.sharing import (
    restore_lost_ontologies,
    share_new_ontology,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import AccessTarget
from naas_abi_core.engine.call_context import as_service_account
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS

ZOO = "https://example.org/zoo"
EX = "https://example.org/zoo/"
PREFIXES = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix ex: <https://example.org/zoo/> .
"""
HEADER = """<https://example.org/zoo> a owl:Ontology ;
    dcterms:title "Zoo" ;
    dcterms:description "Animals and keepers" ;
    owl:imports <http://purl.obolibrary.org/obo/bfo.owl> .
"""
CAT = """ex:Cat a owl:Class ; rdfs:label "Cat"@en , "Chat"@fr ; rdfs:subClassOf ex:Animal ;
    rdfs:subClassOf [ a owl:Restriction ; owl:onProperty ex:eats ; owl:someValuesFrom ex:Food ] .
"""
KEEPER = """ex:Keeper a owl:Class ; rdfs:label "Keeper" .
"""
FEEDS = """ex:feeds a owl:ObjectProperty ; rdfs:label "feeds" ; rdfs:domain ex:Keeper ;
    rdfs:range [ a owl:Class ; owl:unionOf ( ex:Animal ex:Food ) ] .
"""
REST = """ex:Animal a owl:Class ; rdfs:label "Animal"@en , "Animal"@fr ;
    skos:definition "A living being."@en .
ex:Food a owl:Class ; rdfs:label "Food" .
ex:eats a owl:ObjectProperty ; rdfs:label "eats" ; rdfs:domain ex:Animal ; rdfs:range ex:Food .
ex:tom a owl:NamedIndividual , ex:Cat ; rdfs:label "Tom" .
[] a owl:Axiom ; owl:annotatedSource ex:Cat ; owl:annotatedProperty rdfs:subClassOf ;
   owl:annotatedTarget ex:Animal ; rdfs:comment "Since always" .
"""
SOURCE = PREFIXES + HEADER + CAT + KEEPER + FEEDS + REST
RDF_XML = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
         xmlns:owl="http://www.w3.org/2002/07/owl#">
  <owl:Ontology rdf:about="https://example.org/people"><rdfs:label>People</rdfs:label></owl:Ontology>
  <owl:Class rdf:about="https://example.org/people/Person">
    <rdfs:subClassOf>
      <owl:Restriction>
        <owl:onProperty rdf:resource="https://example.org/people/knows"/>
        <owl:someValuesFrom rdf:resource="https://example.org/people/Person"/>
      </owl:Restriction>
    </rdfs:subClassOf>
  </owl:Class>
  <owl:ObjectProperty rdf:about="https://example.org/people/knows"/>
</rdf:RDF>
"""


def ex(name: str) -> URIRef:
    return URIRef(EX + name)


def parsed(text: str) -> Graph:
    return Graph().parse(data=text, format="turtle")


async def imported(world: World, user: str = "member", workspace: str = "ws-1", **kw):
    """What the import route does: import, then give it to the workspace."""
    made = await world.service.import_ontology(
        namespace=NS,
        workspace_id=workspace,
        user_id=user,
        content=kw.get("text", SOURCE).encode("utf-8"),
        filename=kw.get("filename", "zoo.ttl"),
    )
    await share_new_ontology(_user(user), workspace, made.entry.iri, [])
    return made


async def editable(world: World, iri: str = ZOO, workspace: str = "ws-1"):
    return await world.service.editable_ontology(iri, workspace)


# -- import ---------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_import_keeps_every_triple_and_is_listed_for_the_workspace(world):
    made = await imported(world)
    entry = made.entry
    assert (entry.iri, entry.name, entry.label) == (ZOO, "zoo", "Zoo")
    assert entry.description == "Animals and keepers"
    assert entry.source_file == "zoo.ttl"
    assert (made.classes, made.properties) == (4, 2)
    # Restrictions, unions, lists, axiom annotations, imports, individuals: all kept.
    assert isomorphic(world.graph(ZOO), parsed(SOURCE))
    assert made.triples == len(parsed(SOURCE))
    # Given to its workspace, listed there with its source; nowhere else.
    assert ZOO in world.offer("ws-1").ontologies
    refs = await world.refs("member", "ws-1")
    assert ZOO in refs
    items = {i.path: i for i in await world.service.list_ontology_files(catalog_refs=refs)}
    assert (items[ZOO].source, items[ZOO].workspace_id, items[ZOO].name) == (
        "workspace",
        "ws-1",
        "Zoo",
    )
    assert ZOO not in await world.refs("member2", "ws-2")
    # The download is the same graph.
    export = await world.service.export_ontology(ZOO)
    assert export.filename == "zoo.ttl"
    assert isomorphic(parsed(export.content.decode("utf-8")), parsed(SOURCE))


@pytest.mark.asyncio
async def test_blank_nodes_are_stored_as_skolem_iris_every_store_keeps(world):
    """The Oxigraph and Jena adapters drop blank nodes: none reaches the store."""
    await imported(world)
    with as_service_account("api"):
        blank = world.store.query(
            f"ASK {{ GRAPH <{ZOO}> {{ ?s ?p ?o FILTER(isBlank(?s) || isBlank(?o)) }} }}"
        )
        skolem = world.store.query(
            f"ASK {{ GRAPH <{ZOO}> {{ ?s ?p ?o FILTER(STRSTARTS(STR(?s), '{SKOLEM_BASE}')) }} }}"
        )
    assert not blank.askAnswer
    assert skolem.askAnswer
    # Read back, they are blank nodes again.
    assert any(isinstance(s, BNode) for s in world.graph(ZOO).subjects())


@pytest.mark.asyncio
async def test_an_rdf_xml_file_and_an_owl_file_in_turtle_are_imported(world):
    made = await imported(world, text=RDF_XML, filename="people.owl")
    assert (made.entry.iri, made.entry.label) == ("https://example.org/people", "People")
    assert isomorphic(world.graph(made.entry.iri), Graph().parse(data=RDF_XML, format="xml"))
    turtle = PREFIXES + "<https://example.org/owlish> a owl:Ontology .\n"
    made = await imported(world, text=turtle, filename="owlish.owl")
    assert made.entry.label == "owlish"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "filename", "error"),
    [
        (SOURCE, "zoo.txt", OntologyImportError),
        ("   ", "zoo.ttl", OntologyParseError),
        ("<not turtle", "zoo.ttl", OntologyParseError),
        (PREFIXES + KEEPER, "zoo.ttl", OntologyImportError),  # no owl:Ontology
        (PREFIXES + HEADER + "<https://e.org/b> a owl:Ontology .", "zoo.ttl", OntologyImportError),
        (PREFIXES + "[] a owl:Ontology .", "zoo.ttl", OntologyImportError),
        (PREFIXES + "<urn:x:zoo> a owl:Ontology .", "zoo.ttl", OntologyImportError),
        (PREFIXES + f"<{NS}graph/zoo> a owl:Ontology .", "zoo.ttl", OntologyImportError),
    ],
)
async def test_a_file_that_cannot_be_imported_is_refused_and_nothing_is_saved(
    world, text, filename, error
):
    with pytest.raises(error):
        await imported(world, text=text, filename=filename)
    assert world.service._registry.list() == []
    assert not world.service._graphs.has_content(ZOO)


@pytest.mark.asyncio
async def test_a_file_past_the_size_limit_is_refused(world, monkeypatch):
    monkeypatch.setattr(ontology_service, "ONTOLOGY_IMPORT_MAX_BYTES", 100)
    with pytest.raises(OntologyTooLargeError):
        await imported(world)
    assert world.service._registry.list() == []


@pytest.mark.asyncio
async def test_an_iri_taken_is_a_conflict_and_nothing_is_overwritten(world):
    await imported(world)
    before = world.graph(ZOO)
    with pytest.raises(OntologyNameTakenError):
        await imported(world, text=PREFIXES + HEADER, user="other", workspace="ws-9")
    assert isomorphic(world.graph(ZOO), before)
    created = await world.create("member", "ws-1", "Sales")
    for iri in (created.iri, f"{NS}Reports"):  # a created ontology's, a module's
        with pytest.raises(OntologyNameTakenError):
            await imported(world, text=PREFIXES + f"<{iri}> a owl:Ontology .")
    assert {e.iri for e in world.service._registry.list()} == {ZOO, created.iri}


# -- terms ----------------------------------------------------------------------------------------


def changes(before: Graph, after: Graph) -> tuple[set, set]:
    """What went and what came, blank nodes as they are (an edit keeps them)."""
    return set(before - after), set(after - before)


@pytest.mark.asyncio
async def test_a_term_is_corrected_and_nothing_else_changes(world):
    await imported(world)
    target = await editable(world)
    before = world.graph(ZOO)
    item, changed = await world.service.update_term(
        target,
        str(ex("Cat")),
        label="House cat",
        definition="A small domestic feline.",
        parents=[str(ex("Animal")), str(ex("Keeper"))],
    )
    assert changed
    assert (item.name, item.description) == ("House cat", "A small domestic feline.")
    gone, came = changes(before, world.graph(ZOO))
    assert gone == {(ex("Cat"), RDFS.label, Literal("Cat", lang="en"))}
    assert came == {
        (ex("Cat"), RDFS.label, Literal("House cat", lang="en")),
        (ex("Cat"), SKOS.definition, Literal("A small domestic feline.")),
        (ex("Cat"), RDFS.subClassOf, ex("Keeper")),
    }
    # The French label and the restriction superclass stay; the header is the author's.
    graph = world.graph(ZOO)
    assert (ex("Cat"), RDFS.label, Literal("Chat", lang="fr")) in graph
    assert graph.value(URIRef(ZOO), DCTERMS.modified) is None
    assert world.service._registry.get(ZOO).updated is not None
    # The same values again change nothing.
    _item, again = await world.service.update_term(target, str(ex("Cat")), label="House cat")
    assert not again


@pytest.mark.asyncio
async def test_a_property_domain_and_range_are_its_named_values(world):
    await imported(world)
    target = await editable(world)
    before = world.graph(ZOO)
    await world.service.update_term(
        target, str(ex("feeds")), domain=[str(ex("Animal"))], range_=[str(ex("Food"))]
    )
    gone, came = changes(before, world.graph(ZOO))
    assert gone == {(ex("feeds"), RDFS.domain, ex("Keeper"))}
    # The union stays beside the named range.
    assert came == {
        (ex("feeds"), RDFS.domain, ex("Animal")),
        (ex("feeds"), RDFS.range, ex("Food")),
    }
    _item, changed = await world.service.update_term(target, str(ex("eats")), definition="")
    assert not changed  # no definition to remove


@pytest.mark.asyncio
async def test_a_term_change_that_cannot_be_made_is_refused(world):
    await imported(world)
    target = await editable(world)
    before = world.graph(ZOO)
    with pytest.raises(OntologyTermNotFoundError):
        await world.service.update_term(target, f"{EX}Nope", label="Nope")
    with pytest.raises(OntologyTermNotFoundError):  # the header is not a term
        await world.service.update_term(target, ZOO, label="Zoo")
    for change in (
        {"label": "  "},
        {"domain": [str(ex("Food"))]},  # a class has none
        {"parents": [str(ex("Cat"))]},  # itself
        {"parents": ["not an iri"]},
    ):
        with pytest.raises(OntologyQueryError):
            await world.service.update_term(target, str(ex("Cat")), **change)
    with pytest.raises(OntologyQueryError):
        await world.service.update_term(target, str(ex("tom")), parents=[str(ex("Food"))])
    assert isomorphic(world.graph(ZOO), before)


@pytest.mark.asyncio
async def test_deleting_a_term_removes_every_axiom_naming_it_and_lists_them_first(world):
    await imported(world)
    target = await editable(world)
    references = await world.service.term_references(target, str(ex("Food")))
    assert [(r.iri, r.label, r.type) for r in references] == [
        (str(ex("Cat")), "Cat", "entity"),  # its restriction
        (str(ex("eats")), "eats", "relationship"),  # its range
        (str(ex("feeds")), "feeds", "relationship"),  # the union of its range
    ]
    assert world.service._graphs.has_content(ZOO)
    deleted = await world.service.delete_term(target, str(ex("Food")))
    assert [r.iri for r in deleted] == [r.iri for r in references]
    expected = (
        PREFIXES
        + HEADER
        + 'ex:Cat a owl:Class ; rdfs:label "Cat"@en , "Chat"@fr ; rdfs:subClassOf ex:Animal .\n'
        + KEEPER
        + 'ex:feeds a owl:ObjectProperty ; rdfs:label "feeds" ; rdfs:domain ex:Keeper .\n'
        + REST.replace('ex:Food a owl:Class ; rdfs:label "Food" .\n', "").replace(
            "; rdfs:range ex:Food .", "."
        )
    )
    assert isomorphic(world.graph(ZOO), parsed(expected))
    with pytest.raises(OntologyTermNotFoundError):
        await world.service.delete_term(target, str(ex("Food")))


@pytest.mark.asyncio
async def test_a_term_corrected_and_another_deleted_export_with_nothing_else(world):
    """The epic's: the exported file shows both changes and nothing else."""
    await imported(world)
    target = await editable(world)
    await world.service.update_term(target, str(ex("Cat")), label="House cat")
    await world.service.delete_term(target, str(ex("Keeper")))
    expected = (
        PREFIXES
        + HEADER
        + CAT.replace('"Cat"@en', '"House cat"@en')
        + FEEDS.replace("rdfs:domain ex:Keeper ;", "")
        + REST
    )
    export = await world.service.export_ontology(ZOO)
    assert isomorphic(parsed(export.content.decode("utf-8")), parsed(expected))


@pytest.mark.asyncio
async def test_deleting_a_class_takes_its_axiom_annotations_and_individuals_types(world):
    await imported(world)
    target = await editable(world)
    references = await world.service.delete_term(target, str(ex("Cat")))
    assert [r.iri for r in references] == [str(ex("tom"))]
    graph = world.graph(ZOO)
    assert not any(ex("Cat") in triple for triple in graph)
    assert not list(graph.subjects(RDF.type, OWL.Axiom))
    assert not list(graph.subjects(RDF.type, OWL.Restriction))
    assert (ex("tom"), RDF.type, OWL.NamedIndividual) in graph


# -- the ontology ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_imported_ontology_is_renamed_in_its_title_and_its_entry(world):
    await imported(world)
    target = await editable(world)
    before = world.graph(ZOO)
    updated, changed = await world.service.update_ontology(target, label="City zoo", description="")
    assert changed and (updated.label, updated.description) == ("City zoo", None)
    gone, came = changes(before, world.graph(ZOO))
    assert gone == {
        (URIRef(ZOO), DCTERMS.title, Literal("Zoo")),
        (URIRef(ZOO), DCTERMS.description, Literal("Animals and keepers")),
    }
    assert came == {(URIRef(ZOO), DCTERMS.title, Literal("City zoo"))}
    entry = world.service._registry.get(ZOO)
    assert (entry.label, entry.description, entry.name) == ("City zoo", None, "zoo")
    _same, again = await world.service.update_ontology(entry, label="City zoo")
    assert not again


@pytest.mark.asyncio
async def test_an_ontology_made_before_keeps_its_content_and_its_header_says_when(world):
    made = await world.create("member", "ws-1", "Sales", description="Pipeline")
    target = await editable(world, made.iri)
    deal = await world.service.add_class(target, "Deal", None, None)
    before = world.graph(made.iri)
    assert target.source_file is None
    updated, _changed = await world.service.update_ontology(target, label="Sales pipeline")
    await world.service.update_term(updated, deal.id, label="Deal in progress")
    graph = world.graph(made.iri)
    subject = URIRef(made.iri)
    assert graph.value(subject, RDFS.label) == Literal("Sales pipeline")
    assert graph.value(URIRef(deal.id), RDFS.label) == Literal("Deal in progress")
    assert len(list(graph.objects(subject, DCTERMS.modified))) == 1
    kept = {t for t in before if t[1] not in (RDFS.label, DCTERMS.modified)}
    assert kept <= set(graph)


@pytest.mark.asyncio
async def test_module_ontologies_and_ontologies_given_to_read_stay_read_only(world):
    await imported(world)
    await MEMBERSHIPS.grant("member", "admin", world.nexus.containers["ws-2"])
    await world.offers.give_ontology(_user("member"), "ws-2", ZOO)
    for path, workspace in ((world.module, "ws-1"), (ZOO, "ws-2")):
        with pytest.raises(OntologyReadOnlyError):
            await world.service.editable_ontology(path, workspace)


# -- the routes -----------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def routes(app, monkeypatch):
    """The ontology routes, with the activity they record."""
    recorded: list[tuple[str, str, str, str]] = []

    async def record(workspace_id, action, resource_type, resource_id, *_args, **_kw):
        recorded.append((workspace_id, action, resource_type, resource_id))

    monkeypatch.setattr(http, "record_activity", record)
    app.state.recorded = recorded
    return app


def _upload(text: str = SOURCE, filename: str = "zoo.ttl") -> dict:
    return {"file": (filename, text.encode("utf-8"), "text/turtle")}


@pytest.mark.asyncio
async def test_the_import_route_saves_gives_and_refuses(world, routes, monkeypatch):
    async with client(routes, "member") as http_client:
        limits = await http_client.get(_url("/import/limits"))
        assert limits.json() == {
            "formats": [".ttl", ".owl", ".rdf", ".nt", ".n3", ".jsonld"],
            "max_bytes": 10_000_000,
        }
        made = await http_client.post(_url("/import"), files=_upload())
        assert made.status_code == 200, made.text
        body = made.json()
        assert (body["iri"], body["label"], body["source_file"]) == (ZOO, "Zoo", "zoo.ttl")
        assert (body["classes"], body["properties"], body["path"]) == (4, 2, ZOO)
        again = await http_client.post(_url("/import"), files=_upload())
        assert again.status_code == 409
        broken = await http_client.post(_url("/import"), files=_upload("<nope", "b.ttl"))
        assert broken.status_code == 400
        assert "b.ttl could not be read as Turtle" in broken.json()["detail"]
        wrong = await http_client.post(_url("/import"), files=_upload(filename="zoo.pdf"))
        assert wrong.status_code == 400
        monkeypatch.setattr(ontology_service, "ONTOLOGY_IMPORT_MAX_BYTES", 10)
        large = await http_client.post(_url("/import"), files=_upload(filename="big.ttl"))
        assert large.status_code == 413
        AUTHZ.forget_offers()
        listed = (await http_client.get(_url("/ontologies"))).json()["items"]
    found = {item["path"]: item for item in listed}
    assert found[ZOO]["editable"] is True and found[ZOO]["source"] == "workspace"
    assert routes.state.recorded == [("ws-1", "created", "ontology", ZOO)]
    async with client(routes, "viewer") as http_client:
        refused = await http_client.post(
            _url("/import"), files=_upload(PREFIXES + "<https://e.org/v> a owl:Ontology .")
        )
        assert refused.status_code == 403
    assert {e.iri for e in world.service._registry.list()} == {ZOO}


@pytest.mark.asyncio
async def test_the_term_routes_change_list_and_delete(world, routes):
    await imported(world)
    AUTHZ.forget_offers()
    cat, food = str(ex("Cat")), str(ex("Food"))
    async with client(routes, "member") as http_client:
        changed = await http_client.patch(
            _url("/terms"), json={"ontology": ZOO, "iri": cat, "label": "House cat"}
        )
        assert changed.status_code == 200, changed.text
        assert (changed.json()["name"], changed.json()["changed"]) == ("House cat", True)
        same = await http_client.patch(
            _url("/terms"), json={"ontology": ZOO, "iri": cat, "label": "House cat"}
        )
        assert same.json()["changed"] is False
        bad = await http_client.patch(
            _url("/terms"), json={"ontology": ZOO, "iri": cat, "domain": [food]}
        )
        assert bad.status_code == 400
        references = await http_client.get(_url("/terms/references", ontology=ZOO, iri=food))
        assert references.status_code == 200, references.text
        assert [r["iri"] for r in references.json()["items"]] == [
            cat,
            str(ex("eats")),
            str(ex("feeds")),
        ]
        deleted = await http_client.delete(_url("/terms", ontology=ZOO, iri=food))
        assert deleted.status_code == 200, deleted.text
        assert len(deleted.json()["references"]) == 3
        unknown = await http_client.delete(_url("/terms", ontology=ZOO, iri=food))
        assert unknown.status_code == 404
        # The old delete that answered success for any id is gone.
        assert (
            await http_client.delete("/api/ontology/anything?workspace_id=ws-1")
        ).status_code in (
            404,
            405,
        )
    # Activity only for what changed.
    assert routes.state.recorded == [
        ("ws-1", "updated", "ontology", cat),
        ("ws-1", "deleted", "ontology", food),
    ]


@pytest.mark.asyncio
async def test_the_ontology_routes_rename_and_delete_with_the_access_given(world, routes):
    await imported(world)
    await MEMBERSHIPS.grant("member", "admin", world.nexus.containers["ws-2"])
    await world.offers.give_ontology(_user("member"), "ws-2", ZOO)
    await world.offers.share_ontology_with_organization(_user("oadmin"), "org-1", ZOO)
    AUTHZ.forget_offers()
    async with client(routes, "member") as http_client:
        renamed = await http_client.patch(
            _url("/ontologies", ontology=ZOO), json={"label": "City zoo"}
        )
        assert renamed.status_code == 200, renamed.text
        assert (renamed.json()["label"], renamed.json()["changed"]) == ("City zoo", True)
        module = await http_client.patch(
            _url("/ontologies", ontology=world.module), json={"label": "Mine"}
        )
        assert module.status_code == 409
        gone = await http_client.delete(_url("/ontologies", ontology=ZOO))
        assert gone.status_code == 200, gone.text
        again = await http_client.delete(_url("/ontologies", ontology=ZOO))
        assert again.status_code == 404
    assert world.service._registry.get(ZOO) is None
    assert not world.service._graphs.has_content(ZOO)
    for workspace in ("ws-1", "ws-2"):
        offer = world.offer(workspace)
        assert ZOO not in offer.ontologies and ZOO not in offer.ontologies_org, workspace
    assert ZOO not in await world.refs("member2", "ws-2")
    assert routes.state.recorded == [
        ("ws-1", "updated", "ontology", ZOO),
        ("ws-1", "deleted", "ontology", ZOO),
    ]


@pytest.mark.asyncio
async def test_every_new_route_refuses_who_may_not_change_the_ontology(world, routes):
    await imported(world)
    await MEMBERSHIPS.grant("member", "admin", world.nexus.containers["ws-2"])
    await world.offers.give_ontology(_user("member"), "ws-2", ZOO)
    AUTHZ.forget_offers()
    cat = str(ex("Cat"))

    def calls(workspace: str):
        return (
            ("patch", _url("/terms", workspace), {"ontology": ZOO, "iri": cat, "label": "X"}),
            ("delete", _url("/terms", workspace, ontology=ZOO, iri=cat), None),
            ("get", _url("/terms/references", workspace, ontology=ZOO, iri=cat), None),
            ("patch", _url("/ontologies", workspace, ontology=ZOO), {"label": "X"}),
            ("delete", _url("/ontologies", workspace, ontology=ZOO), None),
        )

    async def answers(user: str, workspace: str) -> list[int]:
        found = []
        async with client(routes, user) as http_client:
            for method, url, body in calls(workspace):
                kwargs = {"json": body} if body is not None else {}
                response = await http_client.request(method.upper(), url, **kwargs)
                found.append(response.status_code)
        return found

    # A reader of the workspace that made it: the writes are denied by IAM.
    viewer = await answers("viewer", "ws-1")
    assert viewer[0:2] + viewer[3:] == [403, 403, 403, 403]
    # A workspace given it to read: read-only there.
    assert await answers("member2", "ws-2") == [409, 409, 409, 409, 409]
    # A workspace that does not read it: not found there.
    assert await answers("other", "ws-9") == [404, 404, 404, 404, 404]
    assert isomorphic(world.graph(ZOO), parsed(SOURCE))
    assert world.service._registry.get(ZOO) is not None
    assert routes.state.recorded == []


@pytest.mark.asyncio
async def test_an_org_wide_created_ontology_is_withdrawn_from_every_workspace(world, routes):
    made = await world.create("oadmin", "ws-1", "OrgWide", AccessTarget("organization", "org-1"))
    AUTHZ.forget_offers()
    assert made.iri in await world.refs("member2", "ws-2")
    async with client(routes, "member") as http_client:
        gone = await http_client.delete(_url("/ontologies", ontology=made.iri))
        assert gone.status_code == 200, gone.text
    for workspace in ("ws-1", "ws-2"):
        assert made.iri not in world.offer(workspace).ontologies_org
    assert made.iri not in await world.refs("member2", "ws-2")


@pytest.mark.asyncio
async def test_a_punned_class_is_changed_as_a_class(world):
    """A class that is also an individual (OWL 2 punning) takes parents as a class."""
    text = SOURCE + "ex:Food a owl:NamedIndividual .\n"
    await imported(world, text=text)
    target = await editable(world)
    _item, changed = await world.service.update_term(
        target, str(ex("Food")), parents=[str(ex("Animal"))]
    )
    assert changed
    assert (ex("Food"), RDFS.subClassOf, ex("Animal")) in world.graph(ZOO)


# -- ontologies a platform rebuild took out of the catalog (before #2199) ------------------------


def _lose_entry(world: World, iri: str) -> None:
    """What the platform rebuild did: the registry entry gone, the content kept."""
    world.service._registry.remove(iri)


@pytest.mark.asyncio
async def test_a_lost_ontology_comes_back_to_the_workspace_that_made_it(world):
    """Alice's case: made in ws-1, given to ws-2 to read, then its entry lost. ws-1 and
    ws-2 both give it; its creator is a member of ws-1 only."""
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    made = await world.create("member", "ws-1", "Sales", description="Pipeline")
    target = await editable(world, made.iri)
    await world.service.add_class(target, "Deal", None, None)
    await world.offers.give_ontology(_user("admin"), "ws-2", made.iri)
    before = world.graph(made.iri)
    _lose_entry(world, made.iri)
    assert [e.iri for e in await world.service.lost_ontologies()] == [made.iri]

    restored = await restore_lost_ontologies(world.service, offers=world.offers)
    assert restored == [made.iri]
    entry = world.service._registry.get(made.iri)
    assert (entry.workspace_id, entry.label, entry.description, entry.creator) == (
        "ws-1",
        "Sales",
        "Pipeline",
        "member",
    )
    assert entry.updated is not None
    assert isomorphic(world.graph(made.iri), before)
    assert (await world.service.editable_ontology(made.iri, "ws-1")).iri == made.iri
    AUTHZ.forget_offers()
    assert made.iri in await world.refs("member2", "ws-2")
    # Nothing left to restore: a second start does nothing.
    assert await restore_lost_ontologies(world.service, offers=world.offers) == []


@pytest.mark.asyncio
async def test_a_lost_ontology_whose_workspace_is_unclear_is_left_out(world):
    """Its creator is a member of both workspaces that give it: no guess."""
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    made = await world.create("admin", "ws-1", "Shared", AccessTarget("workspace", "ws-2"))
    _lose_entry(world, made.iri)
    assert await restore_lost_ontologies(world.service, offers=world.offers) == []
    assert world.service._registry.get(made.iri) is None


@pytest.mark.asyncio
async def test_an_imported_ontology_is_never_taken_for_a_lost_one(world):
    """Its header is its author's, not Nexus's: only ontologies made in Nexus are found."""
    await imported(world)
    created = await world.create("member", "ws-1", "Sales")
    _lose_entry(world, ZOO)
    assert [e.iri for e in await world.service.lost_ontologies()] == []
    assert created.iri not in [e.iri for e in await world.service.lost_ontologies()]
