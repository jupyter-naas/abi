"""The Nexus Slides deck contract: ``deck.json``, its layouts and its checks.

Shared by the Nexus API and the Slides agent tools. See ``AGENTS.md`` and
docs/adr/20261222_nexus_slides_deck_contract.md.
"""

from naas_abi.apps.nexus.slides.capacities import (
    Capacities,
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.contract import (
    DeckContract,
    contract_for_theme,
    default_contract,
)
from naas_abi.apps.nexus.slides.deck import DECK_FORMAT_VERSION, DeckDocument, DeckSlide
from naas_abi.apps.nexus.slides.graph import deck_graph
from naas_abi.apps.nexus.slides.port import ShaclEnginePort, ShaclResult
from naas_abi.apps.nexus.slides.report import Report, Violation
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    SlotKind,
    SlotSpec,
    load_catalog,
)

__all__ = [
    "CANVAS_HEIGHT",
    "CANVAS_WIDTH",
    "DECK_FORMAT_VERSION",
    "Capacities",
    "DeckContract",
    "DeckDocument",
    "DeckSlide",
    "LayoutCatalog",
    "LayoutRole",
    "LayoutSpec",
    "Report",
    "ShaclEnginePort",
    "ShaclResult",
    "SlotKind",
    "SlotSpec",
    "Violation",
    "contract_for_theme",
    "deck_graph",
    "default_contract",
    "load_catalog",
    "read_measured_capacities",
    "resolve_capacities",
]
