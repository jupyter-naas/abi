from pathlib import Path

from naas_abi_core import logger
from naas_abi_core.module.Module import BaseModule
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService

_SERVICES = Path(__file__).resolve().parents[2] / "services"


def core_ontologies() -> list[str]:
    """The kernel services' own ontologies, which no module lists: the event
    log's (``EventOntology``), each service's event types (``*EventOntology``)
    and IAM's actions (``ActionOntology``, ``EngineActionTypes``,
    ``ActionEventOntology``), so the store knows the types Activity records and
    Permissions grants (ADR 20261209_activity_permissions_bridge, #1865)."""
    return sorted(str(path) for path in _SERVICES.glob("*/ontologies/modules/*.ttl"))


class EngineOntologyLoader:
    @classmethod
    def load_ontologies(
        cls, triple_store: TripleStoreService, modules: list[BaseModule]
    ) -> None:
        """Load the core services' ontologies, then each module's, into the
        schema graph. Idempotent: ``load_schema`` writes a file only when its
        content changed since it was last loaded."""
        logger.debug("Loading ontologies")
        loaded: set[str] = set()
        paths = [
            *core_ontologies(),
            *(ontology for module in modules for ontology in module.ontologies),
        ]
        for ontology in paths:
            if ontology in loaded:
                continue
            loaded.add(ontology)
            triple_store.load_schema(ontology)
