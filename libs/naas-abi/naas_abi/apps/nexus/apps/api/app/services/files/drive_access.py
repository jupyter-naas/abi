"""Platform Files and Organization Files in a workspace: the double check (#1988).

In workspace W, each is available only when both hold:

1. **the user may use it**: IAM decides (``ListPlatformFiles`` at the platform;
   ``ListOrgFiles`` at W's organization, with W's ``files`` feature), a platform admin
   included;
2. **W's offer gives it**: the ``GivenPlatformFiles`` or ``GivenOrgFiles`` section of
   "<W> access" (``given_files``), ``read`` or ``write`` (``AUTHZ.files_offered``). A
   write needs ``write``.

So a platform admin, or someone a workspace A gives Platform Files, sees them only in
the workspaces whose offer gives them. Outside any workspace (no workspace id), Platform
Files stay IAM's decision alone; Organization Files always come from a workspace.

The files routes and ``GET /api/files/views`` decide with these; so does what Nexus
tells a module's app about its request (``request.scope["abi"]["files"]``, ADR
``20261211_workspace_drives_double_check``) and ``may_use_platform_files`` for an
in-engine module. In a view (``view_as``) the user is the person viewed, as everywhere.
"""

from __future__ import annotations

import asyncio
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import (
    OFF,
    ORG_FILES,
    PLATFORM_FILES,
    READ,
    WRITE,
    Mode,
    narrower_or_equal,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of

# The root of each drive below its type, as the files routes name it.
PLATFORM_ROOT_ID = "platform"
ORGANIZATION_ROOT_ID = "organization"
# What an operation of the files routes needs of the offer.
WRITING_OPS = frozenset({"write", "delete"})
LABELS = {PLATFORM_FILES: "Platform Files", ORG_FILES: "Organization Files"}


def needed(op: str) -> Mode:
    """The mode an operation (``list``, ``read``, ``write``, ``delete``) needs."""
    return WRITE if op in WRITING_OPS else READ


def narrower(a: Mode, b: Mode) -> Mode:
    """The narrower of two modes."""
    return a if narrower_or_equal(a, b) else b


async def offered(workspace_id: str, field: str) -> Mode:
    """What the workspace's offer gives ``field`` (``platform_files``, ``org_files``)."""
    return await authz.AUTHZ.files_offered(workspace_id, field)  # type: ignore[return-value]


async def require_offered(workspace_id: str, field: str, op: str) -> None:
    """Refuse (403) an operation the workspace's offer does not give: none when it gives
    the drive ``off``, a write when it gives it ``read``."""
    mode = await offered(workspace_id, field)
    if narrower_or_equal(needed(op), mode):
        return
    label = LABELS[field]
    if mode == OFF:
        detail = f"{label} are not available in this workspace"
    else:
        detail = f"{label} are read-only in this workspace"
    raise authz.AuthzDenied(403, detail=detail)


async def _held(user: Any, read: str, write: str, **target: Any) -> Mode:
    """The user's own mode on a drive's root, IAM's alone: ``write`` with ``write``
    (``Put*``), ``read`` with ``read`` (``List*``)."""
    may_read, may_write = await asyncio.gather(
        authz.allowed(read, user=user, **target), authz.allowed(write, user=user, **target)
    )
    if not may_read:
        return OFF
    return WRITE if may_write else READ


async def platform_files_mode(user: Any, workspace_id: str | None = None) -> Mode:
    """What the user may do with Platform Files from ``workspace_id``: ``off``, ``read``
    or ``write``. In a workspace, the narrower of the offer's mode and the user's own
    (the offer is read first: an ``off`` asks IAM nothing); without one, the user's own."""
    ceiling: Mode = WRITE
    if workspace_id:
        ceiling = await offered(workspace_id, PLATFORM_FILES)
        if ceiling == OFF:
            return OFF
    own = await _held(user, "ListPlatformFiles", "PutPlatformFile", id=(PLATFORM_ROOT_ID,))
    return narrower(own, ceiling)


async def org_files_mode(user: Any, workspace_id: str | None) -> Mode:
    """What the user may do with Organization Files from ``workspace_id``: its own
    organization's (the one IAM registered it in), with the workspace's ``files``
    feature, within the offer's mode. ``off`` without a workspace or an organization."""
    if not workspace_id:
        return OFF
    ceiling = await offered(workspace_id, ORG_FILES)
    if ceiling == OFF:
        return OFF
    container = await authz.AUTHZ.container_of(workspace_id)
    organization = org_of(container) if container is not None else None
    if organization is None:
        return OFF
    if not await authz.allowed("UseFeature", user=user, workspace=workspace_id, id="files"):
        return OFF
    own = await _held(
        user, "ListOrgFiles", "PutOrgFile", org=organization, id=(ORGANIZATION_ROOT_ID,)
    )
    return narrower(own, ceiling)


async def drive_modes(user: Any, workspace_id: str | None) -> dict[str, Mode]:
    """``{"platform_files": mode, "org_files": mode}`` for the user in ``workspace_id``."""
    platform, organization = await asyncio.gather(
        platform_files_mode(user, workspace_id), org_files_mode(user, workspace_id)
    )
    return {PLATFORM_FILES: platform, ORG_FILES: organization}


__all__ = [
    "LABELS",
    "drive_modes",
    "narrower",
    "needed",
    "offered",
    "org_files_mode",
    "platform_files_mode",
    "require_offered",
]
