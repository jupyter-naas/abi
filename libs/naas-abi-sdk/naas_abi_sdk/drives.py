"""What an app request's user may do with the drives outside its workspace.

Platform Files and Organization Files are not the workspace's own: in workspace W the
user may use them only when IAM lets them (a platform admin may) **and** W's offer gives
them (Workspace settings > Files, ADR ``20261211_workspace_drives_double_check``). IAM
alone cannot tell the second: asking it ``explain(nexus:ListPlatformFiles, ...)`` for the
user answers the same in every workspace, so a module that does shows the platform
drive where W does not give it.

Nexus decides both when it forwards a browser request to a module's app and sends the
answer with it; the app host puts it in ``request.scope["abi"]["files"]``::

    {"platform_files": "read", "org_files": "off"}

each ``off``, ``read`` or ``write``, for the verified ``user_id`` in ``workspace_id``.
The host keeps it only when Nexus sent it for a verified user: the actor is Nexus's
service account ``api``, or, as Nexus calls an app for a signed-in user, the delegation
IAM made for that user naming the host's own account as the actor (only a first-party
identity gets one for another account). Never from the browser nor from another caller;
anything else, or an older Nexus that says nothing, reads ``off``. A write needs
``write``::

    from naas_abi_sdk import drives

    @api.get("/api/gallery")
    async def gallery(request: Request):
        if not drives.may_use_platform_files(request):
            raise HTTPException(403, "Platform Files are not available in this workspace")
        ...

The answer is per request: pass what a job needs as its input, from the request that
started it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

OFF = "off"
READ = "read"
WRITE = "write"
MODES = (OFF, READ, WRITE)
PLATFORM_FILES = "platform_files"
ORG_FILES = "org_files"
DRIVES = (PLATFORM_FILES, ORG_FILES)
# A verified actor whose word the app host keeps: Nexus's service account,
# ``(principal kind, principal name)`` as discovery verifies it. A user's request
# comes with a delegation naming the host's own account instead (``app_host``).
NEXUS_PRINCIPAL = ("service_account", "api")


def _mode(value: Any) -> str:
    return value if value in MODES else OFF


def drive_facts(platform_files: str, org_files: str) -> dict[str, str]:
    """``request.scope["abi"]["files"]`` from the request's fields: an unknown or
    empty mode is ``off``."""
    return {PLATFORM_FILES: _mode(platform_files), ORG_FILES: _mode(org_files)}


def _scope(request: Any) -> Mapping[str, Any]:
    scope = getattr(request, "scope", request)
    return scope if isinstance(scope, Mapping) else {}


def drive_mode(request: Any, drive: str) -> str:
    """``off``, ``read`` or ``write``: what the request's user may do with ``drive``
    (``platform_files`` or ``org_files``) in the request's workspace. ``request`` is a
    Starlette ``Request`` or an ASGI scope."""
    if drive not in DRIVES:
        raise ValueError(f"{drive!r} is not one of {', '.join(DRIVES)}")
    identity = _scope(request).get("abi") or {}
    if not identity.get("user_id") or not identity.get("workspace_id"):
        return OFF
    facts = identity.get("files") or {}
    return _mode(facts.get(drive) if isinstance(facts, Mapping) else None)


def _allows(mode: str, write: bool) -> bool:
    return mode == WRITE if write else mode in (READ, WRITE)


def may_use_platform_files(request: Any, *, write: bool = False) -> bool:
    """Whether the request's user may use Platform Files in its workspace (``write``:
    change them too)."""
    return _allows(drive_mode(request, PLATFORM_FILES), write)


def may_use_org_files(request: Any, *, write: bool = False) -> bool:
    """Whether the request's user may use their workspace's Organization Files
    (``write``: change them too)."""
    return _allows(drive_mode(request, ORG_FILES), write)


__all__ = [
    "DRIVES",
    "MODES",
    "NEXUS_PRINCIPAL",
    "OFF",
    "ORG_FILES",
    "PLATFORM_FILES",
    "READ",
    "WRITE",
    "drive_facts",
    "drive_mode",
    "may_use_org_files",
    "may_use_platform_files",
]
