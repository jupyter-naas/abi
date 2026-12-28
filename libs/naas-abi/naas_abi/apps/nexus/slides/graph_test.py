from naas_abi.apps.nexus.slides.graph import (
    PRES,
    SLOT,
    deck_graph,
    layout_iri,
    slide_node,
)
from rdflib import RDF, Literal, URIRef
from rdflib.namespace import XSD


def test_a_slide_and_its_slots() -> None:
    graph = deck_graph(
        {
            "version": 1,
            "theme": "default",
            "slides": [
                {
                    "id": "s1",
                    "layout": "cover",
                    "slots": {
                        "title": "**Q3** review",
                        "picture": {"src": "a.jpg", "alt": "Team"},
                    },
                },
                {
                    "id": "s2",
                    "layout": "agenda",
                    "slots": {"items": ["One", "One"]},
                    "notes": "Say hi",
                },
            ],
        }
    )
    s1, s2 = slide_node("s1"), slide_node("s2")
    assert (s1, RDF.type, PRES.Slide) in graph
    assert (s1, PRES.usesLayout, layout_iri("cover")) in graph
    assert (s2, PRES.position, Literal(1, datatype=XSD.integer)) in graph
    assert (s2, PRES.notes, Literal("Say hi")) in graph
    title = URIRef(f"{s1}/title")
    assert (s1, SLOT.title, title) in graph
    assert (title, PRES.text, Literal("Q3 review")) in graph
    assert (title, PRES.markdown, Literal("**Q3** review")) in graph
    assert (URIRef(f"{s1}/picture"), PRES.alt, Literal("Team")) in graph
    # Two equal items stay two values: sh:maxCount counts them.
    assert len(list(graph.objects(s2, SLOT["items"]))) == 2


def test_a_deck_that_failed_the_schema_still_maps() -> None:
    graph = deck_graph(
        {
            "slides": [
                {"layout": 3, "slots": ["x"]},
                "not a slide",
                {"id": "s3", "slots": {"body": 42}},
            ]
        }
    )
    assert (slide_node("#1"), PRES.slideId, Literal("#1")) in graph
    assert (URIRef(f"{slide_node('s3')}/body"), PRES.text, Literal("42")) in graph
