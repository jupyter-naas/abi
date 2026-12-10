"""Folder archives prepared in the background: ``/api/files/archives`` (#1786 S2).

* ``POST /archives`` ``{path, scope, workspace_id}``: authorized as a folder
  download is (``read`` in the folder's view), planned against the prepared limits
  (413 ``archive_too_large``, the S1 body), queued (202 with the job). A person has
  ``max_per_user`` archives waiting or being built: past it, 429 ``archive_busy``.
* ``GET /archives``: the caller's archives that have not expired.
* ``GET /archives/{id}``: one of them, with its progress (another person's is 404).
* ``DELETE /archives/{id}``: cancel one waiting or being built, or remove a finished
  one and its zip (204).
* ``GET /archives/{id}/download``: the zip, streamed from object storage, for its
  owner, who must still be allowed to read the folder; 410 once it expired.

None holds a request-scoped database session (``get_current_user_released``): the
store is asked in short calls, the storage read in worker threads. In a view of
someone's workspace their archives are private: none listed, none found; asking for
one is a write (refused).

The routes are built by ``archive_jobs_router`` with the authorization of the files
routes (``_authorize_path``), passed in: this module does not import them.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_released,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__archive import (  # noqa: E501
    RETRY_AFTER_SECONDS,
    ArchiveResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    ArchiveBusyError,
    ArchiveExpiredError,
    ArchiveJob,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.runtime import (
    archive_jobs_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    SCOPE_PATTERN,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from pydantic import BaseModel, Field

# ``_authorize_whole_folder`` of the files routes: (user, path, workspace_id, scope, op,
# files service) -> the storage path, or an HTTP refusal.
Authorize = Callable[[User, str, str | None, str, str, FilesService], Awaitable[str]]

DOWNLOAD_CHUNK = 64 * 1024


class PrepareArchiveRequest(BaseModel):
    path: str = Field(default="", max_length=500)
    workspace_id: str | None = Field(default=None, min_length=1, max_length=100)
    scope: str = Field(default="workspace", pattern=SCOPE_PATTERN)


class ArchiveJobResponse(BaseModel):
    """A prepared archive, as its owner sees it. Times are UTC."""

    id: str
    status: str
    scope: str
    workspace_id: str | None
    path: str
    filename: str
    file_count: int
    total_bytes: int
    done_files: int
    done_bytes: int
    archive_bytes: int | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime | None


class ArchiveJobListResponse(BaseModel):
    archives: list[ArchiveJobResponse]


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def job_response(job: ArchiveJob) -> ArchiveJobResponse:
    return ArchiveJobResponse(
        id=job.id,
        status=job.status,
        scope=job.scope,
        workspace_id=job.workspace_id,
        path=job.path,
        filename=job.filename,
        file_count=job.file_count,
        total_bytes=job.total_bytes,
        done_files=job.done_files,
        done_bytes=job.done_bytes,
        archive_bytes=job.archive_bytes,
        error_code=job.error_code,
        created_at=_utc(job.created_at),  # type: ignore[arg-type]
        started_at=_utc(job.started_at),
        finished_at=_utc(job.finished_at),
        expires_at=_utc(job.expires_at),
    )


def archive_busy_response(exc: ArchiveBusyError) -> JSONResponse:
    """429 with the body of a folder download refused a slot (S1), ``scope: user``."""
    return JSONResponse(
        status_code=429,
        content={
            "detail": str(exc),
            "code": exc.code,
            "scope": "user",
            "in_flight": exc.in_flight,
            "max_per_user": exc.max_per_user,
        },
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archive not found")


def _zip_chunks(service: ArchiveJobService, key: str) -> Iterator[bytes]:
    """The zip, a chunk at a time (Starlette iterates it in worker threads)."""
    with service.exports.open(key) as stream:
        while chunk := stream.read(DOWNLOAD_CHUNK):
            yield chunk


def archive_jobs_router(authorize: Authorize, declares_read: list) -> APIRouter:
    """The routes, with the files routes' authorization and their ``read`` declarations."""
    router = APIRouter()

    @router.post(
        "/archives",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=ArchiveJobResponse,
        dependencies=declares_read,
    )
    async def prepare_folder_archive(
        payload: PrepareArchiveRequest,
        current_user: User = Depends(get_current_user_released),
        service: ArchiveJobService = Depends(archive_jobs_service),
    ):
        """Queue the folder's archive: built in the background, downloaded when ready."""
        scoped_path = await authorize(
            current_user, payload.path, payload.workspace_id, payload.scope, "read", service.files
        )
        try:
            job = await service.create(
                user_id=current_user.id,
                workspace_id=payload.workspace_id,
                scope=payload.scope,
                path=scoped_path,
            )
        except ArchiveBusyError as exc:
            return archive_busy_response(exc)
        return job_response(job)

    @router.get("/archives", response_model=ArchiveJobListResponse)
    async def list_prepared_archives(
        current_user: User = Depends(get_current_user_released),
        service: ArchiveJobService = Depends(archive_jobs_service),
    ) -> ArchiveJobListResponse:
        if viewing():
            return ArchiveJobListResponse(archives=[])  # the person's own: private
        jobs = await service.list(current_user.id)
        return ArchiveJobListResponse(archives=[job_response(job) for job in jobs])

    @router.get("/archives/{job_id}", response_model=ArchiveJobResponse)
    async def get_prepared_archive(
        job_id: str,
        current_user: User = Depends(get_current_user_released),
        service: ArchiveJobService = Depends(archive_jobs_service),
    ) -> ArchiveJobResponse:
        if viewing():
            raise _not_found()
        return job_response(await service.get(current_user.id, job_id))

    @router.delete("/archives/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def cancel_or_remove_prepared_archive(
        job_id: str,
        current_user: User = Depends(get_current_user_released),
        service: ArchiveJobService = Depends(archive_jobs_service),
    ) -> Response:
        await service.cancel_or_remove(current_user.id, job_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get("/archives/{job_id}/download", dependencies=declares_read)
    async def download_prepared_archive(
        job_id: str,
        current_user: User = Depends(get_current_user_released),
        service: ArchiveJobService = Depends(archive_jobs_service),
    ):
        """The zip, for its owner, while they may still read the folder."""
        if viewing():
            raise _not_found()
        job = await service.ready_to_download(current_user.id, job_id)
        # Rights change: the folder is authorized again, as a folder download is.
        await authorize(current_user, job.path, job.workspace_id, job.scope, "read", service.files)
        try:
            size = await run_in_threadpool(service.exports.size, job.storage_key)
        except Exceptions.ObjectNotFound:
            raise ArchiveExpiredError(
                "This archive is no longer available. Prepare it again."
            ) from None
        return ArchiveResponse(
            _zip_chunks(service, job.storage_key),
            filename=job.filename,
            on_close=lambda: None,
            content_length=size,
        )

    return router
