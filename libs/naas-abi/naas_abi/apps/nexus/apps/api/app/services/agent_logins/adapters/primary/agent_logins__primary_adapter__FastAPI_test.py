"""The login routes, through the router, a real IAM and the core service; the
logins are in the document store (SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``); the usage reader is a fake.

The header ``X-Test-User`` names who signs in. The tokens are made at run time
(a token-like string in the source would be a finding of the commit scans).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.agent_logins.adapters.primary import (
    agent_logins__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    document_root,
    fake_profiles,
    flags,
    sessions_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import (
    API_KEY,
    SESSION,
    accepted_kinds,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core import logger
from naas_abi_core.engine.call_context import CallContext, service_account, use_call_context, user
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (  # noqa: E501
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreDocumentAdapter import (  # noqa: E501
    LoginStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (  # noqa: E501
    LoginUsageReaderStaticAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (  # noqa: E501
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
    WaitNotifierNoopAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_TEXT,
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
    TOKEN_CHECKS_PER_MINUTE,
    Logins,
    UsageStatus,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-logins"


def fake_token(fill: str = "x") -> str:
    return "sk-ant-" + "oat01-" + fill * 40


class AsHeaderCaller:
    """ASGI middleware: each request runs as ``api`` on behalf of the user its
    ``X-Test-User`` header names (as Nexus's identity middleware does)."""

    def __init__(self, app: object, nexus: NexusIam) -> None:
        self.app, self.nexus = app, nexus

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        name = dict(scope.get("headers") or []).get(b"x-test-user", b"alice").decode()
        context = CallContext(
            principal=service_account("api"),
            on_behalf_of=user(principal_of(self.nexus, name)),
        )
        with use_call_context(context):
            await self.app(scope, receive, send)


def build_app(nexus: NexusIam, service: AgentSessionService | None) -> FastAPI:
    app = FastAPI()
    app.include_router(routes.router, prefix=PREFIX)
    app.add_middleware(AsHeaderCaller, nexus=nexus)

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "alice")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[get_agent_session_service] = lambda: service
    return app


def build_service(
    tmp_path: Path, nexus: NexusIam, root: DocumentService, usage: LoginUsageReaderStaticAdapter
) -> AgentSessionService:
    service = AgentSessionService(
        store=SessionStoreDocumentAdapter(),
        login_store=LoginStoreDocumentAdapter(),
        login_sealer=LoginSealerAesGcmAdapter(SealingKeyInMemory()),
        login_usage=usage,
        transport=AgentTransportInMemoryAdapter(state_root=str(tmp_path / "agents")),
        publisher=LivePublisherInMemoryAdapter(),
        waits=WaitNotifierNoopAdapter(),
        profiles=fake_profiles(),
        settings=RunnerSettings(idle_check_seconds=0),
        clock=FakeClock(),
        offers=OfferCheckStaticAdapter(),
    )
    service.set_services(IEngine.Services(iam=nexus.iam, document=root))
    return service


@pytest.fixture
def world(request, tmp_path, monkeypatch) -> Iterator[tuple]:
    kind = getattr(request, "param", "sqlite")
    monkeypatch.setattr(live_settings(), "feature_flags", flags())
    usage = LoginUsageReaderStaticAdapter()
    with sessions_iam() as nexus, document_root(tmp_path, kind) as documents:
        service = build_service(tmp_path, nexus, documents, usage)
        yield nexus, service, usage, TestClient(build_app(nexus, service))


def _send(client: TestClient, who: str, method: str, url: str, body: object = None):
    return client.request(method, url, json=body, headers={"X-Test-User": who})


