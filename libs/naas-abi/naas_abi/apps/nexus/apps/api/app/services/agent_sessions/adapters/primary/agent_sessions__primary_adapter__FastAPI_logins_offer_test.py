"""People's own logins and the offers above a workspace, through the routes with
Nexus's own offer check (``WorkspaceOfferCheck``) on a real IAM chain: "<W>
access" under "<O> access", as Nexus makes them (``grouped_iam``).

An organisation that stops offering ``agent_session_logins`` stops its members'
logins in its workspaces, even in a workspace whose own offer still names the
feature: a start or a resume on a login is ``LOGINS_NOT_OFFERED``, and a running
session on a login stops at its next prompt with ``login_not_offered``. A
session with no choice then runs on the organisation's key. The tokens are made
at run time."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI_credential_test import (  # noqa: E501
    _profiles,
    _token,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.offer_check import (
    FEATURE,
    LOGINS_FEATURE,
    WorkspaceOfferCheck,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    build_app,
    build_service,
    wait_for,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import offer_of, with_offer
from naas_abi.apps.nexus.apps.api.app.services.work.testing import document_root, grouped_iam
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
    LoginStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    LoginUsageReaderStaticAdapter,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
)

PREFIX = "/api/agent-sessions"
WS = workspace_container("org-1", "ws-1")


@dataclass
class World:
    nexus: Any
    service: Any
    delivery: CredentialDeliveryInMemoryAdapter
    access_policy_id: str
    check: WorkspaceOfferCheck

    def client(self) -> TestClient:
        return TestClient(build_app(self.nexus, self.service))

    def add(self, name: str, token: str) -> Any:
        context = CallContext(
            principal=service_account("api"), on_behalf_of=user(principal_of(self.nexus, name))
        )
        with use_call_context(context):
            return self.service.logins.add_login(
                CLAUDE_CODE_TOKEN, "Mine", token, acknowledged=ACKNOWLEDGEMENT_VERSION
            )

    def offer_logins(self, *, policy_id: str, offered: bool) -> None:
        """Writes ``policy_id`` (an offer: "<O> access" or "<W> access") with the
        logins feature in it or out of it, every other section kept."""
        iam = self.nexus.iam
        with as_service_account("api"):
            policy = iam.get_policy(policy_id)
            offer = offer_of(policy.document)
            features = (
                offer.features | {LOGINS_FEATURE} if offered else offer.features - {LOGINS_FEATURE}
            )
            iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=with_offer(policy.document, replace(offer, features=frozenset(features))),
            )
        authz.AUTHZ.forget_offers()

    def org_access_id(self) -> str:
        with as_service_account("api"):
            parent = self.nexus.iam.get_policy(self.access_policy_id).parent_id
        assert parent
        return str(parent)

    def workspace_names_logins(self) -> bool:
        with as_service_account("api"):
            document = self.nexus.iam.get_policy(self.access_policy_id).document
        return LOGINS_FEATURE in offer_of(document).features


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """Nexus's loop, in a thread of its own: the offer check reads the offers there."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


@pytest.fixture
def world(tmp_path, loop) -> Iterator[World]:
    delivery = CredentialDeliveryInMemoryAdapter()
    with grouped_iam() as grouped, document_root(tmp_path) as root:
        nexus = grouped.nexus
        nexus.give_features(nexus.principal("max"), [FEATURE], WS)
        check = WorkspaceOfferCheck(loop)
        service = build_service(
            tmp_path,
            nexus,
            root,
            offers=check,
            profiles=_profiles(),
            credentials=delivery,
            login_store=LoginStoreInMemoryAdapter(),
            login_sealer=LoginSealerAesGcmAdapter(SealingKeyInMemory()),
            login_usage=LoginUsageReaderStaticAdapter(),
        )
        service.start_runner("engine-1")
        try:
            yield World(nexus, service, delivery, grouped.access_policy_id, check)
        finally:
            service.stop_runner()
            authz.AUTHZ.forget_offers()


def _post(client: TestClient, url: str, body: Any = None):
    return client.post(url, json=body, headers={"X-Test-User": "max"})


def _shown(client: TestClient, sid: str) -> dict:
    return client.get(f"{PREFIX}/{sid}", headers={"X-Test-User": "max"}).json()


def _state(client: TestClient, sid: str, state: str) -> dict:
    return wait_for(
        lambda: shown if (shown := _shown(client, sid))["state"] == state else None, what=state
    )


def _errors(client: TestClient, sid: str) -> list[str]:
    items = client.get(f"{PREFIX}/{sid}/events?limit=500", headers={"X-Test-User": "max"}).json()[
        "items"
    ]
    return [e["data"].get("code") for e in items if e["kind"] == "error"]


def test_the_organisations_offer_bounds_the_workspaces(world):
    """The check gives what the Features page says ("offered"): the workspace's
    own offer, and each offer above it."""
    org = world.org_access_id()
    assert world.workspace_names_logins()
    assert world.check.logins_offered(WS) is True
    world.offer_logins(policy_id=org, offered=False)
    assert world.workspace_names_logins()  # the workspace still names it
    assert world.check.logins_offered(WS) is False
    assert world.check.logins_offered(f"{WS}/work:project/7") is False
    # A person's own logins are still theirs: adding one asks the platform only.
    assert world.check.logins_offered(None) is True
    world.offer_logins(policy_id=org, offered=True)
    assert world.check.logins_offered(WS) is True
    # The workspace's own offer still counts.
    world.offer_logins(policy_id=world.access_policy_id, offered=False)
    assert world.check.logins_offered(WS) is False


def test_an_organisation_that_stops_logins_stops_a_running_session_and_new_ones(world):
    client = world.client()
    login = world.add("max", _token("g"))
    started = _post(
        client, PREFIX, {"workspace_id": "ws-1", "profile_id": "fake", "credential": login.id}
    )
    assert started.status_code == 201, started.text
    sid = started.json()["id"]
    assert _state(client, sid, "idle")["credential"] == login.id

    world.offer_logins(policy_id=world.org_access_id(), offered=False)
    assert world.workspace_names_logins()

    # The running session stops at its next prompt.
    assert _post(client, f"{PREFIX}/{sid}/prompt", {"content": "hello"}).status_code == 202
    _state(client, sid, "stopped")
    assert "login_not_offered" in _errors(client, sid)

    # A start or a resume on the login is refused.
    refused = _post(
        client, PREFIX, {"workspace_id": "ws-1", "profile_id": "fake", "credential": login.id}
    )
    assert refused.status_code == 403, refused.text
    assert "LOGINS_NOT_OFFERED" in refused.text
    resumed = _post(client, f"{PREFIX}/{sid}/resume", {"credential": login.id})
    assert resumed.status_code == 403, resumed.text
    assert "LOGINS_NOT_OFFERED" in resumed.text

    # With no choice, a new session runs on the organisation's key.
    plain = _post(client, PREFIX, {"workspace_id": "ws-1", "profile_id": "fake"})
    assert plain.status_code == 201, plain.text
    assert _state(client, plain.json()["id"], "idle")["credential"] == "organisation"
    assert [x[1] for x in world.delivery.launched_logins] == [login.id]
