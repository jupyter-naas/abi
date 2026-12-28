"""The ontology registry, projected into the graph read model (#1737).

A decorator of ``OntologyRegistry``: every call goes to the registry it wraps (the
triple store's, the source of truth); after a successful ``add``, ``touch``, ``update``
or ``remove`` the read model is told (``IGraphProjector``), which projects the catalog row
at once and counts the ontology later. A projection that fails never fails the call.
The service and the routes never know it is there: ``ontology/factory.py`` wraps.
"""

from __future__ import annotations

import logging
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import IGraphProjector
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyRegistry

logger = logging.getLogger(__name__)


class ProjectingOntologyRegistry(OntologyRegistry):
    def __init__(self, registry: OntologyRegistry, projector: IGraphProjector) -> None:
        self.registry = registry
        self._projector = projector

    def list(self) -> list[CreatedOntologyData]:
        return self.registry.list()

    def get(self, iri: str) -> CreatedOntologyData | None:
        return self.registry.get(iri)

    def get_by_name(self, name: str) -> CreatedOntologyData | None:
        return self.registry.get_by_name(name)

    def exists(self, iri: str) -> bool:
        return self.registry.exists(iri)

    def add(self, entry: CreatedOntologyData) -> None:
        self.registry.add(entry)
        self._tell(lambda: self._projector.ontology_written(entry.iri), entry.iri)

    def touch(self, iri: str, when: datetime) -> None:
        self.registry.touch(iri, when)
        self._tell(lambda: self._projector.ontology_written(iri), iri)

    def update(self, entry: CreatedOntologyData) -> None:
        self.registry.update(entry)
        self._tell(lambda: self._projector.ontology_written(entry.iri), entry.iri)

    def remove(self, iri: str) -> None:
        self.registry.remove(iri)
        self._tell(lambda: self._projector.ontology_removed(iri), iri)

    @staticmethod
    def _tell(call, iri: str) -> None:
        try:
            call()
        except Exception as exc:  # noqa: BLE001 - a projection never fails the write
            logger.warning("Read model: projecting ontology %s failed (%s)", iri, exc)


__all__ = ["ProjectingOntologyRegistry"]
