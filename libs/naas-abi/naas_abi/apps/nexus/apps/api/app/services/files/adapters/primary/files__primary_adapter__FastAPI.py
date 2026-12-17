"""Files FastAPI primary adapter."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, status
from fastapi import File as FastAPIFile
from fastapi import UploadFile as FastAPIUploadFile
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.bounded_work import BoundedWork
from naas_abi.apps.nexus.apps.api.app.core.request_body import read_upload
from naas_abi.apps.nexus.apps.api.app.core.user_content import user_content_headers
from naas_abi.apps.nexus.apps.api.app.services import usage_limits
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_released,
)
from naas_abi.apps.nexus.apps.api.app.services.files import storage_quota
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__archive import (  # noqa: E501
    ArchiveResponse,
    archive_busy,
    archive_slots,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__archive_jobs import (  # noqa: E501
    archive_jobs_router,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__schemas import (  # noqa: E501
    CreateFileRequest,
    CreateFolderRequest,
    FileContent,
    FileInfo,
    FileListResponse,
    FileView,
    FileViewsResponse,
    RenameRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__stats import (  # noqa: E501
    folder_stats_router,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drive_access import (
    offered,
    require_offered,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drives.scripts.legacy_storage_migration import (
    LegacyStorageMigrator,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    PLATFORM_DRIVE_ROOT,
    SCOPE_MY_DRIVE,
    SCOPE_ORGANIZATION_DRIVE,
    SCOPE_PATTERN,
    SCOPE_PLATFORM_DRIVE,
    SCOPE_SYSTEM_DRIVE,
    SCOPE_WORKSPACE,
    SYSTEM_DRIVE_ROOT,
    WORKSPACE_DRIVE_ROOT,
    drive_scope_of,
    my_drive_root,
    organization_drive_root,
    workspace_drive_root,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    FileContentData,
    FileInfoData,
    FileListResponseData,
    InvalidPathError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.placement import (
    ensure_organization_drive_placed,
    ensure_workspace_drive_placed,
)
from naas_abi.apps.nexus.apps.api.app.services.files.recents import (
    MAX_RECENTS,
    RecentFile,
    recent_files,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService, FileTree
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import TYPE_OF
from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import (
    OFF,
    ORG_FILES,
    PLATFORM_FILES,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    PLATFORM,
    nexus_resource,
    org_container,
    org_of,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from naas_abi_core.engine.call_context import as_service_account

# Every route reads its user on the request's session (``get_current_user_required``),
# except the folder archive: its response streams for as long as the zip takes,
# and a request-scoped session is closed only after the response, so it reads
# its user on a session of its own (``get_current_user_released``). So do the
# prepared archives (``/archives``, S2), which plan, stream or remove in storage, and
# the folder sizes (``/stats``, S3), which list a folder in a worker thread.
# ``router``, joining them, is built at the end of this module.
_user_router = APIRouter(dependencies=[Depends(get_current_user_required)])
_archive_router = APIRouter()


class FilesFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


# What a request does to a file, and the IAM action it needs in each view (the
# ``scope`` of a request): Workspace Files, My Files, Organization Files (decided at
# the organization), Platform Files and System Files (decided at the platform).
_ACTIONS: dict[str, dict[str, str]] = {
    "list": {
        SCOPE_WORKSPACE: "ListFiles",
        SCOPE_MY_DRIVE: "ListMyFiles",
        SCOPE_ORGANIZATION_DRIVE: "ListOrgFiles",
        SCOPE_PLATFORM_DRIVE: "ListPlatformFiles",
        SCOPE_SYSTEM_DRIVE: "ListObjectStoreFiles",
    },
    "read": {
        SCOPE_WORKSPACE: "GetFile",
        SCOPE_MY_DRIVE: "GetMyFile",
        SCOPE_ORGANIZATION_DRIVE: "GetOrgFile",
        SCOPE_PLATFORM_DRIVE: "GetPlatformFile",
        SCOPE_SYSTEM_DRIVE: "GetObjectStoreFile",
    },
    "write": {
        SCOPE_WORKSPACE: "PutFile",
        SCOPE_MY_DRIVE: "PutMyFile",
        SCOPE_ORGANIZATION_DRIVE: "PutOrgFile",
        SCOPE_PLATFORM_DRIVE: "PutPlatformFile",
        SCOPE_SYSTEM_DRIVE: "PutObjectStoreFile",
    },
    "delete": {
        SCOPE_WORKSPACE: "DeleteFile",
        SCOPE_MY_DRIVE: "DeleteMyFile",
        SCOPE_ORGANIZATION_DRIVE: "DeleteOrgFile",
        SCOPE_PLATFORM_DRIVE: "DeletePlatformFile",
        SCOPE_SYSTEM_DRIVE: "DeleteObjectStoreFile",
    },
}
# The id of each view's root below its type (``file/workspace/...``,
# ``platform_file/platform/...``): a path id has one segment at least.
_PLATFORM_FILES_ROOT_ID = "platform"
_SYSTEM_FILES_ROOT_ID = "system"


# Office previews run a converter process; extraction decompresses and writes
# every member. Both run off the event loop, a few at a time for the process,
# and a caller starts a bounded number a minute.
_OFFICE_PREVIEW = BoundedWork("office previews", concurrent=2, per_user=20)
_ARCHIVE_EXTRACT = BoundedWork("archive extractions", concurrent=2, per_user=10)


def _declares(op: str) -> list:
    """The route authorizes inline, once the drive and the path are resolved."""
    return [declares(name) for name in _ACTIONS[op].values()]


def _below(storage_path: str, root: str) -> list[str]:
    """The segments of ``storage_path`` under ``root`` (all of them for no root)."""
    rest = storage_path[len(root) :] if root else storage_path
    return [segment for segment in rest.split("/") if segment]


@dataclass(frozen=True)
class _Target:
    """A path the caller was authorized on, in its view (``scope``), and how
    anything below it is named: ``(head, *segments below root)`` in ``container``."""

    path: str
    scope: str
    root: str
    head: str
    container: str

    def id_of(self, storage_path: str) -> tuple[str, ...]:
        return (self.head, *_below(storage_path, self.root))

    @property
    def is_root(self) -> bool:
        """The view's root itself: the whole drive."""
        return not _below(self.path, self.root)


