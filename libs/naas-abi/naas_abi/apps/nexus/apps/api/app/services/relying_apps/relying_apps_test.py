"""A third-party app signs a person in at an identity provider and calls Nexus as
them (#2046), end to end: the provider over real HTTP (``FakeIdP``), the engine's
identity service and IAM, Nexus's request middleware, the token endpoint, the
OpenAI gateway and the users table on SQLite.

The app (a client portal) is registered in the settings with its client at the
provider, its redirect URI, its service account and its scope. It signs the person
in itself (authorization code + PKCE, at the provider), exchanges the ID token it
got with its service key at ``POST /api/iam/token``, and streams a chat completion
with the token: as the person, held to their rights within the app's scope.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.activity_log.HttpActivityLogMiddleware import (
    HttpActivityLogMiddleware,
    flush_activity_log,
)
from naas_abi.apps.nexus.apps.api.app.services.api_keys.adapters.primary import (
    api_keys__primary_adapter__FastAPI as token_adapter,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_auth_service,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.auth.service import AuthService
from naas_abi.apps.nexus.apps.api.app.services.auth.testing import session_token
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi.apps.nexus.apps.api.app.services.openai_gateway.adapters.primary import (
    openai_gateway__primary_adapter__FastAPI as gateway,
)
from naas_abi.apps.nexus.apps.api.app.services.openai_gateway.adapters.primary import (
    openai_gateway__primary_adapter__FastAPI_test as gateway_test,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps import runtime
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.adapters.secondary.engine import (
    EngineRelyingApps,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.adapters.secondary.postgres import (
    RelyingAppUsersPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.registry import (
    RelyingAppConfig,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.service import (
    RelyingAppService,
)
from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.engine.nats_auth import RELYING_APP_AUDIENCE, JWKSVerifier
from naas_abi_core.services.activity_log.ActivityLogFactory import ActivityLogFactory
from naas_abi_core.services.identity.tests.fake_idp import FakeIdP
from naas_abi_core.services.identity.tests.identity_contract import (
    Pkce,
    identity_service,
)

WS1 = "abi:nexus:organization/org-1/nexus:workspace/ws-1"
CHAT = f"{WS1}/nexus:feature/chat"
AIA = f"{WS1}/module:agent/naas_abi/Aia"
PORTAL_CALLBACK = "https://portal.example/callback"
EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
ID_TOKEN = "urn:ietf:params:oauth:token-type:id_token"


# -- the world: a provider, the portal's client there, its account, the people --------------


@pytest.fixture
def idp():
    with FakeIdP() as provider:
        yield provider


@pytest.fixture
def portal_client(idp):
    """The portal's own client at the provider (as the built-in IdP registers
    one from its configuration, or its admin API)."""
    client_id, secret = idp.add_client(PORTAL_CALLBACK)
    return client_id, secret


@pytest.fixture
def account(team: NexusIam):
    """The portal's IAM service account and its key (abi_sk_)."""
    with as_service_account("engine"):
        record = team.iam.create_service_account("relying-app/portal")
        key = team.iam.create_key(record.id)
    return record, key


@pytest.fixture
def portal(idp, portal_client, account) -> RelyingAppConfig:
    return RelyingAppConfig(
        id="portal",
        name="Client portal",
        provider=idp.provider_name,
        client_id=portal_client[0],
        redirect_uris=(PORTAL_CALLBACK,),
        service_account=account[0].name,
        # The chat of ws-1 with its Aia agent, and nothing else.
        scope=(
            {"actions": ["nexus:UseFeature"], "resources": [CHAT]},
            {"actions": ["module:UseAgent"], "resources": [AIA]},
        ),
    )


@pytest.fixture
def registered(portal, monkeypatch):
    monkeypatch.setattr(settings, "relying_apps", [portal], raising=False)
    return portal


