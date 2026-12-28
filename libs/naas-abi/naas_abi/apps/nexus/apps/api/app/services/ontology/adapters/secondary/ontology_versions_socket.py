"""Each saved version of a workspace ontology told to whoever reads it (#2200): the event
``ontology.version`` on the ontology's Socket.IO room (``ontology_room``), which spans
every API process through the engine's bus (``websocket.broadcast_manager``). A page joins
the rooms of the ontologies its workspace reads (``follow_ontologies``, checked against
the workspace's catalog), the creating workspace and the ones it was given to alike.

What is sent is what the history already shows a reader: the ontology's IRI, the version's
number, who saved it and what it did."""

from __future__ import annotations

from hashlib import sha256

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    OntologyVersionData,
)

EVENT = "ontology.version"


def ontology_room(iri: str) -> str:
    return f"ontology:{sha256(iri.encode('utf-8')).hexdigest()}"


def version_event(ontology: CreatedOntologyData, version: OntologyVersionData) -> dict:
    return {
        "ontology": ontology.iri,
        "label": ontology.label,
        "version": version.number,
        "action": version.action,
        "author_id": version.author_id,
        "author_name": version.author_name,
    }


async def announce_to_readers(ontology: CreatedOntologyData, version: OntologyVersionData) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime

    await runtime.sio.emit(
        EVENT, version_event(ontology, version), room=ontology_room(ontology.iri)
    )


__all__ = ["EVENT", "announce_to_readers", "ontology_room", "version_event"]