def _add(client: TestClient, who: str = "alice", name: str = "Work", token: str | None = None):
    return _send(
        client,
        who,
        "POST",
        PREFIX,
        {
            "kind": CLAUDE_CODE_TOKEN,
            "name": name,
            "token": token or fake_token(),
            "acknowledged": ACKNOWLEDGEMENT_VERSION,
        },
    )


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_add_list_rename_replace_order_refresh_and_remove(world):
    nexus, service, usage, client = world
    added = _add(client)
    assert added.status_code == 201, added.text
    login = added.json()
    assert login["kind_label"] == "Claude subscription" and login["state"] == "ok"
    assert login["usage"]["windows"][0]["name"] == "five_hour"
    assert set(login) >= {"usage_available", "usage_checked_at", "token_set_at"}

    listed = _send(client, "alice", "GET", PREFIX).json()
    assert [x["id"] for x in listed["logins"]] == [login["id"]]
    assert listed["orders"] == {CLAUDE_CODE_TOKEN: [login["id"]]}
    assert listed["kinds"] == {CLAUDE_CODE_TOKEN: "Claude subscription"}
    assert listed["acknowledgement"] == {
        "version": ACKNOWLEDGEMENT_VERSION,
        "text": ACKNOWLEDGEMENT_TEXT,
    }

    renamed = _send(client, "alice", "PATCH", f"{PREFIX}/{login['id']}", {"name": "Home"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Home"
    replaced = _send(
        client, "alice", "PATCH", f"{PREFIX}/{login['id']}", {"token": fake_token("y")}
    )
    assert replaced.status_code == 200, replaced.text
    owner = principal_of(nexus, "alice")
    assert service.logins.open_login(login["id"], session_owner=owner).reveal() == fake_token("y")

    ordered = _send(
        client,
        "alice",
        "PUT",
        f"{PREFIX}/order",
        {"kind": CLAUDE_CODE_TOKEN, "entries": [ORGANISATION, login["id"]]},
    )
    assert ordered.status_code == 200, ordered.text
    assert ordered.json() == {"kind": CLAUDE_CODE_TOKEN, "entries": [ORGANISATION, login["id"]]}

    refreshed = _send(client, "alice", "POST", f"{PREFIX}/{login['id']}/usage")
    assert refreshed.status_code == 200 and refreshed.json()["id"] == login["id"]
    assert _send(client, "alice", "GET", f"{PREFIX}?refresh=true").status_code == 200

    removed = _send(client, "alice", "DELETE", f"{PREFIX}/{login['id']}")
    assert removed.status_code == 204
    assert _send(client, "alice", "GET", PREFIX).json()["logins"] == []


def test_another_user_gets_404_and_never_the_users_from_a_body(world):
    nexus, _, _, client = world
    login = _add(client).json()
    for method, url, body in (
        ("PATCH", f"{PREFIX}/{login['id']}", {"name": "Bob's"}),
        ("PATCH", f"{PREFIX}/{login['id']}", {"token": fake_token("b")}),
        ("DELETE", f"{PREFIX}/{login['id']}", None),
        ("POST", f"{PREFIX}/{login['id']}/usage", None),
    ):
        assert _send(client, "bob", method, url, body).status_code == 404
    assert _send(client, "bob", "GET", PREFIX).json()["logins"] == []
    # A body that names an owner is refused: the user is the signed-in one.
    added = _send(
        client,
        "bob",
        "POST",
        PREFIX,
        {
            "kind": CLAUDE_CODE_TOKEN,
            "name": "Mine",
            "token": fake_token(),
            "acknowledged": ACKNOWLEDGEMENT_VERSION,
            "owner": principal_of(nexus, "alice"),
        },
    )
    assert added.status_code == 422
    assert [x["name"] for x in _send(client, "alice", "GET", PREFIX).json()["logins"]] == ["Work"]


@pytest.mark.parametrize(
    ("status", "code", "http"),
    [
        (UsageStatus.REJECTED, "TOKEN_REJECTED", 422),
        (UsageStatus.UNAVAILABLE, "TOKEN_CHECK_FAILED", 503),
    ],
)
def test_a_refused_token_stores_nothing_and_the_answer_has_no_token(world, status, code, http):
    _, _, usage, client = world
    usage.status = status
    refused = _add(client)
    assert refused.status_code == http
    assert refused.json()["detail"]["code"] == code
    assert fake_token() not in refused.text and "x" * 40 not in refused.text
    assert _send(client, "alice", "GET", PREFIX).json()["logins"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"kind": CLAUDE_CODE_TOKEN, "token": "TOKEN"},  # no name
        {"kind": CLAUDE_CODE_TOKEN, "name": "", "token": "TOKEN"},
        {"kind": CLAUDE_CODE_TOKEN, "name": "x" * 101, "token": "TOKEN"},
        {"kind": CLAUDE_CODE_TOKEN, "name": "Work", "token": "TOKEN", "extra": "TOKEN"},
        {"kind": CLAUDE_CODE_TOKEN, "name": "Work", "token": ["TOKEN"]},
        ["TOKEN"],
    ],
)
def test_a_refused_body_is_not_repeated(world, body):
    _, _, _, client = world
    token = fake_token()

    def with_token(value):
        if isinstance(value, dict):
            return {k: with_token(v) for k, v in value.items()}
        if isinstance(value, list):
            return [with_token(v) for v in value]
        return token if value == "TOKEN" else value

    refused = _send(client, "alice", "POST", PREFIX, with_token(body))
    assert refused.status_code == 422
    assert token not in refused.text and "x" * 40 not in refused.text


