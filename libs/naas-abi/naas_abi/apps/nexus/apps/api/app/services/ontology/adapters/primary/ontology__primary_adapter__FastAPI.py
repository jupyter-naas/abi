"""Ontology FastAPI primary adapter."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import (
    EVERY_ONTOLOGY,
    is_created_ontology,
    live_settings,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__dependencies import (  # noqa: E501
    get_ontology_service,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__schemas import (  # noqa: E501
    CreatedOntology,
    DeletedTerm,
    EntityCreate,
    ImportedOntology,
    ImportLimits,
    OntologyCreate,
    OntologyFileItem,
    OntologyFileStats,
    OntologyItem,
    OntologyOverviewAggregateStats,
    OntologyOverviewGraph,
    OntologyOverviewGraphEdge,
    OntologyOverviewGraphNode,
    OntologyOverviewStats,
    OntologyTypeCounts,
    OntologyUpdate,
    OntologyVersion,
    OntologyVersionComparison,
    OntologyVersionPage,
    RelationshipCreate,
    SavedToDrive,
    TermReference,
    TermUpdate,
    UpdatedOntology,
    UpdatedTerm,
    VersionRestore,
    VersionTermChange,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_drive import (
    save_to_workspace_drive,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_icons_postgres import (
    OntologyIconsPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.dictionary_cache import DICTIONARY_CACHE
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
    OntologyChangedError,
    OntologyFileNotFoundError,
    OntologyImportError,
    OntologyNameInvalidError,
    OntologyNameTakenError,
    OntologyParseError,
    OntologyPathNotFoundError,
    OntologyQueryError,
    OntologyReadOnlyError,
    OntologyServiceUnavailableError,
    OntologyTermNotFoundError,
    OntologyTooLargeError,
    OntologyVersionNotFoundError,
    TermReferenceData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_access import readable_paths
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_icons import (
    OntologyIconsService,
    valid_resource_iri,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    OntologyVersionData,
    TermChange,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import (
    ONTOLOGY_IMPORT_EXTENSIONS,
    ONTOLOGY_IMPORT_MAX_BYTES,
    OntologyService,
    remember_listing,
    remember_listings,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.sharing import (
    share_new_ontology,
    withdraw_ontology,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import (
    AccessTarget,
    AccessTargetInvalidError,
    AccessTargetRefusedError,
    authorize_targets,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from pydantic import BaseModel, Field


async def _drop_dictionary_after_writes(request: Request) -> AsyncIterator[None]:
    """A write here (a term, an import, a cache refresh) drops the kept dictionaries."""
    yield
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        DICTIONARY_CACHE.clear()


router = APIRouter(
    dependencies=[Depends(get_current_user_required), Depends(_drop_dictionary_after_writes)]
)


class OntologyFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


# ── Converters ────────────────────────────────────────────────────────────────


def _item_to_schema(item) -> OntologyItem:
    return OntologyItem(
        id=item.id,
        name=item.name,
        type=item.type,
        description=item.description,
        example=item.example,
        parent_id=item.parent_id,
        parent_name=item.parent_name,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _node_to_schema(node) -> OntologyOverviewGraphNode:
    return OntologyOverviewGraphNode(
        id=node.id,
        label=node.label,
        type=node.type,
        properties=node.properties,
    )


def _edge_to_schema(edge) -> OntologyOverviewGraphEdge:
    return OntologyOverviewGraphEdge(
        id=edge.id,
        source=edge.source,
        target=edge.target,
        type=edge.type,
        label=edge.label,
        properties=edge.properties,
    )


async def ontology_catalog_scope(
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> list[str]:
    """What the caller reads of the workspace's ontologies: its enabled files that
    IAM lets them get (``GetOntology`` on each, ``ontology_access.readable_paths``),
    as their paths. Every route reads through it, so a Deny on one ontology takes
    it out of every list, dictionary and overview, and a path outside it is not
    found. The route's own guard has already authorized the caller for the
    workspace (it runs before this)."""
    # Listed once for the request: the route reads the same files again by these paths.
    remember_listings()
    refs = await _catalog_refs_for_workspace(workspace_id, current_user)
    files = await ontology_service.list_ontology_files(catalog_refs=refs)
    readable = await readable_paths(current_user, workspace_id, [f.path for f in files])
    narrowed = [f for f in files if f.path in readable]
    paths = [f.path for f in narrowed]
    remember_listing(paths, narrowed)
    return paths


async def _catalog_refs_for_workspace(workspace_id: str, user: Any = None) -> list[str]:
    """The ontology refs the workspace offers ("<W> access", ``OfferOntologies``) that
    IAM lets the caller use there (``UseOntology``): what every route reads from. A
    workspace whose access policy is no allow-list yet reads its stored list, as before
    the offer. The service lists the platform ontology beside them (#2234,
    ``list_ontology_files``); a module's file, it is read only (409 on ``/entity``)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

    container = await AUTHZ.container_of(workspace_id) if user is not None else None
    offer = await AUTHZ.offer_of(container) if container else None
    if offer is not None:
        refs = sorted(offer.ontology_refs())
        if EVERY_ONTOLOGY in refs:
            # Every file of the catalog (#2016), each decided by IAM as a named one would be,
            # beside what the offer names by IRI (created ontologies, #1718).
            refs = sorted((set(refs) - {EVERY_ONTOLOGY}) | set(await _every_ref()))
        allowed = await AUTHZ.allowed_ids(
            "UseOntology", user=user, workspace=workspace_id, ids=refs
        )
        return [ref for ref in refs if ref in allowed]
    return await _stored_refs(workspace_id)


