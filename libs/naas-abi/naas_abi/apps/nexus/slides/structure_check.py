"""Level 2: the deck graph against the SHACL structure shapes, on every write.

The shapes decide what is wrong; this module says it in the report's words. Each
SHACL result becomes a violation with the slide id, the slot, the item, the rule, the
limit and the actual value, read back from the deck and its layouts.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote

from naas_abi.apps.nexus.slides.capacities import Capacities
from naas_abi.apps.nexus.slides.graph import LAYOUT, PRES, SHAPE, SLOT
from naas_abi.apps.nexus.slides.markdown import plain_text
from naas_abi.apps.nexus.slides.port import ShaclResult
from naas_abi.apps.nexus.slides.report import Violation, violation
from naas_abi.apps.nexus.slides.spec import LayoutCatalog, LayoutRole
from rdflib import RDF, Graph, Literal, URIRef
from rdflib.term import Node

SH = "http://www.w3.org/ns/shacl#"
MIN_COUNT = URIRef(f"{SH}MinCountConstraintComponent")
NODE = URIRef(f"{SH}NodeConstraintComponent")
CLOSED = URIRef(f"{SH}ClosedConstraintComponent")
SPARQL = URIRef(f"{SH}SPARQLConstraintComponent")


def _local(node: Node | None, namespace: str) -> str | None:
    text = str(node) if node is not None else ""
    return unquote(text[len(namespace) :]) if text.startswith(namespace) else None


class StructureExplainer:
    def __init__(
        self,
        data: Mapping[str, Any],
        graph: Graph,
        catalog: LayoutCatalog,
        capacities: Capacities,
    ) -> None:
        self.graph = graph
        self.catalog = catalog
        self.capacities = capacities
        slides = data.get("slides")
        self.slides = [
            s
            for s in (slides if isinstance(slides, list) else [])
            if isinstance(s, Mapping)
        ]

    # Where a node sits: (slide id, slot, item from 1).
    def locate(self, node: Node | None) -> tuple[str | None, str | None, int | None]:
        if node is None or (node, RDF.type, PRES.Deck) in self.graph:
            return None, None, None
        if (node, RDF.type, PRES.Slide) in self.graph:
            return str(self.graph.value(node, PRES.slideId)), None, None
        for slide, predicate in self.graph.subject_predicates(node):
            slot = _local(predicate, str(SLOT))
            if slot is not None:
                position = self.graph.value(node, PRES.position)
                item = int(position) + 1 if isinstance(position, Literal) else None
                return str(self.graph.value(slide, PRES.slideId)), slot, item
        return None, None, None

    def _layout_of(self, slide: str | None) -> str | None:
        for raw in self.slides:
            if raw.get("id") == slide and isinstance(raw.get("layout"), str):
                return str(raw["layout"])
        return None

    def _title(self, raw: Mapping[str, Any]) -> str | None:
        spec = self.catalog.get(raw.get("layout"))  # type: ignore[arg-type]
        slots = raw.get("slots")
        if spec is None or spec.title_slot is None or not isinstance(slots, Mapping):
            return None
        value = slots.get(spec.title_slot)
        return plain_text(value) if isinstance(value, str) else None

    def _section_titles(self) -> list[str | None]:
        return [self._title(raw) for raw in self.slides if self._is_section(raw)]

    def _count(self, slide: str | None, slot: str) -> int:
        for subject in self.graph.subjects(PRES.slideId, Literal(slide)):
            return len(list(self.graph.objects(subject, SLOT[slot])))
        return 0

    def explain(self, result: ShaclResult) -> Violation:
        slide, slot, item = self.locate(result.focus)
        path_slot = _local(result.path, str(SLOT))
        layout = self._layout_of(slide)
        if result.component == SPARQL:
            return self._deck_rule(result, slide, path_slot)
        if result.path == PRES.alt:
            return violation(
                "structure",
                "image-alt",
                "the image has no alt text",
                slide=slide,
                slot=slot,
                item=item,
            )
        if result.path == PRES.usesLayout:
            unknown = _local(result.value, str(LAYOUT))
            if unknown is None:
                return violation(
                    "structure",
                    "unknown-layout",
                    "the slide has no layout",
                    slide=slide,
                )
            return violation(
                "structure",
                "unknown-layout",
                f'unknown layout "{unknown}"',
                slide=slide,
                actual=unknown,
            )
        if result.component == CLOSED:
            return violation(
                "structure",
                "unknown-slot",
                f"layout {layout} has no slot {path_slot}",
                slide=slide,
                slot=path_slot,
            )
        if path_slot is None or layout is None or layout not in self.catalog:
            raise ValueError(f"unexpected SHACL result: {result}")
        spec = self.catalog[layout].slots[path_slot]
        if result.component == NODE:
            return self._capacity(result.value, layout, path_slot)
        count = self._count(slide, path_slot)
        if result.component == MIN_COUNT and count == 0 and spec.required:
            return violation(
                "structure",
                "required",
                f"required by layout {layout}",
                slide=slide,
                slot=path_slot,
            )
        if result.component == MIN_COUNT:
            return violation(
                "structure",
                "min-items",
                f"{count} items, at least {spec.min_count}",
                slide=slide,
                slot=path_slot,
                limit=spec.min_count,
                actual=count,
            )
        limit = spec.max_items or 1
        return violation(
            "structure",
            "max-items",
            f"{count} items, at most {limit}",
            slide=slide,
            slot=path_slot,
            limit=limit,
            actual=count,
        )

    def _capacity(self, node: Node | None, layout: str, slot: str) -> Violation:
        slide, _, item = self.locate(node)
        capacity = self.capacities.of(layout, slot) or 0
        texts = [
            str(o) for p in (PRES.text, PRES.cell) for o in self.graph.objects(node, p)
        ]
        length = max((len(text) for text in texts), default=0)
        return violation(
            "structure",
            "capacity",
            f"{length} characters, capacity {capacity}",
            slide=slide,
            slot=slot,
            item=item,
            limit=capacity,
            actual=length,
        )

    def _deck_rule(
        self, result: ShaclResult, slide: str | None, slot: str | None
    ) -> Violation:
        rule = _local(result.shape, str(SHAPE))
        if rule == "rule-cover-missing":
            return violation(
                "structure", "cover", "no cover slide, the first slide must be one"
            )
        if rule == "rule-cover-first":
            cover, _, _ = self.locate(result.value)
            position = self.graph.value(result.value, PRES.position)
            number = int(position) + 1 if isinstance(position, Literal) else None
            return violation(
                "structure",
                "cover",
                f"a deck has one cover, its first slide; this is slide {number}",
                slide=cover,
                limit=1,
                actual=number,
            )
        if rule == "rule-unique-title":
            titled, slot, _ = self.locate(result.value)
            title = str(self.graph.value(result.value, PRES.text))
            earlier = next(
                (
                    raw.get("id")
                    for raw in self.slides
                    if (self._title(raw) or "").lower() == title.lower()
                ),
                None,
            )
            return violation(
                "structure",
                "unique-title",
                f'"{title}" is already the title of slide {earlier}',
                slide=titled,
                slot=slot,
                actual=title,
            )
        sections = self._section_titles()
        if rule == "rule-agenda-missing":
            section_slide, _, _ = self.locate(result.value)
            ids = [raw.get("id") for raw in self.slides if self._is_section(raw)]
            rank = ids.index(section_slide) if section_slide in ids else len(ids)
            expected = sections[rank] if rank < len(sections) else None
            return violation(
                "structure",
                "agenda",
                f'missing, section {rank + 1} is "{expected}"',
                slide=slide,
                slot=slot,
                item=rank + 1,
                limit=expected,
            )
        _, _, item = self.locate(result.value)
        entry = str(self.graph.value(result.value, PRES.text))
        rank = (item or 1) - 1
        expected = sections[rank] if rank < len(sections) else None
        detail = (
            f'"{entry}" does not match section {rank + 1} "{expected}"'
            if expected is not None
            else f'"{entry}" matches no section'
        )
        return violation(
            "structure",
            "agenda",
            detail,
            slide=slide,
            slot=slot,
            item=item,
            limit=expected,
            actual=entry,
        )

    def _is_section(self, raw: Mapping[str, Any]) -> bool:
        spec = self.catalog.get(raw.get("layout"))  # type: ignore[arg-type]
        return spec is not None and spec.role is LayoutRole.SECTION
