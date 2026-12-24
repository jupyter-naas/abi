"""Wires the created ontologies' ports to their adapters (#1718).

The triple store is the only source of truth for ontologies: the registry (one entry per
created ontology) and the content (a named graph each) both read and write it, through
``TripleStoreService``. A derived read model (S6, #1737) wraps the registry here, never
in the service or the routes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyServiceUnavailableError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import (
    OntologyGraphs,
    OntologyRegistry,
)


def engine_triple_store() -> Any:
    """The engine's ``TripleStoreService``, read when a call needs it."""
    try:
        from naas_abi import ABIModule

        return ABIModule.get_instance().engine.services.triple_store
    except Exception as exc:
        raise OntologyServiceUnavailableError(
            "Triple store is not initialized. Load API through naas_abi.ABIModule."
        ) from exc


def triple_store_ontology_ports(
    triple_store: Callable[[], Any],
) -> tuple[OntologyRegistry, OntologyGraphs]:
    """The registry and the content of created ontologies, in the store ``triple_store``
    gives (a ``TripleStoreService``)."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_graphs_triple_store import (  # noqa: E501
        TripleStoreOntologyGraphs,
    )
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_registry_triple_store import (  # noqa: E501
        TripleStoreOntologyRegistry,
    )

    return TripleStoreOntologyRegistry(triple_store), TripleStoreOntologyGraphs(triple_store)


def projected_ontology_registry(registry: OntologyRegistry, projector: Any) -> OntologyRegistry:
    """``registry``, its writes projected into the graph read model (``projector``: an
    ``IGraphProjector``, #1737). The registry stays the source of truth."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_registry_projecting import (  # noqa: E501
        ProjectingOntologyRegistry,
    )

    return ProjectingOntologyRegistry(registry, projector)


def sql_ontology_versions() -> Any:
    """The version history of the ontologies (#2200), in Nexus's database: the engine the
    app runs on, read when a call needs it (it is made at startup)."""
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_versions_sql import (  # noqa: E501
        SqlOntologyVersions,
    )

    return SqlOntologyVersions(lambda: database.async_engine)


def socket_version_announcer() -> Any:
    """Each saved version told to the ontology's workspace (``ontology.version``)."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_versions_socket import (  # noqa: E501
        announce_to_workspace,
    )

    return announce_to_workspace


__all__ = [
    "engine_triple_store",
    "projected_ontology_registry",
    "socket_version_announcer",
    "sql_ontology_versions",
    "triple_store_ontology_ports",
]
