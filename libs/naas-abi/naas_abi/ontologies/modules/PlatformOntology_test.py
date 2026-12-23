"""The platform ontology (#2234): it imports every event ontology and both action-type
files, passes the BFO checks, and every class it adds is labelled and defined."""

from __future__ import annotations

from pathlib import Path

import pytest
from naas_abi import NEXUS_ACTION_TYPES_FILE, NEXUS_EVENT_ONTOLOGY_FILES
from naas_abi_core.services.iam.action_types import (
    ENGINE_ACTION_TYPES_FILE,
    event_ontology_files,
)
from naas_abi_core.utils import validate_bfo_ontology
from rdflib import OWL, RDF, RDFS, SKOS, Graph, URIRef

_MODULES = Path(__file__).parent
PLATFORM_ONTOLOGY_FILE = _MODULES / "PlatformOntology.ttl"
PLATFORM_CATALOG_FILE = _MODULES / "PlatformCatalog.ttl"
PLATFORM_ONTOLOGY = URIRef("http://ontology.naas.ai/abi/PlatformOntology")
ABI = "http://ontology.naas.ai/abi/"


def _ontology_iri(path: Path) -> URIRef:
    graph = Graph().parse(path, format="turtle")
    (iri,) = graph.subjects(RDF.type, OWL.Ontology)
    assert isinstance(iri, URIRef)
    return iri


def _imports() -> set[URIRef]:
    graph = Graph().parse(PLATFORM_ONTOLOGY_FILE, format="turtle")
    return {
        i
        for i in graph.objects(PLATFORM_ONTOLOGY, OWL.imports)
        if isinstance(i, URIRef)
    }


@pytest.mark.parametrize(
    "path",
    [
        *event_ontology_files(),
        *NEXUS_EVENT_ONTOLOGY_FILES,
        ENGINE_ACTION_TYPES_FILE,
        NEXUS_ACTION_TYPES_FILE,
        _MODULES / "NexusPlatformOntology.ttl",
        PLATFORM_CATALOG_FILE,
    ],
    ids=lambda path: Path(path).name,
)
def test_the_platform_ontology_imports_it(path):
    assert _ontology_iri(path) in _imports(), (
        f"{Path(path).name} is not imported by PlatformOntology.ttl: add "
        f"`owl:imports <{_ontology_iri(path)}>` to it"
    )


def test_it_imports_only_files_of_the_platform():
    known = {
        _ontology_iri(path)
        for path in (
            *event_ontology_files(),
            *NEXUS_EVENT_ONTOLOGY_FILES,
            ENGINE_ACTION_TYPES_FILE,
            NEXUS_ACTION_TYPES_FILE,
            _MODULES / "NexusPlatformOntology.ttl",
            PLATFORM_CATALOG_FILE,
        )
    } | {URIRef(f"{ABI}ActionOntology")}
    assert _imports() - known == set()


@pytest.mark.parametrize(
    "path", [PLATFORM_ONTOLOGY_FILE, PLATFORM_CATALOG_FILE], ids=lambda p: p.name
)
def test_it_passes_the_bfo_checks(path):
    report = validate_bfo_ontology.validate(str(path))
    assert [r for r in report["imports"] if r["status"] != "ok"] == []
    assert report["errors"] == []


@pytest.mark.parametrize(
    "path", [PLATFORM_ONTOLOGY_FILE, PLATFORM_CATALOG_FILE], ids=lambda p: p.name
)
def test_every_class_it_declares_has_a_label_and_a_definition(path):
    graph = Graph().parse(path, format="turtle")
    classes = {c for c in graph.subjects(RDF.type, OWL.Class) if isinstance(c, URIRef)}
    assert classes
    unlabelled = [c for c in classes if graph.value(c, RDFS.label) is None]
    undefined = [c for c in classes if graph.value(c, SKOS.definition) is None]
    assert (unlabelled, undefined) == ([], [])


def test_an_event_has_its_seven_buckets():
    graph = Graph().parse(PLATFORM_ONTOLOGY_FILE, format="turtle")
    restricted = {
        graph.value(r, OWL.onProperty)
        for r in graph.objects(URIRef(f"{ABI}LogProcess"), RDFS.subClassOf)
    }
    nexus = "http://ontology.naas.ai/nexus/"
    assert restricted == {
        URIRef(f"{ABI}occupiesTemporalRegion"),
        URIRef(f"{ABI}hasParticipant"),
        URIRef(f"{nexus}occursInWorkspace"),
        URIRef(f"{nexus}occursInOrganization"),
        URIRef(f"{nexus}hasActorAccount"),
        URIRef(f"{ABI}realizes"),
    }