async def _allowed_of(
    current_user: User, target: _Target, op: str, paths: Sequence[str]
) -> list[str]:
    """The ``paths`` the caller may ``op``, in one IAM ``filter``."""
    if not paths:
        return []
    action = _ACTIONS[op][target.scope]
    type_name = TYPE_OF[action]
    return await authz.AUTHZ.filter(
        action,
        paths,
        user=current_user,
        resource_of=lambda path: nexus_resource(
            type_name, container=target.container, id=target.id_of(path)
        ),
    )


async def _all_allowed(current_user: User, target: _Target, op: str, paths: Sequence[str]) -> bool:
    """Whether the caller may ``op`` every one of ``paths``."""
    return len(await _allowed_of(current_user, target, op, paths)) == len(paths)


async def _readable(current_user: User, target: _Target, tree: FileTree) -> list[str]:
    """The files of ``tree`` the caller would see browsing it: each one they may
    read, in folders they may all list (the browser hides a folder ``list`` is
    denied on, and what is in it)."""
    hidden = set(tree.dirs) - set(await _allowed_of(current_user, target, "list", tree.dirs))
    readable = await _allowed_of(current_user, target, "read", tree.files)
    return [
        path for path in readable if not any(path == d or path.startswith(f"{d}/") for d in hidden)
    ]


async def _require_visible_and(
    current_user: User, target: _Target, tree: FileTree, op: str
) -> None:
    """Refuse (403) unless the caller sees every folder (``list``) and file
    (``read``) of ``tree`` and may ``op`` each entry: an operation on a folder
    never reaches what a policy hides below it (#904, B2)."""
    allowed = (
        await _all_allowed(current_user, target, "list", tree.dirs)
        and await _all_allowed(current_user, target, "read", tree.files)
        and await _all_allowed(current_user, target, op, tree.entries)
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Part of this folder is not yours to change",
        )


def _ensure_room(files_service: FilesService, target: _Target, adding: int) -> None:
    """A workspace's files stay within ``usage_limits.workspace_storage_bytes``
    (413 past it, #904 Bn12). Other views are decided at their organization or the
    platform, and a person's own files are bounded by their upload cap."""
    if target.scope != SCOPE_WORKSPACE:
        return
    storage_quota.ensure_room(
        files_service, target.root, adding, usage_limits.limits().workspace_storage_bytes
    )


async def _make_room(
    files_service: FilesService, target: _Target, size: int, *, replacing: bool = False
) -> None:
    """``_ensure_room`` for a write of ``size`` bytes, off the event loop (the drive
    may be walked: a listing and a stat a file). Writing over a file is charged only
    what it adds to it."""
    if target.scope != SCOPE_WORKSPACE or usage_limits.limits().workspace_storage_bytes <= 0:
        return

    def charge() -> None:
        adding = size - files_service.file_size(target.path) if replacing else size
        _ensure_room(files_service, target, max(0, adding))

    await asyncio.to_thread(charge)


def _reject_drive_root(target: _Target) -> None:
    """The root of a view is the whole drive, with the system files at its top
    (``.settings``, ``.home``, ``.manifest.json``): never deleted or renamed
    (#904, B4)."""
    if target.is_root:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The root of a drive cannot be deleted or renamed",
        )


def _reject_system_path(*paths: str) -> None:
    """System files (any path segment starting with ".") are read-only over HTTP.

    The UI hides and locks them; this is the same rule enforced server-side, so
    no client can create, change, move or delete them. Server code that owns
    them (folder markers, agents) goes through FilesService directly.
    """
    for path in paths:
        if any(segment.startswith(".") for segment in path.split("/") if segment):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='System files (names starting with ".") are read-only',
            )


async def _record_file(scope: str, storage_path: str, action: str, summary: str = "") -> None:
    """A change in Workspace Files, in its workspace's activity, by its path in the
    drive. The other drives belong to no workspace: nothing is recorded."""
    if scope != SCOPE_WORKSPACE:
        return
    rest = storage_path.removeprefix(f"{WORKSPACE_DRIVE_ROOT}/")
    workspace_id, _, path = rest.partition("/")
    if rest != storage_path and path:
        await record_activity(workspace_id, action, "file", path, summary)


def _to_file_info_schema(value: FileInfoData) -> FileInfo:
    return FileInfo(
        name=value.name,
        path=value.path,
        type=value.type,
        size=value.size,
        modified=value.modified,
        content_type=value.content_type,
    )