def test_a_body_that_is_not_json_or_too_big(world):
    _, _, _, client = world
    not_json = client.post(PREFIX, content=b"token=" + fake_token().encode())
    assert not_json.status_code == 422 and fake_token() not in not_json.text
    big = client.post(PREFIX, content=b"x" * (routes.MAX_BODY + 1))
    assert big.status_code == 413


def test_a_token_that_is_refused_by_its_form_is_not_repeated(world):
    _, _, usage, client = world
    refused = _add(client, token=fake_token() + "\n")
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "INVALID_LOGIN"
    assert fake_token() not in refused.text
    assert usage.calls == []


def test_the_add_needs_the_text_confirmed(world):
    _, _, _, client = world
    refused = _send(
        client,
        "alice",
        "POST",
        PREFIX,
        {"kind": CLAUDE_CODE_TOKEN, "name": "Work", "token": fake_token()},
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "ACKNOWLEDGEMENT_REQUIRED"


def test_no_log_line_has_the_token(world):
    _, _, usage, client = world
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level=0)
    try:
        login = _add(client).json()
        _send(client, "alice", "PATCH", f"{PREFIX}/{login['id']}", {"token": fake_token("y")})
        usage.status = UsageStatus.REJECTED
        _add(client, name="Other", token=fake_token("z"))
        _send(client, "alice", "POST", PREFIX, {"name": "", "token": fake_token("w")})
    finally:
        logger.remove(sink)
    for fill in "xyzw":
        assert all(fill * 40 not in line for line in lines)


def test_off_unless_the_platform_offers_the_feature_or_with_no_service(
    world, monkeypatch, tmp_path
):
    nexus, _, _, client = world
    off = [k for k in flags().enabled_features if k != "agent_session_logins"]
    monkeypatch.setattr(
        live_settings(),
        "feature_flags",
        flags().model_copy(update={"enabled_features": off}),
    )
    assert _send(client, "alice", "GET", PREFIX).status_code == 404
    assert _add(client).status_code == 404
    monkeypatch.setattr(live_settings(), "feature_flags", flags())
    no_service = TestClient(build_app(nexus, None))
    assert _send(no_service, "alice", "GET", PREFIX).status_code == 404


def test_in_a_view_the_logins_are_private(world, monkeypatch):
    _, _, _, client = world
    login = _add(client).json()
    monkeypatch.setattr(routes, "viewing", lambda: True)
    assert _send(client, "alice", "GET", PREFIX).json()["logins"] == []
    assert (
        _send(client, "alice", "PATCH", f"{PREFIX}/{login['id']}", {"name": "X"}).status_code == 404
    )
    assert _send(client, "alice", "DELETE", f"{PREFIX}/{login['id']}").status_code == 404
    assert _add(client, name="Other").status_code == 404


def test_a_session_only_an_api_key_adds_no_login():
    kinds = accepted_kinds(PREFIX)
    assert SESSION in kinds and API_KEY not in kinds


