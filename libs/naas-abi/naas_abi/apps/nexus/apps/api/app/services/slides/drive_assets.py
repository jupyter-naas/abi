"""A deck's binaries in the workspace drive, never in git.

Images a deck shows (and, later, its exports) live in the workspace drive under
``operations/slides/<deck>/``: images in ``assets/``. ``deck.json`` names them by
file name. They are written and read as the Files page does (the same as
``ontology/adapters/secondary/ontology_drive.py``): the caller must put files in
the workspace drive (``PutFile``) or read them (``GetFile``), the drive is placed
when it is not yet, and the Files service acts as the caller.
"""

from __future__ import annotations

import mimetypes
import re
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    workspace_drive_root,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    FileInfoData,
    IsDirectoryError,
    NotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.placement import (
    ensure_workspace_drive_placed,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing

ASSET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def deck_drive_path(slug: str, *parts: str) -> str:
    """A path of the deck in the workspace drive: ``operations/slides/<deck>/...``."""
    return "/".join(("operations", "slides", slug, *parts))


def _asset(slug: str, filename: str) -> str:
    if not ASSET_NAME_RE.match(filename or "") or ".." in filename:
        raise ValueError(f"Invalid asset file name: {filename!r}")
    return deck_drive_path(slug, "assets", filename)


def storage_path(workspace_id: str, path: str) -> str:
    """The object-storage path of a path of the workspace drive."""
    return f"{workspace_drive_root(workspace_id)}/{path}"


async def authorize(action: str, user: Any, workspace_id: str, path: str) -> None:
    """``action`` on ``path`` of the workspace drive, as ``user``, by the Files rules."""
    await authz.require(
        action, user=user, workspace=workspace_id, id=("workspace", *path.split("/"))
    )
    if not viewing():  # placing a drive is a write
        await ensure_workspace_drive_placed(workspace_id)


async def save_deck_asset(
    user: Any, workspace_id: str, slug: str, filename: str, content: bytes, files: Any
) -> FileInfoData:
    """Write ``operations/slides/<deck>/assets/<filename>``, as ``user``; a file of
    that name is replaced."""
    path = _asset(slug, filename)
    await authorize("PutFile", user, workspace_id, path)
    folder, _, name = storage_path(workspace_id, path).rpartition("/")
    return files.upload_file(
        filename=name,
        path=folder,
        content=content,
        content_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
    )


async def read_deck_asset(
    user: Any, workspace_id: str, slug: str, filename: str, files: Any
) -> bytes | None:
    """The bytes of a deck's image, as ``user``; None when there is no such file."""
    path = _asset(slug, filename)
    await authorize("GetFile", user, workspace_id, path)
    try:
        return files.read_file_raw(storage_path(workspace_id, path)).content
    except (NotFoundError, IsDirectoryError):
        return None


async def read_drive_file(user: Any, workspace_id: str, path: str, files: Any) -> bytes | None:
    """A file of the workspace drive (``path`` from its root), as ``user``; None when
    there is none."""
    await authorize("GetFile", user, workspace_id, path)
    try:
        return files.read_file_raw(storage_path(workspace_id, path)).content
    except (NotFoundError, IsDirectoryError):
        return None


async def list_deck_assets(
    user: Any, workspace_id: str, slug: str, files: Any
) -> list[FileInfoData]:
    """The deck's images, as ``user``; none while the folder does not exist."""
    path = deck_drive_path(slug, "assets")
    await authorize("ListFiles", user, workspace_id, path)
    try:
        listed = files.list_files(path=storage_path(workspace_id, path))
    except (NotFoundError, IsDirectoryError):
        return []
    return [f for f in listed.files if f.type == "file" and not f.name.startswith(".")]


__all__ = [
    "ASSET_NAME_RE",
    "authorize",
    "deck_drive_path",
    "list_deck_assets",
    "read_deck_asset",
    "read_drive_file",
    "save_deck_asset",
    "storage_path",
]
