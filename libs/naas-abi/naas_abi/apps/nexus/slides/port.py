"""The ports of the deck checks: the SHACL engine the structure check (level 2) and
the render check (level 3) run on, the sealed browser the render is measured in
(#2205), and the store a theme's measured capacities are kept in."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from rdflib import Graph
from rdflib.term import Node

T = TypeVar("T")


@dataclass(frozen=True)
class ShaclResult:
    """One ``sh:ValidationResult``."""

    focus: Node | None
    component: Node | None
    shape: Node | None = None
    path: Node | None = None
    value: Node | None = None


class ShaclEnginePort(ABC):
    @abstractmethod
    def validate(
        self, data: Graph, shapes: Graph, ontology: Graph | None = None
    ) -> list[ShaclResult]:
        """Check ``data`` (with ``ontology`` mixed in) against ``shapes``: SHACL Core,
        SHACL-SPARQL constraints and SPARQL targets. No inference."""


class SealedBrowserPort(ABC):
    """A headless browser whose pages run no script of theirs and reach nothing but
    themselves (``browser.py``). Raises ``browser.BrowserUnavailable`` when there is
    no browser to run."""

    @abstractmethod
    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        """Show ``html`` (a whole document, at 1280×720), its fonts loaded, and return
        what ``script`` (a JavaScript function of ``arg``) returns on it."""

    @abstractmethod
    def run(self, task: Callable[[Any], T]) -> T:
        """``task(page)`` on a blank sealed page (a Playwright page), and its result."""


class CapacityStorePort(ABC):
    """A theme's measured capacities, by key (``theme_capacities.capacities_for_theme``):
    ``<layouts fingerprint>-<measurement fingerprint>`` to
    ``{"theme", "fingerprint", "slots": {layout: {slot: n}}}``.

    A key names everything a measurement depends on, so a value never goes stale and
    is never updated, only written once. Two processes that miss the same key at once
    both measure it and both write the same value (the same layouts, stylesheets,
    fonts and sizes, in the same image, measure the same): harmless, so a store takes
    no lock. A read that fails is a miss; a write that fails loses nothing but the
    sharing."""

    @abstractmethod
    def get(self, key: str) -> dict[str, Any] | None:
        """The measurement stored under ``key``, or None."""

    @abstractmethod
    def put(self, key: str, measured: Mapping[str, Any]) -> None:
        """Keep ``measured`` under ``key``."""