def test_a_refresh_the_caller_may_not_make_keeps_the_list(world, monkeypatch):
    """A refused refresh of one login (a Deny on ``UpdateLogin`` while
    ``ListLogins`` stays allowed) skips that login: the list still loads."""
    _, service, _, client = world
    login = _add(client).json()

    def denied(login_id: str):
        raise PermissionDeniedError(
            "agent_session:UpdateLogin", f"agent_session:login/alice/{login_id}"
        )

    monkeypatch.setattr(service.logins, "refresh_usage", denied)
    listed = _send(client, "alice", "GET", f"{PREFIX}?refresh=true")
    assert listed.status_code == 200, listed.text
    assert [x["id"] for x in listed.json()["logins"]] == [login["id"]]


class RemoteLogins(Logins):
    """The logins of a remote engine (as its NATS client): the port's calls
    only, none that takes a token."""

    def __init__(self, inner: Logins) -> None:
        self.inner = inner

    def list_logins(self, *, kind=None):
        return self.inner.list_logins(kind=kind)

    def get_login(self, login_id):
        return self.inner.get_login(login_id)

    def rename_login(self, login_id, name):
        return self.inner.rename_login(login_id, name)

    def remove_login(self, login_id):
        return self.inner.remove_login(login_id)

    def set_order(self, kind, entries):
        return self.inner.set_order(kind, entries)

    def refresh_usage(self, login_id):
        return self.inner.refresh_usage(login_id)


def test_with_a_remote_engine_a_token_is_not_taken(world):
    """A Nexus whose ``agent_session`` is a client of a remote engine has no
    call that takes a token: an add or a token replaced is a clear 501; a
    rename still works."""
    nexus, service, usage, client = world
    login = _add(client).json()
    remote = TestClient(build_app(nexus, SimpleNamespace(logins=RemoteLogins(service.logins))))
    added = _add(remote, name="Other")
    assert added.status_code == 501
    assert added.json()["detail"]["code"] == "LOGINS_IN_PROCESS_ONLY"
    replaced = _send(
        remote, "alice", "PATCH", f"{PREFIX}/{login['id']}", {"token": fake_token("y")}
    )
    assert replaced.status_code == 501
    assert fake_token("y") not in replaced.text
    renamed = _send(remote, "alice", "PATCH", f"{PREFIX}/{login['id']}", {"name": "Home"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Home"
    assert len(usage.calls) == 1


def test_a_name_taken_with_a_new_token_changes_nothing(world):
    nexus, service, usage, client = world
    _add(client, name="Work")
    login = _add(client, name="Home").json()
    calls = len(usage.calls)
    both = _send(
        client,
        "alice",
        "PATCH",
        f"{PREFIX}/{login['id']}",
        {"name": "work", "token": fake_token("y")},
    )
    assert both.status_code == 409
    assert both.json()["detail"]["code"] == "LOGIN_NAME_TAKEN"
    assert len(usage.calls) == calls
    owner = principal_of(nexus, "alice")
    assert service.logins.open_login(login["id"], session_owner=owner).reveal() == fake_token()
    assert service.logins.store.get_login(login["id"]).name == "Home"
    ok = _send(
        client,
        "alice",
        "PATCH",
        f"{PREFIX}/{login['id']}",
        {"name": "Laptop", "token": fake_token("y")},
    )
    assert ok.status_code == 200 and ok.json()["name"] == "Laptop"
    assert service.logins.open_login(login["id"], session_owner=owner).reveal() == fake_token("y")


def test_too_many_token_checks_are_429_with_no_vendor_call(world):
    _, _, usage, client = world
    for i in range(TOKEN_CHECKS_PER_MINUTE):
        assert _add(client, name=f"Login {i}").status_code == 201
    calls = len(usage.calls)
    refused = _add(client, name="One more")
    assert refused.status_code == 429
    assert refused.json()["detail"]["code"] == "TOO_MANY_CHECKS"
    assert len(usage.calls) == calls
    assert _add(client, who="bob", name="Bob's").status_code == 201
