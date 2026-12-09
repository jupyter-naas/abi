from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime


class _SessionContext:
    def __init__(self, session: dict):
        self._session = session

    async def __aenter__(self) -> dict:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


@pytest.fixture
def socket(monkeypatch):
    """A connected client per user: sessions by sid, rooms and emits recorded."""
    sessions: dict[str, dict] = {}
    monkeypatch.setattr(runtime.sio, "session", lambda sid: _SessionContext(sessions[sid]))
    # The server's room calls are coroutines: a call left unawaited never joins.
    enter_room = AsyncMock()
    leave_room = AsyncMock()
    emit = AsyncMock()
    monkeypatch.setattr(runtime.sio, "enter_room", enter_room)
    monkeypatch.setattr(runtime.sio, "leave_room", leave_room)
    monkeypatch.setattr(runtime.sio, "emit", emit)
    runtime.workspace_presence.clear()
    runtime.user_workspaces.clear()
    monkeypatch.setattr(runtime, "_connected", {})

    def connect(user_id: str, credential: tuple[str, str] = ("cookie", "secret")) -> str:
        sid = f"sid-{user_id}"
        sessions[sid] = {
            "user_id": user_id,
            "credential": credential,
            "workspaces": set(),
            "broadcast": set(),
            "admin_events": False,
        }
        runtime._connected[sid] = user_id
        return sid

    return type(
        "Socket",
        (),
        {
            "sessions": sessions,
            "enter_room": enter_room,
            "leave_room": leave_room,
            "emit": emit,
            "connect": staticmethod(connect),
        },
    )


@pytest.mark.asyncio
async def test_join_workspace_denies_a_stranger(team: NexusIam, socket) -> None:
    sid = socket.connect("stranger")

    result = await runtime.join_workspace(sid, {"workspace_id": "ws-1"})

    assert result == {"error": "workspace access denied"}
    assert socket.sessions[sid]["workspaces"] == set()
    assert runtime.workspace_presence.get("ws-1") is None
    socket.enter_room.assert_not_called()
    socket.emit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("user", ["viewer", "member", "admin", "owner"])
async def test_join_workspace_allows_every_role(team: NexusIam, socket, user: str) -> None:
    sid = socket.connect(user)

    result = await runtime.join_workspace(sid, {"workspace_id": "ws-1"})

    assert result["workspace_id"] == "ws-1"
    assert user in result["users"]
    assert socket.sessions[sid]["workspaces"] == {"ws-1"}
    assert runtime.workspace_presence["ws-1"] == {user}
    assert runtime.user_workspaces[user] == {"ws-1"}
    socket.enter_room.assert_awaited_once_with(sid, "workspace:ws-1")
    socket.emit.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_member_may_broadcast_in_a_joined_workspace(team: NexusIam, socket) -> None:
    sid = socket.connect("member")
    await runtime.join_workspace(sid, {"workspace_id": "ws-1"})
    socket.emit.reset_mock()
    data = {"workspace_id": "ws-1", "conversation_id": "conv-1", "message": "hi"}

    assert await runtime.typing_start(sid, data) is None
    assert await runtime.typing_stop(sid, data) is None
    assert await runtime.message_created(sid, data) is None
    assert await runtime.cursor_position(sid, {**data, "document_id": "d", "position": 3}) is None

    assert socket.emit.await_count == 4


