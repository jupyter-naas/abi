from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.primary import router
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.primary.analytics__primary_adapter__scoped import (  # noqa: E501
    organization_router,
    platform_router,
    workspace_router,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.primary.analytics__primary_adapter__usage import (  # noqa: E501
    router as usage_router,
)

__all__ = ["organization_router", "platform_router", "router", "usage_router", "workspace_router"]