def _to_file_content_schema(value: FileContentData) -> FileContent:
    return FileContent(
        path=value.path,
        content=value.content,
        content_type=value.content_type,
    )


def _to_file_list_response_schema(value: FileListResponseData) -> FileListResponse:
    return FileListResponse(
        files=[_to_file_info_schema(file) for file in value.files],
        path=value.path,
        total=value.total,
    )


def _normalize_workspace_id(workspace_id: str) -> str:
    normalized = FilesService.normalize_relative_path(workspace_id)
    if "/" in normalized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="workspace_id must be a single path segment",
        )
    return normalized


def _normalize_user_id(user_id: str) -> str:
    normalized = FilesService.normalize_relative_path(user_id)
    if "/" in normalized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user_id must be a single path segment",
        )
    return normalized


def _scope_to_path(root: str, path: str) -> str:
    """Anchor ``path`` under ``root`` regardless of whether the caller already
    prefixed it. Accepts an empty path (returns the root itself). An empty
    ``root`` means "no prefix" : paths are returned as-is, resolving against
    the underlying object-storage root."""
    normalized_path = FilesService.normalize_relative_path(path, allow_empty=True)
    if not root:
        return normalized_path
    if not normalized_path:
        return root
    if normalized_path == root or normalized_path.startswith(f"{root}/"):
        return normalized_path
    return f"{root}/{normalized_path}"


def _resolve_workspace_scoped_path(path: str, workspace_id: str | None) -> tuple[str, str]:
    """Resolve a workspace-drive path to its storage key.

    Callers may pass:
    - a path relative to the workspace root (``docs/readme.md``)
    - a legacy bare-workspace path (``ws-1/docs/readme.md``)
    - a full storage path returned by list/create (``naas_abi/workspace-drive/ws-1/...``)

    List/rename/delete round-trip the full storage path from the API response, so
    already-scoped paths must not be re-prefixed under the workspace root.
    """
    normalized_path = FilesService.normalize_relative_path(path, allow_empty=True)
    normalized_workspace = _normalize_workspace_id(workspace_id) if workspace_id else None
    drive_prefix = f"{WORKSPACE_DRIVE_ROOT}/"

    if not normalized_workspace:
        if not normalized_path:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="workspace_id is required when path is empty",
            )
        if normalized_path.startswith(drive_prefix):
            rest = normalized_path[len(drive_prefix) :]
            if not rest:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="workspace_id is required when path is empty",
                )
            normalized_workspace = _normalize_workspace_id(rest.split("/", 1)[0])
        else:
            # Legacy bare-workspace path layout: <ws>/...
            normalized_workspace = _normalize_workspace_id(normalized_path.split("/", 1)[0])

    root = workspace_drive_root(normalized_workspace)

    # Full storage paths from list/create/rename round-trips.
    if normalized_path == WORKSPACE_DRIVE_ROOT:
        return normalized_workspace, root
    if normalized_path == root or normalized_path.startswith(f"{root}/"):
        return normalized_workspace, normalized_path
    if normalized_path.startswith(drive_prefix):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path is outside the requested workspace",
        )

    # Strip a redundant leading workspace segment, then anchor under the root.
    if normalized_path == normalized_workspace:
        body = ""
    elif normalized_path.startswith(f"{normalized_workspace}/"):
        body = normalized_path[len(normalized_workspace) + 1 :]
    else:
        body = normalized_path

    return normalized_workspace, _scope_to_path(root, body)


def _resolve_my_drive_scoped_path(path: str, user_id: str) -> str:
    normalized_user = _normalize_user_id(user_id)
    return _scope_to_path(my_drive_root(normalized_user), path)


def _resolve_organization_drive_scoped_path(path: str, organization_id: str) -> str:
    """The storage key of ``path`` in the organization's Organization Files. A storage
    path of another organization's lands inside this one (re-anchored), never there."""
    return _scope_to_path(organization_drive_root(organization_id), path)


def _resolve_platform_drive_scoped_path(path: str) -> str:
    return _scope_to_path(PLATFORM_DRIVE_ROOT, path)


def _resolve_system_drive_scoped_path(path: str) -> str:
    return _scope_to_path(SYSTEM_DRIVE_ROOT, path)


def _migrate_legacy_layout(
    files_service: FilesService, *, workspace_id: str | None = None, user_id: str | None = None
) -> None:
    """Move a drive of the old layout, once. The legacy roots belong to nobody
    IAM knows, so the move is Nexus's own, after the caller was authorized."""
    if viewing():
        return  # a page load never moves anything in a view
    migrator = LegacyStorageMigrator(files_service)
    with as_service_account("api"):
        if workspace_id is not None:
            migrator.ensure_workspace_drive_migrated(workspace_id)
        if user_id is not None:
            migrator.ensure_my_drive_migrated(user_id)


async def _authorize_workspace_path(
    current_user: User,
    path: str,
    workspace_id: str | None,
    op: str,
    files_service: FilesService | None = None,
) -> _Target:
    resolved_workspace_id, resolved_path = _resolve_workspace_scoped_path(path, workspace_id)
    root = workspace_drive_root(resolved_workspace_id)
    await authz.require(
        _ACTIONS[op][SCOPE_WORKSPACE],
        user=current_user,
        workspace=resolved_workspace_id,
        id=("workspace", *_below(resolved_path, root)),
    )
    if not viewing():  # placing a drive is a write
        await ensure_workspace_drive_placed(resolved_workspace_id)
    if files_service is not None:
        _migrate_legacy_layout(files_service, workspace_id=resolved_workspace_id)
    container = await authz.AUTHZ.container_of(resolved_workspace_id)
    assert container is not None  # IAM decided in it
    return _Target(resolved_path, SCOPE_WORKSPACE, root, "workspace", container)


