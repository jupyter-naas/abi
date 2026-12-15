"""The work routes: ``/api/work``, the schedules' and a task's review among them."""

from fastapi import APIRouter
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as work_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__review as review_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__schedules as schedule_routes,
)

router = APIRouter()
router.include_router(work_routes.router)
router.include_router(schedule_routes.router)
router.include_router(review_routes.router)

__all__ = ["router"]
