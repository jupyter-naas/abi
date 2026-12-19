"""Who may read the Personnel Cockpit's datasets.

In Nexus: a signed-in user who belongs to the workspace the cockpit is opened in
(``?workspace_id=``), with a session or a personal key (``abi_pk_``). Without
Nexus (the engine alone): no one. There is no shared deployment key.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Query, status


def _no_one() -> str:
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="The Personnel Cockpit opens through Nexus",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _nexus() -> tuple[Any, Any] | None:
    try:
        from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
            get_current_user_required,
            require_workspace_access,
        )
    except ImportError:
        return None
    return get_current_user_required, require_workspace_access


def cockpit_access() -> Any:
    """The router's dependency: a workspace member in Nexus, else no one."""
    nexus = _nexus()
    if nexus is None:
        return _no_one
    current_user_dependency, require_workspace_access = nexus

    async def workspace_member(
        workspace_id: str | None = Query(None, max_length=100),
        current_user: Any = Depends(current_user_dependency),
    ) -> str:
        if not workspace_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Open the cockpit from a workspace",
            )
        await require_workspace_access(str(current_user.id), workspace_id)
        return str(current_user.id)

    return workspace_member
