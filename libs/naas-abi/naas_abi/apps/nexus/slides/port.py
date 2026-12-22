"""The SHACL engine the structure check runs on (level 2), and the render check of
#2205 on its measurement graph (level 3)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from rdflib import Graph
from rdflib.term import Node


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
