"""The relying apps' exchange as the API runs it: the engine's services, the
users table and the configured apps. Tests ``configure`` another."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.relying_apps.service import (
    RelyingAppService,
)
from naas_abi_core import logger

_service: RelyingAppService | None = None


def _nats_url() -> str | None:
    try:
        from naas_abi.apps.nexus.apps.api.app.services.agents.remote.factory import (
            _engine_nats_configuration,
        )

        nats = _engine_nats_configuration()
    except Exception:  # noqa: BLE001 - no engine, no NATS: in process or nothing
        return None
    return getattr(nats, "nats_url", None) if nats is not None else None


def _build() -> RelyingAppService:
    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
    from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
        default_identity,
    )
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.adapters.secondary.engine import (
        EngineRelyingApps,
    )
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.adapters.secondary.postgres import (
        RelyingAppUsersPostgres,
    )

    # credentials.IAM is read at each call: a test that configures it is seen.
    return RelyingAppService(
        EngineRelyingApps(lambda: credentials.IAM(), default_identity, _nats_url),
        RelyingAppUsersPostgres(),
    )


def check_registered_apps(identity: Any = None) -> None:
    """The registered apps against the engine's identity providers, at Nexus's
    start: an app naming no provider, or whose client is Nexus's own there
    (``validate_relying_apps``), raises ``ValueError`` and the start stops.
    Without the identity service yet, each exchange checks it instead."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.registry import (
        validate_relying_apps,
    )
    from naas_abi_core.engine.call_context import as_service_account

    apps = getattr(settings, "relying_apps", None) or []
    if not apps:
        return
    if identity is None:
        from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
            default_identity,
        )

        identity = default_identity()
    providers = None
    if identity is not None:
        try:
            with as_service_account("api"):
                providers = identity.list_providers()
        except Exception as exc:  # noqa: BLE001 - checked again at each exchange
            logger.warning(f"The relying apps' providers could not be read: {exc}")
    if providers is None:
        logger.warning("Relying apps are checked against the identity providers at each exchange")
        return
    validate_relying_apps(apps, providers=providers)


def service() -> RelyingAppService:
    global _service
    if _service is None:
        _service = _build()
    return _service


def configure(found: RelyingAppService | None) -> RelyingAppService | None:
    """Replace the service (tests); returns the previous one. None rebuilds it."""
    global _service
    previous, _service = _service, found
    return previous
