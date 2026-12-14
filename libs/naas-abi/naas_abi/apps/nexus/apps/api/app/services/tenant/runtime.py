"""Build the tenant service on Nexus's database. Tests override ``get_tenant_service``."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.tenant.adapters.secondary.postgres import (
    PostgresPlatformColorsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.service import TenantService


def get_tenant_service() -> TenantService:
    return TenantService(PostgresPlatformColorsStore())