@pytest.fixture
def attempts(monkeypatch):
    """The rate limit's table, in memory: failed exchanges per caller."""
    seen: list[tuple[str, str]] = []

    async def ensure(identifier: str, endpoint: str, limit: int) -> None:
        from fastapi import HTTPException

        if sum(1 for entry in seen if entry == (identifier, endpoint)) >= limit:
            raise HTTPException(status_code=429, detail="Too many attempts.")

    async def record(identifier: str, endpoint: str) -> None:
        seen.append((identifier, endpoint))

    monkeypatch.setattr(token_adapter, "ensure_under_limit", ensure)
    monkeypatch.setattr(token_adapter, "record_attempt", record)
    return seen


class People:
    """The people the provider knows and the rows the sign-in made for them."""

    def __init__(self, idp: FakeIdP, team: NexusIam, sessions) -> None:
        self.idp, self.team, self.sessions = idp, team, sessions

    async def add(self, nexus_id: str, *, status: str = "active", deleted: bool = False):
        user = self.idp.create_user(f"{nexus_id}@example.com")
        async with self.sessions() as db:
            db.add(
                UserModel(
                    id=nexus_id,
                    email=user.email,
                    name=nexus_id.title(),
                    principal_id=self.team.principal(nexus_id),
                    idp_provider=self.idp.provider_name,
                    idp_issuer=self.idp.issuer,
                    idp_subject=user.subject,
                    status=status,
                    deleted_at=datetime(2026, 1, 1) if deleted else None,
                )
            )
            await db.commit()
        return user


@pytest_asyncio.fixture
async def people(idp, team, nexus_db):
    return People(idp, team, nexus_db)


@pytest.fixture
def nexus(team, idp, nexus_db, registered, attempts, monkeypatch, tmp_path):
    """Nexus's API: middleware, token endpoint, gateway and a few routes that
    stand for the rest (the account, a workspace route, the file reads)."""
    identity = identity_service(idp, team.iam)
    previous_iam = credentials.configure_iam(lambda: team.iam)
    previous = runtime.configure(
        RelyingAppService(
            EngineRelyingApps(lambda: team.iam, lambda: identity),
            RelyingAppUsersPostgres(nexus_db),
        )
    )
    gateway_test._client(monkeypatch)  # the gateway's agents, streamed in memory
    log = ActivityLogFactory.ActivityLogServiceSqlite(data_dir=str(tmp_path / "log"))
    app = FastAPI()
    app.state.activity_log_service = log
    app.add_middleware(HttpActivityLogMiddleware)
    # Outside it, as in main.py: the request's caller is set first.
    app.add_middleware(RequestIdentityMiddleware)

    def recorded(actor: str) -> list:
        flush_activity_log(app)
        return log.query(actor)

    app.include_router(token_adapter.router, prefix="/api/iam")
    app.include_router(gateway.router, prefix="/api/v1")
    users = AsyncMock()
    users.get_user_by_id.side_effect = lambda user_id: AuthUserRecord(
        id=user_id,
        email=f"{user_id}@example.com",
        name=user_id.title(),
        created_at=datetime.utcnow(),
    )
    app.dependency_overrides[get_auth_service] = lambda: AuthService(adapter=users)

    def whoami(user=Depends(get_current_user_required)) -> dict:
        context = current_call_context()
        return {
            "id": user.id,
            "scope": list(context.scope) if context.scope is not None else None,
        }

    for path in ("/api/auth/me", "/api/workspaces", "/api/files/", "/api/files/raw/{path:path}"):
        app.add_api_route(path, whoami, methods=["GET"])
    app.add_api_route("/api/files/{path:path}", whoami, methods=["GET", "PUT", "DELETE"])
    app.add_api_route("/api/iam/api-keys", whoami, methods=["GET"])
    try:
        yield TestClient(app), recorded
    finally:
        runtime.configure(previous)
        credentials.configure_iam(previous_iam)
        log.shutdown()


# -- what the portal does ------------------------------------------------------------------


