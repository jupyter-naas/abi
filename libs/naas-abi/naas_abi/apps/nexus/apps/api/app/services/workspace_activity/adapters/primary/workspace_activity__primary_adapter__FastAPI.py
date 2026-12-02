"""``GET /api/workspaces/{workspace_id}/activity``: the workspace's recent changes.

The caller must belong to the workspace (``GetWorkspace``); each change is then kept
only when they may read the resource it names (``IamReadAccess``), so a member never
sees a change on a graph they cannot read. ``resource_type`` (and ``resource_id``)
narrow it to one page's resource; ``before`` is the ``next_before`` of the previous
page.
"""

from __future__ import annotations

from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Query
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    ActivityEntry,
    InvalidActivityQuery,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    get_activity_service,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    MAX_LIMIT,
    WorkspaceActivityService,
)
from pydantic import BaseModel

router = APIRouter(dependencies=[Depends(get_current_user_required)])


class ActivityEntryOut(BaseModel):
    id: str
    at: str
    actor_id: str | None
    actor: str
    action: str
    resource_type: str
    resource_id: str
    # What the resource is called; empty on changes recorded before it was kept.
    resource_label: str
    summary: str


class ActivityPageOut(BaseModel):
    entries: list[ActivityEntryOut]
    next_before: str | None


def _out(entry: ActivityEntry) -> ActivityEntryOut:
    return ActivityEntryOut(
        id=entry.id,
        at=entry.created_at.replace(tzinfo=UTC).isoformat(),
        actor_id=entry.actor_id,
        actor=entry.actor_name or entry.actor_id or "",
        action=entry.action,
        resource_type=entry.resource_type,
        resource_id=entry.resource_id,
        resource_label=entry.label,
        summary=entry.summary,
    )


@router.get(
    "/{workspace_id}/activity",
    response_model=ActivityPageOut,
    dependencies=[guard("GetWorkspace")],
)
async def list_workspace_activity(
    workspace_id: str,
    resource_type: str | None = Query(default=None, max_length=32),
    resource_id: str | None = Query(default=None, max_length=1024),
    limit: int = Query(default=30, ge=1, le=MAX_LIMIT),
    before: str | None = Query(default=None, max_length=200),
    current_user: User = Depends(get_current_user_required),
    service: WorkspaceActivityService = Depends(get_activity_service),
) -> ActivityPageOut:
    try:
        page = await service.page(
            current_user,
            workspace_id,
            resource_type=resource_type or None,
            resource_id=resource_id or None,
            limit=limit,
            before=before or None,
        )
    except InvalidActivityQuery as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ActivityPageOut(entries=[_out(e) for e in page.entries], next_before=page.next_before)
