"""Routes a module mounts answer only callers with a credential a registered
validator accepts (no shared key), unless the module opts out; the check follows the router's own
choice of route."""

from __future__ import annotations

import pytest
from fastapi import APIRouter, FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from naas_abi_core.apps.api import app_html_auth
from naas_abi_core.apps.api.module_routes import mount_module_apis
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.websockets import WebSocketDisconnect

# The old shared key: its variable is spelled in two parts, as nothing reads it.
OLD_KEY = "deployment-key"
RETIRED_KEY_VARIABLE = "ABI_API" + "_KEY"
LINK = "abi_gk_vouched"
ORIGIN = "https://app.example.test"


class Datasets:
    """Mounts a data router and a sub-application."""

    unguarded_api_paths: tuple[str, ...] = ()

    def api(self, app: FastAPI) -> None:
        router = APIRouter()

        @router.get("/rows/{name}")
        def rows(name: str) -> dict:
            return {"rows": [name]}

        @router.get("/secret")
        def secret() -> dict:
            return {"secret": True}

        app.include_router(router, prefix="/api/datasets")
        app.mount(
            "/api/datasets-files",
            FastAPI(routes=[Route("/f", lambda r: PlainTextResponse("file"))]),
        )


class Logos:
    """Serves images to anyone, and says so."""

    unguarded_api_paths = ("/api/logos",)

    def api(self, app: FastAPI) -> None:
        app.add_api_route("/api/logos/{name}", lambda name: {"logo": name})
        app.add_api_route("/app-html/logos/page", lambda: {"page": True})


class SelfChecking:
    """Checks every caller itself, like the Nexus API."""

    api_checks_its_callers = True

    def api(self, app: FastAPI) -> None:
        app.add_api_route("/api/auth/login", lambda: {"login": True}, methods=["POST"])
        app.add_api_route("/api/own/{name}", lambda name: {"own": name})


class Terminal:
    """Mounts a WebSocket route, as a module's ``api(app)`` may."""

    def api(self, app: FastAPI) -> None:
        @app.websocket("/api/terminal/ws")
        async def terminal(websocket: WebSocket) -> None:
            await websocket.accept()
            await websocket.send_text("ready")
            await websocket.close()


@pytest.fixture
def c(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv(RETIRED_KEY_VARIABLE, OLD_KEY)
    monkeypatch.setattr(
        app_html_auth,
        "_EXTRA_APP_HTML_TOKEN_VALIDATORS",
        [lambda token, request: token == LINK],
    )
    app = FastAPI()
    app.add_middleware(CORSMiddleware, allow_origins=[ORIGIN])

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    mount_module_apis(app, [Datasets(), Logos(), SelfChecking(), Terminal()])
    return TestClient(app)


def test_module_routes_keep_to_callers_with_a_credential(c: TestClient) -> None:
    key = {"Authorization": f"Bearer {LINK}"}

    assert c.get("/api/datasets/rows/a").status_code == 401
    assert (
        c.get("/api/datasets/rows/a", headers={"Authorization": "Bearer x"}).status_code
        == 401
    )
    assert c.get("/api/datasets-files/f").status_code == 401
    assert c.get("/api/datasets/rows/a", headers=key).json() == {"rows": ["a"]}
    assert c.get("/api/datasets-files/f", headers=key).text == "file"


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("/api/datasets/rows/%23a", {}),
        ("/api/datasets/rows/a%3Fb", {}),
        ("/api/datasets/secret", {"Host": "x#"}),
        ("/api/datasets/secret", {"Host": "x?"}),
        ("/api/datasets/secret", {"Host": "x/elsewhere?q="}),
        ("/api/datasets/secret/", {}),
    ],
)
def test_module_routes_keep_to_the_route_the_router_picks(
    c: TestClient, path: str, headers: dict[str, str]
) -> None:
    response = c.get(path, headers=headers)

    assert response.status_code in (401, 307), response.text
    assert "secret" not in response.text and "rows" not in response.text


def test_module_routes_keep_their_explicit_opt_outs(c: TestClient) -> None:
    assert c.get("/api/logos/acme").json() == {"logo": "acme"}
    assert c.post("/api/auth/login").json() == {"login": True}
    assert c.get("/api/own/a").json() == {"own": "a"}
    # The engine's own routes and /app-html/ (its own middleware) are not the
    # module guard's.
    assert c.get("/health").status_code == 200
    assert c.get("/app-html/logos/page").status_code == 200


def test_module_route_refusals_keep_their_cors_headers(c: TestClient) -> None:
    response = c.get("/api/datasets/secret", headers={"Origin": ORIGIN})

    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == ORIGIN


def test_the_old_shared_key_gets_401_on_module_routes(c: TestClient) -> None:
    """The old key value opens no guarded route, in the header or ``?token=``."""
    old = {"Authorization": f"Bearer {OLD_KEY}"}

    assert c.get("/api/datasets/rows/a", headers=old).status_code == 401
    assert c.get("/api/datasets-files/f", headers=old).status_code == 401
    assert c.get(f"/api/datasets/secret?token={OLD_KEY}").status_code == 401


def test_without_a_registered_validator_no_credential_passes(
    c: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_html_auth, "_EXTRA_APP_HTML_TOKEN_VALIDATORS", [])

    for token in (LINK, OLD_KEY):
        response = c.get(
            "/api/datasets/rows/a", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 401, token


def test_a_module_websocket_route_opens_with_a_token_and_closes_without(
    c: TestClient,
) -> None:
    # A page sends ``?token=``: the app-html cookie is on /app-html/ only.
    with c.websocket_connect(f"/api/terminal/ws?token={LINK}") as ws:
        assert ws.receive_text() == "ready"

    for path in (
        "/api/terminal/ws",
        "/api/terminal/ws?token=wrong",
        f"/api/terminal/ws?token={OLD_KEY}",
    ):
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            c.websocket_connect(path) as ws,
        ):
            ws.receive_text()
        assert closed.value.code == 1008
