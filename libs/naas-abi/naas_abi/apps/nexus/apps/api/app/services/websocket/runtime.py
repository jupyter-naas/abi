"""
Real-time WebSocket service for NEXUS.

Handles:
- User presence tracking
- Live conversation updates
- Collaborative editing signals
- Notification delivery
"""

import asyncio
import logging
from datetime import datetime
from typing import Any

import socketio
from fastapi import FastAPI, HTTPException
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import (
    SESSION,
    bearer_credential,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.view_as import runtime as view_as_runtime

logger = logging.getLogger(__name__)


def _refuse_every_origin(origin: str | None, environ: Any = None) -> bool:
    """A browser's Origin the socket server takes when no origin is trusted: none.
    engineio checks the Origin only while ``cors_allowed_origins`` is not ``[]``
    (an empty list turns the check off), so the list is never empty."""
    return False


def socket_origins(trusted: list[str], frontend_url: str | None) -> Any:
    """The ``cors_allowed_origins`` of the socket server: the trusted origins;
    none left (a deployed Nexus keeps https ones only), the web app's own https
    origin; else ``_refuse_every_origin``. Never ``[]``."""
    if trusted:
        return trusted
    web_app = (frontend_url or "").rstrip("/")
    if web_app.lower().startswith("https://"):
        return [web_app]
    return _refuse_every_origin


# Create Socket.IO server with proper CORS (align with API CORS settings), the
# Origin check on until ``init_websocket`` sets the trusted origins.
# No packet logging (#904, C9): at INFO, Socket.IO and Engine.IO log every
# packet's content, the CONNECT ``auth`` (a bearer token) and the admin relay
# included. Their loggers stay at ERROR.
sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins=_refuse_every_origin,
    logger=False,
    engineio_logger=False,
    allow_upgrades=True,
)

# In-memory presence tracking
# workspace_id -> set of user_ids
workspace_presence: dict[str, set[str]] = {}

# user_id -> set of workspace_ids they're viewing
user_workspaces: dict[str, set[str]] = {}

# The sockets of this process: sid -> user_id. Checked again every
# REVALIDATE_SECONDS (``revalidate_sockets``).
_connected: dict[str, str] = {}

# How often a connected socket's credential, rooms and rights are checked again
# (#904, C8): a session that ended (logout, suspension, revocation) is
# disconnected, a workspace its user lost is left, within this bound.
REVALIDATE_SECONDS = 30.0

# A socket's credential, kept to check it again: ("cookie", session secret) or
# ("bearer", session token).
Credential = tuple[str, str]


def user_room(user_id: str) -> str:
    """The room of one user's sockets: what is theirs alone (their ingestion
    jobs) is emitted there, never to a workspace room."""
    return f"user:{user_id}"


def _workspace_in_session(session: dict, workspace_id: str) -> bool:
    workspaces = session.get("workspaces")
    if not isinstance(workspaces, set):
        return False
    return workspace_id in workspaces


def _may_broadcast(session: dict, workspace_id: str) -> bool:
    """Decided by IAM when the user joined the room (``Broadcast``): a viewer
    follows a workspace but sends nothing into it."""
    allowed = session.get("broadcast")
    return isinstance(allowed, set) and workspace_id in allowed


@sio.event
async def connect(sid, environ, auth):
    """Handle client connection."""
    logger.info(f"[WS] Connection attempt sid={sid}")

    # Accept Bearer token via Socket.IO auth payload or Authorization header
    token: str | None = None
    if isinstance(auth, dict):
        token = auth.get("token") or auth.get("authorization") or auth.get("Authorization")
        if token and token.lower().startswith("bearer "):
            token = token.split(" ", 1)[1].strip()

    if not token:
        header_auth = environ.get("HTTP_AUTHORIZATION")
        if header_auth and header_auth.lower().startswith("bearer "):
            token = header_auth.split(" ", 1)[1].strip()

    if not token:
        # A sign-in through an identity provider: its session cookie.
        secret = _handshake_secret(environ)
        cookie_user = await _cookie_session_user(environ)
        if secret is None or cookie_user is None:
            logger.warning("[WS] Missing token; rejecting connection")
            return False
        return await _accept(sid, cookie_user, ("cookie", secret))

    # The socket takes a session and nothing else: not an API key, not a coding
    # agent's key, not a link (app, preview, remote app grant), not an agent's
    # delegation. A session token that is expired, revoked, or of a suspended
    # user is no credential at all.
    credential = await bearer_credential(token)
    if credential is None:
        logger.warning("[WS] Invalid token; rejecting connection")
        return False
    if credential.kind != SESSION:
        logger.warning(f"[WS] A {credential.kind} credential is no session; rejecting connection")
        return False

    return await _accept(sid, credential.user_id, ("bearer", token))


