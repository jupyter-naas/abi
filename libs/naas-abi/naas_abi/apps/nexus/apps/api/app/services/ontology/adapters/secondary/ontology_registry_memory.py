"""The created ontologies' registry in memory (#1718): for tests and a local run with no
persistence. Another adapter of ``OntologyRegistry``, as the Nexus graph's is."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyRegistry


class InMemoryOntologyRegistry(OntologyRegistry):
    def __init__(self) -> None:
        self._entries: dict[str, CreatedOntologyData] = {}

    def list(self) -> list[CreatedOntologyData]:
        return [self._entries[iri] for iri in sorted(self._entries)]

    def get(self, iri: str) -> CreatedOntologyData | None:
        return self._entries.get(iri)

    def get_by_name(self, name: str) -> CreatedOntologyData | None:
        return next((e for e in self.list() if e.name == name), None)

    def exists(self, iri: str) -> bool:
        return iri in self._entries

    def add(self, entry: CreatedOntologyData) -> None:
        self._entries[entry.iri] = entry

    def touch(self, iri: str, when: datetime) -> None:
        if iri in self._entries:
            self._entries[iri] = replace(self._entries[iri], updated=when)

    def update(self, entry: CreatedOntologyData) -> None:
        if entry.iri in self._entries:
            self._entries[entry.iri] = replace(
                self._entries[entry.iri], label=entry.label, description=entry.description
            )

    def remove(self, iri: str) -> None:
        self._entries.pop(iri, None)


__all__ = ["InMemoryOntologyRegistry"]
