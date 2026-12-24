"""Each saved version of a workspace ontology told to its workspace (#2200): the event
``ontology.version`` on the workspace's Socket.IO room, which spans every API process
through the engine's bus (``websocket.broadcast_manager``). The pages open on the ontology
show the new version without asking again; nothing else is sent (the ontology's IRI and
the version's number), and its members read the ontology anyway."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    OntologyVersionData,
)

EVENT = "ontology.version"


async def announce_to_workspace(
    ontology: CreatedOntologyData, version: OntologyVersionData
) -> None:
    if not ontology.workspace_id:
        return
    from naas_abi.apps.nexus.apps.api.app.services.websocket.service import WebSocketService

    await WebSocketService().broadcast_to_workspace(
        ontology.workspace_id, EVENT, {"ontology": ontology.iri, "version": version.number}
    )


__all__ = ["EVENT", "announce_to_workspace"]
