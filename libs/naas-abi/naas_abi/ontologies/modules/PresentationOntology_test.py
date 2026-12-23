"""The presentation ontology (#2202): BFO-aligned through ABI and CCO, and it declares
every term the Slides deck contract writes (deck graph, shapes, layout individuals)."""

import json
import re
from pathlib import Path

from rdflib import OWL, RDF, RDFS, Graph, Namespace, URIRef

ABI = Namespace("http://ontology.naas.ai/abi/")
CCO = Namespace("https://www.commoncoreontologies.org/")
PRES = Namespace("http://ontology.naas.ai/presentation/")

_MODULES = Path(__file__).parent
_SLIDES = _MODULES.parent.parent / "apps" / "nexus" / "slides"


def _graph() -> Graph:
    graph = Graph()
    for name in (
        "ABIOntology",
        "DocumentContentEntityOntology",
        "PresentationOntology",
    ):
        graph.parse(_MODULES / f"{name}.ttl")
    return graph


def _ancestors(graph: Graph, cls: URIRef) -> set[URIRef]:
    return {
        c
        for c in graph.transitive_objects(cls, RDFS.subClassOf)
        if isinstance(c, URIRef)
    }


def test_deck_and_slide_are_document_content() -> None:
    graph = _graph()
    for cls in (PRES.Deck, PRES.Slide):
        assert {
            ABI.DocumentContentEntity,
            ABI.GenericallyDependentContinuant,
        } <= _ancestors(graph, cls)


def test_layouts_slots_and_themes_prescribe() -> None:
    graph = _graph()
    directive = CCO.ont00000965  # Prescriptive (directive) information content entity
    for cls in (
        PRES.Layout,
        PRES.Slot,
        PRES.Theme,
        PRES.TitleSlot,
        PRES.TablePlaceholderSlot,
    ):
        assert directive in _ancestors(graph, cls)


def _declared(graph: Graph) -> set[URIRef]:
    kinds = (
        OWL.Class,
        OWL.ObjectProperty,
        OWL.DatatypeProperty,
        OWL.AnnotationProperty,
    )
    return {
        s
        for kind in kinds
        for s in graph.subjects(RDF.type, kind)
        if isinstance(s, URIRef)
    }


def test_the_contract_uses_declared_terms_only() -> None:
    """The deck graph, the layout individuals and the shapes name no pres: term the
    ontology does not declare."""
    from naas_abi.apps.nexus.slides.graph import deck_graph

    used = Graph()
    used.parse(_SLIDES / "generated" / "layouts.ttl")
    used += deck_graph(
        json.loads(
            (_SLIDES / "tests" / "fixtures" / "valid_deck.json").read_text(
                encoding="utf-8"
            )
        )
    )
    terms = {
        str(term)[len(str(PRES)) :]
        for triple in used
        for term in triple
        if isinstance(term, URIRef) and str(term).startswith(str(PRES))
    }
    shapes = (_SLIDES / "generated" / "structure_shapes.ttl").read_text(
        encoding="utf-8"
    )
    terms |= set(re.findall(r"\bpres:([A-Za-z]+)", shapes))
    # Layout individuals (layout/...) and slot predicates (slot/...) are data.
    terms = {term for term in terms if "/" not in term}
    declared = {str(term)[len(str(PRES)) :] for term in _declared(_graph())}
    assert terms - declared == set()
    assert {"Deck", "Slide", "SlotContent", "Layout", "hasSlide", "usesLayout"} <= terms


def test_the_render_check_uses_declared_terms_only() -> None:
    """The render shapes and the measurement graph (#2205) name no pres: term the
    ontology does not declare, and a render measurement is a CCO measurement."""
    from naas_abi.apps.nexus.slides.render_check import measurement_graph_terms

    shapes = (_SLIDES / "generated" / "render_shapes.ttl").read_text(encoding="utf-8")
    terms = set(re.findall(r"\bpres:([A-Za-z]+)", shapes)) | measurement_graph_terms()
    declared = {str(term)[len(str(PRES)) :] for term in _declared(_graph())}
    assert terms - declared == set()
    measurement = CCO.ont00001163  # Measurement information content entity
    assert measurement in _ancestors(_graph(), PRES.BoxMeasurement)
