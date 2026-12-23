"""The ports of the deck checks: the SHACL engine the structure check (level 2) and
the render check (level 3) run on, and the sealed browser the render is measured in
(#2205)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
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
