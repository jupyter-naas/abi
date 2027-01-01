"""The key that the agent of an older coding environment holds ends with it."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import agent_credentials
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_auth import CODING_AUDIENCE
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService

SIDECAR = "http://coder-ada-slides-demo:8378"


@pytest.fixture
def iam():
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    previous = credentials.configure_iam(lambda: iam)
    yield iam
    credentials.configure_iam(previous)


@pytest.fixture
def ada(iam):
    with as_service_account("engine"):
        return iam.ensure_user("https://idp.example", "ada")


def credential(value):
    return asyncio.run(credentials.bearer_credential(value))


def agent_key(iam, user_id: str, sidecar_base: str | None) -> str:
    """The key of an environment, as the older versions made it."""
    acting = CallContext(principal=service_account("api"), on_behalf_of=user(user_id))
    with use_call_context(acting):
        created = iam.create_key(
            user_id,
            audience=CODING_AUDIENCE,
            resource=agent_credentials.environment_resource(user_id, sidecar_base),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )
    return created.value


def test_deleting_the_environment_revokes_its_key_and_only_its_key(iam, ada):
    mine = agent_key(iam, ada.id, SIDECAR)
    other = agent_key(iam, ada.id, "http://coder-ada-b:8378")
    found = credential(mine)
    assert found is not None
    assert (found.kind, found.user_id, found.resource) == ("coding", ada.id, SIDECAR)

    assert agent_credentials.revoke_agent_keys(ada.id, SIDECAR) == 1

    assert credential(mine) is None and credential(other) is not None
    assert agent_credentials.revoke_agent_keys(ada.id, SIDECAR) == 0  # nothing left


def test_the_key_of_an_environment_with_no_sidecar_ends_too(iam, ada):
    value = agent_key(iam, ada.id, None)
    found = credential(value)
    assert found is not None and found.resource == f"coding/{ada.id}"

    assert agent_credentials.revoke_agent_keys(ada.id, None) == 1
    assert credential(value) is None


def test_a_deletion_never_fails_for_a_key(ada):
    previous = credentials.configure_iam(lambda: None)
    try:
        assert agent_credentials.revoke_agent_keys("usr-1", SIDECAR) == 0
    finally:
        credentials.configure_iam(previous)
