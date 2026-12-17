from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveLimits
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.runtime import (
    folder_stats_cache,
    stats_limits,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService


def get_object_storage(request: Request) -> ObjectStorageService:
    storage = getattr(request.app.state, "object_storage", None)
    if storage is not None:
        return storage

    try:
        from naas_abi import ABIModule

        module = ABIModule.get_instance()
        storage = module.engine.services.object_storage
        request.app.state.object_storage = storage
        return storage
    except Exception as exc:  # pragma: no cover - runtime protection
        raise HTTPException(
            status_code=500,
            detail="Object storage is not initialized. Load API through naas_abi.ABIModule.",
        ) from exc


def get_files_service(
    storage: ObjectStorageService = Depends(get_object_storage),
) -> FilesService:
    """The Files service of a request: its writes drop the cached folder sizes they
    change (#1786 S3), in the cache every API process shares."""
    return FilesService(
        storage=storage,
        archive_limits=archive_limits(),
        stats_cache=folder_stats_cache(),
        stats_limits=stats_limits(),
    )


def archive_limits() -> ArchiveLimits:
    """``files.archive`` of the settings, read at call time (``naas_abi``
    replaces the settings object after this module is imported)."""
    archive = nexus_config.settings.files.archive
    return ArchiveLimits(max_files=archive.max_files, max_bytes=archive.max_bytes)


async def may_use_platform_files(
    user_id: str, workspace_id: str | None = None, *, write: bool = False
) -> bool:
    """Whether ``user_id`` may use Platform Files (``write``: change them too) in
    ``workspace_id``, decided as ``GET /api/files/views`` and the files routes decide it
    (``services/files/drive_access.py``, #1988): IAM lets the user (a platform admin
    may) **and** the workspace's offer gives them (``GivenPlatformFiles``, Workspace
    settings › Files), in ``write`` mode for a write. Without a workspace, IAM's
    ``nexus:ListPlatformFiles`` at the platform alone.

    The supported check for an in-engine module; pass the workspace the request comes
    from, never one a browser names. A remote module reads Nexus's decision from its
    request instead (``request.scope["abi"]["files"]``, SDK ``naas_abi_sdk.drives``)."""
    from naas_abi.apps.nexus.apps.api.app.services.files.drive_access import (
        platform_files_mode,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import READ, WRITE

    mode = await platform_files_mode(user_id, workspace_id)
    return mode == WRITE if write else mode in (READ, WRITE)


async def may_use_org_files(user_id: str, workspace_id: str, *, write: bool = False) -> bool:
    """Whether ``user_id`` may use the Organization Files of ``workspace_id``'s
    organization (``write``: change them too), decided as the files routes decide it:
    IAM at the organization, with the workspace's ``files`` feature, **and** the
    workspace's offer (``GivenOrgFiles``)."""
    from naas_abi.apps.nexus.apps.api.app.services.files.drive_access import org_files_mode
    from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import READ, WRITE

    mode = await org_files_mode(user_id, workspace_id)
    return mode == WRITE if write else mode in (READ, WRITE)


async def authorize_storage_read(user: Any, key: str, workspace_id: str) -> str:
    """Authorize ``user`` to read the object at the storage key ``key`` from
    ``workspace_id``, as the Files routes decide a read of it, and return the key.

    For a route that serves a file a record only names (a graph's or an instance's
    ``logo_path``): naming a key in a graph one writes is not reading it. The drive the
    key lies in decides: Workspace Files of its workspace, the Organization Files of
    ``workspace_id``'s organization, Platform Files (IAM and the workspace's offer), the
    caller's My Files; any other key is System Files, the platform admin's. Raises the
    Files routes' ``HTTPException`` (403), or 404 for a key in a drive the caller has
    none of (another person's My Files, another organization's Files)."""
    from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary import (
        files__primary_adapter__FastAPI as files_api,
    )
    from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
        MY_DRIVE_ROOT,
        ORGANIZATION_DRIVE_ROOT,
        PLATFORM_DRIVE_ROOT,
        SCOPE_MY_DRIVE,
        SCOPE_ORGANIZATION_DRIVE,
        SCOPE_PLATFORM_DRIVE,
        SCOPE_SYSTEM_DRIVE,
        SCOPE_WORKSPACE,
        WORKSPACE_DRIVE_ROOT,
    )
    from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import InvalidPathError

    try:
        normalized = FilesService.normalize_relative_path(key)
    except InvalidPathError as exc:
        raise HTTPException(status_code=400, detail="Not a storage path.") from exc
    scope, in_workspace = SCOPE_SYSTEM_DRIVE, None
    for root, drive, named in (
        (WORKSPACE_DRIVE_ROOT, SCOPE_WORKSPACE, None),  # the key names its workspace
        (ORGANIZATION_DRIVE_ROOT, SCOPE_ORGANIZATION_DRIVE, workspace_id),
        (PLATFORM_DRIVE_ROOT, SCOPE_PLATFORM_DRIVE, workspace_id),
        (MY_DRIVE_ROOT, SCOPE_MY_DRIVE, None),
    ):
        if normalized.startswith(f"{root}/"):
            scope, in_workspace = drive, named
            break
    resolved = await files_api._authorize_path(
        current_user=user, path=normalized, workspace_id=in_workspace, scope=scope, op="read"
    )
    if resolved != normalized:  # re-anchored in the caller's own drive: not this key
        raise HTTPException(status_code=404, detail="Not found")
    return normalized
