"""The relying apps' exchange as the API runs it: the engine's services, the
users table and the configured apps. Tests ``configure`` another."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.relying_apps.service import (
    RelyingAppService,
)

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
