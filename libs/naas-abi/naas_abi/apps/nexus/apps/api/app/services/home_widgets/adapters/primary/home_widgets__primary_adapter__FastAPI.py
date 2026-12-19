"""``/api/workspaces/{workspace_id}/home-widgets``: the widgets of the Home desk.

``GET`` (``GetWorkspace``, the workspace's members): the widgets of the features the
caller may use. ``PUT`` (``UpdateWorkspaceTheme``, as the wallpaper: the workspace's
owners and admins, its organization's owners and admins, the platform admin)
replaces them; the widgets the caller cannot see are kept.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import (
    HomeWidget,
    InvalidLayout,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.service import HomeWidgetsService
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from pydantic import BaseModel

router = APIRouter(dependencies=[Depends(get_current_user_required)])
_service: HomeWidgetsService | None = None


def get_home_widgets_service() -> HomeWidgetsService:
    """The process's service: Nexus's database, IAM's features."""
    global _service
    if _service is None:
        from naas_abi.apps.nexus.apps.api.app.core import database
        from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.secondary.iam_features import (  # noqa: E501
            IamFeatureAccess,
        )
        from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.secondary.sql import (  # noqa: E501
            SqlHomeWidgetsStore,
        )

        _service = HomeWidgetsService(
            SqlHomeWidgetsStore(lambda: database.async_engine), IamFeatureAccess()
        )
    return _service


class HomeWidgetOut(BaseModel):
    id: str
    type: str
    size: str
    config: dict[str, Any]
    # Its cell on the desk grid; absent until it is placed.
    x: int | None = None
    y: int | None = None


class HomeWidgetsOut(BaseModel):
    widgets: list[HomeWidgetOut]


def _out(widgets: list[HomeWidget]) -> HomeWidgetsOut:
    return HomeWidgetsOut(widgets=[HomeWidgetOut(**w.as_dict()) for w in widgets])


@router.get(
    "/{workspace_id}/home-widgets",
    response_model=HomeWidgetsOut,
    response_model_exclude_none=True,
    dependencies=[guard("GetWorkspace")],
)
async def get_home_widgets(
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    service: HomeWidgetsService = Depends(get_home_widgets_service),
) -> HomeWidgetsOut:
    return _out(await service.read(current_user, workspace_id))


@router.put(
    "/{workspace_id}/home-widgets",
    response_model=HomeWidgetsOut,
    response_model_exclude_none=True,
    dependencies=[guard("UpdateWorkspaceTheme", denied="Only admins can edit the Home widgets")],
)
async def put_home_widgets(
    workspace_id: str,
    payload: dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user_required),
    service: HomeWidgetsService = Depends(get_home_widgets_service),
) -> HomeWidgetsOut:
    try:
        widgets = await service.replace(current_user, workspace_id, payload.get("widgets"))
    except InvalidLayout as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _out(widgets)