async def _authorize_my_drive_path(
    current_user: User,
    path: str,
    op: str,
    files_service: FilesService | None = None,
) -> _Target:
    if viewing():
        # My Files is the person's alone: it is not shown, and nothing in it is found.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    resolved = _resolve_my_drive_scoped_path(path=path, user_id=current_user.id)
    root = my_drive_root(current_user.id)
    await authz.require(
        _ACTIONS[op][SCOPE_MY_DRIVE],
        user=current_user,
        id=(current_user.id, *_below(resolved, root)),
    )
    if files_service is not None:
        _migrate_legacy_layout(files_service, user_id=current_user.id)
    return _Target(resolved, SCOPE_MY_DRIVE, root, current_user.id, PLATFORM)


async def _authorize_organization_drive_path(
    current_user: User,
    path: str,
    workspace_id: str | None,
    op: str,
) -> _Target:
    """Organization Files of the workspace the request comes from.

    The organization is the one IAM registered the workspace in, never a request
    field: a workspace reaches its own organization's Organization Files alone, and
    one in no organization has none. The workspace's ``files`` feature is checked
    there; who may list, read or change them is decided at the organization's container
    (``ListOrgFiles``, ``GetOrgFile``, ``PutOrgFile``, ``DeleteOrgFile``): its roles
    by level, then the policies attached there. And the workspace's offer must give
    them (``GivenOrgFiles``; ``write`` for a write, ``drive_access``, #1988), for an
    organization's admin and the platform admin too.
    """
    if not workspace_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="workspace_id is required for Organization Files access",
        )
    normalized_workspace = _normalize_workspace_id(workspace_id)
    container = await authz.AUTHZ.container_of(normalized_workspace)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this workspace",
        )
    await authz.require("UseFeature", user=current_user, workspace=normalized_workspace, id="files")
    organization_id = org_of(container)
    if organization_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This workspace belongs to no organization: it has no Organization Files",
        )
    scoped = _resolve_organization_drive_scoped_path(path, organization_id)
    root = organization_drive_root(organization_id)
    await authz.require(
        _ACTIONS[op][SCOPE_ORGANIZATION_DRIVE],
        user=current_user,
        org=organization_id,
        id=("organization", *_below(scoped, root)),
    )
    await require_offered(normalized_workspace, ORG_FILES, op)
    if not viewing():  # placing a drive is a write
        await ensure_organization_drive_placed(organization_id)
    return _Target(
        scoped, SCOPE_ORGANIZATION_DRIVE, root, "organization", org_container(organization_id)
    )


async def _authorize_platform_drive_path(
    current_user: User, path: str, op: str, workspace_id: str | None = None
) -> _Target:
    """Platform Files, decided at the platform (``platform_file/platform/<path>``):
    no role holds it, a policy at the platform grants it (a workspace's offer gives it
    to its people). From a workspace, its offer must give them too (``GivenPlatformFiles``;
    ``write`` for a write, ``drive_access``, #1988), for the platform admin as well.
    Without a workspace, IAM's decision alone."""
    scoped = _resolve_platform_drive_scoped_path(path)
    await authz.require(
        _ACTIONS[op][SCOPE_PLATFORM_DRIVE],
        user=current_user,
        id=(_PLATFORM_FILES_ROOT_ID, *_below(scoped, PLATFORM_DRIVE_ROOT)),
    )
    if workspace_id:
        await require_offered(_normalize_workspace_id(workspace_id), PLATFORM_FILES, op)
    return _Target(
        scoped, SCOPE_PLATFORM_DRIVE, PLATFORM_DRIVE_ROOT, _PLATFORM_FILES_ROOT_ID, PLATFORM
    )


async def _authorize_system_drive_path(current_user: User, path: str, op: str) -> _Target:
    """System Files, the whole object storage, decided at the platform
    (``system_file/system/<path>``): the platform admin's."""
    if viewing():
        # System Files is the whole storage tree: it holds the person's My Files
        # (``naas_abi/my-drive/<id>``), their ``users/<id>`` data and other workspaces' files,
        # all of which the person's own rights reach. None of it is shown in a view.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    scoped = _resolve_system_drive_scoped_path(path)
    await authz.require(
        _ACTIONS[op][SCOPE_SYSTEM_DRIVE],
        user=current_user,
        id=(_SYSTEM_FILES_ROOT_ID, *_below(scoped, SYSTEM_DRIVE_ROOT)),
        denied="Platform admin role required",
    )
    return _Target(scoped, SCOPE_SYSTEM_DRIVE, SYSTEM_DRIVE_ROOT, _SYSTEM_FILES_ROOT_ID, PLATFORM)


async def _authorize_path(
    current_user: User,
    path: str,
    workspace_id: str | None,
    scope: str,
    op: str,
    files_service: FilesService | None = None,
) -> str:
    """The storage path of ``path`` once the caller may ``op`` it."""
    target = await _authorize_target(current_user, path, workspace_id, scope, op, files_service)
    return target.path