def sign_in_at_the_provider(idp: FakeIdP, client: tuple[str, str], user) -> dict:
    """The portal's own sign-in: authorization code + PKCE at the provider."""
    pkce = Pkce.new()
    url = f"{idp.issuer}/authorize?" + urlencode(
        {
            "response_type": "code",
            "client_id": client[0],
            "redirect_uri": PORTAL_CALLBACK,
            "scope": "openid email",
            "state": pkce.state,
            "nonce": pkce.nonce,
            "code_challenge": pkce.challenge,
            "code_challenge_method": "S256",
        }
    )
    callback = idp.sign_in(url, user)
    query = parse_qs(urlsplit(callback).query)
    assert callback.startswith(PORTAL_CALLBACK) and query["state"] == [pkce.state]
    tokens = httpx.post(
        f"{idp.issuer}/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": PORTAL_CALLBACK,
            "code_verifier": pkce.verifier,
        },
        auth=client,
    )
    assert tokens.status_code == 200, tokens.text
    return tokens.json()


def exchange(client: TestClient, id_token: str, key: str, **fields):
    return client.post(
        "/api/iam/token",
        data={
            "grant_type": EXCHANGE,
            "subject_token": id_token,
            "subject_token_type": ID_TOKEN,
            "client_secret": key,
            **fields,
        },
    )


def chat(client: TestClient, token: str, model: str = "aia", **extra):
    return client.post(
        "/api/v1/chat/completions",
        json={"model": model, "stream": True, "messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": f"Bearer {token}"},
        **extra,
    )


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def signed_in_token(nexus, idp, portal_client, account, people, who="member") -> str:
    client, _ = nexus
    user = await people.add(who)
    tokens = sign_in_at_the_provider(idp, portal_client, user)
    response = exchange(client, tokens["id_token"], account[1].value)
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


# -- the journey ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_portal_signs_a_person_in_and_streams_a_chat_as_them(
    nexus, idp, portal_client, account, people, team
):
    client, recorded = nexus
    gateway_test._grant_every_agent(team, "member")  # Aia and Support
    user = await people.add("member")
    tokens = sign_in_at_the_provider(idp, portal_client, user)

    response = exchange(client, tokens["id_token"], account[1].value, client_id="portal")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "Bearer" and 0 < body["expires_in"] <= 600
    assert body["issued_token_type"] == "urn:ietf:params:oauth:token-type:access_token"
    token = body["access_token"]
    claims = JWKSVerifier(team.iam.jwks, audiences=(RELYING_APP_AUDIENCE,)).verify(token)
    assert (claims.subject, claims.resource, claims.actor) == ("member", "portal", None)
    assert claims.expires_at - claims.issued_at <= 600

    streamed = chat(client, token)
    assert streamed.status_code == 200, streamed.text
    assert gateway_test._streamed_text(streamed.text) == "Hello world"
    # As the person, narrowed to the portal's scope: Support is theirs, not the portal's.
    assert chat(client, token, model="support").status_code in (403, 404)
    me = client.get("/api/v1/models", headers=bearer(token)).json()
    assert [m["id"] for m in me["data"]] == ["aia"]
    # The activity log names the person (the actor) and the app.
    events = [
        e for e in recorded("member") if e.attributes.get("path") == "/api/v1/chat/completions"
    ]
    assert events and all(e.attributes["relying_app"] == "portal" for e in events)
    assert token not in json.dumps([e.attributes for e in events], default=str)
    exchanges = [e for e in recorded("anonymous") if e.attributes.get("path") == "/api/iam/token"]
    flat = json.dumps([e.attributes for e in exchanges], default=str)
    assert tokens["id_token"] not in flat and account[1].value not in flat


@pytest.mark.asyncio
async def test_rights_are_the_persons_within_the_apps_scope(
    nexus, idp, portal_client, account, people, team
):
    client, _ = nexus
    # The viewer may chat in ws-1 (the portal admits them) but has no Aia.
    token = await signed_in_token(nexus, idp, portal_client, account, people, "viewer")
    assert chat(client, token).status_code == 403


