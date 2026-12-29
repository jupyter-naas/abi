"""Graph FastAPI primary adapter."""

from __future__ import annotations

import asyncio
import datetime
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.content_disposition import content_disposition
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
    require_superadmin,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__FastAPI import (  # noqa: E501
    authorize_storage_read,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    PLATFORM_DRIVE_ROOT,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import InvalidPathError
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__dependencies import (  # noqa: E501
    get_graph_service,
    graph_section_service,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__schemas import (  # noqa: E501
    AddDataPropertyRequest,
    AddObjectPropertyRequest,
    DeleteDataPropertyRequest,
    DeleteObjectPropertyRequest,
    DiscoveryClass,
    DiscoveryClassMeta,
    DiscoveryClassObjectProperty,
    DiscoveryDataPropertyItem,
    DiscoveryInspectorRelationItem,
    DiscoveryInstance,
    DiscoveryInstanceDetail,
    DiscoveryInstanceDetailRequest,
    DiscoveryInstancesRequest,
    DiscoveryPropertiesRequest,
    DiscoveryProperty,
    DiscoveryRangeOption,
    DiscoveryRelationRow,
    DiscoveryRelationsRequest,
    DiscoveryRelationTarget,
    DiscoveryRelationTargetsRequest,
    DiscoveryRelationType,
    DiscoveryRelationTypesRequest,
    DiscoveryTriplesExportRequest,
    DiscoveryTriplesExportResponse,
    GraphAnalysis,
    GraphClear,
    GraphCreate,
    GraphData,
    GraphDelete,
    GraphDetail,
    GraphEdge,
    GraphInfo,
    GraphKpis,
    GraphLogoUpdate,
    GraphNode,
    GraphOverview,
    GraphPack,
    GraphUpdate,
    IndividualCreate,
    IndividualDelete,
    IndividualSave,
    IndividualTriplesRequest,
    NetworkNodeInstancesRequest,
    NetworkNodePropertiesRequest,
    NetworkSchema,
    NetworkSchemaEdge,
    NetworkSchemaNode,
    TermDefinitionsRequest,
    UpdateDataPropertyRequest,
    UpdateObjectPropertyRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import (
    graph_placements as _graph_placements,  # noqa: F401  (registers the placement sources)
)
from naas_abi.apps.nexus.apps.api.app.services.graph.discovery_triples_export import (
    serialize_discovery_triples,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
    GraphConflictError,
    GraphNameTakenError,
    GraphProtectedError,
    GraphQuerySpecError,
    GraphServiceUnavailableError,
    IndividualValue,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.paths import (
    MAX_DEPTH,
    MAX_HUB_LIMIT,
    MAX_NEIGHBOR_CAP,
    MAX_PATHS,
    MAX_TIMEOUT_SECONDS,
    PathSearch,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.query.adapters.primary.graph_query__primary_adapter__schemas import (  # noqa: E501
    GraphColumnsResponse,
    GraphFacetsRequest,
    GraphFacetsResponse,
    GraphQueryRequest,
    GraphQueryResponse,
    GraphSearchResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.query.adapters.secondary.graph_query__secondary_adapter__triplestore import (  # noqa: E501
    GraphQueryTripleStoreAdapter,
    resolve_fts_backend,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.query.service import (
    CountCache,
    GraphQueryService,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.service import (
    GRAPH_UPLOAD_MAX_BYTES,
    GraphService,
    _detect_rdf_format,
    _scope_cache_key,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.sharing import share_new_graph
from naas_abi.apps.nexus.apps.api.app.services.graph.timeline import (
    MAX_ITEMS,
    MAX_PICKED,
    TimelineSearch,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import (
    AccessTarget,
    AccessTargetInvalidError,
    AccessTargetRefusedError,
    authorize_targets,
)
from naas_abi_core import logger
from naas_abi_core.services.cache.CacheFactory import CacheFactory
from naas_abi_core.services.cache.CachePort import CacheExpiredError, CacheNotFoundError
from naas_abi_core.services.cache.CacheService import CacheService
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.utils.rdf_upload import RdfUploadError
from pydantic import BaseModel, Field

router = APIRouter(dependencies=[Depends(get_current_user_required)])

# What each route authorizes. The graphs themselves are the kernel's: every call
# below runs as the signed-in user and the triple store decides by where IAM
# placed the graph (``workspace_graph_service`` asks ``UseFeature`` first and
# narrows the call to the workspace's own view of the graphs).
_FEATURE = declares("UseFeature")
LIST = [_FEATURE, declares("triple_store:ListGraphs")]
READ = [_FEATURE, declares("triple_store:Query")]
EXPORT = [_FEATURE, declares("triple_store:Export")]
CREATE = [_FEATURE, declares("triple_store:CreateGraph")]
# Creating a graph given to others at once: each target is decided inline
# (``workspaces/access_targets``), then written as the caller.
CREATE_SHARED = [*CREATE, declares("UpdateResourceAccess"), declares("UpdateOrganization")]
INSERT = [_FEATURE, declares("triple_store:Insert")]
REMOVE = [_FEATURE, declares("triple_store:Remove")]
REPLACE = [_FEATURE, declares("triple_store:Remove"), declares("triple_store:Insert")]
CLEAR = [_FEATURE, declares("triple_store:ClearGraph")]
DROP = [_FEATURE, declares("triple_store:DropGraph")]
FEATURE_ONLY = [_FEATURE]
CACHE = [guard("RefreshGraphCache")]


class ExplorerRequest(BaseModel):
    workspace_id: str
    graph_uris: list[str] = Field(default_factory=list, max_length=500)


class ExplorerInstancesRequest(ExplorerRequest):
    class_uris: list[str] = Field(default_factory=list, max_length=500)
    search: str = Field(default="", max_length=500)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)
    # The individuals this relationship links from (a composition bar's detail).
    predicate: str = Field(default="", max_length=2048)
    # Individuals picked by IRI (Explore seeded with a selection).
    instance_uris: list[str] = Field(default_factory=list, max_length=100)


class ExplorerNeighborsRequest(ExplorerRequest):
    """One page of an individual's neighbours, its distribution first (#2025)."""

    instance_uri: str = Field(min_length=1, max_length=2048)
    direction: Literal["any", "out", "in"] = "any"
    predicate: str = Field(default="", max_length=2048)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class PathsOptions(BaseModel):
    """What a path search asks for, and its bounds (#2027)."""

    source_uri: str = Field(min_length=1, max_length=2048)
    target_uri: str = Field(min_length=1, max_length=2048)
    max_depth: int = Field(default=PathSearch.max_depth, ge=1, le=MAX_DEPTH)
    max_paths: int = Field(default=PathSearch.max_paths, ge=1, le=MAX_PATHS)
    direction: Literal["any", "out", "in"] = "any"
    predicates: list[str] = Field(default_factory=list, max_length=100)
    excluded_predicates: list[str] = Field(default_factory=list, max_length=100)
    # An individual with more links is not crossed; 0 crosses them all.
    hub_limit: int = Field(default=PathSearch.hub_limit, ge=0, le=MAX_HUB_LIMIT)
    neighbor_cap: int = Field(default=PathSearch.neighbor_cap, ge=1, le=MAX_NEIGHBOR_CAP)
    timeout_seconds: int = Field(default=10, ge=1, le=MAX_TIMEOUT_SECONDS)

    def search(self) -> PathSearch:
        return PathSearch(
            source=self.source_uri,
            target=self.target_uri,
            max_depth=self.max_depth,
            max_paths=self.max_paths,
            direction=self.direction,
            predicates=tuple(self.predicates),
            excluded_predicates=tuple(self.excluded_predicates),
            hub_limit=self.hub_limit,
            neighbor_cap=self.neighbor_cap,
            timeout_seconds=self.timeout_seconds,
        )


class ExplorerPathsRequest(ExplorerRequest, PathsOptions):
    pass


class TimelineOptions(BaseModel):
    """What one page of the timeline asks for (#2028)."""

    class_uris: list[str] = Field(default_factory=list, max_length=500)
    # The period, both days included; an absent one leaves its side open.
    from_date: datetime.date | None = None
    to_date: datetime.date | None = None
    # Also the dates the individuals hold themselves, not only their temporal region's.
    own_dates: bool = True
    # The individuals no date places, instead of the dated ones.
    undated: bool = False
    # With them, when each was recorded, apart from its dates.
    recorded: bool = False
    # What the period says of these individuals, the ones it rules out included.
    instance_uris: list[str] = Field(default_factory=list, max_length=MAX_PICKED)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=TimelineSearch.limit, ge=1, le=MAX_ITEMS)

    def timeline(self) -> TimelineSearch:
        return TimelineSearch(
            class_uris=tuple(self.class_uris),
            since=self.from_date,
            until=self.to_date,
            own_dates=self.own_dates,
            undated=self.undated,
            recorded=self.recorded,
            instance_uris=tuple(self.instance_uris),
            offset=self.offset,
            limit=self.limit,
        )


class ExplorerTimelineRequest(ExplorerRequest, TimelineOptions):
    pass


@router.post("/explorer/catalog", dependencies=READ)
async def explorer_catalog(
    request: ExplorerRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    try:
        return await graph_service.explorer_catalog(request.workspace_id, request.graph_uris)
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/explorer/overview", dependencies=READ)
async def explorer_overview(
    request: ExplorerRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    try:
        result = await graph_service.explorer_overview(request.workspace_id, request.graph_uris)
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _with_owner_workspaces(result)


class ExplorerRecountRequest(BaseModel):
    workspace_id: str
    graph_uri: str = Field(max_length=2048)


@router.post("/explorer/recount", dependencies=READ)
async def explorer_recount(
    request: ExplorerRecountRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    """Count one graph again now (its page's Recount): ``{graph_uri, computed_at,
    triples}``. Writes through the triple store count their graph themselves."""
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    try:
        return await graph_service.explorer_recount(request.workspace_id, request.graph_uri)
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/explorer/instances", dependencies=READ)
async def explorer_instances(
    request: ExplorerInstancesRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    try:
        return await graph_service.explorer_instances(
            request.workspace_id,
            request.graph_uris,
            request.class_uris,
            request.search,
            request.offset,
            request.limit,
            predicate=request.predicate,
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions

        if isinstance(exc, Exceptions.RequestError):
            raise HTTPException(
                status_code=503,
                detail="Graph data is temporarily unavailable. Try narrowing the graph selection.",
            ) from exc
        raise


@router.post("/explorer/network", dependencies=READ)
async def explorer_network(
    request: ExplorerInstancesRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    try:
        return await graph_service.explorer_network(
            request.workspace_id,
            request.graph_uris,
            request.class_uris,
            request.search,
            request.offset,
            request.limit,
            instance_uris=request.instance_uris,
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/explorer/neighbors", dependencies=READ)
async def explorer_neighbors(
    request: ExplorerNeighborsRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    try:
        return await graph_service.explorer_neighbors(
            request.workspace_id,
            request.graph_uris,
            request.instance_uri,
            request.direction,
            request.predicate,
            request.offset,
            request.limit,
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/explorer/paths", dependencies=READ)
async def explorer_paths(
    request: ExplorerPathsRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    """The paths between two individuals, by a bounded search: chains of asserted triples."""
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    return await _scoped_read(
        graph_service.explorer_paths(request.workspace_id, request.graph_uris, request.search())
    )


@router.post("/explorer/timeline", dependencies=READ)
async def explorer_timeline(
    request: ExplorerTimelineRequest,
    user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    """The individuals with the dates that place them in time, page by page."""
    graph_service = await graph_section_service(graph_service, user.id, request.workspace_id)
    return await _scoped_read(
        graph_service.explorer_timeline(
            request.workspace_id, request.graph_uris, request.timeline()
        )
    )


async def _workspace_names(workspace_ids: set[str]) -> dict[str, str]:
    """``{workspace id: name}`` of the workspaces given; none when the database is out."""
    if not workspace_ids:
        return {}
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
    from sqlalchemy import select

    try:
        async with database.AsyncSessionLocal() as db:
            found = await db.execute(
                select(WorkspaceModel.id, WorkspaceModel.name).where(
                    WorkspaceModel.id.in_(sorted(workspace_ids))
                )
            )
            return {str(workspace_id): str(name) for workspace_id, name in found.all()}
    except Exception as exc:  # noqa: BLE001 - names are a nicety of the graphs' list
        logger.warning(f"Graph owners: no workspace names ({type(exc).__name__})")
        return {}


async def _with_owner_workspaces(result: dict[str, Any]) -> dict[str, Any]:
    """The overview's graphs with the workspace IAM placed each in (the database's Owner
    workspace property). Only the graphs the overview already lists are named."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
    from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import with_owners

    listed = {g["uri"] for g in result.get("graphs", [])} | {
        g["uri"] for g in result.get("graph_metrics", [])
    }
    try:
        placements = await asyncio.to_thread(graph_iam.owners)
    except Exception as exc:  # noqa: BLE001 - owners are a nicety of the graphs' list
        logger.warning(f"Graph owners unavailable ({type(exc).__name__})")
        placements = {}
    owners = {uri: workspace for uri, workspace in placements.items() if uri in listed}
    names = await _workspace_names(set(owners.values()))
    return with_owners(result, owners, names)


# ── Knowledge graph, outside a workspace ──────────────────────────────────────
# The same Explorer reads, over a scope that is no workspace's and is read only:
# * Platform Settings › Data › Knowledge graph: every graph of the catalog and the platform
#   graph, for platform administrators alone (``require_superadmin``);
# * Organization Settings › Knowledge graph: the organization's graph, for its
#   administrators alone (#2235).
# The kernel still decides every call as the caller.


class ScopedExplorerRequest(BaseModel):
    graph_uris: list[str] = Field(default_factory=list, max_length=500)


class ScopedExplorerInstancesRequest(ScopedExplorerRequest):
    class_uris: list[str] = Field(default_factory=list, max_length=500)
    search: str = Field(default="", max_length=500)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)
    predicate: str = Field(default="", max_length=2048)
    instance_uris: list[str] = Field(default_factory=list, max_length=100)


class ScopedExplorerRecountRequest(BaseModel):
    graph_uri: str = Field(max_length=2048)


class ScopedExplorerNeighborsRequest(ScopedExplorerRequest):
    instance_uri: str = Field(min_length=1, max_length=2048)
    direction: Literal["any", "out", "in"] = "any"
    predicate: str = Field(default="", max_length=2048)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class ScopedExplorerPathsRequest(ScopedExplorerRequest, PathsOptions):
    pass


class ScopedExplorerTimelineRequest(ScopedExplorerRequest, TimelineOptions):
    pass


async def _platform_graph_service(
    _admin: User = Depends(require_superadmin),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphService:
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
        platform_scope,
    )

    scope = await asyncio.to_thread(platform_scope, graph_service._get_catalog_store())
    return graph_service.for_scope(scope)


async def _organization_graph_service(
    organization_id: str,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphService:
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
        organization_scope,
    )

    scope = await asyncio.to_thread(organization_scope, organization_id, user=current_user.id)
    return graph_service.for_scope(scope)


async def _own_graph_service(
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphService:
    """Over the caller's own graphs: no request says whose."""
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
        person_scope,
    )

    scope = await asyncio.to_thread(person_scope, user=current_user.id)
    return graph_service.for_scope(scope)


async def _scoped_read(read: Any) -> Any:
    """Await a scoped Explorer read, its refusals mapped as the workspace routes map them."""
    try:
        return await read
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _explorer_routes(prefix: str, scoped: Any, dependencies: list[Any]) -> None:
    """The Explorer's reads under ``prefix``, over the scope of the service ``scoped``
    gives (it authorizes the caller, with ``dependencies``)."""

    @router.post(f"{prefix}/catalog", dependencies=dependencies)
    async def scoped_explorer_catalog(
        request: ScopedExplorerRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        scope = service.access_scope.workspace_id
        return await _scoped_read(service.explorer_catalog(scope, request.graph_uris))

    @router.post(f"{prefix}/overview", dependencies=dependencies)
    async def scoped_explorer_overview(
        request: ScopedExplorerRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        scope = service.access_scope.workspace_id
        result = await _scoped_read(service.explorer_overview(scope, request.graph_uris))
        return await _with_owner_workspaces(result)

    @router.post(f"{prefix}/recount", dependencies=dependencies)
    async def scoped_explorer_recount(
        request: ScopedExplorerRecountRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        scope = service.access_scope.workspace_id
        return await _scoped_read(service.explorer_recount(scope, request.graph_uri))

    @router.post(f"{prefix}/instances", dependencies=dependencies)
    async def scoped_explorer_instances(
        request: ScopedExplorerInstancesRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        return await _scoped_read(
            service.explorer_instances(
                service.access_scope.workspace_id,
                request.graph_uris,
                request.class_uris,
                request.search,
                request.offset,
                request.limit,
                predicate=request.predicate,
            )
        )

    @router.post(f"{prefix}/network", dependencies=dependencies)
    async def scoped_explorer_network(
        request: ScopedExplorerInstancesRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        return await _scoped_read(
            service.explorer_network(
                service.access_scope.workspace_id,
                request.graph_uris,
                request.class_uris,
                request.search,
                request.offset,
                request.limit,
                instance_uris=request.instance_uris,
            )
        )

    @router.post(f"{prefix}/neighbors", dependencies=dependencies)
    async def scoped_explorer_neighbors(
        request: ScopedExplorerNeighborsRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        return await _scoped_read(
            service.explorer_neighbors(
                service.access_scope.workspace_id,
                request.graph_uris,
                request.instance_uri,
                request.direction,
                request.predicate,
                request.offset,
                request.limit,
            )
        )

    @router.post(f"{prefix}/paths", dependencies=dependencies)
    async def scoped_explorer_paths(
        request: ScopedExplorerPathsRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        scope = service.access_scope.workspace_id
        return await _scoped_read(
            service.explorer_paths(scope, request.graph_uris, request.search())
        )

    @router.post(f"{prefix}/timeline", dependencies=dependencies)
    async def scoped_explorer_timeline(
        request: ScopedExplorerTimelineRequest, service: GraphService = Depends(scoped)
    ) -> dict[str, Any]:
        scope = service.access_scope.workspace_id
        return await _scoped_read(
            service.explorer_timeline(scope, request.graph_uris, request.timeline())
        )


_explorer_routes("/admin/explorer", _platform_graph_service, [])
# IAM's grant on the graph follows the organization's admins at the next sync
# (``PlatformGraphAccessPort``); this asks for the right now, so an admin removed a
# second ago is refused at once.
_explorer_routes(
    "/organizations/{organization_id}/explorer",
    _organization_graph_service,
    [guard("ListOrganizationCatalog", workspace=None, org="organization_id")],
)
# Account › My graphs (#2347): the caller's own, whatever they belong to.
_explorer_routes("/me/explorer", _own_graph_service, [])


@router.post("/me/explorer/opening")
async def own_explorer_opening(
    current_user: User = Depends(get_current_user_required),
    service: GraphService = Depends(_own_graph_service),
) -> dict[str, Any]:
    """The caller and what stands around them in their graphs: what the page opens on."""
    from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import person_iri

    scope = service.access_scope.workspace_id
    return await _scoped_read(service.explorer_opening(scope, str(person_iri(current_user.id))))


# Composer query result cache (page rows + count + column discovery). Prefer the engine's
# multi-tier CacheService (hot Redis + cold FS/object-storage) resolved per request via
# `_resolve_query_cache()`; if the engine has no cache configured we fall back to a local
# FS cache. The TTL bounds staleness and the Composer's "always refresh" tick (`force_refresh`)
# bypasses it. TTL is Settings-driven (`graph_query_cache_ttl_seconds`, env
# GRAPH_QUERY_CACHE_TTL_SECONDS); 0 disables caching entirely.
_FALLBACK_QUERY_CACHE = CacheFactory.CacheFS_find_storage(subpath="nexus/graph-query")
_QUERY_CACHE_TTL_SECONDS = settings.graph_query_cache_ttl_seconds


class _QueryResultCache(CountCache):
    """Adapts a naas-abi-core CacheService to the query service's ``fetch``/``store`` port.

    Reads are a hot→cold read-through (``get``). Writes go to the cold tier (durable) AND, when
    a hot tier exists, to hot (fast subsequent reads) — the CacheService's default ``set_json``
    is cold-only, so we populate hot explicitly. A cache failure never breaks a query.
    """

    def __init__(self, cache: CacheService, ttl: datetime.timedelta) -> None:
        self._cache = cache
        self._ttl = ttl

    def fetch(self, key: str) -> dict | None:
        try:
            return self._cache.get(key, ttl=self._ttl)  # hot → cold
        except (CacheNotFoundError, CacheExpiredError):
            return None
        except Exception:  # noqa: BLE001 - cache is best-effort, degrade to a live query
            return None

    def store(self, key: str, value: dict) -> None:
        try:
            self._cache.set_json(key, value)  # cold tier (durable)
            if self._cache.hot_available():
                self._cache.hot.set_json(key, value)  # hot tier (fast reads)
        except Exception:  # noqa: BLE001
            pass


def _resolve_query_cache() -> _QueryResultCache | None:
    """The cache to back a query service. ``None`` disables caching (TTL ≤ 0). Prefers the
    engine's configured (multi-tier) CacheService; falls back to a local FS cache."""
    if _QUERY_CACHE_TTL_SECONDS <= 0:
        return None
    ttl = datetime.timedelta(seconds=_QUERY_CACHE_TTL_SECONDS)
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if services.cache_available():
            return _QueryResultCache(services.cache, ttl)
    except Exception:  # noqa: BLE001 - engine/cache not available → fall back to local FS
        pass
    return _QueryResultCache(_FALLBACK_QUERY_CACHE, ttl)


class GraphFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


# ── Converters ────────────────────────────────────────────────────────────────


def _node_to_schema(node) -> GraphNode:
    return GraphNode(
        id=node.id,
        workspace_id=node.workspace_id,
        type=node.type,
        label=node.label,
        properties=node.properties,
        created_at=node.created_at,
        updated_at=node.updated_at,
    )


def _edge_to_schema(edge) -> GraphEdge:
    return GraphEdge(
        id=edge.id,
        workspace_id=edge.workspace_id,
        source_id=edge.source_id,
        target_id=edge.target_id,
        source_label=edge.source_label,
        target_label=edge.target_label,
        type=edge.type,
        properties=edge.properties,
        created_at=edge.created_at,
        updated_at=edge.updated_at,
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("/list", dependencies=LIST)
async def list_graphs(
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[GraphPack]:
    """List all graphs available in the triple store and nexus ontology graph."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        graphs = await graph_service.list_graphs(workspace_id=workspace_id)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        GraphPack(
            role_label=pack.role_label,
            graphs=[
                GraphInfo(
                    id=g.id,
                    uri=g.uri,
                    label=g.label,
                    role_label=g.role_label,
                    can_write=g.can_write,
                )
                for g in pack.graphs
            ],
        )
        for pack in graphs
    ]


@router.get("/roles", dependencies=LIST)
async def list_graph_roles(
    workspace_id: str = Query(..., description="Workspace ID"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[str]:
    """List distinct knowledge graph role labels used in the workspace."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        roles = await graph_service.list_graph_roles(workspace_id=workspace_id)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return roles


@router.post("/create", dependencies=CREATE_SHARED)
async def create_graph(
    payload: GraphCreate,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphInfo:
    """Create a named graph, ``<namespace>graph/<slug>`` with the slug from its label
    (400 when it gives none, 409 when that graph exists), in the workspace, and give it
    to the ``access`` targets: other workspaces the caller administers, the
    organization for its admins (403 for any other, before anything is made)."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        targets = await authorize_targets(
            current_user,
            payload.workspace_id,
            "graphs",
            [AccessTarget(t.kind, t.id, t.access) for t in payload.access],
        )
    except AccessTargetRefusedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AccessTargetInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        graph = await graph_service.create_graph(
            workspace_id=payload.workspace_id,
            label=payload.label,
            description=payload.description,
            user_id=current_user.id,
            role_label=payload.role_label,
        )
    except GraphNameTakenError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    try:
        await share_new_graph(current_user, graph.uri, targets)
    except Exception as exc:
        # Nothing half made: the grants written were taken back, the graph goes too
        # (in the workspace's view read again: it holds the new graph now).
        fresh = await graph_section_service(graph_service, current_user.id, payload.workspace_id)
        await fresh.discard_new_graph(payload.workspace_id, graph.uri)
        if isinstance(exc, PermissionDeniedError):
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        raise
    # Recorded once the graph is made and given: a discarded one leaves no trace.
    await record_activity(
        payload.workspace_id, "created", "graph", graph.uri, graph.label, label=graph.label
    )
    return GraphInfo(
        id=graph.id,
        uri=graph.uri,
        label=graph.label,
        role_label=graph.role_label,
        can_write=graph.can_write,
    )


@router.get("/detail", dependencies=READ)
async def get_graph_detail(
    workspace_id: str = Query(..., description="Workspace ID"),
    uri: str = Query(..., description="Graph URI"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphDetail:
    """Full metadata for one graph (label, description, role) — used to pre-fill the edit form."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        graph = await graph_service.get_graph(workspace_id=workspace_id, graph_uri=uri)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphDetail(
        id=graph.id,
        uri=graph.uri,
        label=graph.label,
        description=graph.description,
        role_label=graph.role_label,
    )


@router.post("/update", dependencies=INSERT)
async def update_graph(
    payload: GraphUpdate,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphDetail:
    """Update a graph's label, description and role in place (URI/id is preserved)."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        graph = await graph_service.update_graph(
            workspace_id=payload.workspace_id,
            graph_uri=payload.uri,
            label=payload.label,
            description=payload.description,
            role_label=payload.role_label,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(payload.workspace_id, "updated", "graph", graph.uri, "Edited its details")
    return GraphDetail(
        id=graph.id,
        uri=graph.uri,
        label=graph.label,
        description=graph.description,
        role_label=graph.role_label,
    )


@router.post("/clear", dependencies=CLEAR)
async def clear_graph(
    payload: GraphClear,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.clear_graph(workspace_id=payload.workspace_id, graph_uri=payload.uri)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(payload.workspace_id, "updated", "graph", payload.uri, "Cleared it")
    return {"status": "cleared"}


@router.post("/cache/clear", dependencies=CACHE)
async def clear_graph_cache(
    workspace_id: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, bool]:
    """Clear all filesystem graph caches (KPIs, network schema, BFO buckets, …).

    Forces the next request to rebuild from the triple store. Safe to call at any
    time; triggered by the sidebar Refresh button.
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    await graph_service.clear_cache(workspace_id)
    return {"success": True}


@router.post("/delete", dependencies=DROP)
async def delete_graph(
    payload: GraphDelete,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.delete_graph(workspace_id=payload.workspace_id, graph_uri=payload.uri)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(payload.workspace_id, "deleted", "graph", payload.uri, "Deleted it")
    return {"status": "deleted"}


@router.post("/nodes", dependencies=INSERT)
async def create_individual(
    payload: IndividualCreate,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphNode:
    """Insert a new individual into the given named graph."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        node = await graph_service.create_individual(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            label=payload.label,
            class_uri=payload.class_uri,
            properties=payload.properties,
            relations=[(r.predicate_uri, r.other_uri) for r in payload.relations],
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, f"Added {payload.label}"
    )
    return _node_to_schema(node)


@router.post("/nodes/delete", dependencies=REMOVE)
async def delete_individual(
    payload: IndividualDelete,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Delete an individual: remove every triple where it is subject or object in the graph."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.delete_individual(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            expected_triples=payload.expected_triples,
        )
    except GraphConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Removed an individual"
    )
    return {"status": "deleted"}


@router.post("/nodes/triples", dependencies=READ)
async def individual_triples(
    payload: IndividualTriplesRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    """Every triple of the graph the individual is in, as subject or object: what Remove
    instance deletes, and their count to type."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        triples = await graph_service.individual_triples(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "count": len(triples),
        "triples": [
            {
                "subject": t.subject,
                "predicate": t.predicate,
                "object": t.object,
                "object_kind": t.object_kind,
            }
            for t in triples
        ],
    }


# An instance's image in the storage (its logo_path): images only, 5 MB at most.
INSTANCE_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
}
INSTANCE_IMAGE_MAX_BYTES = 5 * 1024 * 1024


def _object_storage(request: Request) -> Any:
    storage = getattr(request.app.state, "object_storage", None)
    if storage is not None:
        return storage
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        storage = ABIModule.get_instance().engine.services.object_storage
    except Exception as exc:  # noqa: BLE001 - no engine: no storage
        raise HTTPException(status_code=500, detail="Object storage is not initialized.") from exc
    request.app.state.object_storage = storage
    return storage


def _image_key(raw: str) -> str | None:
    """The storage key of an image path, as Files normalizes a path, or ``None`` when it
    is none: empty, climbing out (``..``), or not an image type."""
    try:
        key = FilesService.normalize_relative_path(raw)
    except InvalidPathError:
        return None
    return key if os.path.splitext(key)[1].lower() in INSTANCE_IMAGE_TYPES else None


def _shared_logo(key: str) -> bool:
    """An instance's logo in the platform's shared logo folders: an image in a ``logos``
    folder of Platform Files (``…/organizations/<Org>/logos/<file>``), shown to whoever
    reads the instance, as an organization's logo is shown to anyone signed in. An
    instance's logo_path comes from any writer of its graph (its page, an import, a
    pipeline): any other key is read as Files decides."""
    return key.startswith(f"{PLATFORM_DRIVE_ROOT}/") and "logos" in key.split("/")[:-1]


async def _storage_image(request: Request, key: str) -> Response:
    """The image at ``key`` in the object storage, served inert (no script, no sniffing)."""
    ext = os.path.splitext(key)[1].lower()
    storage = _object_storage(request)
    prefix, _, name = key.rpartition("/")
    try:
        content = await asyncio.to_thread(storage.get_object, prefix, name)
    except Exception as exc:  # noqa: BLE001 - not there, or the storage refused
        raise HTTPException(status_code=404, detail="No file at this path.") from exc
    if len(content) > INSTANCE_IMAGE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="The image is larger than 5 MB.")
    return Response(
        content=content,
        media_type=INSTANCE_IMAGE_TYPES[ext],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/logo", dependencies=READ)
async def graph_logo(
    workspace_id: str = Query(..., min_length=1, max_length=100),
    graph_uri: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str | None]:
    """``{logo, logo_path}``: the graph's logo, a URL or a storage path."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        return await graph_service.graph_logo(workspace_id=workspace_id, graph_uri=graph_uri)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/logo", dependencies=INSERT)
async def set_graph_logo(
    payload: GraphLogoUpdate,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str | None]:
    """Set the graph's logo (a URL, an upload's, or a storage path), or remove it.

    A storage path is an image the person setting it may read in Files (an admin picks
    one in Platform Files, say): it is checked here, once, and the logo is then shown to
    whoever reads the graph, as a workspace's logo is, without their own Files rights."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    if payload.kind == "path":
        key = _image_key(payload.value)
        if key is None:
            raise HTTPException(status_code=400, detail="Not an image path.")
        await authorize_storage_read(current_user, key, payload.workspace_id)
    try:
        logo = await graph_service.set_graph_logo(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            kind=payload.kind,
            value=payload.value,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (GraphProtectedError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Changed its logo"
    )
    return logo


@router.get("/logo/image", dependencies=READ)
async def graph_logo_image(
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    graph_uri: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> Response:
    """The graph's logo_path file from the storage: only the path the graph holds. Its
    setter's Files rights were checked when it was set (``POST /logo``, the only writer
    of the Nexus graph's logos): a reader of the graph sees it without their own."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        logo = await graph_service.graph_logo(workspace_id=workspace_id, graph_uri=graph_uri)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    key = _image_key(logo.get("logo_path") or "")
    if key is None:
        raise HTTPException(status_code=404, detail="This graph has no logo file.")
    return await _storage_image(request, key)


@router.get("/nodes/image", dependencies=READ)
async def individual_image(
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    graph_uri: str = Query(..., min_length=1),
    individual_uri: str = Query(..., min_length=1),
    path: str = Query(..., min_length=1, max_length=1024),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> Response:
    """The image at ``path`` in the storage, when the individual holds that path (its
    logo_path) in a graph the caller reads, and the caller may read that file in Files or
    it lies in the platform's shared logo folders (``_shared_logo``): what its page shows
    as its logo."""
    key = _image_key(path)
    if key is None:
        raise HTTPException(status_code=400, detail="Not an image path.")
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        held = await graph_service.individual_holds_path(
            workspace_id=workspace_id,
            graph_uri=graph_uri,
            individual_uri=individual_uri,
            path=path,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not held:
        raise HTTPException(status_code=404, detail="This instance has no such image.")
    if not _shared_logo(key):
        await authorize_storage_read(current_user, key, workspace_id)
    return await _storage_image(request, key)


@router.post("/nodes/definitions", dependencies=READ)
async def term_definitions(
    payload: TermDefinitionsRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    """``{definitions: {IRI: definition}, examples: {IRI: [example]}}``: the schema
    graph's definitions and examples of the terms an instance of ``graph_uri`` uses."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        found, examples = await asyncio.gather(
            graph_service.term_definitions(
                workspace_id=payload.workspace_id, graph_uri=payload.graph_uri, iris=payload.iris
            ),
            graph_service.term_examples(
                workspace_id=payload.workspace_id, graph_uri=payload.graph_uri, iris=payload.iris
            ),
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"definitions": found, "examples": examples}


@router.post("/nodes/save", dependencies=REPLACE)
async def save_individual(
    payload: IndividualSave,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, int]:
    """Save an individual's page: remove its old triples, insert the new ones, in its graph."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        counts = await graph_service.save_individual(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            remove=[
                IndividualValue(v.predicate_uri, v.value, v.kind, v.direction)
                for v in payload.remove
            ],
            add=[
                IndividualValue(v.predicate_uri, v.value, v.kind, v.direction) for v in payload.add
            ],
        )
    except GraphConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return counts


@router.post("/nodes/data-property/add", dependencies=INSERT)
async def add_data_property(
    payload: AddDataPropertyRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Insert a single data property triple on an individual."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.add_data_property(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            predicate_uri=payload.predicate_uri,
            value=payload.value,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return {"status": "added"}


@router.post("/nodes/data-property/delete", dependencies=REMOVE)
async def delete_data_property(
    payload: DeleteDataPropertyRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Delete a single data property triple from an individual."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.delete_data_property(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            predicate_uri=payload.predicate_uri,
            value=payload.value,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return {"status": "deleted"}


@router.post("/nodes/data-property/update", dependencies=REPLACE)
async def update_data_property(
    payload: UpdateDataPropertyRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Replace a data property value for an individual (delete old triple, insert new)."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.update_data_property(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            predicate_uri=payload.predicate_uri,
            old_value=payload.old_value,
            new_value=payload.new_value,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return {"status": "updated"}


@router.post("/nodes/object-property/add", dependencies=INSERT)
async def add_object_property(
    payload: AddObjectPropertyRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Insert a single object property triple on an individual."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.add_object_property(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            predicate_uri=payload.predicate_uri,
            other_uri=payload.other_uri,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return {"status": "added"}


@router.post("/nodes/object-property/delete", dependencies=REMOVE)
async def delete_object_property(
    payload: DeleteObjectPropertyRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Delete a single object property triple from an individual."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.delete_object_property(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            predicate_uri=payload.predicate_uri,
            other_uri=payload.other_uri,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return {"status": "deleted"}


@router.post("/nodes/object-property/update", dependencies=REPLACE)
async def update_object_property(
    payload: UpdateObjectPropertyRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, str]:
    """Replace an object property triple for an individual (delete old triple, insert new)."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        await graph_service.update_object_property(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            individual_uri=payload.individual_uri,
            old_predicate_uri=payload.old_predicate_uri,
            old_other_uri=payload.old_other_uri,
            new_predicate_uri=payload.new_predicate_uri,
            new_other_uri=payload.new_other_uri,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphProtectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    await record_activity(
        payload.workspace_id, "updated", "graph", payload.graph_uri, "Edited an individual"
    )
    return {"status": "updated"}


@router.get("/overview", dependencies=READ)
async def get_graph_overview(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI (URL-encoded)"),
    limit: int = Query(default=500, le=5000),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphOverview:
    """Get overview of a given graph."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        overview = await graph_service.get_graph_overview(
            workspace_id=workspace_id, graph_uri=graph_uri, limit=limit
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphOverview(
        kpis=overview.kpis,
        instances_by_class=overview.instances_by_class,
    )


@router.get("/kpis", dependencies=READ)
async def get_graph_kpis(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI (URL-encoded)"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphKpis:
    """Return Individuals / Relations / Properties KPI counts for a graph.

    Cached for 1 hour and invalidated on every write. An expired entry is served
    immediately with ``stale: true`` while it is rebuilt in the background, so
    only the first request for a graph ever waits on the count queries.
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        kpis = await graph_service.get_graph_kpis(workspace_id=workspace_id, graph_uri=graph_uri)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphKpis(
        individuals=kpis.individuals,
        relations=kpis.relations,
        properties=kpis.properties,
        classes=kpis.classes,
        stale=kpis.stale,
    )


@router.get("/network/schema", dependencies=READ)
async def get_network_schema(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI (URL-encoded)"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> NetworkSchema:
    """Return class-level nodes and edges for the network schema view.

    Cached for 1 hour and invalidated on every write. An expired entry is served
    immediately with ``stale: true`` while it is rebuilt in the background — the
    edge aggregation scans every object-property triple in the graph, which on a
    multi-million-triple graph takes seconds and must never block a response.
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        schema = await graph_service.get_network_schema(
            workspace_id=workspace_id, graph_uri=graph_uri
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return NetworkSchema(
        stale=schema.stale,
        nodes=[
            NetworkSchemaNode(
                class_uri=n.class_uri,
                class_label=n.class_label,
                count=n.count,
                bfo_parent_iri=n.bfo_parent_iri,
            )
            for n in schema.nodes
        ],
        edges=[
            NetworkSchemaEdge(
                source_class_uri=e.source_class_uri,
                target_class_uri=e.target_class_uri,
                relation_uri=e.relation_uri,
                relation_label=e.relation_label,
                count=e.count,
            )
            for e in schema.edges
        ],
    )


@router.get("/network", dependencies=READ)
async def get_graph_network(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI (URL-encoded)"),
    limit: int = Query(default=500, le=5000),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphData:
    """Get all nodes and edges for a given graph."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        network = await graph_service.get_graph_network(
            workspace_id=workspace_id, graph_uri=graph_uri, limit=limit
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphData(
        nodes=[_node_to_schema(n) for n in network.nodes],
        edges=[_edge_to_schema(e) for e in network.edges],
    )


@router.get("/network/search", dependencies=READ)
async def search_graph_network(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI (URL-encoded)"),
    query: str = Query(..., min_length=1, description="Search term matched against node labels"),
    limit: int = Query(default=200, le=2000),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphData:
    """Search nodes by label within a graph. Returns matching individuals and their edges."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        result = await graph_service.search_network(
            workspace_id=workspace_id,
            graph_uri=graph_uri,
            search_query=query,
            limit=limit,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphData(
        nodes=[_node_to_schema(n) for n in result.nodes],
        edges=[_edge_to_schema(e) for e in result.edges],
    )


_EXPORT_FORMAT_META: dict[str, tuple[str, str, str]] = {
    "ttl": ("turtle", "text/turtle", ".ttl"),
    "owl": ("xml", "application/rdf+xml", ".owl"),
    "nt": ("nt", "application/n-triples", ".nt"),
}


@router.get("/export", dependencies=EXPORT)
async def export_graph(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI to export"),
    format: str = Query("ttl", description="Serialization format: ttl, owl, nt"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> StreamingResponse:
    """Export all triples from a named graph, streamed as they are read.

    The count headers are computed first. Supported formats: ttl (Turtle),
    owl (RDF/XML, built in memory), nt (N-Triples).
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    rdflib_format, media_type, ext = _EXPORT_FORMAT_META.get(format, _EXPORT_FORMAT_META["ttl"])
    try:
        export = await graph_service.export_graph(
            workspace_id=workspace_id,
            graph_uri=graph_uri,
            format=rdflib_format,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    graph_name = graph_uri.rstrip("/").split("/")[-1] or "graph"
    filename = f"{graph_name}{ext}"

    return StreamingResponse(
        export.chunks,
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition("attachment", filename),
            "X-Triple-Count": str(export.triple_count),
            "X-Named-Individual-Count": str(export.named_individual_count),
            "Access-Control-Expose-Headers": "X-Triple-Count, X-Named-Individual-Count, Content-Disposition",
        },
    )


async def _read_upload(file: UploadFile) -> bytes:
    """The upload's bytes, refused past ``GRAPH_UPLOAD_MAX_BYTES``."""
    content = await file.read(GRAPH_UPLOAD_MAX_BYTES + 1)
    if len(content) > GRAPH_UPLOAD_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"The file is larger than {GRAPH_UPLOAD_MAX_BYTES // (1024 * 1024)} MB",
        )
    return content


@router.post("/analyze", dependencies=FEATURE_ONLY)
async def analyze_graph_file(
    workspace_id: str = Form(..., description="Workspace ID"),
    file: UploadFile = File(..., description="RDF file to analyse (.ttl, .owl, .rdf, .nt, .n3)"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphAnalysis:
    """Parse an uploaded RDF file and return triple counts broken down by OWL type category.

    No data is persisted. The file is analysed in-memory only.
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    content = await _read_upload(file)
    fmt = _detect_rdf_format(file.filename or "")
    try:
        analysis = await graph_service.analyze_graph_file(content=content, fmt=fmt)
    except RdfUploadError as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse file: {exc}") from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Graph upload analysis failed: %s", exc)
        raise HTTPException(status_code=400, detail="Failed to parse file") from exc
    return GraphAnalysis(
        total_triples=analysis.total_triples,
        total_subjects=analysis.total_subjects,
        named_individuals_subjects=analysis.named_individuals_subjects,
        named_individuals_triples=analysis.named_individuals_triples,
        classes_subjects=analysis.classes_subjects,
        classes_triples=analysis.classes_triples,
        object_properties_subjects=analysis.object_properties_subjects,
        object_properties_triples=analysis.object_properties_triples,
        datatype_properties_subjects=analysis.datatype_properties_subjects,
        datatype_properties_triples=analysis.datatype_properties_triples,
        restrictions_subjects=analysis.restrictions_subjects,
        restrictions_triples=analysis.restrictions_triples,
        unknown_subjects=analysis.unknown_subjects,
        unknown_triples=analysis.unknown_triples,
    )


@router.post("/import", dependencies=INSERT)
async def import_graph_file(
    workspace_id: str = Form(..., description="Workspace ID"),
    graph_uri: str = Form(..., description="Target named graph URI"),
    file: UploadFile = File(..., description="RDF file to import (.ttl, .owl, .rdf, .nt, .n3)"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, object]:
    """Import OWL NamedIndividual triples from an uploaded RDF file into *graph_uri*.

    Only triples whose subject is declared as ``owl:NamedIndividual`` are inserted.
    Returns ``{"status": "imported", "count": N}`` where N is the number of triples inserted.
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    content = await _read_upload(file)
    fmt = _detect_rdf_format(file.filename or "")
    try:
        count = await graph_service.import_individuals_to_graph(
            workspace_id=workspace_id,
            content=content,
            fmt=fmt,
            graph_uri=graph_uri,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except RdfUploadError as exc:
        raise HTTPException(status_code=400, detail=f"Failed to import file: {exc}") from exc
    except Exception as exc:
        logger.warning("Graph upload import failed: %s", exc)
        raise HTTPException(status_code=400, detail="Failed to import file") from exc
    await record_activity(workspace_id, "updated", "graph", graph_uri, f"Imported {count} triples")
    return {"status": "imported", "count": count}


# ── Discovery endpoints ──────────────────────────────────────────────────────


@router.get("/discovery/classes", dependencies=READ)
async def discovery_classes(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: str = Query(..., description="Graph URI"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryClass]:
    """List RDF classes that have NamedIndividuals in the given graph."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        classes = await graph_service.discover_classes(
            workspace_id=workspace_id, graph_uri=graph_uri
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [DiscoveryClass(uri=c.uri, label=c.label, count=c.count) for c in classes]


@router.get("/discovery/classes/all", dependencies=READ)
async def discovery_classes_all(
    workspace_id: str = Query(..., description="Workspace ID"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryClass]:
    """List RDF classes aggregated across all workspace graphs."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        classes = await graph_service.discover_all_classes(workspace_id=workspace_id)
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [DiscoveryClass(uri=c.uri, label=c.label, count=c.count) for c in classes]


@router.get("/discovery/class-meta", dependencies=READ)
async def discovery_class_meta(
    workspace_id: str = Query(..., description="Workspace ID"),
    class_uri: str = Query(..., description="Class URI"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> DiscoveryClassMeta:
    """Return class label and BFO bucket metadata for a class IRI."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        meta = await graph_service.discover_class_meta(
            workspace_id=workspace_id, class_uri=class_uri
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return DiscoveryClassMeta(
        class_uri=meta.class_uri,
        class_label=meta.class_label,
        bfo_parent_iri=meta.bfo_parent_iri,
        bfo_parent_label=meta.bfo_parent_label,
    )


@router.get("/discovery/class-datatype-properties", dependencies=READ)
async def discovery_class_datatype_properties(
    workspace_id: str = Query(..., description="Workspace ID"),
    class_uri: str = Query(..., description="Class URI"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryProperty]:
    """List datatype/annotation properties allowed for instances of a class."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        properties = await graph_service.discover_class_datatype_properties(
            workspace_id=workspace_id, class_uri=class_uri
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [DiscoveryProperty(uri=p.uri, label=p.label, kind=p.kind) for p in properties]


@router.get("/discovery/class-object-properties", dependencies=READ)
async def discovery_class_object_properties(
    workspace_id: str = Query(..., description="Workspace ID"),
    class_uri: str = Query(..., description="Class URI"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryClassObjectProperty]:
    """List object properties allowed for a class with schema-derived range options."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        properties = await graph_service.discover_class_object_properties(
            workspace_id=workspace_id, class_uri=class_uri
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        DiscoveryClassObjectProperty(
            uri=p.uri,
            label=p.label,
            range_options=[
                DiscoveryRangeOption(uri=r.uri, label=r.label, kind=r.kind) for r in p.range_options
            ],
        )
        for p in properties
    ]


@router.post("/discovery/relation-targets", dependencies=READ)
async def discovery_relation_targets(
    payload: DiscoveryRelationTargetsRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryRelationTarget]:
    """List individuals that can be used as object-property range values."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        targets = await graph_service.discover_relation_targets(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            range_class_uris=payload.range_class_uris,
            individual_uris=payload.individual_uris,
            search=payload.search,
            limit=payload.limit,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        DiscoveryRelationTarget(
            uri=t.uri,
            label=t.label,
            class_uri=t.class_uri,
            class_label=t.class_label,
        )
        for t in targets
    ]


@router.post("/discovery/properties", dependencies=READ)
async def discovery_properties(
    payload: DiscoveryPropertiesRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryProperty]:
    """List datatype/annotation properties used by instances of the given classes."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        properties = await graph_service.discover_properties(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            class_uris=payload.class_uris,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [DiscoveryProperty(uri=p.uri, label=p.label, kind=p.kind) for p in properties]


@router.post("/discovery/instances", dependencies=READ)
async def discovery_instances(
    payload: DiscoveryInstancesRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryInstance]:
    """Search instances matching selected classes / properties / global search query."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        instances = await graph_service.discover_instances(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            class_uris=payload.class_uris,
            property_uris=payload.property_uris,
            search=payload.search,
            limit=payload.limit,
            offset=payload.offset,
            enrich=payload.enrich,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        DiscoveryInstance(
            uri=i.uri,
            label=i.label,
            class_uri=i.class_uri,
            class_label=i.class_label,
            properties=i.properties,
            object_properties=i.object_properties,
            domain_relations_count=i.domain_relations_count,
            range_relations_count=i.range_relations_count,
            properties_count=i.properties_count,
            bfo_bucket_uri=i.bfo_bucket_uri,
            bfo_bucket_label=i.bfo_bucket_label,
        )
        for i in instances
    ]


@router.post("/discovery/instance-detail", dependencies=READ)
async def discovery_instance_detail(
    payload: DiscoveryInstanceDetailRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> DiscoveryInstanceDetail:
    """Fetch full detail for a single instance: all data properties and relations."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        detail = await graph_service.discover_instance_detail(
            workspace_id=payload.workspace_id,
            graph_uris=payload.graph_uris,
            instance_uri=payload.instance_uri,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return DiscoveryInstanceDetail(
        uri=detail.uri,
        label=detail.label,
        class_uri=detail.class_uri,
        class_label=detail.class_label,
        data_properties=[
            DiscoveryDataPropertyItem(
                predicate_uri=dp.predicate_uri,
                predicate_label=dp.predicate_label,
                value=dp.value,
            )
            for dp in detail.data_properties
        ],
        relations=[
            DiscoveryInspectorRelationItem(
                role=r.role,
                predicate_uri=r.predicate_uri,
                predicate_label=r.predicate_label,
                other_uri=r.other_uri,
                other_label=r.other_label,
            )
            for r in detail.relations
        ],
    )


@router.post("/discovery/relation-types", dependencies=READ)
async def discovery_relation_types(
    payload: DiscoveryRelationTypesRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryRelationType]:
    """List object-property relation types found for selected/visible instances."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        relation_types = await graph_service.discover_relation_types(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            instance_uris=payload.instance_uris,
            graph_level=payload.graph_level,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [DiscoveryRelationType(uri=r.uri, label=r.label, count=r.count) for r in relation_types]


@router.post("/discovery/relations", dependencies=READ)
async def discovery_relations(
    payload: DiscoveryRelationsRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryRelationRow]:
    """List concrete relation rows (domain → predicate → range) for selected instances."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        relations = await graph_service.discover_relations(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            instance_uris=payload.instance_uris,
            relation_uris=payload.relation_uris,
            limit=payload.limit,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        DiscoveryRelationRow(
            relation_uri=r.relation_uri,
            relation_label=r.relation_label,
            domain_uri=r.domain_uri,
            domain_label=r.domain_label,
            domain_class_uri=r.domain_class_uri,
            domain_class_label=r.domain_class_label,
            range_uri=r.range_uri,
            range_label=r.range_label,
            range_class_uri=r.range_class_uri,
            range_class_label=r.range_class_label,
            role=r.role,
        )
        for r in relations
    ]


@router.post("/discovery/triples-export", dependencies=FEATURE_ONLY)
async def discovery_triples_export(
    payload: DiscoveryTriplesExportRequest,
    current_user: User = Depends(get_current_user_required),
) -> DiscoveryTriplesExportResponse:
    """Serialize discovery preview triples with rdflib (Turtle groups by subject URI)."""
    await authz.require("UseFeature", user=current_user, workspace=payload.workspace_id, id="graph")
    rows = [t.model_dump() for t in payload.triples]
    fmt = payload.format  # type: ignore[arg-type]
    try:
        content, filename, media_type = serialize_discovery_triples(rows, fmt)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DiscoveryTriplesExportResponse(
        content=content,
        filename=filename,
        media_type=media_type,
    )


# ── Network node endpoints ──────────────────────────────────────────────────


@router.post("/network/node-properties", dependencies=READ)
async def network_node_properties(
    payload: NetworkNodePropertiesRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryProperty]:
    """Return all data properties available for instances of a given class in the network view."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        properties = await graph_service.discover_properties(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            class_uris=[payload.class_uri],
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [DiscoveryProperty(uri=p.uri, label=p.label, kind=p.kind) for p in properties]


@router.post("/network/node-instances", dependencies=READ)
async def network_node_instances(
    payload: NetworkNodeInstancesRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[DiscoveryInstance]:
    """Return instances of a given class with the selected data properties for the network table view."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    try:
        instances = await graph_service.discover_instances(
            workspace_id=payload.workspace_id,
            graph_uri=payload.graph_uri,
            class_uris=[payload.class_uri],
            property_uris=payload.property_uris,
            search="",
            limit=payload.limit,
            enrich=payload.enrich,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        DiscoveryInstance(
            uri=i.uri,
            label=i.label,
            class_uri=i.class_uri,
            class_label=i.class_label,
            properties=i.properties,
            object_properties=i.object_properties,
            domain_relations_count=i.domain_relations_count,
            range_relations_count=i.range_relations_count,
            properties_count=i.properties_count,
            bfo_bucket_uri=i.bfo_bucket_uri,
            bfo_bucket_label=i.bfo_bucket_label,
        )
        for i in instances
    ]


@router.get("/network/parents", dependencies=READ)
async def get_network_parents(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_names: list[str] = Query(default=[], alias="graph_names"),
    node_iris: list[str] = Query(default=[], alias="node_iris"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphData:
    """Return parent class nodes for given frontier node IRIs.

    Handles both individuals (returns rdf:type class + edge) and
    classes (returns rdfs:subClassOf parents from schema graph + edges).
    Call once per progressive expansion level.
    """
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        result = await graph_service.get_network_parents(
            workspace_id=workspace_id,
            graph_names=graph_names,
            node_iris=node_iris,
        )
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphData(
        nodes=[_node_to_schema(n) for n in result.nodes],
        edges=[_edge_to_schema(e) for e in result.edges],
    )


# ── Backend-driven query endpoint (Explore rework, AUDIT §7b) ──────────────────


def _build_graph_query_service(graph_service: GraphService) -> GraphQueryService:
    """Wire a GraphQueryService over the configured triple store for this request."""
    triple_store = graph_service._get_triple_store()
    store = GraphQueryTripleStoreAdapter(
        triple_store, fts_backend=resolve_fts_backend(triple_store)
    )

    async def _owned_graphs(workspace_id: str) -> set[str]:
        assert graph_service.access_scope is not None
        graph_service.access_scope.require(workspace_id)
        return set(graph_service.access_scope.readable)

    # Every query target requires an explicit grant; system graphs are not a bypass.
    system_graphs: set[str] = set()
    # Engine's multi-tier cache (hot Redis + cold FS/object-storage) when available, else a
    # local FS fallback; None when TTL <= 0 (caching disabled → the service's no-op caches).
    cache = _resolve_query_cache()
    return GraphQueryService(
        store,
        owned_graphs=_owned_graphs,
        system_graphs=system_graphs,
        count_cache=cache,
        page_cache=cache,
        columns_cache=cache,
        cache_namespace=_scope_cache_key(triple_store, "query"),
    )


@router.post("/query", dependencies=READ)
async def graph_query(
    payload: GraphQueryRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphQueryResponse:
    """Compile a ViewQuerySpec to one SPARQL query and return columns + rows + page + count."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    service = _build_graph_query_service(graph_service)
    try:
        result = await service.run_query(
            spec=payload.spec.to_domain(),
            workspace_id=payload.workspace_id,
            cursor=payload.cursor,
            limit=payload.limit,
            include_sparql=payload.include_sparql,
            force_count_refresh=payload.force_count_refresh,
            force_refresh=payload.force_refresh,
        )
    except GraphAccessError as exc:  # workspace does not own a requested graph
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:  # malformed / guard-exceeded spec
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphQueryResponse.from_result(result)


@router.post("/query/facets", dependencies=READ)
async def graph_query_facets(
    payload: GraphFacetsRequest,
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphFacetsResponse:
    """Distinct values + counts for one column under the other columns' filters (Excel dropdown)."""
    graph_service = await graph_section_service(
        graph_service, current_user.id, payload.workspace_id
    )
    service = _build_graph_query_service(graph_service)
    try:
        result = await service.facets(
            spec=payload.spec.to_domain(),
            workspace_id=payload.workspace_id,
            target_column_id=payload.target_column_id,
            search=payload.search,
            limit=payload.limit,
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphFacetsResponse.from_domain(result)


@router.get("/columns", dependencies=READ)
async def graph_columns(
    workspace_id: str = Query(..., description="Workspace ID"),
    graph_uri: list[str] = Query(..., description="Named graph URI(s)"),
    class_uri: list[str] = Query(..., description="Anchor class URI(s)"),
    force_refresh: bool = Query(default=False, description="Refresh discovered columns"),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphColumnsResponse:
    """Discover selectable columns (ontology ∪ data) for an anchored class + type inference."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    service = _build_graph_query_service(graph_service)
    try:
        cols = await service.discover_columns(
            workspace_id=workspace_id,
            graph_uris=graph_uri,
            class_uris=class_uri,
            force_refresh=force_refresh,
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return GraphColumnsResponse.from_domain(class_uri, cols)


@router.get("/search", dependencies=READ)
async def graph_search(
    workspace_id: str = Query(..., description="Workspace ID"),
    q: str = Query(..., min_length=1, description="Free-text query"),
    class_uri: list[str] = Query(default=[], description="Optional class filter"),
    graph_uri: list[str] = Query(
        default=[], description="Optional named graph URI(s); default = all owned"
    ),
    limit: int = Query(default=20, le=100),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> GraphSearchResponse:
    """Google-like entity search: classes ∪ individuals across owned graphs, each tagged with kind."""
    graph_service = await graph_section_service(graph_service, current_user.id, workspace_id)
    service = _build_graph_query_service(graph_service)
    try:
        hits = await service.search_entities(
            workspace_id=workspace_id,
            graph_uris=graph_uri,
            query=q,
            limit=limit,
            class_uris=class_uri,
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GraphServiceUnavailableError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return GraphSearchResponse.from_domain(q, hits)


@router.get("/admin/catalog")
async def graph_policy_inventory(
    _admin: User = Depends(require_superadmin),
    graph_service: GraphService = Depends(get_graph_service),
) -> list[dict[str, object]]:
    """Platform-admin inventory of effective saved and initial graph assignments."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
        catalog_inventory,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.resource_access_postgres import (
        effective_graph_policies,
    )

    async with AsyncSessionLocal() as db:
        policies = await effective_graph_policies(db)
    return await asyncio.to_thread(
        catalog_inventory, graph_service._get_catalog_store(), live_settings(), policies
    )


# ── Platform Settings › Knowledge graph › Snapshots (#1738) ──────────────────────
# Platform administrators' routes, under ``/admin/snapshots``: their own module.
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__snapshots import (  # noqa: E402, E501
    router as _snapshots_router,
)

router.include_router(_snapshots_router)

# The graph read model's routes (#1737): the term index search and Platform Settings'
# read model (status, Rebuild), in their own module.
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__read_model import (  # noqa: E402, E501
    router as _read_model_router,
)

router.include_router(_read_model_router)
