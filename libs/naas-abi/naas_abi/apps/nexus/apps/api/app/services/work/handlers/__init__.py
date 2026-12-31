"""The work routes: ``/api/work``, the schedules', a task's review, a project's repositories and the coordinators' among them."""

from fastapi import APIRouter
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__coordinators as coordinator_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as work_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__repositories as repository_routes,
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
router.include_router(repository_routes.router)
router.include_router(coordinator_routes.router)

__all__ = ["router"]
