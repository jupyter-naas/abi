"""The deck contract: what a ``deck.json`` must satisfy before it is saved.

    contract = default_contract()          # or contract_for_theme("acme")
    report = contract.validate(deck)       # level 1, then level 2
    if not report.ok:
        raise ToolError(report.text())     # "slide s4, slot body: 612 characters, capacity 480"

    # On a save: level 3 too, the render check (render_check.py), on the deck's theme.
    contract = DeckContract(catalog, capacities, renderer=RenderCheck(theme))
    report = contract.validate(deck, base=saved)   # only the slides that changed are measured

Level 1 (``check_schema``) is cheap and runs on every tool call. Level 2
(``check_structure``) runs on the deck graph on every write. Level 3
(``check_render``) measures the render in a sealed headless Chromium on every save
(#2205) and returns the same report, ``level: "render"``. It runs only when the
contract is given a renderer, so the checks of levels 1 and 2 need no browser.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import cached_property, lru_cache
from typing import TYPE_CHECKING, Any

from naas_abi.apps.nexus.slides.capacities import (
    Capacities,
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.deck import deck_json_schema, deck_model
from naas_abi.apps.nexus.slides.graph import (
    annotate_arrangements,
    deck_graph,
    slide_id_of,
)
from naas_abi.apps.nexus.slides.port import ShaclEnginePort
from naas_abi.apps.nexus.slides.report import Report, ordered, violation
from naas_abi.apps.nexus.slides.schema_check import schema_violations
from naas_abi.apps.nexus.slides.shapes import layout_individuals, structure_shapes
from naas_abi.apps.nexus.slides.spec import LayoutCatalog, load_catalog
from naas_abi.apps.nexus.slides.structure_check import StructureExplainer
from pydantic import BaseModel
from rdflib import Graph

if TYPE_CHECKING:
    from naas_abi.apps.nexus.slides.render_check import RenderCheck

DeckInput = Mapping[str, Any] | str | bytes


class DeckContract:
    """The checks of a deck, for a catalog of layouts and the capacities of a theme."""

    def __init__(
        self,
        catalog: LayoutCatalog | None = None,
        capacities: Capacities | None = None,
        engine: ShaclEnginePort | None = None,
        renderer: RenderCheck | None = None,
    ) -> None:
        self.catalog = catalog if catalog is not None else load_catalog()
        self.capacities = capacities or resolve_capacities(self.catalog)
        if engine is None:
            from naas_abi.apps.nexus.slides.adapters.secondary.pyshacl_engine import (
                PyShaclEngine,
            )

            engine = PyShaclEngine()
        self.engine = engine
        self.renderer = renderer

    @cached_property
    def model(self) -> type[BaseModel]:
        return deck_model(self.catalog, self.capacities)

    def json_schema(self) -> dict[str, Any]:
        return deck_json_schema(self.catalog, self.capacities)

    @cached_property
    def shapes(self) -> Graph:
        return Graph().parse(
            data=structure_shapes(self.catalog, self.capacities), format="turtle"
        )

    @cached_property
    def layouts(self) -> Graph:
        return Graph().parse(
            data=layout_individuals(self.catalog, self.capacities), format="turtle"
        )

    def check_schema(self, deck: DeckInput) -> Report:
        data, report = _read(deck)
        if data is None:
            return report
        found = schema_violations(data, self.model, self.catalog, self.capacities)
        return ordered(found, _slide_order(data))

    def check_structure(self, deck: DeckInput) -> Report:
        data, report = _read(deck)
        if data is None:
            return report
        graph = annotate_arrangements(deck_graph(data), data, self.catalog)
        results = self.engine.validate(graph, self.shapes, self.layouts)
        explainer = StructureExplainer(data, graph, self.catalog, self.capacities)
        return ordered([explainer.explain(r) for r in results], _slide_order(data))

    def check_render(
        self, deck: DeckInput, *, base: Mapping[str, Any] | None = None
    ) -> Report:
        """Level 3: the deck's render measured in headless Chromium (the renderer's
        ``RenderCheck``); with ``base``, only the slides that changed since it.
        Raises ``browser.BrowserUnavailable`` without a browser."""
        if self.renderer is None:
            raise ValueError("this contract has no renderer: it checks levels 1 and 2")
        data, report = _read(deck)
        if data is None:
            return report
        return self.renderer.check(data, base=base)

    def validate(
        self, deck: DeckInput, *, base: Mapping[str, Any] | None = None
    ) -> Report:
        """Level 1, then level 2 when level 1 passes, then level 3 when level 2 passes
        and the contract has a renderer."""
        report = self.check_schema(deck)
        if report.ok:
            report = self.check_structure(deck)
        if report.ok and self.renderer is not None:
            report = self.check_render(deck, base=base)
        return report


def _read(deck: DeckInput) -> tuple[Mapping[str, Any] | None, Report]:
    if isinstance(deck, Mapping):
        return deck, Report()
    try:
        data = json.loads(deck)
    except ValueError as error:
        return None, Report((violation("schema", "format", f"not JSON: {error}"),))
    if not isinstance(data, Mapping):
        return None, Report((violation("schema", "format", "a deck is a JSON object"),))
    return data, Report()


def _slide_order(data: Mapping[str, Any]) -> dict[str, int]:
    slides = data.get("slides")
    count = len(slides) if isinstance(slides, list) else 0
    order: dict[str, int] = {}
    for index in range(count):
        order.setdefault(slide_id_of(data, index), index)
    return order


@lru_cache(maxsize=1)
def default_contract() -> DeckContract:
    """The built-in layouts, with their spec capacities."""
    return DeckContract()


@lru_cache(maxsize=32)
def contract_for_theme(theme: str) -> DeckContract:
    """The built-in layouts, with the capacities measured for ``theme``."""
    catalog = load_catalog()
    return DeckContract(
        catalog, resolve_capacities(catalog, read_measured_capacities(theme))
    )
