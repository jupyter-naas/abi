"""``/api/tenant``: the platform's identity (Platform Settings › General).

``GET`` is public, as the sign-in page needs it before anyone signs in: the
configuration's ``tenant:`` with the effective colors. ``PUT /colors`` and
``DELETE /colors`` change or reset the platform's primary and accent colors; both
declare ``nexus:UpdatePlatformColors`` on ``abi:nexus:platform_branding/-``, which no
role holds: the platform admin does, or whoever a policy grants it. Each change is
recorded in the event log as the settings' ``ConfigurationChange`` (``audited_change``):
when it cannot be recorded, nothing changes (503).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.services.audit import audited_change
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from naas_abi.apps.nexus.apps.api.app.services.tenant.port import PlatformColors
from naas_abi.apps.nexus.apps.api.app.services.tenant.runtime import get_tenant_service
from naas_abi.apps.nexus.apps.api.app.services.tenant.service import (
    InvalidColorError,
    TenantService,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.tenant__schema import (
    PlatformColorsUpdate,
    TenantResponse,
)

router = APIRouter()

UPDATE_COLORS = guard("UpdatePlatformColors", workspace=None)
AUDIT_PREFIX = "settings."
AUDIT_SERVICE = "tenant"
RESOURCE_ID = "platform_branding"


@router.get("", response_model=TenantResponse)
async def get_tenant_config(
    service: TenantService = Depends(get_tenant_service),
) -> TenantResponse:
    """Public endpoint — no auth required."""
    return await service.get_tenant_config()


@router.put("/colors", response_model=TenantResponse, dependencies=[UPDATE_COLORS])
async def set_platform_colors(
    body: PlatformColorsUpdate,
    user: User = Depends(get_current_user_required),
    service: TenantService = Depends(get_tenant_service),
) -> TenantResponse:
    """The platform's primary and accent colors (null: the configuration's)."""
    colors = PlatformColors(primary_color=body.primary_color, accent_color=body.accent_color)
    try:
        return await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "set_platform_colors",
            RESOURCE_ID,
            lambda: service.set_colors(colors, user_id=user.id),
            user=user,
            detail=f"primary {colors.primary_color}, accent {colors.accent_color}",
        )
    except InvalidColorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/colors", response_model=TenantResponse, dependencies=[UPDATE_COLORS])
async def reset_platform_colors(
    user: User = Depends(get_current_user_required),
    service: TenantService = Depends(get_tenant_service),
) -> TenantResponse:
    """Back to the configuration's ``tenant.primary_color`` and ``tenant.accent_color``."""
    return await audited_change(
        AUDIT_PREFIX,
        AUDIT_SERVICE,
        "reset_platform_colors",
        RESOURCE_ID,
        lambda: service.reset_colors(user_id=user.id),
        user=user,
        detail="back to the configuration's",
    )