@pytest.mark.asyncio
async def test_a_viewer_follows_a_workspace_but_sends_nothing_into_it(
    team: NexusIam, socket
) -> None:
    sid = socket.connect("viewer")
    await runtime.join_workspace(sid, {"workspace_id": "ws-1"})
    socket.emit.reset_mock()
    data = {"workspace_id": "ws-1", "conversation_id": "conv-1", "message": "hi"}

    results = [
        await runtime.typing_start(sid, data),
        await runtime.typing_stop(sid, data),
        await runtime.message_created(sid, data),
        await runtime.cursor_position(sid, {**data, "document_id": "d", "position": 3}),
    ]

    assert results == [{"error": "broadcast not allowed"}] * 4
    socket.emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_typing_start_rejects_unjoined_workspace(team: NexusIam, socket) -> None:
    sid = socket.connect("member")

    result = await runtime.typing_start(
        sid,
        {"workspace_id": "ws-1", "conversation_id": "conv-1"},
    )

    assert result == {"error": "workspace not joined"}
    socket.emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_leaving_a_workspace_drops_the_right_to_send_there(team: NexusIam, socket) -> None:
    sid = socket.connect("member")
    await runtime.join_workspace(sid, {"workspace_id": "ws-1"})

    await runtime.leave_workspace(sid, {"workspace_id": "ws-1"})

    assert socket.sessions[sid]["broadcast"] == set()
    socket.leave_room.assert_awaited_once_with(sid, "workspace:ws-1")


@pytest.mark.asyncio
async def test_the_admin_events_room_is_the_platform_administrators(team: NexusIam, socket) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.websocket.admin_events import (
        ADMIN_EVENTS_ROOM,
    )

    team.platform_admin("root")
    refused = {}
    for user in ("owner", "admin", "viewer", "stranger"):
        refused[user] = await runtime.join_admin_events(socket.connect(user))
    socket.enter_room.assert_not_called()
    assert all(r == {"error": "superadmin required"} for r in refused.values())

    sid = socket.connect("root")
    joined = await runtime.join_admin_events(sid)

    assert joined == {"status": "joined", "room": ADMIN_EVENTS_ROOM}
    socket.enter_room.assert_awaited_once_with(sid, ADMIN_EVENTS_ROOM)


@pytest.mark.asyncio
async def test_the_admin_events_room_follows_the_role_held_now(team: NexusIam, socket) -> None:
    sid = socket.connect("member")
    assert await runtime.join_admin_events(sid) == {"error": "superadmin required"}

    team.platform_admin("member")

    assert (await runtime.join_admin_events(sid))["status"] == "joined"


@pytest.mark.asyncio
async def test_connect_refuses_a_link_and_a_scoped_token(monkeypatch) -> None:
    """A link sits in a page URL: it must not open the socket. (Every other kind
    of credential is checked in ``auth/credential_boundaries_test.py``.)"""
    from naas_abi.apps.nexus.apps.api.app.services.apps.app_html_access import (
        mint_app_html_access_token,
    )
    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
    from naas_abi_core.services.iam.IAMService import IAMService

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    monkeypatch.setattr(credentials, "IAM", lambda: iam)

    token, _ = mint_app_html_access_token(user_id="user-1")

    assert await runtime.connect("sid-1", {}, {"token": token}) is False


async def _real_server(monkeypatch, user_id: str):
    """A real Socket.IO server with one connected socket, as runtime's ``sio``:
    its rooms are the manager's, not a mock's."""
    import socketio

    server = socketio.AsyncServer(async_mode="asgi")
    sid = await server.manager.connect(f"eio-{user_id}", "/")
    sessions = {sid: {"user_id": user_id, "workspaces": set(), "broadcast": set()}}
    monkeypatch.setattr(server, "session", lambda s: _SessionContext(sessions[s]))
    monkeypatch.setattr(runtime, "sio", server)
    runtime.workspace_presence.clear()
    runtime.user_workspaces.clear()
    return server, sid


@pytest.mark.asyncio
async def test_a_joined_socket_is_in_its_workspace_room(team: NexusIam, monkeypatch) -> None:
    """Joining puts the socket in ``workspace:<id>``, so what is broadcast there
    reaches it; leaving takes it out."""
    server, sid = await _real_server(monkeypatch, "member")

    await runtime.join_workspace(sid, {"workspace_id": "ws-1"})
    assert "workspace:ws-1" in server.rooms(sid)

    await runtime.leave_workspace(sid, {"workspace_id": "ws-1"})
    assert "workspace:ws-1" not in server.rooms(sid)