async def _authorize_whole_folder(
    current_user: User,
    path: str,
    workspace_id: str | None,
    scope: str,
    op: str,
    files_service: FilesService,
) -> str:
    """``_authorize_path`` for a prepared archive: built later, in the background,
    it holds every file below the folder, so the caller must be able to read all
    of them (#904, B2). A folder with files a policy hides is refused (403): its
    zip is still a direct download, which leaves them out."""
    target = await _authorize_target(current_user, path, workspace_id, scope, op, files_service)
    if target.path:
        tree = await run_in_threadpool(files_service.tree, target.path)
        if len(await _readable(current_user, target, tree)) != len(tree.files):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Part of this folder is hidden from you: download it directly instead",
            )
    return target.path


async def _authorize_target(
    current_user: User,
    path: str,
    workspace_id: str | None,
    scope: str,
    op: str,
    files_service: FilesService | None = None,
) -> _Target:
    if scope == SCOPE_MY_DRIVE:
        return await _authorize_my_drive_path(
            current_user=current_user,
            path=path,
            op=op,
            files_service=files_service,
        )
    if scope == SCOPE_ORGANIZATION_DRIVE:
        return await _authorize_organization_drive_path(
            current_user=current_user,
            path=path,
            workspace_id=workspace_id,
            op=op,
        )
    if scope == SCOPE_PLATFORM_DRIVE:
        return await _authorize_platform_drive_path(
            current_user=current_user, path=path, op=op, workspace_id=workspace_id
        )
    if scope == SCOPE_SYSTEM_DRIVE:
        return await _authorize_system_drive_path(current_user=current_user, path=path, op=op)
    return await _authorize_workspace_path(
        current_user=current_user,
        path=path,
        workspace_id=workspace_id,
        op=op,
        files_service=files_service,
    )


async def authorize_storage_read(current_user: User, key: str, workspace_id: str) -> None:
    """Authorize ``current_user`` to read the object at the storage key ``key`` from
    ``workspace_id``, as the files routes decide a read of it.

    For a key a record names rather than a path a person browses to (a graph's logo_path,
    checked when it is set; an instance's, when it is served). The drive the key lies in
    decides (``drive_scope_of``): a key in no drive is System Files, the platform admin's.
    Raises the files routes' ``HTTPException`` (403), or 404 for a key in a drive the
    caller has none of (another person's My Files, another organization's Files)."""
    try:
        normalized = FilesService.normalize_relative_path(key)
    except InvalidPathError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Not a storage path."
        ) from exc
    scope = drive_scope_of(normalized)
    # A workspace drive's key names its workspace; the others are reached from this one.
    named = None if scope == SCOPE_WORKSPACE else workspace_id
    resolved = await _authorize_path(current_user, normalized, named, scope, "read")
    if resolved != normalized:  # re-anchored in the caller's own drive: not this key
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


# The drive every view is of: the object storage, the platform's file system.
_FILE_SYSTEM = "file_system"


async def _organization_files_view(current_user: User, workspace_id: str) -> FileView | None:
    """Organization Files, as ``_authorize_organization_drive_path`` decides it: the
    workspace's offer gives them, the organization IAM registered the workspace in, the
    workspace's ``files`` feature, then ``ListOrgFiles`` at the organization."""
    if await offered(workspace_id, ORG_FILES) == OFF:
        return None
    container = await authz.AUTHZ.container_of(workspace_id)
    organization_id = org_of(container) if container is not None else None
    if organization_id is None:
        return None
    if not await authz.allowed("UseFeature", user=current_user, workspace=workspace_id, id="files"):
        return None
    if not await authz.allowed(
        "ListOrgFiles", user=current_user, org=organization_id, id=("organization",)
    ):
        return None
    return FileView(
        id="organization_files",
        label="Organization Files",
        drive=_FILE_SYSTEM,
        scope=SCOPE_ORGANIZATION_DRIVE,
        root=organization_drive_root(organization_id),
    )


async def _platform_files_view(current_user: User, workspace_id: str | None) -> FileView | None:
    """Platform Files, as ``_authorize_platform_drive_path`` decides it: from a
    workspace, its offer gives them; then ``ListPlatformFiles`` at the platform."""
    if workspace_id and await offered(workspace_id, PLATFORM_FILES) == OFF:
        return None
    if not await authz.allowed(
        _ACTIONS["list"][SCOPE_PLATFORM_DRIVE], user=current_user, id=(_PLATFORM_FILES_ROOT_ID,)
    ):
        return None
    return FileView(
        id="platform_files",
        label="Platform Files",
        drive=_FILE_SYSTEM,
        scope=SCOPE_PLATFORM_DRIVE,
        root=PLATFORM_DRIVE_ROOT,
    )


async def _view_if(allowed: Awaitable[bool], view: FileView) -> FileView | None:
    return view if await allowed else None


