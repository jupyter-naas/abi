from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.websocket.service import WebSocketService
from pydantic import BaseModel

router = APIRouter(
    prefix="/websocket",
    tags=["websocket"],
    dependencies=[Depends(get_current_user_required)],
)
service = WebSocketService()


class BroadcastMessage(BaseModel):
    workspace_id: str
    event: str
    data: dict[str, Any]


# What a member may broadcast (#904, C8): a workspace's own signals, named
# ``workspace.<name>``. Never an event the server emits (``chat.ingestion.status``,
# ``user_joined``, ``user_typing``, ``new_message``, ``platform_event``, ...), which
# the web app trusts as the server's; and the payload says who sent it.
BROADCAST_EVENT = re.compile(r"workspace\.[a-z0-9][a-z0-9_.-]{0,63}")


@router.post("/broadcast", dependencies=[declares("Broadcast")])
async def broadcast_to_workspace(
    message: BroadcastMessage,
    current_user: User = Depends(get_current_user_required),
) -> dict[str, str]:
    await authz.require("Broadcast", user=current_user, workspace=message.workspace_id)
    if not BROADCAST_EVENT.fullmatch(message.event):
        raise HTTPException(status_code=403, detail="Only workspace.<name> events may be broadcast")
    return await service.broadcast_to_workspace(
        workspace_id=message.workspace_id,
        event=message.event,
        data={**message.data, "sender_id": current_user.id},
    )


@router.get("/presence/{workspace_id}", dependencies=[guard("GetPresence")])
async def get_presence(workspace_id: str) -> dict[str, Any]:
    users = service.get_workspace_presence(workspace_id)
    return {
        "workspace_id": workspace_id,
        "users": users,
        "count": len(users),
    }


@router.get("/presence/user/{user_id}")
async def get_user_presence(
    user_id: str,
    current_user: User = Depends(get_current_user_required),
) -> dict[str, Any]:
    if user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only view your own presence")
    workspaces = service.get_user_workspaces(user_id)
    return {
        "user_id": user_id,
        "workspaces": workspaces,
        "count": len(workspaces),
    }


class WebSocketFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router