async def _every_ref() -> list[str]:
    """Each ontology file of the catalog by the ref Settings › Ontologies names it
    (``ontology_entries``): what a workspace offering every file reads. Not the ontologies
    created in workspaces: each is given by its IRI (#1718)."""
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.resource_access import (  # noqa: E501
        ontology_entries,
    )

    entries = await ontology_entries(ServiceRegistry.instance().ontology)
    return sorted(entry["id"] for entry in entries if not is_created_ontology(entry))


async def _stored_refs(workspace_id: str) -> list[str]:
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.resource_access_postgres import (
        load_resource_policy,
    )

    async with AsyncSessionLocal() as db:
        saved = await load_resource_policy(db, workspace_id, "ontologies")
    return list(saved.data["enabled"])


async def _require_catalog_path(
    ontology_path: str,
    catalog_refs: list[str] | None,
    ontology_service: OntologyService,
) -> None:
    files = await ontology_service.list_ontology_files(catalog_refs=catalog_refs)
    if ontology_path not in {item.path for item in files}:
        raise OntologyPathNotFoundError(f"Ontology path not found: {ontology_path}")


def _attachment(filename: str) -> str:
    """A ``Content-Disposition`` for ``filename``, as ``FileResponse`` writes it."""
    fallback = "".join(
        char if char.isascii() and char.isprintable() and char not in '"\\' else "_"
        for char in filename
    )
    header = f'attachment; filename="{fallback}"'
    if fallback != filename:
        header += f"; filename*=utf-8''{quote(filename)}"
    return header


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("", dependencies=[guard("ListOntologies", literal="-")])
async def list_ontology_items(
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """List all ontology items (OWL Classes and Object Properties)."""
    try:
        items = await ontology_service.list_items(catalog_refs=catalog_refs)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"items": [_item_to_schema(i) for i in items]}


