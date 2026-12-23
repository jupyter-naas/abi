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
from naas_abi.apps.nexus.slides.schema_check import chosen, placed_items
from naas_abi.apps.nexus.slides.spec import (
    STRUCTURED_KINDS,
    LayoutCatalog,
    LayoutRole,
    SlotKind,
)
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

    def _slide_and_slot(
        self, node: Node | None
    ) -> tuple[URIRef | None, str | None, list[Node]]:
        """Walk up from a nested node (a field, an item, a child) to its slide: the
        slide node, the slot's name and the chain of nodes below the slot."""
        chain: list[Node] = []
        current = node
        for _ in range(8):
            if current is None:
                return None, None, chain
            chain.insert(0, current)
            parents = list(self.graph.subject_predicates(current))
            if not parents:
                return None, None, chain
            subject, predicate = parents[0]
            if (subject, RDF.type, PRES.Slide) in self.graph:
                return subject, _local(predicate, str(SLOT)), chain  # type: ignore[return-value]
            current = subject
        return None, None, chain

    def _structured(self, result: ShaclResult) -> Violation | None:
        """A result on a node inside a structured slot: a field, an item, a person."""
        slide_node, slot, chain = self._slide_and_slot(result.focus)
        if slide_node is None or slot is None:
            return None
        slide = str(self.graph.value(slide_node, PRES.slideId))
        layout = self._layout_of(slide)
        spec = self.catalog.get(layout) if layout else None
        if spec is None or slot not in spec.slots:
            return None
        slot_spec = spec.slots[slot]
        if slot_spec.kind not in STRUCTURED_KINDS:
            return None
        raw = next((r for r in self.slides if r.get("id") == slide), {})
        value = (raw.get("slots") or {}).get(slot)
        keys = [key for key, _ in placed_items(value)]
        # The item: its preset key from the node's place in the slot.
        key = self._key(chain, slot_spec.kind is SlotKind.TREE)
        item = keys.index(key) + 1 if key in keys else None
        field = None
        if chain and result.path == PRES.text:
            field = _local(self._parent_predicate(chain[-1]), str(SLOT))
        if result.path == PRES.text and field is not None:
            preset = slot_spec.preset_for(value, chosen(raw, spec, slot))
            capacity = (
                self.capacities.field(spec.id, slot, preset.id, field)
                if preset
                else None
            ) or 0
            length = max(
                (len(str(t)) for t in self.graph.objects(result.focus, PRES.text)),
                default=0,
            )
            box = f"box {key}, " if slot_spec.kind is SlotKind.TREE else ""
            return violation(
                "structure",
                "capacity",
                f"{box}field {field}: {length} characters, capacity {capacity}",
                slide=slide,
                slot=slot,
                item=item,
                limit=capacity,
                actual=length,
            )
        field = _local(result.path, str(SLOT))
        if field is not None and result.component == MIN_COUNT:
            box = f"box {key}, " if slot_spec.kind is SlotKind.TREE else ""
            return violation(
                "structure",
                "required",
                f"{box}field {field} is required",
                slide=slide,
                slot=slot,
                item=item,
            )
        if result.path == PRES.child:
            return violation(
                "structure",
                "arrangement",
                f"no arrangement of layout {spec.id} places this tree: it places "
                f"{slot_spec.presets_named()}",
                slide=slide,
                slot=slot,
            )
        return None

    def _parent_predicate(self, node: Node) -> Node | None:
        for _, predicate in self.graph.subject_predicates(node):
            return predicate
        return None

    def _key(self, chain: list[Node], tree: bool) -> str | None:
        """``1``, ``2``… for an item; ``root``, ``1``, ``1.2`` for a person."""
        positions = []
        for node in chain:
            if self._parent_predicate(node) in (PRES.child,) or (
                not tree and isinstance(self.graph.value(node, PRES.position), Literal)
            ):
                position = self.graph.value(node, PRES.position)
                if isinstance(position, Literal):
                    positions.append(int(position) + 1)
        if not tree:
            return str(positions[0]) if positions else None
        return ".".join(str(p) for p in positions) if positions else "root"

    def explain(self, result: ShaclResult) -> Violation:
        structured = self._structured(result) if result.component != SPARQL else None
        if structured is not None:
            return structured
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
        if rule == "rule-arrangement":
            slot = _local(result.path, str(SLOT))
            layout = self._layout_of(slide)
            spec = self.catalog[layout].slots[slot] if layout and slot else None
            return violation(
                "structure",
                "arrangement",
                f"no arrangement of layout {layout} places this value: it places "
                f"{spec.presets_named() if spec else 'other values'}",
                slide=slide,
                slot=slot,
            )
        if rule is not None and rule.startswith("rule-tab-label-"):
            title = str(self.graph.value(result.value, PRES.text) or "")
            layout = rule[len("rule-tab-label-") :]
            spec = self.catalog.get(layout)
            label = (
                next(
                    (n for n, s in spec.slots.items() if s.shown == "tabs"), "tab_label"
                )
                if spec
                else "tab_label"
            )
            capacity = self.capacities.of(layout, label) or 0
            return violation(
                "structure",
                "tab-label",
                f"the title ({len(title)} characters) does not fit its tab "
                f"({capacity}): give the section a shorter tab label (slot {label})",
                slide=slide,
                slot=label,
                limit=capacity,
                actual=len(title),
            )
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