@_user_router.get(
    "/views",
    response_model=FileViewsResponse,
    dependencies=[
        declares(_ACTIONS["list"][scope])
        for scope in (
            SCOPE_MY_DRIVE,
            SCOPE_WORKSPACE,
            SCOPE_ORGANIZATION_DRIVE,
            SCOPE_PLATFORM_DRIVE,
            SCOPE_SYSTEM_DRIVE,
        )
    ],
)
async def list_file_views(
    workspace_id: str | None = Query(default=None, max_length=100),
    current_user: User = Depends(get_current_user_required),
) -> FileViewsResponse:
    """The views of the file system the caller may open, from ``workspace_id``: IAM's
    ``List*`` on each view's root, decided as the files routes decide them. Without a
    workspace, the views that belong to none (My Files, Platform Files, System Files).
    From a workspace, Platform Files and Organization Files also need its offer to give
    them (``drive_access``, #1988): a platform admin sees them only where it does.
    In a view of someone's workspace (``view_as``), My Files and System Files are not
    listed, as the files routes refuse them there."""
    user_id = current_user.id
    in_view = viewing()
    workspace = _normalize_workspace_id(workspace_id) if workspace_id else None
    checks: list[Awaitable[FileView | None]] = []
    if not in_view:
        checks.append(
            _view_if(
                authz.allowed("ListMyFiles", user=current_user, id=(user_id,)),
                FileView(
                    id="my_files",
                    label="My Files",
                    drive=_FILE_SYSTEM,
                    scope=SCOPE_MY_DRIVE,
                    root=my_drive_root(_normalize_user_id(user_id)),
                ),
            )
        )
    if workspace:
        checks.append(
            _view_if(
                authz.allowed(
                    _ACTIONS["list"][SCOPE_WORKSPACE],
                    user=current_user,
                    workspace=workspace,
                    id=("workspace",),
                ),
                FileView(
                    id="workspace_files",
                    label="Workspace Files",
                    drive=_FILE_SYSTEM,
                    scope=SCOPE_WORKSPACE,
                    root=workspace_drive_root(workspace),
                ),
            )
        )
        checks.append(_organization_files_view(current_user, workspace))
    checks.append(_platform_files_view(current_user, workspace))
    if not in_view:
        checks.append(
            _view_if(
                authz.allowed(
                    _ACTIONS["list"][SCOPE_SYSTEM_DRIVE],
                    user=current_user,
                    id=(_SYSTEM_FILES_ROOT_ID,),
                ),
                FileView(
                    id="system_files",
                    label="System Files",
                    drive=_FILE_SYSTEM,
                    scope=SCOPE_SYSTEM_DRIVE,
                    root=SYSTEM_DRIVE_ROOT,
                ),
            )
        )
    found = await asyncio.gather(*checks)
    return FileViewsResponse(views=[view for view in found if view is not None])


def _folders_above(path: str, root: str) -> list[str]:
    """The folders between the drive's ``root`` (itself included) and ``path``."""
    root = root.strip("/")
    folders: list[str] = []
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    while parent and (parent == root or parent.startswith(f"{root}/") or not root):
        folders.append(parent)
        if parent == root:
            break
        parent = parent.rsplit("/", 1)[0] if "/" in parent else ""
    return folders


def _events_log() -> Any | None:
    """The engine's event log, None when this deployment keeps none."""
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        return services.events if services.events_available() else None
    except Exception:  # noqa: BLE001 - no engine (tests, a bare API): no recents
        return None


@_user_router.get("/recents", response_model=FileListResponse, dependencies=_declares("list"))
async def list_recent_files(
    workspace_id: str = Query(max_length=100),
    limit: int = Query(default=MAX_RECENTS, ge=1, le=MAX_RECENTS),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
    events: Any = Depends(_events_log),
) -> FileListResponse:
    """The workspace's recently changed Workspace Files (the sidebar's Recents), newest
    first, at most ``MAX_RECENTS``: read from the object storage's log of writes and
    deletions (``files/recents.py``), never from a listing of the storage.

    Listing the drive's root is checked as a folder listing is; then each file is kept
    only when the caller would see it browsing the drive (#904, B2, as ``_readable``):
    they may read it, and list every folder above it, so a closed folder stays closed
    at any depth and a file a policy hides stays hidden. One IAM filter per action. The
    log is read as Nexus (``api``), which holds ``event:*``, never as the caller."""
    target = await _authorize_target(
        current_user, "", workspace_id, SCOPE_WORKSPACE, "list", files_service
    )
    root = target.path.strip("/")
    if events is None:
        return FileListResponse(files=[], path=root, total=0)

    def candidates() -> list[RecentFile]:
        # A few more than asked, for the ones IAM keeps from the caller.
        with as_service_account("api"):
            return list(islice(recent_files(events, root), limit * 3))

    found = await run_in_threadpool(candidates)
    folders = sorted(
        {folder for item in found for folder in _folders_above(item.path, target.root)}
    )
    hidden = set(folders) - set(await _allowed_of(current_user, target, "list", folders))
    readable = set(await _allowed_of(current_user, target, "read", [item.path for item in found]))
    kept = [
        item
        for item in found
        if item.path in readable
        and not any(folder in hidden for folder in _folders_above(item.path, target.root))
    ][:limit]
    return FileListResponse(
        files=[
            FileInfo(
                name=item.path.rsplit("/", 1)[-1],
                path=item.path,
                type="file",
                size=item.size,
                modified=item.modified,
                content_type=files_service.content_type_of(item.path),
            )
            for item in kept
        ],
        path=root,
        total=len(kept),
    )


