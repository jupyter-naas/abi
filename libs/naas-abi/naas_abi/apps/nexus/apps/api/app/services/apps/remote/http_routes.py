"""Browser requests to a remote module's app, forwarded over NATS.

* ``/app-remote/<grant>/<module_id>/<app>/<path>`` serves the app. The page
  runs sandboxed in an opaque origin (``SANDBOX``), away from the Nexus session,
  so the browser sends it no cookie: the grant in the path is its credential
  (``grant.py``, an IAM grant: revocable, eight hours at most, checked again at
  every request), and relative URLs carry it.
* ``/app-html/remote/<module_id>/<app>/<path>``, the catalog URL, runs the
  usual ``/app-html/`` access check and redirects a user to a fresh grant;
  an ``ABI_API_KEY`` caller (no user, no browser) is answered directly.

A grant names the workspace the app opens in (``access.py``). The request is
forwarded for the grant's user, narrowed to opening that app (the grant's
scope): the host receives a delegation naming its module and the user,
never the user's credential and never a header. The module gets the
user's id and the workspace, and what the user may do with Platform Files and
Organization Files there (``drive_access``: IAM and the workspace's offer, #1988).
Headers pass on allow-lists both ways. The
module's cookies stay on its own path, under names of their own, and only those
come back to it.

A page opens a WebSocket at a relative URL below its grant root:
``/app-remote/<grant>/<module_id>/<app>/<path>`` takes the handshake
(``serve_remote_app_socket``), checks the grant as for HTTP, and relays the
frames over NATS both ways once the module's app accepted the socket. The
grant is checked again every GRANT_RECHECK_SECONDS while the socket is open.
A link made in a view opens no WebSocket: a socket would let the page write
as the person. The catalog URL takes no WebSocket: a browser does not follow
a redirect on a handshake.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import unquote_plus, urljoin, urlsplit

import jwt
from fastapi import HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.security.utils import get_authorization_scheme_param
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.apps import links
from naas_abi.apps.nexus.apps.api.app.services.apps.remote import access
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.factory import (
    get_remote_app_directory,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.grant import (
    GRANT_ROUTE_PREFIX,
    RemoteAppGrant,
    grant_root,
    is_segment,
    mint_remote_app_grant,
    read_remote_app_grant,
    redact_request_target,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.port import (
    INLINE_BYTES,
    MAX_SOCKET_MESSAGE_BYTES,
    MAX_SOCKETS_PER_MODULE,
    MAX_STREAMS_PER_MODULE,
    MAX_UPLOADS_PER_MODULE,
    AppRequest,
    AppResponse,
    RemoteApp,
    RemoteAppStreamFailed,
    RemoteAppUnavailable,
    RemoteSocket,
    RemoteSocketClosed,
    RemoteSocketRefused,
    SocketMessage,
    SocketRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drive_access import drive_modes, narrower
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import (
    OFF,
    ORG_FILES,
    PLATFORM_FILES,
    READ,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.runtime import IAMUnavailableError
from naas_abi.apps.nexus.apps.api.app.services.view_as.confinement import read_only_detail
from naas_abi.apps.nexus.apps.api.app.services.view_as.port import LinkView
from naas_abi_core.apps.api.abi_api_key_auth import (
    APP_HTML_TOKEN_COOKIE,
    extract_abi_api_token,
    is_abi_api_token_valid,
    routed_path,
)
from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_auth import (
    APP_AUDIENCE,
    GRANT_KEY_PREFIX,
    PERSONAL_KEY_PREFIX,
    SERVICE_KEY_PREFIX,
)
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

_log = logging.getLogger(__name__)

METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
# No allow-same-origin: the page cannot reach the Nexus origin's storage, and
# the API takes nothing from it but the grant.
SANDBOX = "sandbox allow-scripts allow-forms allow-popups allow-downloads"
SECURITY_HEADERS = {
    "Content-Security-Policy": SANDBOX,
    # The page's URL holds the grant: no Referer carries it anywhere.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    # From the opaque origin, the app's fetch() calls are cross-origin. They
    # carry no credential but the grant in their URL, and may read every
    # header the browser gets (the returned ones below).
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Expose-Headers": "*",
}

# Request headers the app may read: content negotiation, conditional and range
# requests, and its own x- headers. Never credentials or proxy headers.
_FORWARDED = frozenset({"content-type", "content-disposition", "range", "user-agent"})
_FORWARDED_PREFIXES = ("accept", "if-")
_NOT_THE_APPS = ("x-forwarded-", "x-real-ip", "x-api-key")
# Response headers the browser gets from the module, besides its x- headers,
# a same-app Location, app-scoped cookies and Content-Length. The content-*
# and range ones keep the forwarded Accept-Encoding and Range requests
# working; the others are an API's: rate limits, auth challenges, pagination.
_RETURNED = frozenset(
    {
        "content-type",
        "content-disposition",
        "cache-control",
        "etag",
        "last-modified",
        "vary",
        "content-encoding",
        "content-language",
        "content-range",
        "accept-ranges",
        "retry-after",
        "www-authenticate",
        "link",
    }
)
# x- response headers that are not the app's to set: proxies, CDNs and edge
# runtimes in front of Nexus act on these (X-Accel-Redirect serves any file it
# names, X-Middleware-Rewrite reroutes), and Nexus sets framing and sniffing
# itself. A deny-list, not an allow-list: an app's API has headers of its own
# (request ids, rate limits) that no list could name. The deployments ABI
# ships (Caddy, Cloudflare) act on no x- response header.
_NOT_RETURNED = (
    "x-accel-",
    "x-sendfile",
    "x-lighttpd-",
    "x-litespeed-",
    "x-envoy-",
    "x-middleware-",
    "x-nextjs-",
    "x-vercel-",
    "x-nf-",
    "x-amz-",
    "x-amzn-",
    "x-goog-",
    "x-ms-",
    "x-azure-",
    "x-varnish",
    "x-cache",
    "x-original-",
    "x-rewrite-",
    "x-http-method-override",
    "x-forwarded-",
    "x-real-ip",
    "x-frame-options",
    "x-content-type-options",
)
# The module's cookies, renamed in the browser so that only they come back.
APP_COOKIE_PREFIX = "abi_app."
# RFC 6265 cookie names: an HTTP token.
_COOKIE_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
# Characters no header value may carry (they would split or end the header).
_BAD_VALUE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")


async def _presented_user(request: Request) -> tuple[str, datetime | None]:
    """The signed-in user behind the request and when their credential
    expires; no user for an ABI_API_KEY caller. A session token the engine
    issued, or a link (an ``/app-html/`` grant: a share link stays a share link)."""
    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials

    token = extract_abi_api_token(request)
    if not token:
        return "", None
    # A session counts only if it is still one: not revoked, issued after its
    # user's last revocation, the user not suspended.
    found = await credentials.bearer_credential(token)
    if found is not None and found.kind == credentials.SESSION:
        expires = datetime.fromtimestamp(found.expires_at, UTC) if found.expires_at else None
        return found.user_id, expires
    link = await links.aopen_link(token, APP_AUDIENCE)
    if link is not None and link.resource.startswith(links.APP_HTML_ROOT):
        # The view that made the link, from this one lookup (``open_remote_app`` reads it).
        if (state := getattr(request, "state", None)) is not None:
            state.presented_view = link.view
        return link.user_id, link.expires_at
    return "", None


def _is_forwarded(name: str) -> bool:
    if name in _FORWARDED or name.startswith(_FORWARDED_PREFIXES):
        return True
    return name.startswith("x-") and not name.startswith(_NOT_THE_APPS)


def _forwarded_headers(request: HTTPConnection) -> tuple[tuple[str, str], ...]:
    headers = [
        (name, value) for name, value in request.headers.items() if _is_forwarded(name.lower())
    ]
    # Only the app's own cookies pass, under their own names and with their
    # values as the browser sent them (quoted ones included).
    cookies = "; ".join(
        pair[len(APP_COOKIE_PREFIX) :]
        for header in request.headers.getlist("cookie")
        for pair in (part.strip() for part in header.split(";"))
        if pair.startswith(APP_COOKIE_PREFIX) and pair.split("=", 1)[0].strip() != APP_COOKIE_PREFIX
    )
    if cookies:
        headers.append(("cookie", cookies))
    return tuple(headers)


def _bearer(request: HTTPConnection) -> str:
    scheme, token = get_authorization_scheme_param(request.headers.get("authorization"))
    return token if scheme.lower() == "bearer" else ""


def _issued_by_nexus(value: str) -> bool:
    """A credential the engine issued for Nexus, expired or not: a key (personal,
    service or grant) or a token it signed (ES256). One that no longer opens
    anything is still a credential: it never reaches the module."""
    if value.startswith((PERSONAL_KEY_PREFIX, GRANT_KEY_PREFIX, SERVICE_KEY_PREFIX)):
        return True
    try:
        return jwt.get_unverified_header(value).get("alg") == "ES256"
    except jwt.InvalidTokenError:
        return False


def _is_nexus_credential(value: str, presented: tuple[str, ...]) -> bool:
    """A credential the request was authenticated with, the ABI_API_KEY, or
    any token or key the engine issued, whatever else authenticated the
    request."""
    return value in presented or is_abi_api_token_valid(value) or _issued_by_nexus(value)


async def _container_of(workspace_id: str) -> str:
    """The workspace's container, the container the app's calls are made in;
    empty for none, or while IAM is not there to say."""
    if not workspace_id:
        return ""
    try:
        return await AUTHZ.container_of(workspace_id) or ""
    except IAMUnavailableError:
        return ""


async def _drives(user_id: str, workspace_id: str, *, read_only: bool) -> dict[str, str]:
    """What the user may do with Platform Files and Organization Files in the workspace
    (``off``, ``read``, ``write``), Nexus's decision (``drive_access``: IAM and the
    workspace's offer), for the module's app to read instead of asking IAM for the user
    alone. Never from the browser. None said without a user or a workspace; ``off``
    while IAM is not there to say; at most ``read`` for a link made in a view."""
    if not (user_id and workspace_id):
        return {}
    try:
        modes: dict[str, str] = dict(await drive_modes(user_id, workspace_id))
    except IAMUnavailableError:
        return {PLATFORM_FILES: OFF, ORG_FILES: OFF}
    if read_only:
        modes = {key: narrower(mode, READ) for key, mode in modes.items()}  # type: ignore[arg-type]
    return modes


def _query(
    request: HTTPConnection, *, presented: tuple[str, ...] = (), dropped: tuple[str, ...] = ()
) -> str:
    """The query as the browser sent it, byte for byte, less any Nexus
    credential in ``token`` and the ``dropped`` parameters (Nexus's own). An
    app's own ``token`` parameter is kept. ``presented`` are the credentials
    that authenticated this request (never a value the query alone holds)."""
    raw = request.scope.get("query_string", b"").decode("latin-1")
    presented = tuple(p for p in presented if p)

    def kept(part: str) -> bool:
        name, _, value = part.partition("=")
        name = unquote_plus(name)
        if name in dropped:
            return False
        return name != "token" or not _is_nexus_credential(unquote_plus(value), presented)

    return "&".join(part for part in raw.split("&") if part and kept(part))


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def _reinterpreted(path: str) -> bool:
    """Browsers read "%2e" as "." and "\\" as "/" when they resolve a path:
    a dot segment the check below cannot see. Such paths are refused."""
    lowered = path.lower()
    return "%2e" in lowered or "%5c" in lowered or "\\" in path


def _same_app_location(value: str, root: str, path: str) -> str | None:
    """A redirect that stays in the app, as an absolute path; else None."""
    target = urlsplit(value.strip())
    if target.scheme or target.netloc or _reinterpreted(target.path):
        return None
    resolved = urlsplit(urljoin(f"http://nexus{root}{path}", value.strip()))
    if resolved.netloc != "nexus" or not _within(resolved.path, root):
        return None
    # The request's own path is joined in: "%252e%252e" reached the route as
    # "%2e%2e", which the browser would read as a dot segment.
    if _reinterpreted(resolved.path):
        return None
    location = resolved.path
    if resolved.query:
        location += f"?{resolved.query}"
    if resolved.fragment:
        location += f"#{resolved.fragment}"
    return location


def _app_cookie(value: str, root: str) -> str | None:
    """A cookie the module sets on its own path and host, renamed; else None."""
    pair, _, attributes = value.partition(";")
    name, separator, cookie_value = pair.partition("=")
    name = name.strip()
    if not separator or not _COOKIE_NAME.fullmatch(name) or name == APP_HTML_TOKEN_COOKIE:
        return None
    rest = f"{cookie_value.strip()};{attributes}" if attributes else cookie_value.strip()
    path = None
    for attribute in attributes.split(";"):
        key, _, attribute_value = attribute.partition("=")
        key = key.strip().lower()
        if key == "domain":
            return None
        if key == "path":
            path = attribute_value.strip()
    if path is None or _reinterpreted(path) or not _within(path.rstrip("/") or "/", root):
        return None
    return f"{APP_COOKIE_PREFIX}{name}={rest}"


def _is_returned(name: str) -> bool:
    if name in _RETURNED:
        return True
    return name.startswith("x-") and not name.startswith(_NOT_RETURNED)


def _sendable(name: str, value: str) -> bool:
    """A header HTTP can carry: latin-1, no line break, NUL or control byte."""
    try:
        name.encode("latin-1")
        value.encode("latin-1")
    except UnicodeEncodeError:
        return False
    return bool(_COOKIE_NAME.fullmatch(name)) and not _BAD_VALUE.search(value)


def _returned_headers(
    headers: tuple[tuple[str, str], ...], root: str, path: str = "/", status: int = 200
) -> list[tuple[str, str]]:
    returned = []
    for name, value in headers:
        lower = name.lower()
        if not _sendable(name, value):
            continue
        if _is_returned(lower):
            returned.append((name, value))
        elif lower == "location" and not 300 <= status < 400:
            # A created resource's address (201): the browser does not go there.
            returned.append((name, value))
        elif lower == "location":
            location = _same_app_location(value, root, path)
            if location is not None:
                returned.append((name, location))
        elif lower == "set-cookie":
            cookie = _app_cookie(value, root)
            if cookie is not None:
                returned.append((name, cookie))
    return returned


def _content_length(headers: tuple[tuple[str, str], ...]) -> int | None:
    value = next((v for k, v in headers if k.lower() == "content-length"), "").strip()
    return int(value) if value.isdigit() else None


class _Slots:
    """Bodies streaming to or from each module from this worker, at most
    ``limit`` per module (uploads, or responses)."""

    def __init__(self, limit: int, busy: str) -> None:
        self.limit, self.busy = limit, busy
        self.active: dict[str, int] = {}

    def acquire(self, module_id: str) -> Callable[[], None]:
        """Take a slot (503 when none is left); call the result to give it back."""
        if self.active.get(module_id, 0) >= self.limit:
            raise HTTPException(status_code=503, detail=self.busy, headers=SECURITY_HEADERS)
        self.active[module_id] = self.active.get(module_id, 0) + 1
        released = False

        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self.active[module_id] -= 1
                if not self.active[module_id]:
                    del self.active[module_id]

        return release

    @contextlib.contextmanager
    def slot(self, module_id: str) -> Iterator[None]:
        release = self.acquire(module_id)
        try:
            yield
        finally:
            release()


_uploads = _Slots(MAX_UPLOADS_PER_MODULE, "Too many uploads to this app")
_streams = _Slots(MAX_STREAMS_PER_MODULE, "Too many responses streaming from this app")


async def _close(body: AsyncIterator[bytes]) -> None:
    """Close a module's body: the module hears of it and stops its app."""
    closing = getattr(body, "aclose", None)
    if closing is not None:
        with contextlib.suppress(Exception):
            await closing()


class _RemoteAppStream(StreamingResponse):
    """A module's streamed body, holding one of its module's stream slots.

    It stops when the browser leaves, even while the stream is idle
    (server-sent events), whatever ASGI spec version the server speaks, and
    it always closes the body, so the module stops its app. A body that
    breaks off raises from its iterator (RemoteAppStreamFailed): the server
    then aborts the connection."""

    def __init__(
        self, body: AsyncIterator[bytes], release: Callable[[], None], status_code: int
    ) -> None:
        super().__init__(body, status_code=status_code)
        self._body, self._release = body, release

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        import anyio

        failed: list[Exception] = []
        try:
            async with anyio.create_task_group() as group:

                async def respond() -> None:
                    try:
                        await self.stream_response(send)
                    except RemoteAppStreamFailed as exc:  # raised below, not as a group
                        failed.append(exc)
                    except Exception:  # the browser left mid-stream: not an error
                        _log.debug("A remote app's reader left mid-stream", exc_info=True)
                    group.cancel_scope.cancel()

                group.start_soon(respond)
                await self.listen_for_disconnect(receive)
                group.cancel_scope.cancel()
        finally:
            self._release()
            with anyio.CancelScope(shield=True):
                await _close(self._body)
        if failed:
            raise failed[0]


async def _read_head(request: Request) -> tuple[bytes, AsyncIterator[bytes] | None]:
    """The whole body when it is small; else its first bytes and the rest,
    read only as the module pulls it."""
    stream = request.stream().__aiter__()
    head = bytearray()
    async for chunk in stream:
        head += chunk
        if len(head) > INLINE_BYTES:
            return b"", _rest(bytes(head), stream)
    return bytes(head), None


async def _rest(head: bytes, stream: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    yield head
    async for chunk in stream:
        if chunk:
            yield chunk


_EXPIRED = "This app link has expired. Open the app again."


async def _granted(grant: str, module_id: str, app: str) -> RemoteAppGrant:
    """The grant IAM still honours: not expired, revoked, of another audience, nor
    of a suspended user."""
    granted = await asyncio.to_thread(read_remote_app_grant, grant)
    if granted is None or (granted.module_id, granted.app) != (module_id, app):
        raise HTTPException(status_code=401, detail=_EXPIRED, headers=SECURITY_HEADERS)
    return granted


def _read_only_in_a_view(view: LinkView | None, request: Request) -> None:
    """A link made in a view forwards only GET and HEAD: the app would otherwise write
    as the person."""
    if view is not None and request.method.upper() not in ("GET", "HEAD"):
        raise HTTPException(
            status_code=403, detail=read_only_detail(view.person), headers=SECURITY_HEADERS
        )


def _unavailable(module_id: str, app: str, exc: RemoteAppUnavailable) -> HTTPException:
    if exc.status >= 500:
        _log.warning("Remote app %s/%s: %s", module_id, app, exc.reason)
    return HTTPException(status_code=exc.status, detail=exc.reason, headers=SECURITY_HEADERS)


async def serve_remote_app(
    grant: str, module_id: str, app: str, path: str, request: Request
) -> Response:
    granted = await _granted(grant, module_id, app)
    _read_only_in_a_view(granted.view, request)
    return await _forward(
        module_id,
        app,
        path,
        request,
        user_id=granted.user_id,
        workspace_id=granted.workspace_id,
        root=grant_root(grant, module_id, app),
        presented=(grant, _bearer(request)),
        scope=granted.scope,
        read_only=granted.view is not None,
    )


async def _forward(
    module_id: str,
    app: str,
    path: str,
    request: Request,
    *,
    user_id: str,
    workspace_id: str,
    root: str,
    presented: tuple[str, ...],
    scope: tuple[dict, ...] | None = None,
    read_only: bool = False,
) -> Response:
    """Send the request to the module's app. ``presented``: the credentials
    that authenticated it, kept out of the query the app gets. ``scope``: what
    the grant narrows the user to (opening this app). ``read_only``: a link made in
    a view, whose drives are said at most ``read``."""
    directory = get_remote_app_directory()
    try:
        limit = await directory.upload_limit(module_id, app)
    except RemoteAppUnavailable as exc:
        raise _unavailable(module_id, app, exc) from exc
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(
            status_code=413, detail=f"Upload exceeds {limit} bytes", headers=SECURITY_HEADERS
        )
    body, rest = await _read_head(request)
    if len(body) > limit:  # chunked, so no Content-Length to refuse it by
        raise HTTPException(
            status_code=413, detail=f"Upload exceeds {limit} bytes", headers=SECURITY_HEADERS
        )
    forwarded = AppRequest(
        method=request.method,
        path="/" + path,
        query=_query(request, presented=presented),
        headers=_forwarded_headers(request),
        body=body,
        user_id=user_id,
        workspace_id=workspace_id,
        container=await _container_of(workspace_id),
        drives=await _drives(user_id, workspace_id, read_only=read_only),
        body_stream=rest,
        # The module holds to its own limit too, whatever this says.
        max_body_bytes=limit,
        root_path=root,
    )
    # For the grant's user, narrowed to opening this app: the transport gives
    # the host a delegation naming its module and the user. With no user (the
    # deployment's key), the host gets a token for it alone.
    acting = CallContext(
        principal=service_account("api"),
        on_behalf_of=user(user_id) if user_id else None,
        scope=scope,
        triggered_via="api",
    )
    try:
        with use_call_context(acting):
            if rest is None:
                answer = await directory.forward(module_id, app, forwarded)
            else:
                with _uploads.slot(module_id):
                    answer = await directory.forward(module_id, app, forwarded)
    except RemoteAppUnavailable as exc:
        raise _unavailable(module_id, app, exc) from exc
    return await _response(module_id, answer, request.method, root, "/" + path)


async def _response(
    module_id: str, answer: AppResponse, method: str, root: str, path: str
) -> Response:
    length = _content_length(answer.headers)
    response: Response
    if answer.body_stream is not None:
        try:
            release = _streams.acquire(module_id)
        except HTTPException:
            await _close(answer.body_stream)
            raise
        response = _RemoteAppStream(answer.body_stream, release, answer.status)
        if length is not None:
            # A body cut short then fails in the browser, through any proxy.
            response.headers["content-length"] = str(length)
    else:
        response = Response(content=answer.body, status_code=answer.status)
        if method.upper() == "HEAD" and length is not None:
            response.headers["content-length"] = str(length)  # what GET would send
    for name, value in _returned_headers(answer.headers, root, path, answer.status):
        response.headers.append(name, value)
    response.headers.update(SECURITY_HEADERS)
    return response


async def redirect_remote_app_root(
    grant: str, module_id: str, app: str, request: Request
) -> Response:
    """``.../<app>`` -> ``.../<app>/``: relative links in the entry page resolve."""
    await _granted(grant, module_id, app)
    # The routed path and the raw query: nothing of ``request.url``, which is
    # rebuilt from the ``Host`` header.
    raw_query = request.scope.get("query_string", b"").decode("latin-1")
    query = f"?{raw_query}" if raw_query else ""
    return RedirectResponse(
        f"{routed_path(request)}/{query}",
        status_code=307,
        headers=SECURITY_HEADERS,
    )


def remote_app_grant_url(
    user_id: str,
    module_id: str,
    app: str,
    not_after: datetime | None = None,
    workspace_id: str = "",
    view: LinkView | None = None,
) -> str:
    """The app's root under a fresh grant, ending with ``/``."""
    grant = mint_remote_app_grant(
        user_id=user_id,
        module_id=module_id,
        app=app,
        minutes=nexus_config.settings.remote_app_grant_expire_minutes,
        not_after=not_after,
        workspace_id=workspace_id,
        view=view,
    )
    return grant_root(grant, module_id, app) + "/"


async def open_remote_app(module_id: str, app: str, request: Request, path: str = "") -> Response:
    """The catalog URL, after the ``/app-html/`` access check.

    A user gets the same page under a fresh grant (307: a POST stays a POST),
    for the workspace ``?workspace_id=`` names, or the first of theirs that
    enables the app, and no longer than the credential that was presented (a
    share link stays a share link). An ``ABI_API_KEY`` caller is a script, not
    a browser: it is answered directly, with no user and no workspace."""
    if not is_segment(module_id, app):
        raise HTTPException(status_code=404, detail="Not Found")
    user_id, expires = await _presented_user(request)
    view = getattr(getattr(request, "state", None), "presented_view", None)
    _read_only_in_a_view(view, request)  # a 307 keeps the method: no write gets a grant
    if not user_id:
        # No user: only the deployment's ABI_API_KEY (a script, not a browser).
        presented = extract_abi_api_token(request) or ""
        if not is_abi_api_token_valid(presented):
            raise HTTPException(status_code=403, detail="A remote app opens for a signed-in user")
        return await _forward(
            module_id,
            app,
            path,
            request,
            user_id="",
            workspace_id="",
            root=RemoteApp(module_id, app).root_path,
            presented=(presented, _bearer(request)),
        )
    workspace_id = await access.remote_app_workspace(
        user_id,
        RemoteApp(module_id, app).app_id,
        request.query_params.get("workspace_id") or None,
    )
    # The /app-html/ access check took this credential, from the query too.
    query = _query(
        request,
        presented=(extract_abi_api_token(request) or "", _bearer(request)),
        dropped=("workspace_id",),
    )
    try:
        grant_url = await asyncio.to_thread(
            remote_app_grant_url, user_id, module_id, app, expires, workspace_id, view
        )
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except links.LinkLimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    target = grant_url + path
    return RedirectResponse(f"{target}?{query}" if query else target, status_code=307)


# -- WebSockets ---------------------------------------------------------------

# While a socket is open, its grant is read again this often: a grant revoked or
# expired, or of a user now suspended, ends the socket with 1008.
GRANT_RECHECK_SECONDS = 60.0
# Checks of an open socket's grant that may fail in a row before it closes.
GRANT_CHECK_FAILURES = 3
# The re-check's clock (a test replaces it).
_sleep = asyncio.sleep
_sockets = _Slots(MAX_SOCKETS_PER_MODULE, "Too many open sockets to this app")
# Close codes (RFC 6455, section 7.4.1).
_NORMAL, _GOING_AWAY, _POLICY, _TOO_LARGE, _ERROR = 1000, 1001, 1008, 1009, 1011
# A side that cannot send any more waits this long for the other side's close,
# which tells why the socket ended better than "gone".
_END_GRACE_SECONDS = 1.0


@dataclass(frozen=True)
class _End:
    """Why a relayed socket ended: who ended it (the browser, the module, or
    Nexus itself), with the code and reason the other side gets."""

    side: str
    code: int
    reason: str = ""


def _close_code(code: int) -> int:
    """``code`` as a close frame may carry it (1005, 1006 and 1015 only report)."""
    if code in (0, 1005):
        return _NORMAL
    if code in (1006, 1015) or not 1000 <= code <= 4999:
        return _ERROR
    return code


def _close_reason(reason: str) -> str:
    """At most 123 bytes of UTF-8, as a close frame holds."""
    return reason.encode()[:123].decode(errors="ignore")


async def _deny(websocket: WebSocket, status: int, detail: str) -> None:
    """Refuse a handshake: with its HTTP status when the server can send one
    (the WebSocket denial response), else with a close before the accept,
    which the server answers 403."""
    if "websocket.http.response" in websocket.scope.get("extensions", {}):
        await websocket.send_denial_response(
            JSONResponse({"detail": detail}, status_code=status, headers=SECURITY_HEADERS)
        )
    else:
        code = _POLICY if status in (401, 403) else _ERROR
        await websocket.close(code=code, reason=_close_reason(detail))


async def serve_remote_app_socket(
    websocket: WebSocket, grant: str, module_id: str, app: str, path: str = ""
) -> None:
    """A page's WebSocket to its app, at a URL below its grant root.

    The grant is checked as for HTTP, and again every GRANT_RECHECK_SECONDS. A
    link made in a view opens none (403): a socket would let the page write as
    the person. The ``Origin`` is not checked: the page's origin is opaque
    (``null``), and the grant is the credential. The browser's socket is
    accepted only once the module's app accepted it, with its subprotocol and
    its headers through the same allow-list as HTTP."""
    granted = await asyncio.to_thread(read_remote_app_grant, grant)
    if granted is None or (granted.module_id, granted.app) != (module_id, app):
        await _deny(websocket, 401, _EXPIRED)
        return
    if granted.view is not None:
        await _deny(websocket, 403, read_only_detail(granted.view.person))
        return
    try:
        release = _sockets.acquire(module_id)
    except HTTPException as exc:
        await _deny(websocket, exc.status_code, str(exc.detail))
        return
    try:
        socket = await _open_socket(websocket, grant, granted, module_id, app, path)
        if socket is not None:
            await _relay(websocket, socket, grant, module_id, app)
    finally:
        release()


async def _open_socket(
    websocket: WebSocket,
    grant: str,
    granted: RemoteAppGrant,
    module_id: str,
    app: str,
    path: str,
) -> RemoteSocket | None:
    """The module's socket, once the browser's is accepted; None when the
    handshake was refused."""
    root = grant_root(grant, module_id, app)
    request = SocketRequest(
        path="/" + path,
        # The grant authenticated the handshake: it never reaches the app.
        query=_query(websocket, presented=(grant, _bearer(websocket))),
        headers=_forwarded_headers(websocket),
        subprotocols=tuple(websocket.scope.get("subprotocols") or ()),
        user_id=granted.user_id,
        workspace_id=granted.workspace_id,
        container=await _container_of(granted.workspace_id),
        root_path=root,
    )
    # As for HTTP: for the grant's user, narrowed to opening this app.
    acting = CallContext(
        principal=service_account("api"),
        on_behalf_of=user(granted.user_id),
        scope=granted.scope,
        triggered_via="api",
    )
    try:
        with use_call_context(acting):
            socket = await get_remote_app_directory().open_socket(module_id, app, request)
    except RemoteAppUnavailable as exc:
        if exc.status >= 500:
            _log.warning("Remote app %s/%s: %s", module_id, app, exc.reason)
        await _deny(websocket, exc.status, exc.reason)
        return None
    except RemoteSocketRefused as exc:
        await _deny(websocket, 403, exc.reason or "The app refused the socket")
        return None
    try:
        # A subprotocol the browser did not ask for would fail its handshake.
        subprotocol = socket.subprotocol if socket.subprotocol in request.subprotocols else None
        headers = [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in _returned_headers(socket.headers, root, request.path)
        ]
        await websocket.accept(subprotocol=subprotocol, headers=headers)
    except BaseException:
        await asyncio.shield(socket.close(_GOING_AWAY, ""))
        raise
    return socket


async def _relay(
    websocket: WebSocket, socket: RemoteSocket, grant: str, module_id: str, app: str
) -> None:
    """The frames both ways, until a side ends the socket or its grant
    expires; then the other side gets the close."""
    tasks = [
        asyncio.ensure_future(_browser_to_module(websocket, socket)),
        asyncio.ensure_future(_module_to_browser(websocket, socket)),
        asyncio.ensure_future(_watch_grant(grant, module_id, app)),
    ]
    end = _End("nexus", _GOING_AWAY, "")  # Nexus stops (the relay is cancelled)
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        first = next(task for task in tasks if task in done)
        if first.exception() is not None:
            _log.warning("A remote app's socket relay failed", exc_info=first.exception())
            end = _End("nexus", _ERROR, "")
        else:
            end = first.result()
    finally:
        # One unit, shielded: a cancel of this handler (the server, or the
        # browser gone) never stops the clean-up halfway, and the module
        # always gets the close.
        cleanup = asyncio.ensure_future(_end_relay(tasks, websocket, socket, end))
        _cleanups.add(cleanup)
        cleanup.add_done_callback(_cleanups.discard)
        await asyncio.shield(cleanup)


_cleanups: set[asyncio.Task] = set()


async def _end_relay(
    tasks: list[asyncio.Future], websocket: WebSocket, socket: RemoteSocket, end: _End
) -> None:
    """The module's close first: a send that waits in the middle of a
    message then ends without a close of its own (1011, "cut off"), and the
    module gets the real code. Then the relay's tasks stop, and the browser
    gets the close unless it ended the socket itself."""
    code, reason = _close_code(end.code), _close_reason(end.reason)
    try:
        # The module gets the browser's code; a socket the module ended is released.
        await socket.close(code, reason)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if end.side != "browser":
            with contextlib.suppress(Exception):
                await websocket.close(code=code, reason=reason)


async def _browser_to_module(websocket: WebSocket, socket: RemoteSocket) -> _End:
    """The browser's messages to the module. A slow module stops this loop,
    and the server then stops reading the browser."""
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                code = message.get("code") or 1005
                # A browser gone without a close went away: never an "error" of the app's.
                return _End(
                    "browser", _GOING_AWAY if code == 1006 else code, message.get("reason") or ""
                )
            text = message.get("text")
            data = text.encode() if text is not None else (message.get("bytes") or b"")
            if len(data) > MAX_SOCKET_MESSAGE_BYTES:
                return _End("nexus", _TOO_LARGE, "Message too large")
            await socket.send(SocketMessage(data, text=text is not None))
    except RemoteSocketClosed:
        await _sleep(_END_GRACE_SECONDS)  # the module's own close, if it sent one, wins
        return _End("nexus", _ERROR, "The app is gone")
    except (WebSocketDisconnect, OSError, RuntimeError):
        return _End("browser", _GOING_AWAY, "")


async def _module_to_browser(websocket: WebSocket, socket: RemoteSocket) -> _End:
    """The app's messages to the browser. A slow browser stops this loop, and
    the module's app then waits in its ``send``."""
    while True:
        message = await socket.receive()
        if message.closed:
            return _End("module", message.code, message.reason)
        try:
            if message.text:
                await websocket.send_text(message.data.decode())
            else:
                await websocket.send_bytes(message.data)
        except UnicodeDecodeError:
            return _End("nexus", 1007, "Invalid UTF-8")
        except (WebSocketDisconnect, OSError, RuntimeError):
            return _End("browser", _GOING_AWAY, "")


async def _watch_grant(grant: str, module_id: str, app: str) -> _End:
    """The grant, read again every GRANT_RECHECK_SECONDS: revoked, expired, or
    of a suspended user, it ends the socket (1008). A check that fails (IAM
    not there) is tried again at the next tick: only GRANT_CHECK_FAILURES in
    a row end it (1011), so that one IAM error does not close every socket of
    the worker at once."""
    failures = 0
    while True:
        await _sleep(GRANT_RECHECK_SECONDS)
        try:
            granted = await asyncio.to_thread(read_remote_app_grant, grant)
        except Exception:
            failures += 1
            _log.warning(
                "A remote app's grant could not be checked (%d in a row)", failures, exc_info=True
            )
            if failures >= GRANT_CHECK_FAILURES:
                return _End("nexus", _ERROR, "The app link could not be checked")
            continue
        failures = 0
        if (
            granted is None
            or (granted.module_id, granted.app) != (module_id, app)
            or granted.view is not None
        ):
            return _End("nexus", _POLICY, _EXPIRED)


# -- logs ---------------------------------------------------------------------


class RedactGrantFilter(logging.Filter):
    """Hides credentials in uvicorn's access log, whose third argument is the
    path with its query: a remote app's grant, and the value of a credential
    parameter such as the app-html routes' ``?token=``."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], redact_request_target(args[2]), *args[3:])
        return True


class RedactWebSocketGrantFilter(logging.Filter):
    """Hides credentials in uvicorn's WebSocket lines on ``uvicorn.error``
    (``'%s - "WebSocket %s" [accepted]'``, ``403``, a denial's status), whose
    second argument is the path with its query."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if (
            isinstance(record.msg, str)
            and '"WebSocket %s"' in record.msg
            and isinstance(args, tuple)
            and len(args) >= 2
            and isinstance(args[1], str)
        ):
            record.args = (args[0], redact_request_target(args[1]), *args[2:])
        return True


def redact_grants_in_access_log() -> None:
    """The access log, and uvicorn's WebSocket lines: never a grant."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactGrantFilter) for f in access.filters):
        access.addFilter(RedactGrantFilter())
    error = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, RedactWebSocketGrantFilter) for f in error.filters):
        error.addFilter(RedactWebSocketGrantFilter())


class RemoteAppPreflight:
    """Answers CORS preflights of remote app pages (``Origin: null``) before
    the API's CORS middleware, which allows only the Nexus origins. Allowing
    any origin is safe here: no request to these routes carries a cookie or
    an Authorization, only the grant in its URL."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "OPTIONS"
            or not scope["path"].startswith(GRANT_ROUTE_PREFIX + "/")
        ):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if "access-control-request-method" not in headers:
            await self.app(scope, receive, send)
            return
        response = Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": ", ".join(METHODS),
                "Access-Control-Allow-Headers": headers.get("access-control-request-headers", ""),
                "Access-Control-Max-Age": "600",
            },
        )
        await response(scope, receive, send)
