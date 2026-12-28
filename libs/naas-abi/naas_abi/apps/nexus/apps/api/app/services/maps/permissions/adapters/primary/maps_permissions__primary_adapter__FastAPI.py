"""HTTP routes for Maps availability, mounted under ``/api/maps/permissions``.

Settings → Maps → Access: which workspaces may use each deployment layer /
basemap (seeds) and each custom one this workspace owns. Reading is for the
workspace's administrators (``GetMapsAccess``); changing follows ``permissions/service.py``
(deployment items and "every workspace" need a platform superadmin; custom
items only touch workspaces the actor administers).

Where an item is used is each workspace's offer (``iam/given_maps``): the answer reads it
across every workspace, and a change is written into the offer of each workspace it
changes, as the caller (IAM refuses what they do not hold: 403). A workspace whose access
policy is no allow-list yet is read from ``maps_grants``; a change it would need is
refused (409) until the access migration has converted it.

``/mode`` (#1935): whether the workspace is given every deployment feed (or basemap), the
ones added later too, or the ones it uses by name. Switching to by name is a narrowing (a
workspace admin may: one added later is not given); back to every one is giving every
item (the platform admin's).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    is_platform_admin,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import given_maps
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.adapters.primary.maps_basemaps__primary_adapter__FastAPI import (  # noqa: E501
    get_maps_basemap_service,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.service import MapsBasemapService
from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.adapters.primary.maps_layouts__primary_adapter__FastAPI import (  # noqa: E501
    get_maps_layout_service,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.service import MapsLayoutService
from naas_abi.apps.nexus.apps.api.app.services.maps.permissions.adapters.secondary.postgres import (
    PostgresWorkspaceDirectory,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.permissions.factory import (
    postgres_maps_access,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.permissions.permissions__schema import (
    DEPLOYMENT,
    KIND_BASEMAP,
    KIND_LAYOUT,
    MapsGrant,
    MapsPermissionError,
    MapsPermissionValidationError,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.permissions.port import WorkspaceDirectoryPort
from naas_abi.apps.nexus.apps.api.app.services.maps.permissions.service import (
    MapsAccess,
    MapsActor,
    MapsOfferPendingError,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.seeds import maps_seed_registry
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    PermissionDeniedError,
    RevisionConflictError,
)
from pydantic import BaseModel, Field

router = APIRouter()

_directory = PostgresWorkspaceDirectory()


def get_maps_access() -> MapsAccess:
    return postgres_maps_access()


def get_workspace_directory() -> WorkspaceDirectoryPort:
    return _directory


class GrantIn(BaseModel):
    all_workspaces: bool = False
    workspace_ids: list[str] = Field(default_factory=list, max_length=500)


def _grant_out(grant: MapsGrant) -> dict[str, Any]:
    return {
        "all_workspaces": grant.workspace_ids is None,
        "workspace_ids": sorted(grant.workspace_ids or ()),
    }


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, MapsPermissionValidationError):
        return HTTPException(status_code=422, detail={"errors": exc.errors})
    if isinstance(exc, (MapsPermissionError, PermissionDeniedError)):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, IAMNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (MapsOfferPendingError, RevisionConflictError, IAMConflictError)):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=500, detail=f"Permission change failed: {exc}")


async def _items(
    request: Request,
    workspace_id: str,
    layouts: MapsLayoutService,
    basemaps: MapsBasemapService,
    superadmin: bool,
) -> list[dict[str, Any]]:
    """(kind, id, title, owner, editable) for the items this workspace can manage or sees."""
    registry = maps_seed_registry(request.app)
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, item_id: str, title: str, owner: str, editable: bool) -> None:
        if (kind, item_id) in seen:
            return
        seen.add((kind, item_id))
        items.append(
            {"kind": kind, "item_id": item_id, "title": title, "owner": owner, "editable": editable}
        )

    listed_layouts = (await layouts.list(workspace_id)).layouts
    listed_basemaps = (await basemaps.list(workspace_id)).basemaps
    titles = {(KIND_LAYOUT, layout.id): layout.title for layout in listed_layouts}
    titles.update({(KIND_BASEMAP, b.id): b.title for b in listed_basemaps})

    # Deployment items: all seeds, even those this workspace may not use (so they can be re-enabled).
    for seed in registry.layouts.values():
        add(
            KIND_LAYOUT,
            seed.id,
            titles.get((KIND_LAYOUT, seed.id), seed.title),
            DEPLOYMENT,
            superadmin,
        )
    for basemap_seed in registry.basemaps.values():
        b = basemap_seed.basemap
        add(KIND_BASEMAP, b.id, titles.get((KIND_BASEMAP, b.id), b.title), DEPLOYMENT, superadmin)
    for layout in listed_layouts:
        if not layout.system:
            add(
                KIND_LAYOUT,
                layout.id,
                layout.title,
                layout.shared_from or workspace_id,
                not layout.shared_from,
            )
    for basemap in listed_basemaps:
        if not basemap.system:
            add(
                KIND_BASEMAP,
                basemap.id,
                basemap.title,
                basemap.shared_from or workspace_id,
                not basemap.shared_from,
            )
    return items


@router.get("", dependencies=[guard("GetMapsAccess")])
async def list_permissions(
    request: Request,
    response: Response,
    workspace_id: str = Query(..., min_length=1),
    current_user=Depends(get_current_user_required),
    layouts: MapsLayoutService = Depends(get_maps_layout_service),
    basemaps: MapsBasemapService = Depends(get_maps_basemap_service),
    access: MapsAccess = Depends(get_maps_access),
    directory: WorkspaceDirectoryPort = Depends(get_workspace_directory),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    superadmin = await is_platform_admin(current_user.id)
    items = await _items(request, workspace_id, layouts, basemaps, superadmin)
    stored = {kind: await access.policy(kind) for kind in (KIND_LAYOUT, KIND_BASEMAP)}
    workspaces = await directory.administered(current_user.id, superadmin=superadmin)
    every = [w.id for w in await directory.every()] if access.offers is not None else []
    # Each workspace's offer, read once for every item.
    assignments = await access.assignments(every)
    found = []
    for item in items:
        grant = await access.view(
            item["kind"],
            item["item_id"],
            item["owner"],
            workspaces=every,
            assignments=assignments,
            stored=stored[item["kind"]],
        )
        found.append({**item, **_grant_out(grant)})
    return {
        "superadmin": superadmin,
        "workspaces": [{"id": w.id, "name": w.name} for w in workspaces],
        "items": found,
    }


@router.put("/{kind}/{item_id}", dependencies=[guard("UpdateMapsAccess")])
async def update_permission(
    kind: Literal["layout", "basemap"],
    item_id: str,
    body: GrantIn,
    request: Request,
    workspace_id: str = Query(..., min_length=1),
    current_user=Depends(get_current_user_required),
    layouts: MapsLayoutService = Depends(get_maps_layout_service),
    basemaps: MapsBasemapService = Depends(get_maps_basemap_service),
    access: MapsAccess = Depends(get_maps_access),
    directory: WorkspaceDirectoryPort = Depends(get_workspace_directory),
) -> dict[str, Any]:
    superadmin = await is_platform_admin(current_user.id)
    items = await _items(request, workspace_id, layouts, basemaps, superadmin)
    item = next((i for i in items if i["kind"] == kind and i["item_id"] == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail=f"No {kind} {item_id!r} in this workspace")
    if not item["editable"]:
        raise HTTPException(
            status_code=403,
            detail=(
                "Only a platform superadmin can change deployment items"
                if item["owner"] == DEPLOYMENT
                else "Shared from another workspace: change its access there"
            ),
        )
    workspaces = await directory.administered(current_user.id, superadmin=superadmin)
    known = {w.id for w in workspaces}
    if superadmin:
        unknown = set(body.workspace_ids) - known
        if unknown:
            raise HTTPException(
                status_code=422,
                detail={"errors": ["unknown workspaces: " + ", ".join(sorted(unknown))]},
            )
    actor = MapsActor(current_user.id, superadmin, frozenset(known))
    try:
        if access.offers is not None:
            # Each workspace's offer, written as the caller.
            grant = await access.give(
                kind,
                item_id,
                item["owner"],
                all_workspaces=body.all_workspaces,
                workspace_ids=set(body.workspace_ids),
                actor=actor,
                user=current_user,
                workspaces=[w.id for w in await directory.every()],
            )
        else:
            grant = await access.update(
                kind,
                item_id,
                item["owner"],
                all_workspaces=body.all_workspaces,
                workspace_ids=set(body.workspace_ids),
                actor=actor,
            )
    except Exception as exc:
        raise _http_error(exc) from exc
    return {**item, **_grant_out(grant)}


# -- every deployment item, or those named ------------------------------------------------

KINDS = (KIND_LAYOUT, KIND_BASEMAP)
NOT_AN_OFFER = "This workspace's access policy is not an allow-list yet"


class ModeIn(BaseModel):
    kind: Literal["layout", "basemap"]
    every: bool


def _seeds(request: Request) -> dict[str, list[str]]:
    """The deployment's items of each kind (the seeds), by id."""
    registry = maps_seed_registry(request.app)
    return {
        KIND_LAYOUT: [seed.id for seed in registry.layouts.values()],
        KIND_BASEMAP: [seed.basemap.id for seed in registry.basemaps.values()],
    }