@_user_router.get("/", response_model=FileListResponse, dependencies=_declares("list"))
async def list_files(
    path: str = Query("", description="Directory path to list"),
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    limit: int | None = Query(
        default=None,
        ge=1,
        le=1000,
        description="Max entries to return. Omit to return the full listing.",
    ),
    offset: int = Query(default=0, ge=0, description="Number of entries to skip"),
    search: str | None = Query(
        default=None,
        max_length=255,
        description="Case-insensitive substring filter on entry name (this folder only)",
    ),
    sort_by: str = Query(
        default="name",
        pattern="^(name|size|modified)$",
        description="Column to sort the full listing by before paging",
    ),
    sort_dir: str = Query(
        default="asc",
        pattern="^(asc|desc)$",
        description="Sort direction",
    ),
    include_hidden: bool = Query(
        default=True,
        description='List system entries (names starting with ".")',
    ),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    if viewing() and scope in (SCOPE_MY_DRIVE, SCOPE_SYSTEM_DRIVE):
        # The person's My Files is private to them, and System Files holds it: an empty
        # listing, the page still opens.
        return FileListResponse(files=[], path=path, total=0)
    scoped_path = await _authorize_path(
        current_user, path, workspace_id, scope, "list", files_service=files_service
    )
    return _to_file_list_response_schema(
        files_service.list_files(
            path=scoped_path,
            limit=limit,
            offset=offset,
            search=search,
            sort_by=sort_by,
            sort_dir=sort_dir,
            include_hidden=include_hidden,
        )
    )


@_user_router.post("/", response_model=FileInfo, dependencies=_declares("write"))
async def create_file(
    payload: CreateFileRequest,
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    _reject_system_path(payload.path)
    target = await _authorize_target(
        current_user,
        payload.path,
        payload.workspace_id,
        payload.scope,
        "write",
        files_service=files_service,
    )
    await _make_room(files_service, target, len(payload.content.encode("utf-8")))
    info = files_service.create_file(
        path=target.path,
        content=payload.content,
        content_type=payload.content_type,
    )
    await _record_file(payload.scope, info.path, "created")
    return _to_file_info_schema(info)


@_user_router.post("/folder", response_model=FileInfo, dependencies=_declares("write"))
async def create_folder(
    payload: CreateFolderRequest,
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    _reject_system_path(payload.path)
    scoped_path = await _authorize_path(
        current_user,
        payload.path,
        payload.workspace_id,
        payload.scope,
        "write",
        files_service=files_service,
    )
    info = files_service.create_folder(path=scoped_path)
    await _record_file(payload.scope, info.path, "created", "New folder")
    return _to_file_info_schema(info)


@_user_router.post("/rename", response_model=FileInfo, dependencies=_declares("write"))
async def rename_file(
    payload: RenameRequest,
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    _reject_system_path(payload.old_path, payload.new_path)
    old = await _authorize_target(
        current_user,
        payload.old_path,
        payload.workspace_id,
        payload.scope,
        "delete",
        files_service=files_service,
    )
    new = await _authorize_target(
        current_user,
        payload.new_path,
        payload.workspace_id,
        payload.scope,
        "write",
        files_service=files_service,
    )
    _reject_drive_root(old)
    _reject_drive_root(new)
    if old.root != new.root:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot move files across workspaces",
        )
    # What moves is everything below the old path: the caller must see it all
    # and may delete it there, and may write each entry where it lands.
    tree = files_service.tree(old.path)
    await _require_visible_and(current_user, old, tree, "delete")
    if not await _all_allowed(current_user, new, "write", tree.moved_to(new.path)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Part of this folder may not be written where it would land",
        )
    info = files_service.rename(old_path=old.path, new_path=new.path)
    moved_from = old.path.split("/", 3)[-1]
    await _record_file(payload.scope, info.path, "updated", f"Renamed from {moved_from}")
    return _to_file_info_schema(info)


@_user_router.post("/upload", response_model=FileInfo, dependencies=_declares("write"))
async def upload_file(
    file: FastAPIUploadFile = FastAPIFile(...),
    path: str = Form("", max_length=500),
    workspace_id: str | None = Form(default=None),
    scope: str = Form(default="workspace"),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    filename = PurePosixPath(file.filename or "untitled").name or "untitled"
    _reject_system_path(path, filename)
    # Decided on the file it writes, not on the folder: a Deny written as
    # ``folder/*`` covers an upload into ``folder`` (#904, B2). The folder is
    # resolved first, so the file name is never read as a path's workspace segment.
    folder = FilesService.normalize_relative_path(path, allow_empty=True)
    if scope == SCOPE_WORKSPACE:
        workspace_id, folder = _resolve_workspace_scoped_path(folder, workspace_id)
    target = await _authorize_target(
        current_user,
        f"{folder}/{filename}" if folder else filename,
        workspace_id,
        scope,
        "write",
        files_service=files_service,
    )
    if target.is_root or PurePosixPath(target.path).name != filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid file name")
    content = await read_upload(file, files_service.max_upload_size)
    await _make_room(files_service, target, len(content), replacing=True)
    info = files_service.upload_file(
        filename=filename,
        path=target.path.rpartition("/")[0],
        content=content,
        content_type=file.content_type,
    )
    await _record_file(scope, info.path, "created", "Uploaded")
    return _to_file_info_schema(info)


@_user_router.get("/preview/pdf/{path:path}", dependencies=_declares("read"))
async def preview_file_as_pdf(
    path: str,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    scoped_path = await _authorize_path(
        current_user, path, workspace_id, scope, "read", files_service=files_service
    )
    preview = await _OFFICE_PREVIEW.run(
        current_user.id, files_service.preview_file_as_pdf, path=scoped_path
    )

    return Response(
        content=preview.content,
        media_type="application/pdf",
        headers=user_content_headers(preview.filename, "application/pdf"),
    )


@_archive_router.get("/archive/{path:path}", dependencies=_declares("read"))
async def download_folder_archive(
    path: str,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_released),
    files_service: FilesService = Depends(get_files_service),
):
    """The folder as a zip, streamed as it is built.

    Authorized first; then the files the caller may read below it, and one
    recursive listing, in worker threads, checks the limits: past them, 413
    (``archive_too_large``) before any byte. The zip is read from storage and
    written in worker threads as the client downloads it. A person builds one
    archive at a time and the deployment a few (429 ``archive_busy``). No
    database session is held while it streams.
    """
    target = await _authorize_target(
        current_user, path, workspace_id, scope, "read", files_service=files_service
    )
    # The folder's files the caller may read, each decided as a request naming it
    # would be: what a policy hides below the folder stays out (#904, B2).
    readable = (
        await _readable(
            current_user, target, await run_in_threadpool(files_service.tree, target.path)
        )
        if target.path
        else None  # the whole store (System Files): the platform admin's
    )
    slots = archive_slots()
    # The slots may be the shared key-value store's: off the event loop.
    slot = await run_in_threadpool(slots.claim, current_user.id)
    if slot is None:
        return await run_in_threadpool(archive_busy, slots, current_user.id)
    try:
        plan = await run_in_threadpool(
            files_service.plan_folder_archive,
            target.path,
            files=readable,
            max_bytes=usage_limits.limits().archive_max_bytes,
        )
    except BaseException:
        slot.release()
        raise
    return ArchiveResponse(
        slot.kept(files_service.iter_folder_archive(plan)),
        filename=plan.filename,
        on_close=slot.release,
    )


@_user_router.post("/extract/{path:path}", response_model=FileInfo, dependencies=_declares("write"))
async def extract_archive(
    path: str,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    _reject_system_path(path)
    target = await _authorize_target(
        current_user, path, workspace_id, scope, "write", files_service=files_service
    )
    # Charged what it will write (its members' sizes), once planned and before
    # anything is written; in the extraction's worker thread.
    extracted = await _ARCHIVE_EXTRACT.run(
        current_user.id,
        files_service.extract_archive,
        path=target.path,
        before_write=lambda size: _ensure_room(files_service, target, size),
    )
    await _record_file(scope, extracted.path, "created", f"Extracted from {path}")
    return _to_file_info_schema(extracted)


@_user_router.get("/raw/{path:path}", dependencies=_declares("read"))
async def read_file_raw(
    path: str,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    scoped_path = await _authorize_path(
        current_user, path, workspace_id, scope, "read", files_service=files_service
    )
    raw_file = files_service.read_file_raw(path=scoped_path)

    return Response(
        content=raw_file.content,
        media_type=raw_file.media_type,
        headers=user_content_headers(raw_file.filename, raw_file.media_type),
    )


@_user_router.get("/{path:path}", response_model=FileContent, dependencies=_declares("read"))
async def read_file(
    path: str,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    scoped_path = await _authorize_path(
        current_user, path, workspace_id, scope, "read", files_service=files_service
    )
    return _to_file_content_schema(files_service.read_file(path=scoped_path))


@_user_router.put("/{path:path}", response_model=FileInfo, dependencies=_declares("write"))
async def update_file(
    path: str,
    payload: CreateFileRequest,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    _reject_system_path(path)
    effective_workspace_id = workspace_id or payload.workspace_id
    target = await _authorize_target(
        current_user, path, effective_workspace_id, scope, "write", files_service=files_service
    )
    await _make_room(files_service, target, len(payload.content.encode("utf-8")), replacing=True)
    info = files_service.update_file(
        path=target.path,
        content=payload.content,
        content_type=payload.content_type,
    )
    await _record_file(scope, info.path, "updated", "Edited")
    return _to_file_info_schema(info)


@_user_router.delete("/{path:path}", dependencies=_declares("delete"))
async def delete_file(
    path: str,
    workspace_id: str | None = Query(default=None, max_length=100),
    scope: str = Query(default="workspace", pattern=SCOPE_PATTERN),
    current_user: User = Depends(get_current_user_required),
    files_service: FilesService = Depends(get_files_service),
):
    _reject_system_path(path)
    target = await _authorize_target(
        current_user, path, workspace_id, scope, "delete", files_service=files_service
    )
    _reject_drive_root(target)
    # A folder goes with everything below it: the caller must see it all and may
    # delete each entry (#904, B2).
    tree = files_service.tree(target.path)
    await _require_visible_and(current_user, target, tree.below, "delete")
    deleted = files_service.delete_path(path=target.path)
    await _record_file(scope, target.path, "deleted")
    return deleted


router = APIRouter()
router.include_router(_archive_router)
# Before ``_user_router``, whose ``/{path:path}`` would take ``/archives``. A
# prepared archive holds the whole folder: ``_authorize_whole_folder`` (#904, B2).
router.include_router(archive_jobs_router(_authorize_whole_folder, _declares("read")))
# Before ``_user_router`` too: its ``/{path:path}`` would take ``/stats/...``.
router.include_router(folder_stats_router(_authorize_path, _declares("read")))
router.include_router(_user_router)
