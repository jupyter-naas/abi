"""Pick the RemoteMapsSource for this API process from the engine's NATS config."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.maps.remote.adapters.discovery import (
    DiscoveryRemoteMapsSource,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.adapters.in_memory import (
    InMemoryRemoteMapsSource,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.port import RemoteMapsSource

# A read of discovery or of one module's manifests: small, answered at once.
REQUEST_TIMEOUT_SECONDS = 5


def build_remote_maps_source(nats: Any | None) -> RemoteMapsSource:
    """Empty unless the engine runs NATS with discovery (``nats.discovery``)."""
    if nats is None or getattr(nats, "discovery", None) is None:
        return InMemoryRemoteMapsSource()

    def clients() -> tuple[Any, Any, str]:
        from naas_abi.apps.nexus.apps.api.app.services.engine_credentials import (
            api_host_token,
            api_token,
        )
        from naas_abi_sdk.discovery import DiscoveryClient
        from naas_abi_sdk.transport import Transport

        # The API acting alone (no user): a host token addressed to the module.
        transport = Transport(
            nats.nats_url,
            api_token(),
            timeout=REQUEST_TIMEOUT_SECONDS,
            host_token=api_host_token(),
        )
        project = nats.discovery.project
        return DiscoveryClient(transport, project), transport, project

    return DiscoveryRemoteMapsSource(clients)


def get_remote_maps_source() -> RemoteMapsSource:
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote.factory import (
        _engine_nats_configuration,
    )

    return build_remote_maps_source(_engine_nats_configuration())