async def _mode(request: Request, workspace_id: str) -> dict[str, Any]:
    container = await AUTHZ.container_of(workspace_id)
    offer = await AUTHZ.offer_of(container) if container else None
    if offer is None:
        raise HTTPException(status_code=409, detail=NOT_AN_OFFER)
    seeds = _seeds(request)
    return {
        "workspace_id": workspace_id,
        **{kind: given_maps.mode_of(offer, kind, seeds[kind]) for kind in KINDS},
    }


@router.get("/mode", dependencies=[guard("GetMapsAccess")])
async def read_mode(
    request: Request,
    response: Response,
    workspace_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    """For feeds (``layout``) and basemaps: ``every`` (every deployment item given, the
    ones added later too), ``used`` (the deployment items the workspace uses), ``seeds``
    (every deployment item)."""
    response.headers["Cache-Control"] = "no-store"
    return await _mode(request, workspace_id)


@router.put("/mode", dependencies=[guard("UpdateMapsAccess")])
async def update_mode(
    body: ModeIn,
    request: Request,
    workspace_id: str = Query(..., min_length=1),
    current_user=Depends(get_current_user_required),
) -> dict[str, Any]:
    """Give every deployment item of ``kind`` (``every``: the platform admin's), or name
    the ones the workspace uses (a narrowing); what it uses now is unchanged. Answers as
    ``GET /mode``."""
    from naas_abi.apps.nexus.apps.api.app.services.feature_access.runtime import (
        get_feature_access_service,
    )

    seeds = _seeds(request)[body.kind]

    def apply(offer: Any) -> Any:
        return replace(
            offer, **given_maps.with_mode(offer, body.kind, every=body.every, seeds=seeds)
        )

    await _mode(request, workspace_id)  # 409 before any write
    try:
        await get_feature_access_service().set_maps(
            current_user,
            workspace_id,
            apply,
            detail=f"{body.kind}:{'every' if body.every else 'named'}",
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    return await _mode(request, workspace_id)
