"""The work service over a local ``nats-server``, for the work tests.

``Served(service, url)`` runs ``WorkPrimaryAdapterNATS`` on its own loop; ``client(identity)`` gives a
``WorkSecondaryAdapterNATSClient`` that calls it with that identity's engine token (``TEST_TOKENS``).
"""

from __future__ import annotations

import asyncio
from typing import Any

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import PrimaryServer
from naas_abi_core.services.work.adapters.primary.work__primary_adapter__NATS import (
    WorkPrimaryAdapterNATS,
)
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)


class Served:
    def __init__(self, service: Any, nats_url: str) -> None:
        self.service, self.nats_url = service, nats_url
        self.primary = WorkPrimaryAdapterNATS(service, TEST_TOKENS.verifier)
        self.server = PrimaryServer(nats_url, self.primary)
        self.server.start()
        self.clients: list[WorkSecondaryAdapterNATSClient] = []

    def client(
        self, identity: str = "api", **options: Any
    ) -> WorkSecondaryAdapterNATSClient:
        options.setdefault("timeout_seconds", 20.0)
        client = WorkSecondaryAdapterNATSClient(
            self.nats_url, TEST_TOKENS.source(identity), **options
        )
        self.clients.append(client)
        return client

    def run(self, coro: Any, timeout: float = 15) -> Any:
        """Run ``coro`` on the primary's loop (``stop_accepting``...)."""
        loop = self.server._loop
        assert loop is not None
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=timeout)

    def stop(self) -> None:
        for client in self.clients:
            client.close_connection()
        self.server.stop()
