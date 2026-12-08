"""The routes of a workspace's move to another organization (epic #1856, S3 #1859).

- ``GET /api/workspaces/{id}/move?organization_id=O2``: the plan (``MovePlan``), 200;
  or the blocker, with its status (``STATUS_OF``).
- ``POST /api/workspaces/{id}/move`` ``{"organization_id": O2, "keep": [...]}``: the
  move, 200 with the workspace moved and the people kept; or the blocker, with its
  status; or 500 when a step failed (the move undone: ``WorkspaceMoveService``).
  ``keep``: of the plan's ``losing``, the user ids kept as members of the workspace
  (left out: every one of them; ``[]``: none). No mail is sent to them.

Who may: the platform admin, or an owner or admin of both organizations; the service
decides (``MoveAccessPort.may_move``). A move deletes W in O1 and creates it in O2, as
IAM's ``move_container`` requires: the routes declare both actions. A caller who may
not move W but sees it gets 403; one who does not see it gets 404, as for an unknown
workspace.

``PATCH /api/workspaces/{id}`` never moves a workspace: it refuses ``organization_id``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.iam import (
    WorkspaceMoveAccessIam,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.local import (
    ActivityLogMoveActivity,
    LocalMoveCaches,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.sql import (
    WorkspaceMoveRowsSql,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import (
    FORBIDDEN,
    ORGANIZATION_NOT_READY,
    SAME_ORGANIZATION,
    UNKNOWN_ORGANIZATION,
    UNKNOWN_WORKSPACE,
    MovedWorkspace,
    MovePlan,
    WorkspaceMoveRefused,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.service import (
    WorkspaceMoveService,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()

MOVE_FAILED = "move_failed"
STATUS_OF = {
    FORBIDDEN: 403,
    UNKNOWN_WORKSPACE: 404,
    UNKNOWN_ORGANIZATION: 404,
    SAME_ORGANIZATION: 409,
    ORGANIZATION_NOT_READY: 409,
    MOVE_FAILED: 500,
}
MESSAGES = {
    FORBIDDEN: "Only the platform admin, or an owner or admin of both organizations, "
    "can move this workspace",
    UNKNOWN_WORKSPACE: "Workspace not found",
    UNKNOWN_ORGANIZATION: "Organization not found",
    SAME_ORGANIZATION: "The workspace is already in this organization",
    ORGANIZATION_NOT_READY: "This organization is not set up yet: open its settings once, "
    "then move the workspace",
    MOVE_FAILED: "The workspace could not be moved: nothing was changed",
}
# What the routes authorize: W deleted in O1, created in O2 (``move_container``).
MOVE_ACTIONS = [declares("DeleteWorkspace"), declares("CreateWorkspace")]


class MoveRequest(BaseModel):
    organization_id: str = Field(..., min_length=1, max_length=200)
    # Of the plan's ``losing``, those kept as members; None: every one of them.
    keep: list[str] | None = Field(default=None, max_length=1000)


def _activity_log(request: Request) -> Any:
    return getattr(request.app.state, "activity_log_service", None)


def get_workspace_move_service(
    request: Request, db: AsyncSession = Depends(get_db)
) -> WorkspaceMoveService:
    return WorkspaceMoveService(
        WorkspaceMoveRowsSql(db),
        WorkspaceMoveAccessIam(),
        LocalMoveCaches(),
        ActivityLogMoveActivity(lambda: _activity_log(request)),
    )


async def _refused(reason: str, plan: MovePlan | None, workspace_id: str, user: User):
    """The HTTP error of a refusal. A caller refused who does not see the workspace
    learns nothing of it: 404, as for one that does not exist."""
    if reason == FORBIDDEN and not await authz.AUTHZ.allowed(
        "GetWorkspace", user=user, workspace=workspace_id
    ):
        reason = UNKNOWN_WORKSPACE
    detail: dict[str, Any] = {"reason": reason, "message": MESSAGES[reason]}
    if plan is not None and reason not in (FORBIDDEN, UNKNOWN_WORKSPACE):
        detail["blockers"] = list(plan.blockers)
    return HTTPException(status_code=STATUS_OF[reason], detail=detail)


def _moved(moved: MovedWorkspace) -> dict[str, Any]:
    return {
        "workspace_id": moved.workspace_id,
        "from_organization": moved.from_organization,
        "to_organization": moved.to_organization,
        "plan": moved.plan.to_dict(),
        "kept": list(moved.kept),
    }


@router.get("/{workspace_id}/move", dependencies=MOVE_ACTIONS)
async def plan_workspace_move(
    workspace_id: str,
    organization_id: str = Query(..., min_length=1, max_length=200),
    current_user: User = Depends(get_current_user_required),
    service: WorkspaceMoveService = Depends(get_workspace_move_service),
) -> dict[str, Any]:
    plan = await service.plan(workspace_id, organization_id, current_user.id)
    if plan.blockers:
        raise await _refused(plan.blockers[0], plan, workspace_id, current_user)
    return plan.to_dict()


@router.post("/{workspace_id}/move", dependencies=MOVE_ACTIONS)
async def move_workspace(
    workspace_id: str,
    body: MoveRequest,
    current_user: User = Depends(get_current_user_required),
    service: WorkspaceMoveService = Depends(get_workspace_move_service),
) -> dict[str, Any]:
    try:
        moved = await service.move(
            workspace_id, body.organization_id, current_user.id, keep=body.keep
        )
    except WorkspaceMoveRefused as refused:
        reason = refused.reason if refused.reason in STATUS_OF else MOVE_FAILED
        raise await _refused(reason, refused.plan, workspace_id, current_user) from refused
    return _moved(moved)
