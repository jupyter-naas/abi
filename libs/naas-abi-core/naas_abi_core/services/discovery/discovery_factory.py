import re

from naas_abi_core.engine.nats_auth import TokenVerifier
from naas_abi_core.engine.nats_seal import engine_seal_key_of
from naas_abi_core.services.discovery.adapters.primary.discovery_nats import (
    DiscoveryNATS,
)
from naas_abi_core.services.discovery.adapters.secondary.discovery_jetstream import (
    JetStreamRegistry,
)
from naas_abi_core.services.discovery.discovery_ports import EventSinkPort
from naas_abi_core.services.discovery.discovery_service import DiscoveryService
from naas_abi_core.services.iam.IAMPorts import IIAMService
from nats.aio.client import Client
from nats.js.api import KeyValueConfig
from nats.js.errors import BucketNotFoundError


async def start_discovery(
    nc: Client,
    verifier: TokenVerifier,
    project: str = "default",
    lease_seconds: float = 20,
    iam: IIAMService | None = None,
    seal_key: bytes | None = None,
    events: EventSinkPort | None = None,
) -> DiscoveryNATS:
    """Serve discovery for ``project``; with ``iam``, every operation is
    authorized (the serving engine always passes its IAM); with ``events``
    (its event service), its changes are recorded. ``seal_key``: the key of the
    engine's login (``nats_seal.engine_seal_key(nats.nats_url)``); by default
    that of the login ``nc`` was configured with."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", project):
        raise ValueError("Invalid discovery project")
    js = nc.jetstream()
    name = f"ABI_DISCOVERY_{project}"
    try:
        bucket = await js.key_value(name)
    except BucketNotFoundError:
        bucket = await js.create_key_value(
            KeyValueConfig(bucket=name, history=1, max_value_size=512 * 1024)
        )
    primary = DiscoveryNATS(
        DiscoveryService(
            JetStreamRegistry(
                js,
                bucket,
                name,
                seal_key=seal_key if seal_key is not None else engine_seal_key_of(nc),
            ),
            lease_seconds=lease_seconds,
            project=project,
            iam=iam,
            events=events,
        ),
        verifier,
        project,
    )
    await primary.start(nc)
    return primary
