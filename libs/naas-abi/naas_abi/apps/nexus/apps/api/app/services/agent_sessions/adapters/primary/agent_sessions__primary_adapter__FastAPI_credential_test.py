"""A start and a resume name the session's credential through the routes: the
caller's own login or ``organisation``. Another user's login is a 404, as one
that does not exist; the session shows the credential's id, never a value. The
tokens are made at run time."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    FAKE_PROGRAM,
    FAKE_SPEC,
    build_app,
    build_service,
    document_root,
    sessions_iam,
    wait_for,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi_core.engine.call_context import CallContext, service_account, use_call_context, user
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
    LoginState,
)
from naas_abi_core.services.agent_session.ProfilePorts import LoginSource, SecretSlot
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"
SLOT = SecretSlot(
    name="model_key",
    env="FAKE_API_KEY",
    provider="fake-key",
    logins=(LoginSource(CLAUDE_CODE_TOKEN, "FAKE_OAUTH_TOKEN", "fake-login"),),
)


def _token(fill: str) -> str:
    return "sk-ant-" + "oat01-" + fill * 40


def _profiles() -> ProfileCatalog:
    program = replace(FAKE_PROGRAM, secrets=(SLOT,))
    spec = replace(FAKE_SPEC, secrets={"model_key": "ORGANISATION_KEY"})
    return ProfileCatalog(programs=[program], builtins=[("fake", spec)])


@pytest.fixture
def world(tmp_path) -> Iterator[tuple[Any, Any, CredentialDeliveryInMemoryAdapter]]:
    delivery = CredentialDeliveryInMemoryAdapter()
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        service = build_service(
            tmp_path,
            nexus,
            documents,
            profiles=_profiles(),
            credentials=delivery,
            login_store=LoginStoreInMemoryAdapter(),
            login_sealer=LoginSealerAesGcmAdapter(SealingKeyInMemory()),
            login_usage=LoginUsageReaderStaticAdapter(),
        )
        service.start_runner("engine-1")
        try:
            yield nexus, service, delivery
        finally:
            service.stop_runner()


def _add(nexus: Any, service: Any, name: str, token: str) -> Any:
    context = CallContext(
        principal=service_account("api"), on_behalf_of=user(principal_of(nexus, name))
    )
    with use_call_context(context):
        return service.logins.add_login(
            CLAUDE_CODE_TOKEN, "Mine", token, acknowledged=ACKNOWLEDGEMENT_VERSION
        )


def _post(client: TestClient, who: str, url: str, body: Any = None):
    return client.post(url, json=body, headers={"X-Test-User": who})


def _start(client: TestClient, who: str, **body: Any):
    return _post(client, who, PREFIX, {"workspace_id": "ws-1", "profile_id": "fake", **body})


def _idle(client: TestClient, who: str, sid: str) -> dict:
    return wait_for(
        lambda: (
            shown
            if (shown := client.get(f"{PREFIX}/{sid}", headers={"X-Test-User": who}).json())[
                "state"
            ]
            == "idle"
            else None
        ),
        what="idle",
    )


def test_a_start_on_the_callers_login_shows_its_id_never_a_value(world):
    nexus, service, delivery = world
    client = TestClient(build_app(nexus, service))
    token = _token("n")
    login = _add(nexus, service, "alice", token)
    started = _start(client, "alice", credential=login.id)
    assert started.status_code == 201, started.text
    assert "credential" in started.json()
    shown = _idle(client, "alice", started.json()["id"])
    assert shown["credential"] == login.id
    assert (token in started.text) is False
    assert [x[1] for x in delivery.launched_logins] == [login.id]


def test_another_users_login_is_a_404_as_one_that_does_not_exist(world):
    nexus, service, delivery = world
    client = TestClient(build_app(nexus, service))
    login = _add(nexus, service, "alice", _token("o"))
    for credential in (login.id, "no-such-login"):
        refused = _start(client, "bob", credential=credential)
        assert refused.status_code == 404, refused.text
        assert refused.json() == {"detail": "Not found"}
    assert delivery.launched_logins == []


def test_a_resume_names_another_credential(world):
    nexus, service, delivery = world
    client = TestClient(build_app(nexus, service))
    login = _add(nexus, service, "alice", _token("p"))
    sid = _start(client, "alice", credential=login.id).json()["id"]
    _idle(client, "alice", sid)
    # A removed login stops its session; the owner resumes it on the key.
    context = CallContext(
        principal=service_account("api"), on_behalf_of=user(principal_of(nexus, "alice"))
    )
    with use_call_context(context):
        service.logins.remove_login(login.id)
    wait_for(
        lambda: (
            client.get(f"{PREFIX}/{sid}", headers={"X-Test-User": "alice"}).json()["state"]
            == "stopped"
        ),
        what="stopped",
    )
    resumed = _post(client, "alice", f"{PREFIX}/{sid}/resume", {"credential": "organisation"})
    assert resumed.status_code == 200, resumed.text
    assert _idle(client, "alice", sid)["credential"] == "organisation"
    # No body: the session's own.
    assert _post(client, "alice", f"{PREFIX}/{sid}/resume").status_code == 200


def test_a_session_that_waits_for_a_usage_limit_shows_until_when(world):
    nexus, service, delivery = world
    client = TestClient(build_app(nexus, service))
    login = _add(nexus, service, "alice", _token("w"))
    resets = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
    store = service.logins.store
    store.put_login(store.get_login(login.id).but(state=LoginState.OUT, out_until=resets))
    sid = _start(client, "alice", credential=login.id).json()["id"]
    shown = wait_for(
        lambda: (
            got
            if (got := client.get(f"{PREFIX}/{sid}", headers={"X-Test-User": "alice"}).json())[
                "usage_wait_until"
            ]
            else None
        ),
        what="the wait",
    )
    assert shown["state"] == "stopped"
    assert shown["usage_wait_until"] == resets.isoformat()
    assert delivery.launched_logins == []


def test_a_credential_of_the_wrong_shape_is_refused_and_never_repeated(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    pasted = _token("q")
    for credential, status in (("", 422), ("x" * 129, 422), (f"a {pasted}", 409)):
        refused = _start(client, "alice", credential=credential)
        assert refused.status_code == status, (credential[:8], refused.text)
        assert (pasted in refused.text) is False
    refused = _post(client, "alice", f"{PREFIX}/no-such/resume", {"credential": "x", "other": 1})
    assert refused.status_code == 422