@pytest.mark.asyncio
async def test_a_platform_administrator_is_in_the_admin_events_room(
    team: NexusIam, monkeypatch
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.websocket.admin_events import (
        ADMIN_EVENTS_ROOM,
    )

    team.platform_admin("root")
    server, sid = await _real_server(monkeypatch, "root")

    await runtime.join_admin_events(sid)
    assert ADMIN_EVENTS_ROOM in server.rooms(sid)

    await runtime.leave_admin_events(sid)
    assert ADMIN_EVENTS_ROOM not in server.rooms(sid)


# -- #904 C9: Socket.IO keeps packets out of the log ---------------------------------------------


def test_socketio_does_not_log_packets_at_info() -> None:
    """Engine.IO and Socket.IO log every packet's content at INFO (CONNECT's
    ``auth`` with its token included): both stay at WARNING or above."""
    import logging

    assert runtime.sio.logger.getEffectiveLevel() >= logging.WARNING
    assert runtime.sio.eio.logger.getEffectiveLevel() >= logging.WARNING


@pytest.mark.asyncio
async def test_a_connect_packet_with_a_token_logs_no_token(monkeypatch, caplog) -> None:
    import logging

    from engineio import packet as eio_packet
    from engineio.async_socket import AsyncSocket

    secret = "tok-0123456789-secret"
    monkeypatch.setattr(runtime.sio.eio, "_trigger_event", AsyncMock())
    caplog.set_level(logging.DEBUG)

    socket = AsyncSocket(runtime.sio.eio, "eio-sid-1")
    await socket.receive(eio_packet.Packet(eio_packet.MESSAGE, data=f'0{{"token":"{secret}"}}'))

    assert secret not in caplog.text


# -- #904 C8: private events, and sockets that outlive their rights ------------------------------


@pytest.mark.asyncio
async def test_a_connected_socket_is_in_its_users_own_room(monkeypatch) -> None:
    """What is the user's alone (their ingestion jobs) goes to ``user:<id>``,
    which their sockets enter when they connect, and nobody else's."""
    import socketio

    server = socketio.AsyncServer(async_mode="asgi")
    monkeypatch.setattr(runtime, "sio", server)
    monkeypatch.setattr(runtime, "_connected", {})
    sessions: dict[str, dict] = {}
    monkeypatch.setattr(server, "session", lambda s: _SessionContext(sessions.setdefault(s, {})))
    sid = await server.manager.connect("eio-member", "/")

    assert await runtime._accept(sid, "member", ("cookie", "secret")) is True

    assert runtime.user_room("member") in server.rooms(sid)
    assert runtime.user_room("other") not in server.rooms(sid)


@pytest.mark.asyncio
async def test_a_socket_whose_session_ended_is_disconnected(team: NexusIam, socket, monkeypatch):
    """Logout, suspension or a revoked session: the next check disconnects the
    socket, whatever rooms it is in."""
    disconnect = AsyncMock()
    monkeypatch.setattr(runtime.sio, "disconnect", disconnect)
    live: dict[str, str | None] = {"secret-member": "member", "secret-admin": "admin"}

    async def session_user(secret: str) -> str | None:
        return live.get(secret)

    monkeypatch.setattr(runtime, "_session_user", session_user)
    member = socket.connect("member", ("cookie", "secret-member"))
    admin = socket.connect("admin", ("cookie", "secret-admin"))
    await runtime.join_workspace(member, {"workspace_id": "ws-1"})

    live["secret-member"] = None  # the member signed out
    await runtime.revalidate_sockets()

    disconnect.assert_awaited_once_with(member)
    assert admin in runtime._connected


@pytest.mark.asyncio
async def test_a_bearer_socket_is_disconnected_once_its_token_is_refused(
    team: NexusIam, socket, monkeypatch
) -> None:
    disconnect = AsyncMock()
    monkeypatch.setattr(runtime.sio, "disconnect", disconnect)
    monkeypatch.setattr(runtime, "bearer_credential", AsyncMock(return_value=None))
    sid = socket.connect("member", ("bearer", "expired-token"))

    await runtime.revalidate_sockets()

    disconnect.assert_awaited_once_with(sid)


@pytest.mark.asyncio
async def test_a_socket_leaves_a_workspace_its_user_lost(team: NexusIam, socket, monkeypatch):
    """Removed from a workspace (or suspended there): the socket leaves its room
    at the next check, and may no longer send into it."""
    monkeypatch.setattr(runtime, "_session_user", AsyncMock(return_value="member"))
    sid = socket.connect("member", ("cookie", "secret-member"))
    await runtime.join_workspace(sid, {"workspace_id": "ws-1"})
    assert socket.sessions[sid]["broadcast"] == {"ws-1"}

    team.deny("member", ["nexus:*"], ["*"], team.workspace("org-1", "ws-1"))
    await runtime.revalidate_sockets()

    socket.leave_room.assert_awaited_with(sid, "workspace:ws-1")
    assert socket.sessions[sid]["workspaces"] == set()
    assert socket.sessions[sid]["broadcast"] == set()
    assert "member" not in runtime.workspace_presence.get("ws-1", set())
    data = {"workspace_id": "ws-1", "conversation_id": "conv-1"}
    assert await runtime.typing_start(sid, data) == {"error": "workspace not joined"}


@pytest.mark.asyncio
async def test_a_socket_leaves_the_admin_room_when_the_role_is_taken_away(
    team: NexusIam, socket, monkeypatch
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.websocket.admin_events import (
        ADMIN_EVENTS_ROOM,
    )

    monkeypatch.setattr(runtime, "_session_user", AsyncMock(return_value="root"))
    team.platform_admin("root")
    sid = socket.connect("root", ("cookie", "secret-root"))
    assert (await runtime.join_admin_events(sid))["status"] == "joined"

    from naas_abi.apps.nexus.apps.api.app.services.iam.names import PLATFORM

    team.deny("root", ["nexus:ManageSystem"], ["*"], PLATFORM)
    await runtime.revalidate_sockets()

    socket.leave_room.assert_awaited_with(sid, ADMIN_EVENTS_ROOM)
    assert socket.sessions[sid]["admin_events"] is False


@pytest.mark.asyncio
async def test_a_failed_check_keeps_the_socket_until_the_next_one(
    team: NexusIam, socket, monkeypatch
) -> None:
    """A lookup that fails (the database away) is no answer: the socket stays,
    and the next check decides."""
    disconnect = AsyncMock()
    monkeypatch.setattr(runtime.sio, "disconnect", disconnect)
    monkeypatch.setattr(runtime, "_session_user", AsyncMock(side_effect=OSError("db down")))
    socket.connect("member", ("cookie", "secret-member"))

    await runtime.revalidate_sockets()

    disconnect.assert_not_awaited()


# -- review round 1: "cannot check now" is not "ended" ---------------------------------------------


@pytest.fixture
def sessions_of(monkeypatch):
    """The session store as the socket check reads it: secret -> "live", "ended"
    or "unavailable" (its provider away during a due refresh)."""
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime as oidc_runtime
    from naas_abi.apps.nexus.apps.api.app.services.oidc.service import SessionUnverifiable

    states: dict[str, str] = {}

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Service:
        async def resolve(self, secret, *, strict=False):
            state = states.get(secret, "ended")
            if state == "unavailable":
                if strict:
                    raise SessionUnverifiable("the provider is away")
                return None
            if state == "ended":
                return None
            return SimpleNamespace(id=f"s-{secret}", user_id=secret.removeprefix("secret-"))

    monkeypatch.setattr(database, "AsyncSessionLocal", Db)
    monkeypatch.setattr(oidc_runtime, "RUNTIME", SimpleNamespace(service=lambda db: Service()))
    monkeypatch.setattr(runtime.view_as_runtime, "is_viewing", AsyncMock(return_value=False))
    return states


@pytest.mark.asyncio
async def test_a_session_its_provider_cannot_refresh_now_keeps_its_socket(
    team: NexusIam, socket, sessions_of, monkeypatch
) -> None:
    """The identity provider restarting while a session's refresh is due: the
    socket stays, and the next check decides. A session that ended is still cut."""

    async def gone(sid):  # as the server's disconnect handler does
        runtime._connected.pop(sid, None)

    disconnect = AsyncMock(side_effect=gone)
    monkeypatch.setattr(runtime.sio, "disconnect", disconnect)
    away = socket.connect("member", ("cookie", "secret-member"))
    ended = socket.connect("admin", ("cookie", "secret-admin"))
    sessions_of["secret-member"] = "unavailable"
    sessions_of["secret-admin"] = "ended"

    await runtime.revalidate_sockets()

    disconnect.assert_awaited_once_with(ended)
    assert away in runtime._connected

    sessions_of["secret-member"] = "live"
    await runtime.revalidate_sockets()
    assert disconnect.await_count == 1


@pytest.mark.asyncio
async def test_a_bearer_check_that_errors_keeps_the_socket(team: NexusIam, socket, monkeypatch):
    """A token that cannot be checked now (IAM away) is not a refused one."""
    disconnect = AsyncMock()
    monkeypatch.setattr(runtime.sio, "disconnect", disconnect)
    calls: list[dict] = []

    async def bearer_credential(token, **kwargs):
        calls.append(kwargs)
        if kwargs.get("strict"):
            raise OSError("IAM away")
        return None

    monkeypatch.setattr(runtime, "bearer_credential", bearer_credential)
    socket.connect("member", ("bearer", "a-token"))

    await runtime.revalidate_sockets()

    disconnect.assert_not_awaited()
    assert calls == [{"strict": True}]


# -- the Origin check is never off (#904 review, from the #914 security note) ------
#
# engineio checks a browser's Origin only when ``cors_allowed_origins != []``: an
# empty list turns the check off. A deployed Nexus whose ``api.cors_origins``
# holds no https origin leaves ``trusted_cors_origins`` empty.


def _deployed(monkeypatch, frontend_url: str, origins: list[str]) -> FastAPI:
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "frontend_url", frontend_url)
    monkeypatch.setattr(
        runtime.sio.eio, "cors_allowed_origins", runtime.sio.eio.cors_allowed_origins
    )
    app = FastAPI()
    app.state.abi_cors_origins = origins
    return runtime.init_websocket(app)


async def _handshake(app: FastAPI, origin: str) -> int:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://nexus.example.com") as http:
        r = await http.get("/ws/socket.io/?EIO=4&transport=polling", headers={"Origin": origin})
    return r.status_code


def test_the_server_starts_with_the_origin_check_on() -> None:
    assert runtime.sio.eio.cors_allowed_origins != []


@pytest.mark.asyncio
async def test_no_trusted_origin_falls_back_to_the_https_web_app(monkeypatch) -> None:
    app = _deployed(monkeypatch, "https://nexus.example.com", ["http://nexus.example.com"])

    assert runtime.sio.eio.cors_allowed_origins == ["https://nexus.example.com"]
    assert await _handshake(app, "https://evil.example") == 400
    assert await _handshake(app, "https://nexus.example.com") == 200


@pytest.mark.asyncio
async def test_no_trusted_origin_and_no_https_web_app_refuses_every_origin(
    monkeypatch,
) -> None:
    app = _deployed(monkeypatch, "http://nexus.example.com", ["http://nexus.example.com"])

    assert runtime.sio.eio.cors_allowed_origins != []
    assert await _handshake(app, "https://evil.example") == 400
    assert await _handshake(app, "http://nexus.example.com") == 400
