from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.primary.connections__primary_adapter__FastAPI import (  # noqa: E501
    router,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.primary.odata__primary_adapter__FastAPI import (
    router as odata_router,
)

__all__ = ["odata_router", "router"]
