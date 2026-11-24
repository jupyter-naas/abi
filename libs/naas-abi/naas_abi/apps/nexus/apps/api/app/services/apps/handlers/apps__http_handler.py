from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary import router
from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary.apps__primary_adapter__FastAPI import (  # noqa: E501
    public_router,
)

__all__ = ["public_router", "router"]
