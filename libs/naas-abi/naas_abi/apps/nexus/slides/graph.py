"""``deck.json`` as an RDF graph, the data the structure shapes check.

    <urn:nexus-slides:deck> a pres:Deck ; pres:themeId "default" ; pres:hasSlide <…slide:s1> .
    <urn:nexus-slides:slide:s1> a pres:Slide ; pres:slideId "s1" ; pres:position 0 ;
        pres:usesLayout layout:cover ; pres:isSlideOf <urn:nexus-slides:deck> ;
        slot:title <urn:nexus-slides:slide:s1/title> .
    <urn:nexus-slides:slide:s1/title> a pres:SlotContent ; pres:text "Q3 review" ;
        pres:markdown "**Q3** review" .

Each slot is a predicate of its own (``slot:<name>``), so the shapes can say which
slots a layout has (``sh:closed``) and how many values each takes (``sh:maxCount``).
Each value is a node: its plain text (``pres:text``, what capacities count), each item
of a list with its ``pres:position``, an image's ``pres:src`` and ``pres:alt``, a table
row's ``pres:cell``. A structured item or person is a node whose fields are
``slot:<field>`` values and whose children (a tree) are ``pres:child`` nodes, each with
its ``pres:position``. ``annotate_arrangements`` adds, for each structured slot of a
slide, the preset that places it (``pres:arrangement "steps@row-3"``), what the
capacities per preset are checked against. The mapping reads a deck that failed the schema check too, so the
graph check can run on anything.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from naas_abi.apps.nexus.slides.markdown import plain_text
from rdflib import RDF, XSD, Graph, Literal, Namespace, URIRef

PRES = Namespace("http://ontology.naas.ai/presentation/")
LAYOUT = Namespace("http://ontology.naas.ai/presentation/layout/")
SLOT = Namespace("http://ontology.naas.ai/presentation/slot/")
SHAPE = Namespace("http://ontology.naas.ai/presentation/shape/")
NODE = "urn:nexus-slides:"
DECK_NODE = URIRef(f"{NODE}deck")


def layout_iri(layout_id: str) -> URIRef:
    return LAYOUT[quote(layout_id, safe="")]


def slot_predicate(name: str) -> URIRef:
    return SLOT[quote(name, safe="")]


def slide_node(slide_id: str) -> URIRef:
    return URIRef(f"{NODE}slide:{quote(slide_id, safe='')}")


def slide_id_of(data: Mapping[str, Any], index: int) -> str:
    """A slide's id, or its number when it has none (a deck that failed the schema)."""
    slide = data.get("slides", [])[index]
    identifier = slide.get("id") if isinstance(slide, Mapping) else None
    return identifier if isinstance(identifier, str) and identifier else f"#{index + 1}"


def _int(value: int) -> Literal:
    return Literal(value, datatype=XSD.integer)


def deck_graph(data: Mapping[str, Any]) -> Graph:
    graph = Graph()
    graph.bind("pres", PRES)
    graph.bind("slot", SLOT)
    graph.bind("layout", LAYOUT)
    graph.add((DECK_NODE, RDF.type, PRES.Deck))
    if isinstance(data.get("theme"), str):
        graph.add((DECK_NODE, PRES.themeId, Literal(data["theme"])))
    slides = data.get("slides")
    for index, slide in enumerate(slides if isinstance(slides, list) else []):
        if not isinstance(slide, Mapping):
            continue
        slide_id = slide_id_of(data, index)
        node = slide_node(slide_id)
        graph.add((DECK_NODE, PRES.hasSlide, node))
        graph.add((node, PRES.isSlideOf, DECK_NODE))
        graph.add((node, RDF.type, PRES.Slide))
        graph.add((node, PRES.slideId, Literal(slide_id)))
        graph.add((node, PRES.position, _int(index)))
        if isinstance(slide.get("layout"), str):
            graph.add((node, PRES.usesLayout, layout_iri(slide["layout"])))
        if isinstance(slide.get("notes"), str):
            graph.add((node, PRES.notes, Literal(slide["notes"])))
        slots = slide.get("slots")
        for name, value in (slots if isinstance(slots, Mapping) else {}).items():
            if value is not None:
                _add_value(graph, node, str(name), value)
    return graph


def _add_value(graph: Graph, slide: URIRef, name: str, value: Any) -> None:
    base = f"{slide}/{quote(name, safe='')}"
    predicate = slot_predicate(name)
    if isinstance(value, list):
        for position, item in enumerate(value):
            node = URIRef(f"{base}/{position}")
            graph.add((slide, predicate, node))
            graph.add((node, PRES.position, _int(position)))
            _describe(graph, node, item)
        return
    node = URIRef(base)
    graph.add((slide, predicate, node))
    _describe(graph, node, value)


def _describe(graph: Graph, node: URIRef, value: Any) -> None:
    graph.add((node, RDF.type, PRES.SlotContent))
    if isinstance(value, Mapping) and "src" not in value and "alt" not in value:
        _describe_item(graph, node, value)
    elif isinstance(value, Mapping):
        for key in ("src", "alt"):
            if isinstance(value.get(key), str):
                graph.add((node, PRES[key], Literal(value[key])))
    elif isinstance(value, list):  # a table row
        for cell in value:
            graph.add((node, PRES.cell, Literal(plain_text(str(cell)))))
    else:
        graph.add((node, PRES.markdown, Literal(str(value))))
        graph.add((node, PRES.text, Literal(plain_text(str(value)))))


def _describe_item(graph: Graph, node: URIRef, value: Mapping[str, Any]) -> None:
    """An item of a structured slot: its fields, and its children for a tree."""
    for key, field in value.items():
        if key == "children" and isinstance(field, list):
            for position, child in enumerate(field):
                child_node = URIRef(f"{node}/{position}")
                graph.add((node, PRES.child, child_node))
                graph.add((child_node, PRES.position, _int(position)))
                if isinstance(child, Mapping):
                    graph.add((child_node, RDF.type, PRES.SlotContent))
                    _describe_item(graph, child_node, child)
        elif isinstance(field, str):
            field_node = URIRef(f"{node}/{quote(str(key), safe='')}")
            graph.add((node, slot_predicate(str(key)), field_node))
            graph.add((field_node, RDF.type, PRES.SlotContent))
            graph.add((field_node, PRES.markdown, Literal(field)))
            graph.add((field_node, PRES.text, Literal(plain_text(field))))


def arrangement_of(slot: str, preset: str) -> Literal:
    return Literal(f"{slot}@{preset}")


def annotate_arrangements(graph: Graph, data: Mapping[str, Any], catalog: Any) -> Graph:
    """Each structured slot's preset, on its slide: ``pres:arrangement "<slot>@<preset>"``.
    A value no preset places gets none, and the arrangement rule reports it."""
    from naas_abi.apps.nexus.slides.schema_check import chosen
    from naas_abi.apps.nexus.slides.spec import STRUCTURED_KINDS

    slides = data.get("slides")
    for index, slide in enumerate(slides if isinstance(slides, list) else []):
        if not isinstance(slide, Mapping):
            continue
        spec = (
            catalog.get(slide.get("layout"))
            if isinstance(slide.get("layout"), str)
            else None
        )
        values = slide.get("slots")
        if spec is None or not isinstance(values, Mapping):
            continue
        for name, slot in spec.slots.items():
            if slot.kind not in STRUCTURED_KINDS or values.get(name) is None:
                continue
            preset = slot.preset_for(values[name], chosen(slide, spec, name))
            if preset is not None:
                node = slide_node(slide_id_of(data, index))
                graph.add((node, PRES.arrangement, arrangement_of(name, preset.id)))
    return graph
