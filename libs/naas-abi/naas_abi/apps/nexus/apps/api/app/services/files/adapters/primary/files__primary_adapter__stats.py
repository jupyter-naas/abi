"""A folder's size and file count: ``/api/files/stats`` (#1786 S3).

* ``GET /stats/{path}?scope=&workspace_id=&refresh=``: one folder, authorized as a
  read of it (the same action as reading a file in its view). ``refresh`` lists it
  again rather than read the cache (the web's "Calculate size").
* ``POST /stats`` ``{paths, scope, workspace_id}``: up to ``MAX_BATCH_PATHS`` folders
  of one view, for the rows of a listing. Each path is authorized on its own and
  answered on its own, ``{path, stats, error}``: a refused or missing folder is an
  ``error`` (``status``, ``detail``) beside the others' sizes, never a failed batch.

Neither holds a request-scoped database session (``get_current_user_released``):
the listing runs in a worker thread through ``FolderStatsService``, which answers
from the cache, lists a folder once however many ask, and a few at a time.

The routes are built by ``folder_stats_router`` with the authorization of the files
routes (``_authorize_path``), passed in: this module does not import them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_released,
)
from naas_abi.apps.nexus.apps.api.app.services.exceptions import http_status_of
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    SCOPE_PATTERN,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStats
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.runtime import (
    folder_stats_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.service import (
    FolderStatsService,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core import logger
from pydantic import BaseModel, Field

# ``_authorize_path`` of the files routes: (user, path, workspace_id, scope, op) -> the
# storage path, or an HTTP refusal.
Authorize = Callable[[User, str, str | None, str, str], Awaitable[str]]

# The rows of a listing are asked a page at a time.
MAX_BATCH_PATHS = 20


class FolderStatsBody(BaseModel):
    file_count: int
    total_bytes: int
    truncated: bool
    computed_at: datetime


class FolderStatsResponse(FolderStatsBody):
    path: str


class FolderStatsError(BaseModel):
    status: int
    detail: str


class FolderStatsItem(BaseModel):
    path: str
    stats: FolderStatsBody | None = None
    error: FolderStatsError | None = None


class FolderStatsBatchRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=MAX_BATCH_PATHS)
    workspace_id: str | None = Field(default=None, min_length=1, max_length=100)
    scope: str = Field(default="workspace", pattern=SCOPE_PATTERN)


class FolderStatsBatchResponse(BaseModel):
    results: list[FolderStatsItem]


def _body(stats: FolderStats) -> FolderStatsBody:
    return FolderStatsBody(
        file_count=stats.file_count,
        total_bytes=stats.total_bytes,
        truncated=stats.truncated,
        computed_at=stats.computed_at,
    )


def _error(exc: Exception) -> FolderStatsError:
    """A path's failure as the files routes would answer it alone."""
    if isinstance(exc, HTTPException):
        return FolderStatsError(status=exc.status_code, detail=str(exc.detail))
    mapped = http_status_of(exc)
    if mapped is not None:
        return FolderStatsError(status=mapped[0], detail=mapped[1])
    logger.error(f"Folder sizes: {exc!r}")
    return FolderStatsError(status=500, detail="The size of this folder could not be computed")


def folder_stats_router(authorize: Authorize, declares_read: list) -> APIRouter:
    """The routes, with the files routes' authorization and their ``read`` declarations."""
    router = APIRouter()

    @router.get(
        "/stats/{path:path}", response_model=FolderStatsResponse, dependencies=declares_read
    )
    async def get_folder_stats(
        path: str,
        workspace_id: str | None = Query(default=None, max_length=100),
        scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
        refresh: bool = Query(default=False, description="List the folder again"),
        current_user: User = Depends(get_current_user_released),
        files_service: FilesService = Depends(get_files_service),
        stats_service: FolderStatsService = Depends(folder_stats_service),
    ) -> FolderStatsResponse:
        scoped_path = await authorize(current_user, path, workspace_id, scope, "read")
        stats = await stats_service.stats(files_service, scoped_path, refresh=refresh)
        return FolderStatsResponse(path=path, **_body(stats).model_dump())

    @router.post(
        "/stats", response_model=FolderStatsBatchResponse, dependencies=declares_read
    )
    async def get_folders_stats(
        payload: FolderStatsBatchRequest,
        current_user: User = Depends(get_current_user_released),
        files_service: FilesService = Depends(get_files_service),
        stats_service: FolderStatsService = Depends(folder_stats_service),
    ) -> FolderStatsBatchResponse:
        async def one(path: str) -> FolderStatsItem:
            try:
                scoped = await authorize(
                    current_user, path, payload.workspace_id, payload.scope, "read"
                )
                stats = await stats_service.stats(files_service, scoped)
            except Exception as exc:  # noqa: BLE001 - one path's failure is its own
                return FolderStatsItem(path=path, error=_error(exc))
            return FolderStatsItem(path=path, stats=_body(stats))

        results = await asyncio.gather(*(one(path) for path in payload.paths))
        return FolderStatsBatchResponse(results=list(results))

    return router
