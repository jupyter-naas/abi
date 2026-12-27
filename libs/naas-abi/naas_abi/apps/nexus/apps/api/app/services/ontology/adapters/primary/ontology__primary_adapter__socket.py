"""A page follows the versions of the ontologies its workspace reads (#2200).

The socket event ``follow_ontologies`` (``{"workspace_id": ...}``) joins the Socket.IO room
of each ontology created in a workspace that the caller reads there, the creating workspace
and the ones it was given to alike, and leaves the rooms of the workspace followed before.
The server decides the list, as the routes do: the workspace's catalog
(``_catalog_refs_for_workspace``), then ``GetOntology`` and ``ListOntologyVersions`` on each.
It answers the latest version number of each, so a page tells what changed while it was
away. Each saved version then reaches the room (``ontology_versions_socket``)."""

from __future__ import annotations

import logging
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_versions_socket import (  # noqa: E501
    ontology_room,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_access import readable_paths
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import is_created_id

logger = logging.getLogger(__name__)

EVENT = "follow_ontologies"


async def followed_ontologies(service: Any, user_id: str, workspace_id: str) -> list[str]:
    """The IRIs of the created ontologies ``user_id`` reads the history of in ``workspace_id``."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
        ontology__primary_adapter__FastAPI as http,
    )

    refs = await http._catalog_refs_for_workspace(workspace_id, user_id)
    files = await service.list_ontology_files(catalog_refs=refs)
    created = [item.path for item in files if is_created_id(item.path)]
    if not created:
        return []
    readable = await readable_paths(user_id, workspace_id, created)
    listed = await authz.allowed_ids(
        "ListOntologyVersions", user=user_id, workspace=workspace_id, ids=created
    )
    return [iri for iri in created if iri in readable and iri in listed]


async def follow_ontologies(sid: str, data: Any) -> dict:
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
    from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime

    sio = runtime.sio
    workspace_id = data.get("workspace_id") if isinstance(data, dict) else None
    if not isinstance(workspace_id, str) or not workspace_id:
        return {"error": "workspace_id required"}
    async with sio.session(sid) as session:
        user_id = session.get("user_id")
    if not user_id:
        return {"error": "unauthorized"}
    try:
        service = ServiceRegistry.instance().ontology
        iris = await followed_ontologies(service, user_id, workspace_id)
        history = service.history
        versions = await history.latest(iris) if history is not None else {}
    except Exception:  # noqa: BLE001 - the page keeps working without live versions
        logger.exception("[WS] follow_ontologies failed workspace=%s", workspace_id)
        return {"error": "unavailable"}

    rooms = {ontology_room(iri) for iri in iris}
    async with sio.session(sid) as session:
        before = session.get("ontologies")
        session["ontologies"] = rooms
    for room in (before or set()) - rooms:
        await sio.leave_room(sid, room)
    for room in rooms - (before or set()):
        await sio.enter_room(sid, room)
    return {"workspace_id": workspace_id, "versions": versions}


def register(sio: Any) -> None:
    sio.on(EVENT, follow_ontologies)


__all__ = ["EVENT", "follow_ontologies", "followed_ontologies", "register"]
