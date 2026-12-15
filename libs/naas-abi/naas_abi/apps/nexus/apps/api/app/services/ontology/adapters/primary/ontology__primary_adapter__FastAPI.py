"""Ontology FastAPI primary adapter."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import EVERY_ONTOLOGY
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__dependencies import (  # noqa: E501
    get_ontology_service,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__schemas import (  # noqa: E501
    EntityCreate,
    ImportRequest,
    OntologyFileItem,
    OntologyItem,
    OntologyOverviewAggregateStats,
    OntologyOverviewGraph,
    OntologyOverviewGraphEdge,
    OntologyOverviewGraphNode,
    OntologyOverviewStats,
    OntologyTypeCounts,
    ReferenceClass,
    ReferenceOntology,
    ReferenceProperty,
    RelationshipCreate,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_icons_postgres import (
    OntologyIconsPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyFileNotFoundError,
    OntologyParseError,
    OntologyPathNotFoundError,
    OntologyQueryError,
    OntologyServiceUnavailableError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_access import readable_paths
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_icons import (
    OntologyIconsService,
    valid_resource_iri,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import (
    OntologyService,
    remember_listing,
    remember_listings,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from pydantic import BaseModel, Field

router = APIRouter(dependencies=[Depends(get_current_user_required)])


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
    the offer."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

    container = await AUTHZ.container_of(workspace_id) if user is not None else None
    offer = await AUTHZ.offer_of(container) if container else None
    if offer is not None:
        refs = sorted(offer.ontologies)
        if EVERY_ONTOLOGY in refs:
            # Every file (#2016): each one decided by IAM, as a named one would be.
            refs = await _every_ref()
        allowed = await AUTHZ.allowed_ids(
            "UseOntology", user=user, workspace=workspace_id, ids=refs
        )
        return [ref for ref in refs if ref in allowed]
    return await _stored_refs(workspace_id)


async def _every_ref() -> list[str]:
    """Each ontology file of the deployment by the ref Settings › Ontologies names it
    (``ontology_entries``): what a workspace offering every file reads."""
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.resource_access import (  # noqa: E501
        ontology_entries,
    )

    entries = await ontology_entries(ServiceRegistry.instance().ontology)
    return sorted(entry["id"] for entry in entries)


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
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """Complete dictionary of the workspace's visible ontology file catalog."""
    try:
        return await ontology_service.workspace_dictionary(catalog_refs=catalog_refs)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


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
    ontology_service: OntologyService = Depends(get_ontology_service),
    catalog_refs: list[str] = Depends(ontology_catalog_scope),
) -> dict:
    """List ontology files in the workspace catalog."""
    try:
        items = await ontology_service.list_ontology_files(catalog_refs=catalog_refs)
    except OntologyServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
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
            )
            for i in items
        ]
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


@router.post("/entity", dependencies=[guard("CreateOntologyEntity", literal="-")])
async def create_entity(
    data: EntityCreate,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> OntologyItem:
    """Create a new ontology entity."""
    item = await ontology_service.create_entity(
        name=data.name,
        description=data.description,
        base_class=data.base_class,
    )
    await record_activity(workspace_id, "created", "ontology", item.id, data.name)
    return _item_to_schema(item)


@router.post("/relationship", dependencies=[guard("CreateOntologyEntity", literal="-")])
async def create_relationship(
    data: RelationshipCreate,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> OntologyItem:
    """Create a new ontology relationship."""
    item = await ontology_service.create_relationship(
        name=data.name,
        description=data.description,
        base_property=data.base_property,
    )
    await record_activity(workspace_id, "created", "ontology", item.id, data.name)
    return _item_to_schema(item)


@router.delete("/{item_id}", dependencies=[guard("DeleteOntologyEntity", id="item_id")])
async def delete_item(
    item_id: str,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> dict:
    """Delete an ontology item."""
    await ontology_service.delete_item(item_id=item_id)
    await record_activity(workspace_id, "deleted", "ontology", item_id)
    return {"success": True}


@router.post("/import", dependencies=[guard("ImportOntology", literal="-")])
async def import_reference_ontology(
    request: ImportRequest,
    workspace_id: str = Query(..., min_length=1),
    ontology_service: OntologyService = Depends(get_ontology_service),
) -> dict:
    """Import a reference ontology from content (TTL, OWL, RDF)."""
    try:
        ontology = await ontology_service.import_ontology(
            content=request.content,
            filename=request.filename,
        )
    except OntologyParseError as exc:
        raise HTTPException(status_code=500, detail="Failed to parse ontology file") from exc
    await record_activity(workspace_id, "created", "ontology", ontology.file_path, ontology.name)
    return ReferenceOntology(
        id=ontology.id,
        name=ontology.name,
        file_path=ontology.file_path,
        format=ontology.format,
        classes=[
            ReferenceClass(
                iri=c.iri,
                label=c.label,
                definition=c.definition,
                examples=c.examples,
                sub_class_of=c.sub_class_of,
            )
            for c in ontology.classes
        ],
        properties=[
            ReferenceProperty(
                iri=p.iri,
                label=p.label,
                definition=p.definition,
                inverse_of=p.inverse_of,
            )
            for p in ontology.properties
        ],
        imported_at=ontology.imported_at,
    ).model_dump()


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
    # A remote module's ontology has no file: its stored text is the download.
    return Response(
        content=export.content or b"",
        media_type="application/octet-stream",
        headers={"Content-Disposition": _attachment(export.filename)},
    )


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
