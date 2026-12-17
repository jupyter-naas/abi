"""Tests for the /app-html credential helpers and middleware: links only."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from naas_abi_core.apps.api.app_html_auth import (
    AppHtmlAuthMiddleware,
    clear_app_html_token_validators,
    extract_app_html_token,
    is_app_html_request_authorized,
    register_app_html_token_validator,
    routed_path,
)
from starlette.requests import Request
from starlette.websockets import WebSocketDisconnect


@pytest.fixture(autouse=True)
def _reset_validators() -> Iterator[None]:
    clear_app_html_token_validators()
    yield
    clear_app_html_token_validators()


# The shared deployment key of earlier releases, spelled in two parts: nothing
# reads the variable now, and the tests prove its old value opens nothing.
RETIRED_KEY_VARIABLE = "ABI_API" + "_KEY"


@pytest.fixture()
def old_key(monkeypatch: pytest.MonkeyPatch) -> str:
    """The variable of the old shared key, still set in the environment."""
    key = "an-old-deployment-key"
    monkeypatch.setenv(RETIRED_KEY_VARIABLE, key)
    return key


def test_extract_app_html_token_from_header_and_query() -> None:
    header_scope = {
        "type": "http",
        "method": "GET",
        "path": "/app-html/axi/devops/host/",
        "headers": [(b"authorization", b"Bearer header-token")],
        "query_string": b"",
    }
    query_scope = {
        "type": "http",
        "method": "GET",
        "path": "/app-html/axi/devops/host/",
        "headers": [],
        "query_string": b"token=query-token",
    }
    assert extract_app_html_token(Request(header_scope)) == "header-token"
    assert extract_app_html_token(Request(query_scope)) == "query-token"


def test_a_cookie_is_no_app_html_credential() -> None:
    """Gn4: a link once planted the ``abi_app_html_token`` cookie from any
    ``?token=``, so a crafted URL signed its victim into someone else's grant.
    No cookie is a credential of ``/app-html/`` any more."""
    cookie_scope = {
        "type": "http",
        "method": "GET",
        "path": "/app-html/axi/devops/host/",
        "headers": [(b"cookie", b"abi_app_html_token=cookie-token")],
        "query_string": b"",
    }
    assert extract_app_html_token(Request(cookie_scope)) is None


def test_app_html_middleware_stamps_no_cookie_for_a_link() -> None:
    """Gn4: a ``?token=`` link opens the request it comes with and nothing
    after it: no cookie carries it to the next request."""

    def _accept_jwt(token: str, request: Request) -> bool:
        return token == "jwt-ok" and routed_path(request).startswith("/app-html/")

    register_app_html_token_validator(_accept_jwt)

    app = FastAPI()
    app.add_middleware(AppHtmlAuthMiddleware)

    @app.get("/app-html/{path:path}")
    def _html(path: str) -> dict[str, str]:
        return {"path": path}

    client = TestClient(app)
    first = client.get("/app-html/report/counter_uas/map/?token=jwt-ok")
    assert first.status_code == 200
    assert "set-cookie" not in first.headers

    client.cookies.set("abi_app_html_token", "jwt-ok")
    second = client.get("/app-html/report/counter_uas/reports.json")
    assert second.status_code == 401


def test_a_websocket_under_app_html_needs_a_credential() -> None:
    """Fn2: the guard covers every ASGI scope under ``/app-html/``, a
    WebSocket's included, not only HTTP requests."""
    register_app_html_token_validator(lambda token, request: token == "abi_gk_link")
    app = FastAPI()
    app.add_middleware(AppHtmlAuthMiddleware)

    @app.websocket("/app-html/{path:path}")
    async def _socket(websocket: WebSocket, path: str) -> None:
        await websocket.accept()
        await websocket.send_text(path)
        await websocket.close()

    with TestClient(app).websocket_connect(
        "/app-html/axi/devops/live", headers={"Authorization": "Bearer abi_gk_link"}
    ) as socket:
        assert socket.receive_text() == "axi/devops/live"
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        TestClient(app).websocket_connect("/app-html/axi/devops/live") as socket,
    ):
        socket.receive_text()
    assert refused.value.code == 1008


