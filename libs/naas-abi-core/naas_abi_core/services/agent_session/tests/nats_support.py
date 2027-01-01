"""The service over a local ``nats-server``, for the agent_session tests.

``RemoteService`` gives the operations of ``AgentSessionService`` through the
NATS client, and everything else (its store, its runner, ...) from the service
itself, so a test written for in-process callers runs over NATS unchanged.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.primary.agent_session__primary_adapter__NATS import (
    AgentSessionPrimaryAdapterNATS,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.iam.names import container_name
from naas_abi_core.services.iam.tests.authorization_contract import PrimaryServer

OPERATIONS = frozenset(
    {
        "start",
        "prompt",
        "answer",
        "cancel",
        "stop",
        "resume",
        "close",
        "list",
        "list_all",
        "list_live",
        "stop_all_agents",
        "allow_agents_again",
        "agents_stop",
        "get",
        "events",
        "stream",
        "take_over",
        "give_back",
        "attach_terminal",
        "get_sandbox_policy",
        "update_sandbox_policy",
        "effective_sandbox_policy",
        "answer_access",
        "list_access_requests",
        "add_file",
    }
)


def workspace_container(workspace_id: str, org_id: str = "org-1") -> str:
    """A Nexus workspace's container name: where a session of it starts."""
    org = container_name("nexus", "organization", org_id)
    return container_name("nexus", "workspace", workspace_id, parent=org)


class RemoteService:
    """The service's operations over NATS; the rest from the service."""

    def __init__(self, local: Any, client: AgentSessionSecondaryAdapterNATSClient):
        self._local, self._client = local, client

    def start(self, *, workspace_id: str, **options: Any) -> Any:
        """In the workspace's container, as Nexus calls it, unless the call
        has a container already."""
        context = current_call_context()
        if not context.container:
            context = replace(context, container=workspace_container(workspace_id))
        with use_call_context(context):
            return self._client.start(workspace_id=workspace_id, **options)

    def __getattr__(self, name: str) -> Any:
        if name in OPERATIONS:
            return getattr(self._client, name)
        return getattr(self._local, name)


class Served:
    """``service`` served by its NATS primary on ``nats_url``; ``client(identity)``
    makes clients that call it with that identity's engine token."""

    def __init__(self, service: Any, nats_url: str) -> None:
        self.service, self.nats_url = service, nats_url
        self.primary = AgentSessionPrimaryAdapterNATS(service, TEST_TOKENS.verifier)
        self.server = PrimaryServer(nats_url, self.primary)
        self.server.start()
        self.clients: list[AgentSessionSecondaryAdapterNATSClient] = []

    def client(
        self, identity: str = "api", **options: Any
    ) -> AgentSessionSecondaryAdapterNATSClient:
        client = AgentSessionSecondaryAdapterNATSClient(
            self.nats_url, TEST_TOKENS.source(identity), **options
        )
        self.clients.append(client)
        return client

    def remote(self, identity: str = "api") -> RemoteService:
        return RemoteService(self.service, self.client(identity))

    def run(self, coro: Any, timeout: float = 15) -> Any:
        """Run ``coro`` on the primary's loop (``stop_accepting``...)."""
        import asyncio

        loop = self.server._loop
        assert loop is not None
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=timeout)

    def stop(self) -> None:
        for client in self.clients:
            client.close_connection()
        self.server.stop()
