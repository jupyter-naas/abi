from __future__ import annotations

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
