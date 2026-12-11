"""Browser requests to an engine module's app (a bundled app, ``html:`` in its manifest).

* ``/app-module/<grant>/<module/path>/<app>/<file>`` serves the app, from the API
  origin and never from the Nexus web origin. The page runs sandboxed in an
  opaque origin (``sandbox.SANDBOX``): it holds no authority of any origin, the
  browser sends it no cookie, and the grant in its path is its only credential
  (an ``/app-html/`` link locked to the app's folder: ``app_html_access.py``,
  revocable, eight hours at most, checked again at every request). Relative
  URLs carry it. Browser files only: the asset map of the catalog.
* ``/app-html/<module/path>/<app>/<file>``, the catalog URL, after the
  ``/app-html/`` access check: the deployment's ``ABI_API_KEY`` (a script,
  in the Authorization header, never a ``?token=``) gets the file, sandboxed
  too; a user's link to one app is sent to a fresh grant URL, no longer than
  the link, unless it came in the query of a request
  from another site, through the web host's proxy too (``sandbox.planted_link``).
  A link to every app is refused. No cookie is set: a link opens the request it
  comes with, and nothing after it.

The page learns its workspace from its URL (``?workspace=``), never from the
window that frames it. An app whose page calls an API of its module as its user
declares those paths in its manifest (``api_paths``): its grant authenticates
there, and nowhere else (``services/auth/credentials.py``, the ``app`` kind).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import unquote_plus

from fastapi import FastAPI, HTTPException, Request
from fastapi.params import Depends
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from naas_abi.apps.nexus.apps.api.app.services.apps import links
from naas_abi.apps.nexus.apps.api.app.services.apps.sandbox import (
    SECURITY_HEADERS,
    planted_link,
    reinterpreted,
)
from naas_abi_core.apps.api.abi_api_key_auth import (
    extract_abi_api_token,
    extract_bearer_token,
    is_abi_api_token_valid,
)
from naas_abi_core.engine.nats_auth import APP_AUDIENCE, GRANT_KEY_PREFIX
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

GRANT_ROUTE_PREFIX = "/app-module"
_EXPIRED = "This app link has expired. Open the app again."
_NOT_FOUND = "App file not found"


def grant_root(grant: str, app_root: str) -> str:
    """Where the browser sees the app whose folder is ``app_root``
    (``/app-html/<module/path>/<app>/``): ends with ``/``."""
    return f"{GRANT_ROUTE_PREFIX}/{grant}/{app_root.removeprefix(links.APP_HTML_ROOT)}"


def _asset(path: str) -> tuple[str, str] | None:
    """``(file, app folder)`` of the browser file ``/app-html/`` serves at
    ``path`` (below ``/app-html/``); None for anything else."""
    from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary.apps__primary_adapter__FastAPI import (  # noqa: E501
        _scan_apps_html_assets,
    )

    if reinterpreted(path) or ".." in path.split("/"):
        return None
    try:
        found = _scan_apps_html_assets().get(path)
    except Exception:  # noqa: BLE001 - no engine loaded: no app is served
        return None
    if found is None or not Path(found[0]).is_file():
        return None
    return found


def _refused(status: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status, detail=detail, headers=SECURITY_HEADERS)


def _sandboxed_file(file: str) -> FileResponse:
    return FileResponse(file, headers=SECURITY_HEADERS)


async def serve_module_app(grant: str, path: str) -> Response:
    """A browser file of the app the grant opens."""
    link = None
    if grant.startswith(GRANT_KEY_PREFIX):
        link = await links.aopen_link(grant, APP_AUDIENCE)
    if link is None or not link.resource.startswith(links.APP_HTML_ROOT):
        raise _refused(401, _EXPIRED)
    found = _asset(path)
    if found is None:
        raise _refused(404, _NOT_FOUND)
    file, app_root = found
    if link.resource != app_root:  # another app's, or every app's
        raise _refused(401, _EXPIRED)
    return _sandboxed_file(file)


def _query_without_token(request: Request) -> str:
    raw = request.scope.get("query_string", b"").decode("latin-1")
    kept = [
        part for part in raw.split("&") if part and unquote_plus(part.partition("=")[0]) != "token"
    ]
    return "&".join(kept)


async def serve_app_html(path: str, request: Request) -> Response:
    """The catalog URL: the file for the deployment's key, a grant URL for a
    user's link (see the module docstring)."""
    token = extract_abi_api_token(request)
    found = _asset(path)
    # The deployment's key counts from the Authorization header only (F7).
    if is_abi_api_token_valid(extract_bearer_token(request)):
        if found is None:
            raise _refused(404, _NOT_FOUND)
        return _sandboxed_file(found[0])
    if planted_link(request, token):
        raise _refused(403, "Open this app from Nexus")
    link = await links.aopen_link(token or "", APP_AUDIENCE)
    # A link to one app only: a link to every app (resource /app-html/) would
    # become a grant that acts as its user on this app's api_paths, with no
    # module:OpenApp asked on the app. Nexus makes no such link any more.
    if (
        link is None
        or not link.resource.startswith(links.APP_HTML_ROOT)
        or link.resource == links.APP_HTML_ROOT
    ):
        raise _refused(401, "Invalid authentication credentials")
    if found is None:
        raise _refused(404, _NOT_FOUND)
    _file, app_root = found
    if app_root != link.resource:
        raise _refused(401, "Invalid authentication credentials")
    from naas_abi.apps.nexus.apps.api.app.services.apps import app_html_access

    try:
        grant, _ = await asyncio.to_thread(
            app_html_access.mint_app_html_access_token,
            user_id=link.user_id,
            path_prefix=app_root,
            not_after=link.expires_at,
            view=link.view,
        )
    except ValueError as exc:
        raise _refused(401, str(exc)) from exc
    except links.LinkLimitReached as exc:
        raise _refused(429, str(exc)) from exc
    except links.LinksUnavailable as exc:
        raise _refused(503, str(exc)) from exc
    except PermissionDeniedError as exc:
        raise _refused(403, str(exc)) from exc
    rest = (links.APP_HTML_ROOT + path)[len(app_root) :]
    query = _query_without_token(request)
    target = grant_root(grant, app_root) + rest
    return RedirectResponse(f"{target}?{query}" if query else target, status_code=307)


