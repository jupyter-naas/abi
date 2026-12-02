"""An ontology saved into the workspace drive as a file (#1718, "Save to drive").

Written as the Files page writes one: the caller must put files in the workspace's
drive (``PutFile`` on ``workspace/<name>``, Files' own rule), the drive is placed when
it is not yet, and the file service writes the bytes as the caller. A file of the same
name is replaced: saving again saves the ontology as it is now.
"""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    workspace_drive_root,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FileInfoData
from naas_abi.apps.nexus.apps.api.app.services.files.placement import (
    ensure_workspace_drive_placed,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing

TURTLE = "text/turtle"


async def save_to_workspace_drive(
    user: Any, workspace_id: str, filename: str, content: bytes, files: Any
) -> FileInfoData:
    """Write ``filename`` at the root of the workspace drive, as ``user``."""
    await authz.require("PutFile", user=user, workspace=workspace_id, id=("workspace", filename))
    if not viewing():  # placing a drive is a write
        await ensure_workspace_drive_placed(workspace_id)
    # As the Files routes write: in the request's call context, the caller's.
    return files.upload_file(
        filename=filename,
        path=workspace_drive_root(workspace_id),
        content=content,
        content_type=TURTLE,
    )


__all__ = ["save_to_workspace_drive"]