@router.get("/dictionary", dependencies=[guard("ListOntologies", literal="-")])
async def workspace_dictionary(
    request: Request,
    workspace_id: str = Query(..., min_length=1),
    fresh: bool = Query(False, description="Build it again (after an edit made in Nexus)"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> Response:
    """Complete dictionary of the workspace's visible ontology file catalog, kept encoded
    while its files stay the same (``dictionary_cache``); an unchanged one answers 304."""

    async def build() -> dict[str, Any]:
        value = await ontology_service.workspace_dictionary(catalog_refs=catalog_refs)
        body = json.dumps(jsonable_encoder(value), separators=(",", ":")).encode()
        return {"body": body, "etag": '"' + hashlib.sha256(body).hexdigest()[:32] + '"'}

    try:
        files = await ontology_service.list_ontology_files(catalog_refs=catalog_refs)
        kept = await DICTIONARY_CACHE.get(catalog_refs, [f.path for f in files], build, fresh=fresh)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    # The browser asks again each time (no-cache) and reads its own copy while unchanged.
    headers = {"ETag": kept["etag"], "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == kept["etag"]:
        return Response(status_code=304, headers=headers)
    return Response(content=kept["body"], media_type="application/json", headers=headers)


class BfoBucketRefresh(BaseModel):
    iri: str = Field(min_length=1, max_length=8192)


@router.post("/bfo-bucket/refresh", dependencies=[guard("RefreshOntologyCache", literal="-")])
async def refresh_bfo_bucket(
    data: BfoBucketRefresh,
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """Clear the cached BFO bucket of one class and resolve it again."""
    try:
        bucket = await ontology_service.refresh_bfo_bucket(data.iri, catalog_refs=catalog_refs)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    DICTIONARY_CACHE.clear()
    return {"iri": data.iri, "bfoBucket": bucket}


@router.get("/process-slices", dependencies=[guard("GetOntology", id="path")])
async def list_process_slices(
    path: str = Query(..., min_length=1, max_length=4096),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """Process slices consolidated into one workspace ontology file."""
    return {"items": await ontology_service.process_slices(path, catalog_refs=catalog_refs)}


@router.get("/classes", dependencies=[guard("ListOntologies", literal="-")])
async def list_classes(
    ontology_path: str | None = Query(None, alias="ontology_path"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """List ontology classes by file path (or all when omitted)."""
    try:
        items = await ontology_service.list_classes(
            ontology_path=ontology_path, catalog_refs=catalog_refs
        )
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"items": [_item_to_schema(i) for i in items]}


@router.get("/relationships", dependencies=[guard("ListOntologies", literal="-")])
async def list_relations(
    ontology_path: str | None = Query(None, alias="ontology_path"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """List ontology object properties by file path (or all when omitted)."""
    try:
        items = await ontology_service.list_relations(
            ontology_path=ontology_path, catalog_refs=catalog_refs
        )
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"items": [_item_to_schema(i) for i in items]}


@router.get("/ontologies", dependencies=[guard("ListOntologies", literal="-")])
async def list_ontology_files(
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """List the workspace's ontologies: the modules' files and the ones created in
    workspaces (``source``), and whether the caller may add to each (``editable``: a
    created one of this workspace, for its writers)."""
    try:
        items = await ontology_service.list_ontology_files(catalog_refs=catalog_refs)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    created = {i.path for i in items if getattr(i, "source", "module") == "workspace"}
    writer = bool(created) and await authz.allowed(
        "CreateOntologyEntity", user=current_user, workspace=workspace_id, id="-"
    )
    counted = await ontology_service.ontology_stats([i.path for i in items])
    return {
        "items": [
            OntologyFileItem(
                name=i.name,
                path=i.path,
                module_name=i.module_name,
                submodule_name=i.submodule_name,
                description=i.description,
                license=i.license,
                contributors=i.contributors,
                date=i.date,
                imports=i.imports,
                source="workspace" if i.path in created else "module",
                iri=getattr(i, "iri", None),
                workspace_id=getattr(i, "workspace_id", None),
                editable=writer and i.path in created and i.workspace_id == workspace_id,
                stats=_file_stats(counted.get(i.path)),
            )
            for i in items
        ]
    }


def _file_stats(stats: Any) -> OntologyFileStats | None:
    if stats is None or not stats.data:
        return None
    data = stats.data
    return OntologyFileStats(
        types=int(data.get("types") or 0),
        label=int(data.get("label") or 0),
        definition=int(data.get("definition") or 0),
        example=int(data.get("example") or 0),
        coverage=data.get("coverage"),
        computed_at=stats.computed_at.isoformat(),
    )


# Creating an ontology given to others at once: each target is decided inline
# (``workspaces/access_targets``), then written by Nexus (``ontology/sharing``).
@router.post(
    "/ontologies",
    dependencies=[
        guard("CreateOntologyEntity", literal="-"),
        declares("UpdateResourceAccess"),
        declares("UpdateOrganization"),
    ],
)
async def create_ontology(
    payload: OntologyCreate,
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> CreatedOntology:
    """Create an ontology, ``<namespace><Name>``: a named graph headed by an
    ``owl:Ontology``, in the workspace, given to it and to the ``access`` targets (other
    workspaces the caller administers, the organization for its admins; each to read).
    400 for a name that gives none (``Graph`` is reserved), 409 when it is taken, 403 or
    422 for a target refused, before anything is made."""
    if any(t.access != "read" for t in payload.access):
        raise HTTPException(
            status_code=422,
            detail="An ontology is given to read: the workspace that makes it edits it.",
        )
    try:
        targets = await authorize_targets(
            current_user,
            workspace_id,
            "ontologies",
            [AccessTarget(t.kind, t.id, t.access) for t in payload.access],
        )
    except AccessTargetRefusedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AccessTargetInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        created = await ontology_service.create_ontology(
            namespace=live_settings().ontology_namespace(),
            workspace_id=workspace_id,
            user_id=str(current_user.id),
            name=payload.name,
            label=payload.label,
            description=payload.description,
        )
    except OntologyNameInvalidError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OntologyNameTakenError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    try:
        await share_new_ontology(current_user, workspace_id, created.iri, targets)
    except Exception as exc:
        # Nothing half made: the grants written were taken back, the ontology goes too.
        await ontology_service.discard_ontology(created.iri)
        if isinstance(exc, PermissionDeniedError):
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        raise
    await record_activity(
        workspace_id, "created", "ontology", created.iri, created.label, label=created.label
    )
    return CreatedOntology(**_created_fields(created))


def _created_fields(entry: CreatedOntologyData) -> dict[str, Any]:
    """What ``CreatedOntology`` says of a registry entry."""
    return {
        "iri": entry.iri,
        "name": entry.name,
        "label": entry.label,
        "description": entry.description,
        "path": entry.iri,
        "workspace_id": entry.workspace_id,
        "created": entry.created,
    }


@router.get("/overview/stats", dependencies=[guard("GetOntology", id="ontology_path")])
async def get_ontology_overview_stats(
    ontology_path: str = Query(..., alias="ontology_path", min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyOverviewStats:
    """Return element counts for a specific ontology path."""
    try:
        await _require_catalog_path(ontology_path, catalog_refs, ontology_service)
        stats = await ontology_service.get_overview_stats(ontology_path=ontology_path)
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(
            status_code=500, detail="Failed to compute ontology overview stats"
        ) from exc
    return OntologyOverviewStats(
        name=stats.name,
        path=stats.path,
        total_items=stats.total_items,
        classes=stats.classes,
        object_properties=stats.object_properties,
        data_properties=stats.data_properties,
        named_individuals=stats.named_individuals,
        imports=stats.imports,
    )


@router.get("/overview/stats/all", dependencies=[guard("ListOntologies", literal="-")])
async def get_all_ontologies_overview_stats(
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyOverviewAggregateStats:
    """Return consolidated overview stats across the workspace catalog."""
    try:
        stats = await ontology_service.get_all_overview_stats(catalog_refs=catalog_refs)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(
            status_code=500, detail="Failed to compute consolidated ontology overview stats"
        ) from exc
    return OntologyOverviewAggregateStats(
        name=stats.name,
        path=stats.path,
        ontologies_count=stats.ontologies_count,
        total_items=stats.total_items,
        classes=stats.classes,
        object_properties=stats.object_properties,
        data_properties=stats.data_properties,
        named_individuals=stats.named_individuals,
        imports=stats.imports,
    )


@router.get("/counts/types", dependencies=[guard("ListOntologies", literal="-")])
async def get_ontology_type_counts(
    ontology_path: str | None = Query(None, alias="ontology_path"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyTypeCounts:
    """Return counts for owl:NamedIndividual and owl:DatatypeProperty."""
    try:
        counts = await ontology_service.get_type_counts(
            ontology_path=ontology_path, catalog_refs=catalog_refs
        )
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(
            status_code=500, detail="Failed to compute ontology type counts"
        ) from exc
    return OntologyTypeCounts(
        name=counts.name,
        path=counts.path,
        data_properties=counts.data_properties,
        named_individuals=counts.named_individuals,
    )


@router.get("/overview/graph", dependencies=[guard("ListOntologies", literal="-")])
async def get_ontology_overview_graph(
    ontology_path: str | None = Query(None, alias="ontology_path"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyOverviewGraph:
    """Return ontology dependency graph based on owl:imports relations."""
    try:
        graph = await ontology_service.get_overview_graph(
            ontology_path=ontology_path, catalog_refs=catalog_refs
        )
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(
            status_code=500,
            detail={
                "message": "Failed to compute ontology overview graph",
                "mode": "single_ontology" if ontology_path else "imports_overview",
                "ontology_path": ontology_path,
                "error": str(exc),
            },
        ) from exc
    return OntologyOverviewGraph(
        nodes=[_node_to_schema(n) for n in graph.nodes],
        edges=[_edge_to_schema(e) for e in graph.edges],
        prefixes=graph.prefixes,
    )


@router.get("/overview/parents", dependencies=[guard("GetOntology", id="ontology_path")])
async def get_class_parents(
    ontology_path: str = Query(..., alias="ontology_path"),
    class_iris: list[str] = Query(..., alias="class_iris"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyOverviewGraph:
    """Return direct rdfs:subClassOf parents for the given class IRIs."""
    try:
        await _require_catalog_path(ontology_path, catalog_refs, ontology_service)
        result = await ontology_service.get_class_parents(
            class_iris=class_iris,
            ontology_path=ontology_path,
            catalog_refs=catalog_refs,
        )
    except OntologyQueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return OntologyOverviewGraph(
        nodes=[_node_to_schema(n) for n in result.nodes],
        edges=[_edge_to_schema(e) for e in result.edges],
    )


@router.get("/overview/hierarchy", dependencies=[guard("GetOntology", id="ontology_path")])
async def get_subclassof_hierarchy(
    ontology_path: str = Query(..., alias="ontology_path"),
    class_iris: list[str] = Query(..., alias="class_iris"),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyOverviewGraph:
    """Return the full rdfs:subClassOf hierarchy starting from class_iris.

    Each returned node has a precomputed `level` (1-based) in its `properties`
    dict, so the frontend can group nodes by level without recomputing BFS.
    """
    try:
        await _require_catalog_path(ontology_path, catalog_refs, ontology_service)
        result = await ontology_service.get_subclassof_hierarchy(
            class_iris=class_iris,
            ontology_path=ontology_path,
            catalog_refs=catalog_refs,
        )
    except OntologyQueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return OntologyOverviewGraph(
        nodes=[_node_to_schema(n) for n in result.nodes],
        edges=[_edge_to_schema(e) for e in result.edges],
    )


@router.post("/cache/clear", dependencies=[guard("RefreshOntologyCache", literal="-")])
async def clear_ontology_cache(
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """Refresh permission-keyed local graph snapshots after workspace authorization."""
    await ontology_service.clear_cache(catalog_refs=catalog_refs)
    return {"success": True}


async def _editable(
    ontology: str | None,
    workspace_id: str,
    catalog_refs: list[str],
    ontology_service: OntologyService,
):
    """The created ontology a term goes to: one the workspace reads (404 else) and
    made (a module's, or one given here to read, is read-only: 409)."""
    try:
        if ontology:
            await _require_catalog_path(ontology, catalog_refs, ontology_service)
        return await ontology_service.editable_ontology(ontology, workspace_id)
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _term_errors(exc: Exception) -> HTTPException:
    """A term refused: taken, or the ontology changed since the caller read it (409);
    unknown in the ontology (404), else not one (400)."""
    if isinstance(exc, (OntologyNameTakenError, OntologyChangedError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (OntologyTermNotFoundError, OntologyVersionNotFoundError)):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.post("/entity", dependencies=[guard("CreateOntologyEntity", literal="-")])
async def create_entity(
    data: EntityCreate,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyItem:
    """Add a class to an ontology created in this workspace (``ontology``: its IRI),
    saved in its named graph. A module ontology is read-only (409)."""
    target = await _editable(data.ontology, workspace_id, catalog_refs, ontology_service)
    try:
        item = await ontology_service.add_class(
            target,
            name=data.name,
            description=data.description,
            base_class=data.base_class,
            base_version=data.base_version,
        )
    except (
        OntologyNameInvalidError,
        OntologyNameTakenError,
        OntologyQueryError,
        OntologyChangedError,
    ) as exc:
        raise _term_errors(exc) from exc
    await record_activity(workspace_id, "created", "ontology", item.id, data.name)
    return _item_to_schema(item)


@router.post("/relationship", dependencies=[guard("CreateOntologyEntity", literal="-")])
async def create_relationship(
    data: RelationshipCreate,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyItem:
    """Add an object property to an ontology created in this workspace, saved in its
    named graph. A module ontology is read-only (409)."""
    target = await _editable(data.ontology, workspace_id, catalog_refs, ontology_service)
    try:
        item = await ontology_service.add_object_property(
            target,
            name=data.name,
            description=data.description,
            base_property=data.base_property,
            domain=data.domain,
            range_=data.range,
            base_version=data.base_version,
        )
    except (
        OntologyNameInvalidError,
        OntologyNameTakenError,
        OntologyQueryError,
        OntologyChangedError,
    ) as exc:
        raise _term_errors(exc) from exc
    await record_activity(workspace_id, "created", "ontology", item.id, data.name)
    return _item_to_schema(item)


def _references(found: list[TermReferenceData]) -> list[TermReference]:
    return [TermReference(iri=r.iri, label=r.label, type=r.type) for r in found]


@router.patch("/terms", dependencies=[guard("UpdateOntologyEntity", literal="-")])
async def update_term(
    data: TermUpdate,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> UpdatedTerm:
    """Change a term of an ontology of this workspace (made or imported in it): its label,
    definition, parents, and a property's domain and range; what is given changes, nothing
    else. 404 for a term it does not declare, 409 for a module's or one given to read."""
    target = await _editable(data.ontology, workspace_id, catalog_refs, ontology_service)
    try:
        item, changed = await ontology_service.update_term(
            target,
            data.iri,
            label=data.label,
            definition=data.definition,
            parents=data.parents,
            domain=data.domain,
            range_=data.range,
            base_version=data.base_version,
        )
    except (OntologyTermNotFoundError, OntologyQueryError, OntologyChangedError) as exc:
        raise _term_errors(exc) from exc
    if changed:
        await record_activity(workspace_id, "updated", "ontology", item.id, item.name)
    return UpdatedTerm(
        **_item_to_schema(item).model_dump(),
        changed=changed,
        version=await _latest(target, ontology_service),
    )


@router.get("/terms/references", dependencies=[guard("GetOntology", id="ontology")])
async def list_term_references(
    ontology: str = Query(..., min_length=1, max_length=4096),
    iri: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """The terms of the ontology that name ``iri``: what deleting it takes from them,
    said before it is deleted."""
    target = await _editable(ontology, workspace_id, catalog_refs, ontology_service)
    try:
        found = await ontology_service.term_references(target, iri)
    except (OntologyTermNotFoundError, OntologyQueryError) as exc:
        raise _term_errors(exc) from exc
    return {"items": _references(found)}


@router.delete("/terms", dependencies=[guard("DeleteOntologyEntity", literal="-")])
async def delete_term(
    ontology: str = Query(..., min_length=1, max_length=4096),
    iri: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    base_version: int | None = Query(None, ge=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> DeletedTerm:
    """Delete a term of an ontology of this workspace, with every axiom naming it. 404 for
    a term it does not declare (nothing changes, no activity)."""
    target = await _editable(ontology, workspace_id, catalog_refs, ontology_service)
    try:
        found = await ontology_service.delete_term(target, iri, base_version=base_version)
    except (OntologyTermNotFoundError, OntologyQueryError, OntologyChangedError) as exc:
        raise _term_errors(exc) from exc
    await record_activity(workspace_id, "deleted", "ontology", iri)
    return DeletedTerm(
        iri=iri, references=_references(found), version=await _latest(target, ontology_service)
    )


@router.patch("/ontologies", dependencies=[guard("UpdateOntology", literal="-")])
async def update_ontology(
    payload: OntologyUpdate,
    ontology: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> UpdatedOntology:
    """Change the label or the description of an ontology of this workspace (its catalog
    entry and its header). Its name and IRI stay."""
    target = await _editable(ontology, workspace_id, catalog_refs, ontology_service)
    try:
        updated, changed = await ontology_service.update_ontology(
            target,
            label=payload.label,
            description=payload.description,
            base_version=payload.base_version,
        )
    except (OntologyQueryError, OntologyChangedError) as exc:
        raise _term_errors(exc) from exc
    if changed:
        await record_activity(
            workspace_id, "updated", "ontology", updated.iri, updated.label, label=updated.label
        )
    return UpdatedOntology(
        **_created_fields(updated),
        changed=changed,
        version=await _latest(updated, ontology_service),
    )


@router.delete("/ontologies", dependencies=[guard("DeleteOntology", literal="-")])
async def delete_ontology(
    ontology: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """Delete an ontology of this workspace: the access given to every workspace first
    (its own, the ones given it, its organization's), then its catalog entry and its
    content. Its version history is read by nobody from then on, and purged 30 days
    later (#2200). A module's, or one given here to read, is read-only (409)."""
    target = await _editable(ontology, workspace_id, catalog_refs, ontology_service)
    try:
        await withdraw_ontology(current_user, target.iri)
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    await ontology_service.delete_ontology(target)
    await record_activity(
        workspace_id, "deleted", "ontology", target.iri, target.label, label=target.label
    )
    return {"iri": target.iri, "deleted": True}


# ── Version history (#2200) ───────────────────────────────────────────────────────────


async def _latest(ontology: CreatedOntologyData, ontology_service: OntologyService) -> int | None:
    """The latest version's number, for the next change to name (``base_version``)."""
    head = await ontology_service.head_version(ontology)
    return head.number if head is not None else None


async def _versioned(
    ontology: str, catalog_refs: list[str], ontology_service: OntologyService
) -> CreatedOntologyData:
    """The ontology whose history is read: one the caller reads in the workspace (404
    else) and made or imported in a workspace (a module's follows its package: 404). Its
    access rules are its versions': who no longer reads it reads none of them."""
    try:
        await _require_catalog_path(ontology, catalog_refs, ontology_service)
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    entry = await ontology_service.created_ontology(ontology)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"{Path(ontology).name} is a module ontology: its versions are its package's.",
        )
    return entry


def _version(version: OntologyVersionData) -> OntologyVersion:
    return OntologyVersion(
        id=version.id,
        number=version.number,
        author_id=version.author_id,
        author_name=version.author_name,
        created_at=version.created_at.replace(tzinfo=UTC),
        action=version.action,
        subject=version.subject,
        subject_label=version.subject_label,
        restored_from=version.restored_from,
        triples=version.triples,
        removed_count=version.removed_count,
        added_count=version.added_count,
    )


def _term_changes(found: list[TermChange]) -> list[VersionTermChange]:
    return [
        VersionTermChange(iri=t.iri, label=t.label, type=t.type, properties=list(t.properties))
        for t in found
    ]


@router.get("/versions", dependencies=[guard("ListOntologyVersions", id="ontology")])
async def list_ontology_versions(
    ontology: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    before: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=200),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyVersionPage:
    """The versions of an ontology of a workspace, newest first, ``limit`` at a time
    (``before``: the ``next_before`` of the page read). One that predates the history
    gets its first version now: its content."""
    entry = await _versioned(ontology, catalog_refs, ontology_service)
    items, total = await ontology_service.list_versions(entry, before=before, limit=limit)
    latest = await _latest(entry, ontology_service)
    last = items[-1].number if items else None
    return OntologyVersionPage(
        items=[_version(v) for v in items],
        total=total,
        latest=latest,
        next_before=last if last is not None and last > 1 and len(items) == limit else None,
    )


@router.get("/versions/compare", dependencies=[guard("GetOntologyVersion", id="ontology")])
async def compare_ontology_versions(
    ontology: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    target: str = Query(..., min_length=1, max_length=64),
    base: str | None = Query(None, min_length=1, max_length=64),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> OntologyVersionComparison:
    """The terms added, removed and changed from ``base`` (default: the version before)
    to ``target``. 404 for a version the ontology's history does not hold."""
    entry = await _versioned(ontology, catalog_refs, ontology_service)
    try:
        found = await ontology_service.compare_versions(entry, target, base)
    except OntologyVersionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return OntologyVersionComparison(
        base=_version(found.base) if found.base is not None else None,
        target=_version(found.target),
        added=_term_changes(found.added),
        removed=_term_changes(found.removed),
        changed=_term_changes(found.changed),
        triples_added=found.triples_added,
        triples_removed=found.triples_removed,
    )


@router.get("/versions/export", dependencies=[guard("GetOntologyVersion", id="ontology")])
async def export_ontology_version(
    ontology: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    version: str = Query(..., min_length=1, max_length=64),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> Response:
    """A version of the ontology as Turtle, ``<Name>-v<number>.ttl``: what it held when it
    was saved."""
    entry = await _versioned(ontology, catalog_refs, ontology_service)
    try:
        export = await ontology_service.version_turtle(entry, version)
    except OntologyVersionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=export.content or b"",
        media_type="text/turtle; charset=utf-8",
        headers={"Content-Disposition": _attachment(export.filename)},
    )


@router.post("/versions/restore", dependencies=[guard("RestoreOntologyVersion", literal="-")])
async def restore_ontology_version(
    payload: VersionRestore,
    ontology: str = Query(..., min_length=1, max_length=4096),
    workspace_id: str = Query(..., min_length=1),
    version: str = Query(..., min_length=1, max_length=64),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> UpdatedOntology:
    """Give an ontology of this workspace the content of one of its versions again: a new
    version, the later ones kept (``changed`` false and no version when it holds that
    already). 409 for a module's, one given here to read, or a ``base_version`` that is
    no longer the latest; 404 for a version its history does not hold."""
    target = await _editable(ontology, workspace_id, catalog_refs, ontology_service)
    try:
        restored, changed = await ontology_service.restore_version(
            target, version, base_version=payload.base_version
        )
    except (OntologyVersionNotFoundError, OntologyChangedError) as exc:
        raise _term_errors(exc) from exc
    if changed:
        await record_activity(
            workspace_id, "updated", "ontology", restored.iri, restored.label, label=restored.label
        )
    return UpdatedOntology(
        **_created_fields(restored),
        changed=changed,
        version=await _latest(restored, ontology_service),
    )


@router.get("/import/limits", dependencies=[guard("ListOntologies", literal="-")])
async def ontology_import_limits() -> ImportLimits:
    """The formats and the size an import accepts, shown before a file is chosen."""
    return ImportLimits(
        formats=list(ONTOLOGY_IMPORT_EXTENSIONS), max_bytes=ONTOLOGY_IMPORT_MAX_BYTES
    )


@router.post("/import", dependencies=[guard("ImportOntology", literal="-")])
async def import_ontology_file(
    file: UploadFile = File(..., description="Ontology file (.ttl, .owl, .rdf, .nt, .n3, .jsonld)"),
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> ImportedOntology:
    """Import an ontology file into the workspace: every triple of it saved at the IRI of
    the ``owl:Ontology`` it declares, listed in the catalog, given to the workspace. 400
    for a file that is not accepted or does not parse, 413 past the size limit, 409 for an
    IRI taken; nothing is saved then."""
    content = await file.read(ONTOLOGY_IMPORT_MAX_BYTES + 1)
    try:
        imported = await ontology_service.import_ontology(
            namespace=live_settings().ontology_namespace(),
            workspace_id=workspace_id,
            user_id=str(current_user.id),
            content=content,
            filename=file.filename or "",
        )
    except OntologyTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except (OntologyImportError, OntologyParseError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OntologyNameTakenError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    entry = imported.entry
    try:
        await share_new_ontology(current_user, workspace_id, entry.iri, [])
    except Exception as exc:
        # Nothing half made: the ontology goes when its workspace cannot be given it.
        await ontology_service.discard_ontology(entry.iri)
        if isinstance(exc, PermissionDeniedError):
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        raise
    await record_activity(
        workspace_id, "created", "ontology", entry.iri, entry.label, label=entry.label
    )
    return ImportedOntology(
        **_created_fields(entry),
        source_file=entry.source_file or "",
        triples=imported.triples,
        classes=imported.classes,
        properties=imported.properties,
    )


@router.get("/export", dependencies=[guard("ExportOntology", id="ontology_path")])
async def export_ontology_file(
    ontology_path: str = Query(..., alias="ontology_path", min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> Response:
    """Export a selected ontology file as attachment."""
    try:
        await _require_catalog_path(ontology_path, catalog_refs, ontology_service)
        export = await ontology_service.export_ontology(ontology_path=ontology_path)
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Ontology file does not exist") from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if export.path is not None:
        return FileResponse(
            path=str(export.path),
            filename=export.filename,
            media_type="application/octet-stream",
        )
    # A remote module's ontology, or a created one, has no file: its text is the download.
    return Response(
        content=export.content or b"",
        media_type="application/octet-stream",
        headers={"Content-Disposition": _attachment(export.filename)},
    )


@router.post(
    "/ontologies/drive",
    dependencies=[guard("ExportOntology", id="ontology_path"), declares("PutFile")],
)
async def save_ontology_to_drive(
    ontology_path: str = Query(..., alias="ontology_path", min_length=1),
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
    files_service: Any = Depends(get_files_service),
) -> SavedToDrive:
    """Save an ontology into the workspace drive: a created one as Turtle,
    ``<OntologyName>.ttl`` (a module's as its file), at the drive's root, replacing a
    file of that name. Files' rule applies: the caller puts files there (``PutFile``)."""
    try:
        await _require_catalog_path(ontology_path, catalog_refs, ontology_service)
        export = await ontology_service.export_ontology(ontology_path=ontology_path)
    except OntologyPathNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OntologyFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Ontology file does not exist") from exc
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if export.content is not None:
        content = export.content
    elif export.path is not None:
        content = export.path.read_bytes()
    else:
        raise HTTPException(status_code=404, detail="Ontology file does not exist")
    saved = await save_to_workspace_drive(
        current_user, workspace_id, export.filename, content, files_service
    )
    return SavedToDrive(name=saved.name, path=saved.path, size=saved.size)


# Workspace-shared UI icons. Reads and writes use the same permitted catalog as the dictionary.
class OntologyIconUpdate(BaseModel):
    kind: str = Field(min_length=1, max_length=24)
    resource_id: str = Field(min_length=1, max_length=8192)
    icon: str | None = Field(default=None, max_length=2048)


OBJECT_IMAGE_DIR = Path(__file__).resolve().parents[5] / "uploads" / "object-images"
OBJECT_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"}
MAX_OBJECT_IMAGE_BYTES = 5 * 1024 * 1024


def get_ontology_icons_service() -> OntologyIconsService:
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

    return OntologyIconsService(OntologyIconsPostgres(AsyncSessionLocal))


@router.get("/icons", dependencies=[guard("ListIcons", literal="-")])
async def list_ontology_icons(
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    icons_service: OntologyIconsService = Depends(get_ontology_icons_service),
) -> dict:
    can_edit = await authz.allowed("UpdateIcons", user=current_user, workspace=workspace_id, id="-")
    return {"items": await icons_service.list_icons(workspace_id, None), "can_edit": can_edit}


@router.put("/icons", dependencies=[declares("UpdateIcons")])
async def save_ontology_icon(
    updates: OntologyIconUpdate,
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    ontology_service: OntologyService = Depends(get_ontology_service),
    icons_service: OntologyIconsService = Depends(get_ontology_icons_service),
) -> dict:
    await authz.require(
        "UpdateIcons", user=current_user, workspace=workspace_id, id=updates.resource_id
    )
    if updates.kind != "file" and valid_resource_iri(updates.resource_id):
        allowed: set[tuple[str, str]] = set()
    else:
        # What the caller reads of the workspace's ontologies, as every read route.
        refs = await ontology_catalog_scope(workspace_id, current_user, ontology_service)
        dictionary = await ontology_service.workspace_dictionary(catalog_refs=refs)
        files = await ontology_service.list_ontology_files(catalog_refs=refs)
        allowed = {(item["type"], item["id"]) for item in dictionary["items"]}
        allowed.update(("file", item.path) for item in files)
    try:
        await icons_service.save_icon(
            workspace_id, current_user.id, allowed, updates.kind, updates.resource_id, updates.icon
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"kind": updates.kind, "resource_id": updates.resource_id, "icon": updates.icon}


@router.post("/icons/upload", dependencies=[guard("UpdateIcons", literal="-")])
async def upload_object_image(
    workspace_id: str = Query(..., min_length=1),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user_required),
) -> dict:
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in OBJECT_IMAGE_EXTENSIONS:
        raise HTTPException(
            status_code=400, detail="Upload a PNG, JPG, GIF, WEBP, SVG, or AVIF image."
        )
    content = await file.read()
    if len(content) > MAX_OBJECT_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Image must be 5MB or smaller.")
    OBJECT_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{workspace_id}-{os.urandom(8).hex()}{ext}"
    path = OBJECT_IMAGE_DIR / filename
    path.write_bytes(content)
    return {"url": f"/uploads/object-images/{filename}"}
