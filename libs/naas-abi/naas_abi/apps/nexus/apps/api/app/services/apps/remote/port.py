"""Apps served by remote modules over NATS (abi.app.v1).

Nexus lists them next to the apps of
loaded modules and forwards their requests under
``/app-html/remote/<module_id>/<app>/``. The module answers; Nexus is the only
HTTP entry point.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Protocol

ROUTE_PREFIX = "/app-html/remote"
# Bodies up to this travel inline; larger ones stream, pulled by the reader
# (naas_abi_sdk.app_streams.INLINE_BYTES).
INLINE_BYTES = 256 * 1024
# The largest upload Nexus forwards to an app that sets no max_upload_bytes.
DEFAULT_MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
# Uploads streaming at once to one module, per API worker.
MAX_UPLOADS_PER_MODULE = 16
# Modules the platform runs for itself: their apps are not in the catalog and no
# generic route opens them. The built-in identity provider is reached at /idp,
# by the route that knows which service account it runs as
# (services/idp), and its admin app by services only, over NATS.
INTERNAL_MODULES = frozenset({"idp"})
# Responses streaming at once from one module, per API worker (downloads,
# server-sent events): one module's streams cannot take a worker for all.
MAX_STREAMS_PER_MODULE = 256
# WebSockets open at once to one module, per API worker.
MAX_SOCKETS_PER_MODULE = 256
# The largest WebSocket message Nexus relays, both ways: a larger one closes
# the socket with 1009 (naas_abi_sdk.app_frames.MAX_MESSAGE_BYTES).
MAX_SOCKET_MESSAGE_BYTES = 1024 * 1024


class RemoteAppUnavailable(Exception):
    """The app could not answer: ``status`` is the HTTP status to return."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status, self.reason = status, reason


class RemoteAppStreamFailed(Exception):
    """A response body broke off after its status was sent. Raised from the
    body's iterator so that the server aborts the connection: the browser sees
    a failed download, never a short one that looks whole."""


@dataclass(frozen=True)
class RemoteApp:
    module_id: str
    name: str
    title: str = ""
    description: str = ""
    category: str = "module"
    icon_emoji: str = ""
    entry: str = "index.html"
    max_upload_bytes: int = 0  # 0: DEFAULT_MAX_UPLOAD_BYTES
    # Tile image: an https:// URL or a /modules/<path> asset; "": icon_emoji.
    avatar_url: str = ""

    @property
    def upload_limit(self) -> int:
        return self.max_upload_bytes or DEFAULT_MAX_UPLOAD_BYTES

    @property
    def root_path(self) -> str:
        return f"{ROUTE_PREFIX}/{self.module_id}/{self.name}"

    @property
    def url(self) -> str:
        return f"{self.root_path}/{self.entry}"

    @property
    def module_path(self) -> str:
        """Its catalog ``module_path``: apart from the paths of loaded modules."""
        return f"remote/{self.module_id}"

    @property
    def app_id(self) -> str:
        """``<module_path>:<app_name>``, as every catalog app."""
        return f"{self.module_path}:{self.name}"


@dataclass(frozen=True)
class AppRequest:
    method: str
    path: str  # below the app's root, starting with "/"
    query: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""
    user_id: str = ""
    # The workspace the user opened the app from (its grant names it).
    workspace_id: str = ""
    # The workspace's container name: the container the app's calls are made in.
    container: str = ""
    # What the user may do in the workspace with the drives outside it, Nexus's
    # decision (``files/drive_access.py``): ``{"platform_files": mode, "org_files":
    # mode}``, each ``off``, ``read`` or ``write``; empty without a user or a workspace.
    drives: Mapping[str, str] = field(default_factory=dict)
    # A large body, read as the module pulls it (after ``body``).
    body_stream: AsyncIterator[bytes] | None = None
    max_body_bytes: int = 0
    # Where the browser sees the app (its grant URL); the app's own root if empty.
    root_path: str = ""


@dataclass(frozen=True)
class AppResponse:
    status: int
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""
    # A large, chunked or endless body (downloads, server-sent events), pulled
    # from the module as it is iterated; closing it tells the module.
    body_stream: AsyncIterator[bytes] | None = None


@dataclass(frozen=True)
class SocketRequest:
    """A browser's WebSocket handshake to a remote app."""

    path: str  # below the app's root, starting with "/"
    query: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    # Sec-WebSocket-Protocol: what the browser asks for, in its order.
    subprotocols: tuple[str, ...] = ()
    user_id: str = ""
    workspace_id: str = ""
    container: str = ""
    root_path: str = ""


@dataclass(frozen=True)
class SocketMessage:
    """One whole WebSocket message, or the end of one direction (``closed``,
    with its close code and reason)."""

    data: bytes = b""
    text: bool = False  # UTF-8 text; else binary
    closed: bool = False
    code: int = 0
    reason: str = ""


class RemoteSocketRefused(Exception):
    """The app closed the socket before it accepted it."""

    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code, self.reason = code, reason


class RemoteSocketClosed(Exception):
    """The module's side of the socket is gone: nothing more can be sent."""


class RemoteSocket(Protocol):
    """An open WebSocket to a module's app."""

    # The subprotocol the app chose ("" for none), and the handshake's headers.
    subprotocol: str
    headers: tuple[tuple[str, str], ...]

    async def receive(self) -> SocketMessage:
        """The app's next message. The last one is ``closed``: the app's close,
        or an abnormal end (code 1006) when the module is gone."""
        ...

    async def send(self, message: SocketMessage) -> None:
        """Send one of the browser's messages. Waits while the module's queue
        is full; RemoteSocketClosed once the module is gone."""
        ...

    async def close(self, code: int, reason: str = "") -> None:
        """End the socket: the module gets the close, and nothing more is
        read from it. Also releases a socket the module ended."""
        ...


class RemoteAppDirectory(Protocol):
    async def list_apps(self) -> list[RemoteApp]:
        """Apps of READY module instances, one entry per module and app."""
        ...

    async def forward(
        self,
        module_id: str,
        app: str,
        request: AppRequest,
        *,
        service_account: str | None = None,
    ) -> AppResponse:
        """The module's answer; RemoteAppUnavailable when there is none.

        ``service_account``: only the instance running as that account (its
        subject token) answers. A module in ``INTERNAL_MODULES`` is forwarded
        to only with one."""
        ...

    async def upload_limit(self, module_id: str, app: str) -> int:
        """The largest request body to forward to the app."""
        ...

    async def open_socket(
        self,
        module_id: str,
        app: str,
        request: SocketRequest,
        *,
        service_account: str | None = None,
    ) -> RemoteSocket:
        """A WebSocket the app accepted, on a READY instance (another one when
        the first refuses before it accepts). RemoteSocketRefused when the app
        refuses it; RemoteAppUnavailable when no instance can take it (a
        module whose SDK has no WebSocket support included)."""
        ...