def add_routes(app: FastAPI, *, dependencies: Sequence[Depends] = ()) -> None:
    """``/app-module/`` (its grant is its credential) and ``/app-html/``
    (``dependencies``: its access check)."""
    app.add_api_route(
        f"{GRANT_ROUTE_PREFIX}/{{grant}}/{{path:path}}",
        serve_module_app,
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    app.add_api_route(
        "/app-html/{path:path}",
        serve_app_html,
        methods=["GET"],
        dependencies=list(dependencies),
    )


# Request headers a sandboxed page may send its app's API: its grant and a body.
_PAGE_HEADERS = ("authorization", "content-type", "accept", "accept-language", "range")
_PAGE_METHODS = "GET, HEAD, POST, PUT, PATCH, DELETE"


class AppApiFromSandbox:
    """CORS for a bundled app's page (``Origin: null``, an opaque origin) on the
    API paths an app declares, and nowhere else. Outside the API's own CORS
    middleware, which allows the Nexus origins only. ``*`` and never
    credentials: such a request carries no cookie, only the app's grant, which
    reaches those paths alone (``credentials.accepts``)."""

    def __init__(self, app: ASGIApp, paths: Callable[[], tuple[str, ...]] | None = None) -> None:
        self.app = app
        self._paths = paths

    def _declared(self) -> tuple[str, ...]:
        if self._paths is not None:
            return self._paths()
        from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary.apps__primary_adapter__FastAPI import (  # noqa: E501
            all_app_api_paths,
        )

        return all_app_api_paths()

    def _applies(self, scope: Scope) -> dict[str, str] | None:
        if scope["type"] != "http":
            return None
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if headers.get("origin", "").strip() != "null":
            return None
        path = str(scope.get("path") or "")
        for prefix in self._declared():
            if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                return headers
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = self._applies(scope)
        if headers is None:
            await self.app(scope, receive, send)
            return
        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            asked = [
                h.strip().lower()
                for h in headers.get("access-control-request-headers", "").split(",")
            ]
            allowed = ", ".join(h for h in asked if h in _PAGE_HEADERS)
            response = Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": _PAGE_METHODS,
                    "Access-Control-Allow-Headers": allowed,
                    "Access-Control-Max-Age": "600",
                },
            )
            await response(scope, receive, send)
            return

        started = False

        async def send_with_cors(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                kept = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if not k.lower().startswith(b"access-control-allow-")
                ]
                kept.append((b"access-control-allow-origin", b"*"))
                kept.append((b"access-control-expose-headers", b"*"))
                message = {**message, "headers": kept}
            await send(message)

        try:
            await self.app(scope, receive, send_with_cors)
        except Exception:
            # Starlette's outermost middleware answers an unhandled error without
            # this CORS: the page would read "Failed to fetch", not its API's 500.
            # Answered here, and raised on so it is logged as before.
            if not started:
                await JSONResponse(
                    {"detail": "Internal Server Error"},
                    status_code=500,
                    headers={"Access-Control-Allow-Origin": "*"},
                )(scope, receive, send)
            raise