async def _session_user(secret: str) -> str | None:
    """The user of a live session cookie, None when it names none (unknown,
    ended, expired, suspended) or the session views as someone. Raises when it
    cannot be told now: the lookup fails, or a due refresh finds its provider
    away (``SessionUnverifiable``)."""
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime as oidc_runtime

    async with database.AsyncSessionLocal() as db:
        session = await oidc_runtime.RUNTIME.service(db).resolve(secret, strict=True)
    if session is None:
        return None
    if await view_as_runtime.is_viewing(session.id):
        # A view (services/view_as) opens no socket: no presence, no room for
        # the person.
        logger.warning("[WS] The session is viewing as someone; no socket")
        return None
    return session.user_id


def _handshake_secret(environ: dict[str, Any]) -> str | None:
    """The session secret of the handshake's cookie."""
    from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime as oidc_runtime
    from starlette.datastructures import Headers

    return oidc_runtime.session_secret(Headers({"cookie": environ.get("HTTP_COOKIE", "")}))


async def _cookie_session_user(environ: dict[str, Any]) -> str | None:
    """The user of the handshake's session cookie, if it names a live session."""
    secret = _handshake_secret(environ)
    if secret is None:
        return None
    try:
        return await _session_user(secret)
    except Exception:  # noqa: BLE001 - fail closed
        logger.exception("[WS] session lookup failed")
        return None


async def _holder(credential: Credential) -> str | None:
    """Whose the credential a socket connected with is now: None once it is no
    live session. Raises when a session lookup fails."""
    kind, value = credential
    if kind == "cookie":
        return await _session_user(value)
    # Refused (expired, revoked, suspended): None. Not checkable now: raises.
    # The engine's session token expires within minutes and cannot be swapped on
    # an open socket: a bearer client reconnects with a fresh one.
    found = await bearer_credential(value, strict=True)
    if found is None or found.kind != SESSION:
        return None
    return found.user_id


async def _accept(sid: str, user_id: str, credential: Credential) -> bool:
    logger.info(f"[WS] Client connected sid={sid} user={user_id}")

    # Store user_id with session, and the credential to check it again.
    async with sio.session(sid) as session:
        session["user_id"] = user_id
        session["credential"] = credential
        session["workspaces"] = set()
        session["broadcast"] = set()
        session["admin_events"] = False

    # What is the user's alone reaches every socket of theirs, and no one else's.
    await sio.enter_room(sid, user_room(user_id))
    _connected[sid] = user_id
    return True


@sio.event
async def disconnect(sid):
    """Handle client disconnection."""
    _connected.pop(sid, None)
    async with sio.session(sid) as session:
        user_id = session.get("user_id")
        workspaces = session.get("workspaces", set())

    if not user_id:
        return

    # Remove from all workspaces
    for workspace_id in workspaces:
        if workspace_id in workspace_presence:
            workspace_presence[workspace_id].discard(user_id)

            # Notify others in workspace
            await sio.emit(
                "user_left",
                {"user_id": user_id, "workspace_id": workspace_id},
                room=f"workspace:{workspace_id}",
                skip_sid=sid,
            )

    # Clean up user tracking
    if user_id in user_workspaces:
        del user_workspaces[user_id]

    logger.info(f"[WS] Disconnected sid={sid} user={user_id}")