@pytest.mark.asyncio
async def test_basic_client_authentication_is_accepted(
    nexus, idp, portal_client, account, people, team
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    user = await people.add("member")
    id_token = sign_in_at_the_provider(idp, portal_client, user)["id_token"]
    basic = base64.b64encode(f"portal:{account[1].value}".encode()).decode()
    response = client.post(
        "/api/iam/token",
        data={"grant_type": EXCHANGE, "subject_token": id_token, "subject_token_type": ID_TOKEN},
        headers={"Authorization": f"Basic {basic}"},
    )
    assert response.status_code == 200, response.text


# -- where the token goes, and where it does not -----------------------------------------


@pytest.mark.asyncio
async def test_the_token_opens_the_gateway_and_the_file_reads_only(
    nexus, idp, portal_client, account, people, team
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    token = await signed_in_token(nexus, idp, portal_client, account, people)
    for path in ("/api/files/", "/api/files/raw/ws-1/report.pdf"):
        found = client.get(path, headers=bearer(token))
        assert found.status_code == 200, (path, found.text)
        assert found.json()["id"] == "member"
        assert found.json()["scope"] is not None  # narrowed to the portal's scope
    for method, path in (
        ("GET", "/api/auth/me"),
        ("GET", "/api/iam/api-keys"),
        ("GET", "/api/workspaces"),
        ("GET", "/api/files/ws-1/report.pdf"),  # content, not a download
        ("PUT", "/api/files/ws-1/report.pdf"),
        ("DELETE", "/api/files/ws-1/report.pdf"),
    ):
        refused = client.request(method, path, headers=bearer(token))
        # A real credential, of a kind the route does not take.
        assert refused.status_code == 403, (method, path, refused.status_code)
        assert refused.json()["detail"] == "A relying-app credential cannot be used here"
    # The token endpoint takes it for nothing either (no grant takes a bearer).
    again = client.post(
        "/api/iam/token",
        data={"grant_type": "client_credentials", "client_secret": token},
    )
    assert again.status_code == 401


@pytest.mark.asyncio
async def test_the_websocket_refuses_the_token(nexus, idp, portal_client, account, people, team):
    from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime as websocket

    token = await signed_in_token(nexus, idp, portal_client, account, people)
    assert await websocket.connect("sid-1", {}, {"token": token}) is False
    assert (
        await websocket.connect("sid-2", {"HTTP_AUTHORIZATION": f"Bearer {token}"}, None) is False
    )


@pytest.mark.asyncio
async def test_a_session_or_a_key_cannot_be_made_into_the_apps_token(nexus, team, account):
    client, _ = nexus
    session = session_token(team.iam, "member")
    # Only an ID token is exchanged, and an engine session is none.
    as_jwt = exchange(
        client, session, account[1].value, subject_token_type="urn:ietf:params:oauth:token-type:jwt"
    )
    assert as_jwt.status_code == 400 and as_jwt.json()["detail"] == "invalid_request"
    as_id_token = exchange(client, session, account[1].value)
    assert as_id_token.status_code == 400 and as_id_token.json()["detail"] == "invalid_grant"
    with as_service_account("api"):
        personal = team.iam.create_key(team.principal("member")).value
    as_key = exchange(
        client,
        personal,
        account[1].value,
        subject_token_type="urn:ietf:params:oauth:token-type:api_key",
    )
    assert as_key.status_code == 400 and as_key.json()["detail"] == "invalid_request"


# -- revocation ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_suspended_person_loses_the_token_and_gets_no_other(
    nexus, idp, portal_client, account, people, team
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    user = await people.add("member")
    id_token = sign_in_at_the_provider(idp, portal_client, user)["id_token"]
    token = exchange(client, id_token, account[1].value).json()["access_token"]
    with as_service_account("engine"):
        team.iam.suspend_principal(team.principal("member"))
    assert chat(client, token).status_code == 401
    refused = exchange(client, id_token, account[1].value)
    assert refused.status_code == 400 and refused.json()["detail"] == "invalid_grant"


@pytest.mark.asyncio
async def test_a_disabled_app_ends_its_tokens(
    nexus, idp, portal_client, account, people, team, portal, monkeypatch
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    token = await signed_in_token(nexus, idp, portal_client, account, people)
    monkeypatch.setattr(
        settings, "relying_apps", [portal.model_copy(update={"enabled": False})], raising=False
    )
    assert chat(client, token).status_code == 401


@pytest.mark.asyncio
async def test_a_changed_scope_ends_the_live_tokens(
    nexus, idp, portal_client, account, people, team, portal, monkeypatch
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    token = await signed_in_token(nexus, idp, portal_client, account, people)
    narrowed = RelyingAppConfig.model_validate(
        {**portal.model_dump(), "scope": [{"actions": ["nexus:UseFeature"], "resources": [CHAT]}]}
    )
    monkeypatch.setattr(settings, "relying_apps", [narrowed], raising=False)
    assert chat(client, token).status_code == 401


# -- an External viewer's turns kept in Nexus (#2050) --------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("may_send", [False, True])
async def test_a_turn_is_recorded_only_where_the_apps_scope_lets_the_person_send(
    may_send, nexus, idp, portal_client, account, people, team, portal, nexus_db, monkeypatch
):
    """The gateway records an External viewer's turn as their Nexus conversation (#2050),
    decided as the token is: the person's rights within the app's scope. An app whose
    scope has no ``nexus:SendMessage`` has its people's turns answered, not recorded."""
    from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.secondary.postgres import (
        ChatSecondaryAdapterPostgres,
    )
    from naas_abi.apps.nexus.apps.api.app.services.openai_gateway import conversations

    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    if may_send:
        scope = [
            *portal.scope,
            {"actions": ["nexus:SendMessage"], "resources": [f"{WS1}/nexus:conversation/*"]},
        ]
        widened = RelyingAppConfig.model_validate({**portal.model_dump(), "scope": scope})
        monkeypatch.setattr(settings, "relying_apps", [widened], raising=False)
    token = await signed_in_token(nexus, idp, portal_client, account, people)

    async def external_viewer(_user: object) -> bool:
        return True  # the person's level (portals_test): here, what the token decides

    recorded: list[bool] = []
    real_record_turn = conversations.record_turn

    async def record_turn(**turn: object) -> bool:
        recorded.append(await real_record_turn(**turn))
        return recorded[-1]

    monkeypatch.setattr(gateway.conversations, "kept_for", external_viewer)
    monkeypatch.setattr(gateway.conversations, "record_turn", record_turn)
    before = conversations.configure(nexus_db)
    try:
        streamed = chat(client, token, params={"workspace_id": "ws-1"})
        answered = client.post(
            "/api/v1/chat/completions?workspace_id=ws-1",
            json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(token),
        )
    finally:
        conversations.configure(before)

    assert streamed.status_code == 200 and answered.status_code == 200, answered.text
    assert gateway_test._streamed_text(streamed.text) == "Hello world"
    assert recorded == [may_send, may_send]
    async with nexus_db() as db:
        kept = await ChatSecondaryAdapterPostgres(db=db).list_conversations_by_workspace(
            "ws-1", "member", 10, 0
        )
    assert len(kept) == (2 if may_send else 0)


# -- the app's client is its own -----------------------------------------------------------


class IgnoresTheClient:
    """An engine that predates ``VerifyTokenRequest.client_id``: the field is
    dropped, and tokens verify for Nexus's own client."""

    def __init__(self, identity) -> None:
        self._identity = identity

    def verify_token(self, token, *, nonce=None, client_id=None):
        return self._identity.verify_token(token, nonce=nonce)

    def __getattr__(self, name):
        return getattr(self._identity, name)


@pytest.mark.asyncio
async def test_an_engine_that_ignores_the_client_still_gives_nexus_tokens_nothing(
    nexus, idp, portal_client, account, people, team, nexus_db
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    old = IgnoresTheClient(identity_service(idp, team.iam))
    runtime.configure(
        RelyingAppService(
            EngineRelyingApps(lambda: team.iam, lambda: old),
            RelyingAppUsersPostgres(nexus_db),
        )
    )
    user = await people.add("member")
    portal_id = portal_client[0]
    for id_token in (
        # Nexus's own ID token (an id_token_hint at sign-out): the old engine says yes.
        idp.issue_id_token(user.subject),
        # Both clients, issued to Nexus's: yes again for the old engine.
        idp.issue_id_token(user.subject, audience=[idp.client_id, portal_id], azp=idp.client_id),
        # The portal's own: the old engine refuses it (for Nexus's client).
        sign_in_at_the_provider(idp, portal_client, user)["id_token"],
    ):
        response = exchange(client, id_token, account[1].value)
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == "invalid_grant"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["nexus_client", "unknown_provider"])
async def test_an_app_on_nexuss_client_or_no_provider_gets_nothing(
    nexus, idp, portal_client, account, people, team, portal, monkeypatch, change
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    user = await people.add("member")
    id_token = idp.issue_id_token(user.subject)  # Nexus's client's
    update = {"client_id": idp.client_id} if change == "nexus_client" else {"provider": "nope"}
    monkeypatch.setattr(settings, "relying_apps", [portal.model_copy(update=update)], raising=False)
    response = exchange(client, id_token, account[1].value)
    assert response.status_code == 401 and response.json()["detail"] == "invalid_client"


# -- who gets nothing ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "who, row",
    [
        ("unknown", None),
        ("invited", {"status": "invited"}),
        ("deleted", {"deleted": True}),
    ],
)
async def test_a_person_without_a_live_account_gets_nothing(
    nexus, idp, portal_client, account, people, team, who, row
):
    client, _ = nexus
    if row is None:
        user = idp.create_user("nobody@example.com")  # never signed in to Nexus
    else:
        team.grant(who, "member", team.workspace("org-1", "ws-1"))
        user = await people.add(who, **row)
    id_token = sign_in_at_the_provider(idp, portal_client, user)["id_token"]
    response = exchange(client, id_token, account[1].value)
    assert response.status_code == 400 and response.json()["detail"] == "invalid_grant"


@pytest.mark.asyncio
async def test_a_person_allowed_nothing_the_app_reaches_gets_nothing(
    nexus, idp, portal_client, account, people
):
    client, _ = nexus
    user = await people.add("stranger")
    id_token = sign_in_at_the_provider(idp, portal_client, user)["id_token"]
    response = exchange(client, id_token, account[1].value)
    assert response.status_code == 400 and response.json()["detail"] == "invalid_grant"


@pytest.mark.asyncio
async def test_a_token_the_provider_gave_another_client_gets_nothing(
    nexus, idp, account, people, team
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    user = await people.add("member")
    # Nexus's own client's ID token (or any other app's): not the portal's.
    for audience in (idp.client_id, "someone-else"):
        response = exchange(
            client, idp.issue_id_token(user.subject, audience=audience), account[1].value
        )
        assert response.status_code == 400 and response.json()["detail"] == "invalid_grant"
    expired = idp.issue_id_token(user.subject, audience="x", issued_at=0)
    assert exchange(client, expired, account[1].value).status_code == 400


@pytest.mark.asyncio
async def test_the_app_must_be_registered_and_hold_its_own_key(
    nexus, idp, portal_client, account, people, team
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    user = await people.add("member")
    id_token = sign_in_at_the_provider(idp, portal_client, user)["id_token"]
    with as_service_account("engine"):
        other = team.iam.create_service_account("ci/other")
        other_key = team.iam.create_key(other.id).value
    with as_service_account("api"):
        personal = team.iam.create_key(team.principal("member")).value
    cases = [
        {"client_secret": other_key},  # a key, but no app's
        {"client_secret": personal},  # a person's key
        {"client_secret": "abi_sk_aaaaaaaaaaaaaaaa_x"},  # no key at all
        {"client_secret": account[1].value, "client_id": "unregistered"},
    ]
    for fields in cases:
        response = exchange(client, id_token, **{"key": fields.pop("client_secret")}, **fields)
        assert response.status_code == 401, fields
        assert response.json()["detail"] == "invalid_client"
    with as_service_account("engine"):
        team.iam.revoke_key(account[0].id, account[1].record.key_id)
    revoked = exchange(client, id_token, account[1].value)
    assert revoked.status_code == 401 and revoked.json()["detail"] == "invalid_client"


@pytest.mark.asyncio
async def test_a_bad_request_is_refused_before_anything_is_checked(nexus, account):
    client, _ = nexus
    missing = client.post(
        "/api/iam/token",
        data={"grant_type": EXCHANGE, "subject_token_type": ID_TOKEN, "client_secret": "x"},
    )
    assert missing.status_code == 400 and missing.json()["detail"] == "invalid_request"
    access = exchange(
        client,
        "x",
        account[1].value,
        subject_token_type="urn:ietf:params:oauth:token-type:access_token",
    )
    assert access.status_code == 400 and access.json()["detail"] == "invalid_request"


@pytest.mark.asyncio
async def test_one_persons_refusals_never_lock_the_portals_other_people_out(
    nexus, idp, portal_client, account, people, attempts, team
):
    """Every exchange of a portal comes from its server: refused grants count per
    person once the app is authenticated, never against the address."""
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    member = await people.add("member")
    stranger = await people.add("stranger")  # allowed nothing the portal reaches
    member_token = sign_in_at_the_provider(idp, portal_client, member)["id_token"]
    stranger_token = sign_in_at_the_provider(idp, portal_client, stranger)["id_token"]
    assert exchange(client, member_token, account[1].value).status_code == 200
    assert attempts == []
    for _ in range(settings.rate_limit_ip_attempts):
        refused = exchange(client, stranger_token, account[1].value)
        assert refused.status_code in (400, 429)
    # The stranger is limited...
    assert exchange(client, stranger_token, account[1].value).status_code == 429
    # ...and nobody else: not the member, not the address.
    assert exchange(client, member_token, account[1].value).status_code == 200
    assert not any(endpoint == "iam_token" for _, endpoint in attempts)
    person_keys = {key for key, endpoint in attempts if endpoint == "iam_token_grant"}
    assert len(person_keys) == 1
    (key,) = person_keys
    assert key.startswith("relying-app:portal:") and stranger.subject not in key


@pytest.mark.asyncio
async def test_tokens_nobody_verifies_count_per_app_with_a_higher_limit(
    nexus, idp, portal_client, account, people, attempts, team, monkeypatch
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    member = await people.add("member")
    member_token = sign_in_at_the_provider(idp, portal_client, member)["id_token"]
    monkeypatch.setattr(settings, "rate_limit_ip_attempts", 2)
    app_limit = 2 * token_adapter.APP_GRANTS_FACTOR
    for _ in range(app_limit):
        assert exchange(client, "not-a-token", account[1].value).status_code == 400
    assert {key for key, _ in attempts} == {"relying-app:portal"}
    # Over the app's own limit, the app waits; the address was never counted.
    assert exchange(client, member_token, account[1].value).status_code == 429


@pytest.mark.asyncio
async def test_an_unauthenticated_flood_is_still_limited_per_address(
    nexus, idp, portal_client, account, people, attempts, team
):
    client, _ = nexus
    gateway_test._grant_every_agent(team, "member")
    member = await people.add("member")
    member_token = sign_in_at_the_provider(idp, portal_client, member)["id_token"]
    for _ in range(settings.rate_limit_ip_attempts // 2):
        assert exchange(client, member_token, "abi_sk_aaaaaaaaaaaaaaaa_x").status_code == 401
        missing = client.post(
            "/api/iam/token",
            data={"grant_type": EXCHANGE, "subject_token_type": ID_TOKEN, "client_secret": "x"},
        )
        assert missing.status_code == 400
    # Over the address's limit, even the right key waits.
    assert exchange(client, member_token, account[1].value).status_code == 429
