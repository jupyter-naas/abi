"""OpenShell's OCSF records in NATS mode, over a local ``nats-server``: the
receiver runs in the process that serves the API, and reaches the engine's
secrets (its bearer token) and activity log through their NATS clients. A
gateway's decision is in the activity log for the sandbox's owner, and a call
with no token, or another one, is refused and records nothing."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.activity_log.adapters.primary.activity_log__primary_adapter__NATS import (
    ActivityLogPrimaryAdapterNATS,
)
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSecondaryAdapterNATSClient import (
    ActivityLogSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.testing import ocsf_samples as samples
from naas_abi_core.services.agent_session.tests.agent_session_sandbox_audit_test import (
    ALICE_SANDBOX,
    SECRET_NAME,
    World,
)
from naas_abi_core.services.iam.tests.authorization_contract import (
    PrimaryServer,
    nats_server,
    wire,
)
from naas_abi_core.services.secret.adaptors.primary.secret__primary_adapter__NATS import (
    SecretPrimaryAdapterNATS,
)
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


@pytest.fixture
def world(tmp_path: Path, nats_url: str) -> Iterator[World]:
    """The world of the in-process tests, with the engine's services on the
    broker and their clients in the receiver's service."""
    world = World(tmp_path)
    memory = MemorySecrets()
    memory.values[SECRET_NAME] = world.token
    held = Secret([memory])
    wire(held, world.iam)
    servers = [
        PrimaryServer(nats_url, SecretPrimaryAdapterNATS(held, TEST_TOKENS.verifier)),
        PrimaryServer(
            nats_url, ActivityLogPrimaryAdapterNATS(world.log, TEST_TOKENS.verifier)
        ),
    ]
    source = TEST_TOKENS.source("engine")
    clients: list[Any] = [
        SecretSecondaryAdapterNATSClient(nats_url, source),
        ActivityLogSecondaryAdapterNATSClient(nats_url, source),
    ]
    for server in servers:
        server.start()
    wire(world.service, world.iam, secret=clients[0], activity_log=clients[1])
    yield world
    for client in clients:
        client.close()
    for server in servers:
        server.stop()


def _denials(world: World) -> list[Any]:
    return world.entries(world.alice.id, "sandbox.network.denied")


def test_a_denial_is_in_the_activity_log(world: World):
    answer = world.post(samples.network(ALICE_SANDBOX, host="blocked.example"))
    assert answer.status == 200
    (entry,) = _denials(world)
    assert "blocked.example" in str(entry.attributes)


@pytest.mark.parametrize("authorization", [None, "Bearer another-token", "Bearer "])
def test_a_call_without_the_token_is_refused(world: World, authorization: str | None):
    answer = world.post(
        samples.network(ALICE_SANDBOX, host="blocked.example"),
        authorization=authorization,
    )
    assert answer.status == 401
    assert _denials(world) == []