def test_app_html_middleware_refuses_the_old_shared_key(old_key: str) -> None:
    """The old key value gets 401, in the header and in ``?token=``, and no
    cookie: the engine has no shared key."""
    app = FastAPI()
    app.add_middleware(AppHtmlAuthMiddleware)

    @app.get("/app-html/{path:path}")
    def _html(path: str) -> dict[str, str]:
        return {"path": path}

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"ok": "1"}

    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/app-html/axi/devops/host/").status_code == 401
    by_header = client.get(
        "/app-html/axi/devops/host/", headers={"Authorization": f"Bearer {old_key}"}
    )
    assert by_header.status_code == 401
    by_query = client.get(f"/app-html/axi/devops/host/?token={old_key}")
    assert by_query.status_code == 401
    assert "abi_app_html_token" not in by_query.headers.get("set-cookie", "")
    # Preflight must not require a token (CORS).
    assert client.options("/app-html/axi/devops/host/").status_code in {200, 405}


def test_a_link_still_opens_app_html_while_the_old_key_is_set(old_key: str) -> None:
    def _accept_link(token: str, request: Request) -> bool:
        return token == "abi_gk_link"

    register_app_html_token_validator(_accept_link)
    client = TestClient(_app_html_app())

    assert client.get("/app-html/a/?token=abi_gk_link").status_code == 200
    assert client.get(f"/app-html/a/?token={old_key}").status_code == 401


def test_nothing_passes_without_a_registered_validator() -> None:
    client = TestClient(_app_html_app())
    for token in ("abi", "abi_gk_link", "x"):
        assert client.get(f"/app-html/a/?token={token}").status_code == 401


def test_app_html_middleware_accepts_registered_jwt_validator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    def _accept_jwt(token: str, request: Request) -> bool:
        return token == "jwt-ok" and request.url.path.startswith("/app-html/")

    register_app_html_token_validator(_accept_jwt)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/app-html/axi/devops/host/",
        "headers": [(b"authorization", b"Bearer jwt-ok")],
        "query_string": b"",
    }
    assert is_app_html_request_authorized(Request(scope)) is True

    bad_scope = {
        "type": "http",
        "method": "GET",
        "path": "/app-html/axi/devops/host/",
        "headers": [(b"authorization", b"Bearer wrong")],
        "query_string": b"",
    }
    assert is_app_html_request_authorized(Request(bad_scope)) is False


def test_a_link_is_checked_once_per_request_and_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A validator asks IAM, synchronously: the middleware runs it in a thread
    (not on the loop that serves everyone) and once per request."""
    import asyncio
    import threading

    calls: list[tuple[str, bool]] = []

    def _validator(token: str, request: Request) -> bool:
        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False
        calls.append((threading.current_thread().name, on_loop))
        return token == "link-ok"

    register_app_html_token_validator(_validator)
    app = FastAPI()
    app.add_middleware(AppHtmlAuthMiddleware)

    @app.get("/app-html/{path:path}")
    def _html(path: str) -> dict[str, str]:
        return {"path": path}

    client = TestClient(app)
    response = client.get("/app-html/axi/devops/host/?token=link-ok")
    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0][1] is False  # no running loop in the thread that validated
    assert client.get("/app-html/axi/?token=nope").status_code == 401
    assert len(calls) == 2


def _app_html_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(AppHtmlAuthMiddleware)

    @app.get("/app-html/{path:path}")
    def _html(path: str) -> dict[str, str]:
        return {"path": path}

    return app


def test_app_html_access_keeps_the_routed_path_whatever_the_host(old_key: str) -> None:
    """The check covers the path the router serves, whatever ``Host`` says."""
    client = TestClient(_app_html_app(), base_url="http://abi.local")
    for host in ("abi.local/elsewhere?q=", "abi.local/health#", "abi.local"):
        response = client.get(
            "/app-html/x/apps/x_proxy/index.html", headers={"host": host}
        )
        assert response.status_code in {400, 401}, host
        assert "path" not in response.text


def _url_showing(url: object) -> property:
    def shown(self: Request) -> object:
        return url

    return property(shown)


def test_app_html_access_keeps_the_routed_path_when_the_url_differs(
    old_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``request.url`` that names another path changes nothing: the middleware
    and the validators decide on the path the router serves."""
    from starlette.datastructures import URL

    seen: list[str] = []

    def _validator(token: str, request: Request) -> bool:
        seen.append(routed_path(request))
        return token == "link-for-a" and routed_path(request).startswith("/app-html/a/")

    register_app_html_token_validator(_validator)
    client = TestClient(_app_html_app())
    for shown in ("http://abi.local/health", "http://abi.local/app-html/a/x"):
        monkeypatch.setattr(Request, "url", _url_showing(URL(shown)))
        assert client.get("/app-html/b/secret.html").status_code == 401
        assert client.get("/app-html/b/secret.html?token=link-for-a").status_code == 401
        assert client.get("/app-html/a/page.html?token=link-for-a").status_code == 200
    assert set(seen) == {"/app-html/b/secret.html", "/app-html/a/page.html"}
