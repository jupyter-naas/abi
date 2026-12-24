"""Ports of the ontologies created in a workspace (#1718).

A created ontology is two things kept apart:

- its entry in the **registry** (``OntologyRegistry``): name, IRI, label, description,
  the workspace that made it, who made it, when it was made and last changed. What
  lists them, looks one up and refuses a duplicate. Where it is kept is the adapter's
  (today the Nexus graph of the triple store; Nexus's own tables are an option): the
  routes and the service never depend on it;
- its **content**, a named graph at its IRI in the engine's triple store
  (``OntologyGraphs``): the ``owl:Ontology`` header, the classes and properties, and
  for an imported one every triple of its file, blank nodes included.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    NewVersion,
    OntologyVersionData,
    VersionContent,
)
from rdflib import Graph


class OntologyRegistry(ABC):
    """The created ontologies' entries. Blocking calls: callers run them off the loop."""

    @abstractmethod
    def list(self) -> list[CreatedOntologyData]:
        """Every entry, by IRI."""

    @abstractmethod
    def get(self, iri: str) -> CreatedOntologyData | None:
        """The entry of ``iri``, else None."""

    @abstractmethod
    def get_by_name(self, name: str) -> CreatedOntologyData | None:
        """The entry named ``name`` (its PascalCase name), else None."""

    @abstractmethod
    def exists(self, iri: str) -> bool:
        """Whether an entry holds ``iri``."""

    @abstractmethod
    def add(self, entry: CreatedOntologyData) -> None:
        """Register a new ontology. The caller checked that its IRI is free."""

    @abstractmethod
    def touch(self, iri: str, when: datetime) -> None:
        """Say ``iri`` last changed ``when``."""

    @abstractmethod
    def update(self, entry: CreatedOntologyData) -> None:
        """Replace the label and the description of ``entry.iri`` with ``entry``'s."""

    @abstractmethod
    def remove(self, iri: str) -> None:
        """Forget ``iri`` (a creation taken back). No entry is no error."""


class OntologyGraphs(ABC):
    """The content of created ontologies: a named graph each, at its IRI."""

    @abstractmethod
    def has_content(self, iri: str) -> bool:
        """Whether the named graph ``iri`` holds any triple (any graph's, not only an
        ontology's: its IRI is taken)."""

    @abstractmethod
    def graph(self, iri: str) -> Graph:
        """The named graph ``iri``."""

    @abstractmethod
    def write_header(self, entry: CreatedOntologyData) -> None:
        """Start the named graph with the ``owl:Ontology`` header of ``entry``."""

    @abstractmethod
    def change(self, iri: str, removed: Graph, added: Graph) -> None:
        """Remove ``removed`` from the named graph ``iri``, then add ``added``. Blank
        nodes are kept: one of ``removed`` is one ``graph`` gave."""

    @abstractmethod
    def drop(self, iri: str) -> None:
        """Drop the named graph ``iri``."""

    @abstractmethod
    def nexus_headers(self) -> list[CreatedOntologyData]:
        """Every named graph headed by an ontology Nexus made (``write_header``: the graph's
        own IRI an ``owl:Ontology`` with ``dcterms:creator`` and ``dcterms:created``), as an
        entry with no workspace: what can bring back a registry entry that was lost."""


class OntologyVersions(ABC):
    """The version history of each ontology of a workspace, by its IRI (#2200): its live
    history, and those of deleted ontologies until they are purged. Versions are never
    changed once recorded."""

    @abstractmethod
    async def head(self, iri: str) -> OntologyVersionData | None:
        """The latest version of ``iri``, else None (no history yet)."""

    @abstractmethod
    async def page(
        self, iri: str, *, before: int | None = None, limit: int = 50
    ) -> tuple[list[OntologyVersionData], int]:
        """Versions of ``iri`` newest first, numbered below ``before`` when given, at most
        ``limit``; and how many it has in all."""

    @abstractmethod
    async def get(self, iri: str, version_id: str) -> OntologyVersionData | None:
        """The version ``version_id`` of ``iri``'s live history, else None."""

    @abstractmethod
    async def latest(self, iris: list[str]) -> dict[str, int]:
        """The latest version number of each of ``iris`` with a live history."""

    @abstractmethod
    async def numbered(self, iri: str, number: int) -> OntologyVersionData | None:
        """The version numbered ``number`` of ``iri``'s live history, else None."""

    @abstractmethod
    async def contents(self, iri: str, number: int) -> list[VersionContent]:
        """What rebuilds version ``number``: the nearest checkpoint at or before it, then
        each version after it up to ``number``, oldest first."""

    @abstractmethod
    async def append(self, iri: str, workspace_id: str, version: NewVersion) -> OntologyVersionData:
        """Record ``version``, the next of ``iri``'s history (1 starts the history).
        ``OntologyChangedError`` when that number is taken: another save came first."""

    @abstractmethod
    async def discard(self, iri: str, version_id: str) -> None:
        """Take back a version whose content could not be written."""

    @abstractmethod
    async def retire(self, iri: str, when: datetime) -> None:
        """The ontology ``iri`` was deleted ``when``: its history is no longer read, and a
        new ontology at ``iri`` starts its own."""

    @abstractmethod
    async def purge(self, before: datetime) -> int:
        """Delete the histories retired before ``before``; how many."""


__all__ = ["OntologyGraphs", "OntologyRegistry", "OntologyVersions"]
