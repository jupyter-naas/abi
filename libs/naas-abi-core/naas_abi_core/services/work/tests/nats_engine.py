"""An engine's services as the NATS mode wires them, over a local ``nats-server``, for the tests of what the work service
asks of the others.

``nats_engine(owners, url)`` does what a serving engine does with its ``nats:`` block: `EngineNATSLoader` exposes each
owner, verified with IAM's own keys, and `EngineNATSDependencies` gives each owner the others as NATS facades, on tokens
that IAM signs. So a call crosses the broker, its caller is read from its token, and the owner's IAM check decides.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, cast

from naas_abi_core.engine import nats_runtime
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.engine_loaders.EngineNATSLoader import EngineNATSLoader
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_credentials import issuer_source
from naas_abi_core.services.iam.IAMService import IAMService


@contextmanager
def nats_engine(owners: IEngine.Services, nats_url: str) -> Iterator[IEngine.Services]:
    """The facades of `owners` (what a module's `services` is), while their endpoints answer on `nats_url`."""
    iam = cast(IAMService, owners.iam)
    sources: dict[str, Any] = {}

    def account(name: str) -> Any:
        if name not in sources:
            sources[name] = issuer_source(iam, name)
        return sources[name]

    config = NATSConfiguration(nats_url=nats_url)
    wiring = EngineNATSDependencies(config, account("engine"), for_account=account)
    started: list[Any] = []
    try:
        facades = wiring.build(owners)
        owners.wire_services(facades)
        loader = EngineNATSLoader(cast(Any, SimpleNamespace(nats=config)))
        started = loader.expose_services(owners)
        yield facades
    finally:
        wiring.close()
        for primary in started:
            nats_runtime.run_coro(cast(Any, primary).stop())
        nats_runtime.close()