@sio.event
async def join_workspace(sid, data):
    """User joins a workspace room."""
    workspace_id = data.get("workspace_id")

    if not workspace_id:
        return {"error": "workspace_id required"}

    async with sio.session(sid) as session:
        user_id = session.get("user_id")
        if not user_id:
            return {"error": "unauthorized"}

    try:
        await authz.require("GetPresence", user=user_id, workspace=workspace_id)
    except HTTPException:
        logger.warning(
            "[WS] Workspace join denied sid=%s user=%s workspace=%s",
            sid,
            user_id,
            workspace_id,
        )
        return {"error": "workspace access denied"}

    can_broadcast = await authz.allowed("Broadcast", user=user_id, workspace=workspace_id)

    async with sio.session(sid) as session:
        workspaces = session.get("workspaces")
        if not isinstance(workspaces, set):
            workspaces = set()
            session["workspaces"] = workspaces
        workspaces.add(workspace_id)
        broadcast = session.get("broadcast")
        if not isinstance(broadcast, set):
            broadcast = set()
            session["broadcast"] = broadcast
        if can_broadcast:
            broadcast.add(workspace_id)
        else:
            broadcast.discard(workspace_id)

    # Join Socket.IO room
    await sio.enter_room(sid, f"workspace:{workspace_id}")

    # Track presence
    if workspace_id not in workspace_presence:
        workspace_presence[workspace_id] = set()
    workspace_presence[workspace_id].add(user_id)

    if user_id not in user_workspaces:
        user_workspaces[user_id] = set()
    user_workspaces[user_id].add(workspace_id)

    # Notify others
    await sio.emit(
        "user_joined",
        {
            "user_id": user_id,
            "workspace_id": workspace_id,
            "timestamp": datetime.now(UTC).isoformat(),
        },
        room=f"workspace:{workspace_id}",
        skip_sid=sid,
    )

    # Return current presence list
    return {"workspace_id": workspace_id, "users": list(workspace_presence[workspace_id])}


@sio.event
async def leave_workspace(sid, data):
    """User leaves a workspace room."""
    workspace_id = data.get("workspace_id")

    if not workspace_id:
        return {"error": "workspace_id required"}

    async with sio.session(sid) as session:
        user_id = session.get("user_id")

    await _drop_workspace(sid, user_id, workspace_id)
    return {"status": "left", "workspace_id": workspace_id}


async def _drop_workspace(sid: str, user_id: str | None, workspace_id: str) -> None:
    """Take the socket out of a workspace: its room, its presence, its right to send."""
    async with sio.session(sid) as session:
        session.get("workspaces", set()).discard(workspace_id)
        session.get("broadcast", set()).discard(workspace_id)

    # Leave Socket.IO room
    await sio.leave_room(sid, f"workspace:{workspace_id}")

    # Remove from presence
    if workspace_id in workspace_presence:
        workspace_presence[workspace_id].discard(user_id)

    if user_id in user_workspaces:
        user_workspaces[user_id].discard(workspace_id)

    # Notify others
    await sio.emit(
        "user_left",
        {"user_id": user_id, "workspace_id": workspace_id},
        room=f"workspace:{workspace_id}",
        skip_sid=sid,
    )


@sio.event
async def typing_start(sid, data):
    """User started typing in a conversation."""
    workspace_id = data.get("workspace_id")
    conversation_id = data.get("conversation_id")

    async with sio.session(sid) as session:
        user_id = session.get("user_id")
        if not _workspace_in_session(session, workspace_id):
            return {"error": "workspace not joined"}
        if not _may_broadcast(session, workspace_id):
            return {"error": "broadcast not allowed"}

    # Broadcast to workspace (excluding sender)
    await sio.emit(
        "user_typing",
        {"user_id": user_id, "conversation_id": conversation_id, "typing": True},
        room=f"workspace:{workspace_id}",
        skip_sid=sid,
    )


@sio.event
async def typing_stop(sid, data):
    """User stopped typing."""
    workspace_id = data.get("workspace_id")
    conversation_id = data.get("conversation_id")

    async with sio.session(sid) as session:
        user_id = session.get("user_id")
        if not _workspace_in_session(session, workspace_id):
            return {"error": "workspace not joined"}
        if not _may_broadcast(session, workspace_id):
            return {"error": "broadcast not allowed"}

    await sio.emit(
        "user_typing",
        {"user_id": user_id, "conversation_id": conversation_id, "typing": False},
        room=f"workspace:{workspace_id}",
        skip_sid=sid,
    )


