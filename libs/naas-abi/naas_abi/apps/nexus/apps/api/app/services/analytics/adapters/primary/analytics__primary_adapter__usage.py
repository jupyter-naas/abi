"""Account Usage: the account is always the authenticated person."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.core.timezones import valid_timezone
from naas_abi.apps.nexus.apps.api.app.services.analytics.activity_service import (
    FEED_PAGE,
    MAX_FEED_PAGE,
    InvalidActivityFilter,
    selection_of,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__activity import (  # noqa: E501
    ActivitySecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__postgres import (  # noqa: E501
    AccountUsageSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import UsagePeriod, UsageResponse
from naas_abi.apps.nexus.apps.api.app.services.analytics.usage_service import AccountUsageService
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import current_view
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


def get_usage_service(db: AsyncSession = Depends(get_db)) -> AccountUsageService:
    return AccountUsageService(
        AccountUsageSecondaryAdapterPostgres(db), ActivitySecondaryAdapterPostgres(db)
    )


@router.get("/usage", response_model=UsageResponse)
async def account_usage(
    period: UsagePeriod = "this_week",
    timezone: str = Query("UTC", max_length=128),
    categories: list[str] | None = Query(None),
    types: list[str] | None = Query(None),
    outcomes: list[str] | None = Query(None),
    limit: int = Query(FEED_PAGE, ge=1, le=MAX_FEED_PAGE),
    offset: int = Query(0, ge=0, le=100_000),
    user=Depends(get_current_user_required),
    service: AccountUsageService = Depends(get_usage_service),
) -> UsageResponse:
    if current_view() is not None:
        raise HTTPException(status_code=403, detail="Usage is private to the signed-in person")
    if not valid_timezone(timezone):
        raise HTTPException(status_code=422, detail="Unknown time zone")
    try:
        selection = selection_of(categories, types, outcomes)
    except InvalidActivityFilter as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await service.usage(user.id, period, timezone, selection, limit=limit, offset=offset)
