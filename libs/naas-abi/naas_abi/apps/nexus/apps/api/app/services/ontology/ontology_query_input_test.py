"""Ontology routes keep request values as data.

``class_iris`` reach SPARQL only as validated IRIs, and an imported ontology
is parsed by rdflib in a worker, off the event loop, in time linear in its size.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from naas_abi.apps.nexus.apps.api.app.services.ontology import service as ontology_service
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyImportError,
    OntologyParseError,
    OntologyQueryError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import OntologyService
from rdflib import Literal, URIRef
from rdflib.namespace import OWL, RDF, SKOS

TTL = b"""
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix dc: <http://purl.org/dc/elements/1.1/> .
@prefix ex: <http://example.com/onto/> .

<http://example.com/onto> dc:title "Example ontology" .
ex:Person a owl:Class ;
    rdfs:label "Person" ;
    skos:definition "A human being." ;
    skos:example "Ada" .
ex:Thing a owl:Class .
ex:knows a owl:ObjectProperty ;
    rdfs:label "knows" ;
    skos:definition "Is acquainted with." .
""".decode()


@pytest.mark.parametrize(
    "value",
    [
        "urn:a> } SERVICE <http://127.0.0.1:1/> { ?s ?p ?o",
        "urn:a>",
        "urn:a b",
        "",
        'urn:"x"',
    ],
)
def test_ontology_queries_keep_class_iris_to_iris(value: str) -> None:
    with pytest.raises(OntologyQueryError):
        ontology_service._class_iri_values(["http://example.com/onto/Person", value])


def test_ontology_queries_still_take_iris() -> None:
    assert (
        ontology_service._class_iri_values(["http://example.com/onto/Person", "urn:x:y"])
        == "<http://example.com/onto/Person> <urn:x:y>"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get_class_parents", "get_subclassof_hierarchy"])
async def test_ontology_routes_keep_class_iris_to_iris_before_loading(method: str) -> None:
    service = OntologyService()

    async def unreachable(**_kwargs):
        raise AssertionError("the catalog is not read for a refused request")

    service.list_ontology_files = unreachable  # type: ignore[method-assign]
    with pytest.raises(OntologyQueryError):
        await getattr(service, method)(
            class_iris=["urn:a> } SERVICE <http://127.0.0.1:1/> {"], ontology_path="x.ttl"
        )


def test_ontology_import_keeps_what_the_file_declares() -> None:
    graph = ontology_service._parse_import(TTL.encode(), "example.ttl")
    assert ontology_service._ontology_title(graph) == "Example ontology"
    person = URIRef("http://example.com/onto/Person")
    assert (person, RDF.type, OWL.Class) in graph
    assert graph.value(person, SKOS.definition) == Literal("A human being.")
    assert (URIRef("http://example.com/onto/knows"), RDF.type, OWL.ObjectProperty) in graph


@pytest.mark.asyncio
async def test_ontology_import_keeps_to_linear_parsing() -> None:
    """Many class headers whose bodies never close are refused quickly."""
    body = (
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        + "<http://e/x> a owl:Class ; " * 40_000
        + "x" * 1_000_000
    )
    started = time.monotonic()
    with pytest.raises(OntologyParseError):
        await _import(body.encode(), "slow.ttl")
    assert time.monotonic() - started < 30


async def _import(content: bytes, filename: str):
    return await OntologyService().import_ontology(
        namespace="http://ontology.naas.ai/",
        workspace_id="ws-1",
        user_id="u",
        content=content,
        filename=filename,
    )


@pytest.mark.asyncio
async def test_ontology_import_keeps_the_event_loop_free(monkeypatch) -> None:
    def slow_parse(content: bytes, filename: str):
        time.sleep(1.0)
        return ontology_service.Graph()

    monkeypatch.setattr(ontology_service, "_parse_import", slow_parse)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    task = asyncio.create_task(ticker())
    with pytest.raises(OntologyImportError):  # the empty graph declares no ontology
        await _import(b"x", "empty.ttl")
    task.cancel()
    assert ticks >= 10


RDF_XML = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
         xmlns:owl="http://www.w3.org/2002/07/owl#"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
  <owl:Ontology rdf:about="http://example.com/onto">
    <dc:title>XML ontology</dc:title>
  </owl:Ontology>
  <owl:Class rdf:about="http://example.com/onto/Person">
    <rdfs:label>Person</rdfs:label>
    <dc:title>A class title, not the ontology's</dc:title>
  </owl:Class>
  <owl:ObjectProperty rdf:about="http://example.com/onto/knows">
    <rdfs:label>knows</rdfs:label>
  </owl:ObjectProperty>
</rdf:RDF>
"""


@pytest.mark.parametrize("name", ["people.owl", "people.rdf"])
def test_ontology_import_keeps_the_format_of_the_file_name(name: str) -> None:
    graph = ontology_service._parse_import(RDF_XML.encode(), name)
    assert ontology_service._ontology_title(graph) == "XML ontology"
    assert (URIRef("http://example.com/onto/Person"), RDF.type, OWL.Class) in graph
    assert (URIRef("http://example.com/onto/knows"), RDF.type, OWL.ObjectProperty) in graph


def test_ontology_import_keeps_the_ontologys_own_title() -> None:
    """Another subject's title never names the ontology."""
    ttl = (
        TTL
        + '<http://example.com/onto/Person> <http://purl.org/dc/elements/1.1/title> "Aaa" .\n'
        + "<http://example.com/onto> a <http://www.w3.org/2002/07/owl#Ontology> .\n"
    )
    for _ in range(3):
        graph = ontology_service._parse_import(ttl.encode(), "x.ttl")
        assert ontology_service._ontology_title(graph) == "Example ontology"


def test_ontology_import_still_reads_an_owl_file_in_turtle() -> None:
    graph = ontology_service._parse_import(TTL.encode(), "example.owl")
    assert ontology_service._ontology_title(graph) == "Example ontology"
    assert len(set(graph.subjects(RDF.type, OWL.Class))) == 2


def test_ontology_import_keeps_one_parse_for_other_formats(monkeypatch) -> None:
    calls: list[str] = []
    real = ontology_service.rdf_upload.parse_upload

    def counted(content, fmt, **kwargs):
        calls.append(fmt)
        return real(content, fmt, **kwargs)

    monkeypatch.setattr(ontology_service.rdf_upload, "parse_upload", counted)
    with pytest.raises(OntologyParseError, match="bad.rdf could not be read as RDF/XML"):
        ontology_service._parse_import(b"<not rdf/xml", "bad.rdf")
    assert calls == ["xml"]
    calls.clear()
    with pytest.raises(OntologyParseError, match="RDF/XML or Turtle"):
        ontology_service._parse_import(b"<not rdf/xml", "bad.owl")
    assert calls == ["xml", "turtle"]