@sio.event
async def message_created(sid, data):
    """New message created - broadcast to workspace."""
    workspace_id = data.get("workspace_id")
    conversation_id = data.get("conversation_id")
    message = data.get("message")

    async with sio.session(sid) as session:
        if not _workspace_in_session(session, workspace_id):
            return {"error": "workspace not joined"}
        if not _may_broadcast(session, workspace_id):
            return {"error": "broadcast not allowed"}

    # Broadcast to all users in workspace
    await sio.emit(
        "new_message",
        {
            "conversation_id": conversation_id,
            "message": message,
            "timestamp": datetime.now(UTC).isoformat(),
        },
        room=f"workspace:{workspace_id}",
    )


@sio.event
async def cursor_position(sid, data):
    """User cursor position in collaborative editing."""
    workspace_id = data.get("workspace_id")
    document_id = data.get("document_id")
    position = data.get("position")

    async with sio.session(sid) as session:
        user_id = session.get("user_id")
        if not _workspace_in_session(session, workspace_id):
            return {"error": "workspace not joined"}
        if not _may_broadcast(session, workspace_id):
            return {"error": "broadcast not allowed"}

    # Broadcast cursor position
    await sio.emit(
        "cursor_update",
        {"user_id": user_id, "document_id": document_id, "position": position},
        room=f"workspace:{workspace_id}",
        skip_sid=sid,
    )


@sio.event
async def join_admin_events(sid, data=None):
    """Subscribe a connected client to the platform admin event stream.

    Membership is the platform administrator's (``nexus:ManageSystem``, decided
    by IAM on every join, so a role granted or taken away after the socket
    connected counts; managed with PATCH /api/admin/users/{id}, bootstrapped from
    config ``users``); anyone else receives an error and is not added to the
    room. Once joined, the client receives every ``platform_event`` emitted by
    the EventService relay.
    """
    from naas_abi.apps.nexus.apps.api.app.services.websocket.admin_events import (
        ADMIN_EVENTS_ROOM,
    )

    async with sio.session(sid) as session:
        user_id = session.get("user_id")

    if not user_id or not await authz.allowed("ManageSystem", user=user_id):
        logger.warning("[WS] admin events join denied sid=%s user=%s", sid, user_id)
        return {"error": "superadmin required"}

    await sio.enter_room(sid, ADMIN_EVENTS_ROOM)
    async with sio.session(sid) as session:
        session["admin_events"] = True
    logger.info("[WS] admin events join sid=%s user=%s room=%s", sid, user_id, ADMIN_EVENTS_ROOM)
    return {"status": "joined", "room": ADMIN_EVENTS_ROOM}


@sio.event
async def leave_admin_events(sid, data=None):
    from naas_abi.apps.nexus.apps.api.app.services.websocket.admin_events import (
        ADMIN_EVENTS_ROOM,
    )

    await sio.leave_room(sid, ADMIN_EVENTS_ROOM)
    async with sio.session(sid) as session:
        session["admin_events"] = False
    return {"status": "left", "room": ADMIN_EVENTS_ROOM}


# -- checking connected sockets again (#904, C8) ---------------------------------------------------


async def revalidate_socket(sid: str) -> None:
    """Check one socket as if it joined now: its credential still a live
    session of the same user (else it is disconnected), each workspace room it
    is in still allowed (else it leaves), its right to send recomputed, and the
    admin events room still the platform administrator's.

    A lookup that fails (the database away) decides nothing: the next check does."""
    from naas_abi.apps.nexus.apps.api.app.services.websocket.admin_events import (
        ADMIN_EVENTS_ROOM,
    )

    async with sio.session(sid) as session:
        user_id = session.get("user_id")
        credential = session.get("credential")
        workspaces = set(session.get("workspaces") or ())
        admin_events = bool(session.get("admin_events"))

    try:
        holder = await _holder(credential) if credential else None
    except Exception as exc:  # noqa: BLE001 - not an answer: checked again next time
        logger.warning("[WS] socket check failed sid=%s: %s", sid, type(exc).__name__)
        return
    if not user_id or holder != user_id:
        logger.info("[WS] session ended; disconnecting sid=%s user=%s", sid, user_id)
        await sio.disconnect(sid)
        return

    for workspace_id in workspaces:
        if not await authz.allowed("GetPresence", user=user_id, workspace=workspace_id):
            logger.info("[WS] workspace access ended sid=%s workspace=%s", sid, workspace_id)
            await _drop_workspace(sid, user_id, workspace_id)
            continue
        can_broadcast = await authz.allowed("Broadcast", user=user_id, workspace=workspace_id)
        async with sio.session(sid) as session:
            broadcast = session.setdefault("broadcast", set())
            if can_broadcast:
                broadcast.add(workspace_id)
            else:
                broadcast.discard(workspace_id)

    if admin_events and not await authz.allowed("ManageSystem", user=user_id):
        logger.info("[WS] admin events left sid=%s user=%s", sid, user_id)
        await sio.leave_room(sid, ADMIN_EVENTS_ROOM)
        async with sio.session(sid) as session:
            session["admin_events"] = False


async def revalidate_sockets() -> None:
    """Check every socket of this process again (``revalidate_socket``)."""
    for sid in list(_connected):
        try:
            await revalidate_socket(sid)
        except Exception:  # noqa: BLE001 - one socket never stops the others' check
            logger.exception("[WS] socket check failed sid=%s", sid)


async def _revalidate_forever(every: float) -> None:
    while True:
        await asyncio.sleep(every)
        await revalidate_sockets()


_revalidation: asyncio.Task[None] | None = None


def start_socket_revalidation(every: float = REVALIDATE_SECONDS) -> asyncio.Task[None]:
    """Check this process's sockets every ``every`` seconds. Idempotent."""
    global _revalidation
    if _revalidation is None or _revalidation.done():
        _revalidation = asyncio.get_running_loop().create_task(_revalidate_forever(every))
    return _revalidation


def get_workspace_presence(workspace_id: str) -> list[str]:
    """Get list of users currently in a workspace."""
    return list(workspace_presence.get(workspace_id, set()))


def get_user_workspaces(user_id: str) -> list[str]:
    """Get list of workspaces a user is currently viewing."""
    return list(user_workspaces.get(user_id, set()))


def init_websocket(app: FastAPI):
    """Initialize WebSocket support in FastAPI app.

    In embedded ABI mode, we must mount Socket.IO in-place on the shared app.
    In standalone mode, this also works and avoids replacing the root ASGI app.
    CORS is handled by both Socket.IO (for WS) and FastAPI middleware (for HTTP).
    """
    ws_path = getattr(settings, "websocket_path", "/ws/socket.io")
    from naas_abi.apps.nexus.apps.api.app.core.transport_security import trusted_cors_origins

    cors_origins = trusted_cors_origins(
        getattr(app.state, "abi_cors_origins", [settings.frontend_url]),
        settings.environment,
        settings.frontend_url,
    )
    cors_origins = socket_origins(cors_origins, settings.frontend_url)
    sio.eio.cors_allowed_origins = cors_origins
    logger.info("[WS] Configured origins: %s", cors_origins)
    mount_prefix = ws_path.rsplit("/", 1)[0] if "/" in ws_path.strip("/") else "/ws"
    if not mount_prefix.startswith("/"):
        mount_prefix = f"/{mount_prefix}"
    if mount_prefix == "":
        mount_prefix = "/ws"

    if not getattr(app.state, "_nexus_socketio_mounted", False):
        logger.info(
            "[WS] Mounting Socket.IO app at prefix=%s (raw_path=%s)",
            mount_prefix,
            ws_path,
        )
        socket_app = socketio.ASGIApp(
            sio,
            # Disable internal path filtering because mount path rewriting can differ
            # between HTTP and WebSocket scopes across ASGI stacks.
            socketio_path=None,
            on_startup=None,
            on_shutdown=None,
        )
        app.mount(mount_prefix, socket_app)
        app.state._nexus_socketio_mounted = True
    else:
        logger.info("[WS] Socket.IO app already mounted")

    return app
