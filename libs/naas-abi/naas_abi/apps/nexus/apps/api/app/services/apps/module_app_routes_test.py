"""Bundled module apps run sandboxed, off the Nexus web origin (#904 G2, Gn4).

``/app-module/<grant>/<module/path>/<app>/<file>`` serves an engine module's
app the way ``/app-remote/`` serves a remote one: from the API origin, in an
opaque origin (a ``sandbox`` CSP without ``allow-same-origin``), the grant in
the path its only credential. ``/app-html/`` answers the deployment's key with
the file, sandboxed too, and sends a user's link to a grant URL.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.apps import app_html_access, module_app_routes
from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary import (
    apps__primary_adapter__FastAPI as catalog,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.grant import (
    mint_remote_app_grant,
    redact_grant_path,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi_core.apps.api.abi_api_key_auth import (
    AppHtmlAbiKeyMiddleware,
    clear_app_html_token_validators,
    require_abi_api_token,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService

API_KEY = "the-deployments-key-6e2b9d4f1a8c7035"
BOARD = "/app-html/acme/ops/board/"
CHART = "/app-html/acme/ops/chart/"


@pytest.fixture(autouse=True)
def iam(monkeypatch):
    service = IAMService(IAMStoreMemory())
    service.bootstrap()
    previous = credentials.configure_iam(lambda: service)
    monkeypatch.setenv("ABI_API_KEY", API_KEY)
    clear_app_html_token_validators()
    app_html_access.register_nexus_app_html_jwt_auth()
    yield service
    clear_app_html_token_validators()
    credentials.configure_iam(previous)


@pytest.fixture(autouse=True)
def apps(tmp_path: Path, monkeypatch) -> Path:
    """Two apps of module ``acme.ops``: their browser files, and a server file
    the asset map leaves out."""
    files = {
        "board/index.html": "<script src='app.js'></script>",
        "board/app.js": "console.log('board')",
        "board/server.py": "SECRET = 1",
        "chart/index.html": "<p>chart</p>",
    }
    assets: dict[str, tuple[str, str]] = {}
    for rel, body in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        if not rel.endswith(".py"):
            app = rel.split("/")[0]
            assets[f"acme/ops/{rel}"] = (str(path), f"/app-html/acme/ops/{app}/")
    monkeypatch.setattr(catalog, "_scan_apps_html_assets", lambda: assets)
    monkeypatch.setattr(
        catalog, "_scan_apps_html_paths", lambda: {k: v[0] for k, v in assets.items()}
    )
    return tmp_path


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(AppHtmlAbiKeyMiddleware)
    module_app_routes.add_routes(app, dependencies=[Depends(require_abi_api_token)])
    return TestClient(app, follow_redirects=False)


def _link(root: str = BOARD, user_id: str = "u-1") -> str:
    token, _ = app_html_access.mint_app_html_access_token(user_id=user_id, path_prefix=root)
    return token


def _sandboxed(response) -> None:
    policy = response.headers["content-security-policy"]
    assert policy.startswith("sandbox allow-scripts")
    assert "allow-same-origin" not in policy
    assert "allow-popups-to-escape-sandbox" not in policy
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"


# -- G2: every file of a bundled app runs sandboxed -------------------------------


def test_the_deployments_key_gets_the_file_sandboxed():
    response = _client().get(
        "/app-html/acme/ops/board/index.html", headers={"Authorization": f"Bearer {API_KEY}"}
    )
    assert response.status_code == 200
    assert "app.js" in response.text
    _sandboxed(response)


def test_the_deployments_key_is_no_query_credential():
    """F7: ``?token=<ABI_API_KEY>`` opens nothing, even on the route itself
    (no middleware, no dependency in front): the key is a header credential."""
    bare = FastAPI()
    module_app_routes.add_routes(bare)
    for client in (_client(), TestClient(bare, follow_redirects=False)):
        refused = client.get(f"/app-html/acme/ops/board/index.html?token={API_KEY}")
        assert refused.status_code == 401, refused.text
        assert "app.js" not in refused.text
    answered = TestClient(bare).get(
        "/app-html/acme/ops/board/index.html", headers={"Authorization": f"Bearer {API_KEY}"}
    )
    assert answered.status_code == 200


def test_the_key_in_a_web_host_link_opens_nothing():
    """F7 (review): the web host's proxy sends ``?token=<key>`` upstream twice,
    in the query and copied into ``Authorization: Bearer``. That bearer came
    from the URL: refused, on the route and behind the middleware."""
    bare = FastAPI()
    module_app_routes.add_routes(bare)
    copied = {"Authorization": f"Bearer {API_KEY}"}
    for client in (_client(), TestClient(bare, follow_redirects=False)):
        refused = client.get(f"/app-html/acme/ops/board/index.html?token={API_KEY}", headers=copied)
        assert refused.status_code == 401, refused.text
        assert "app.js" not in refused.text


def test_a_grant_url_serves_the_app_sandboxed_from_its_own_path():
    grant = _link()
    client = _client()

    page = client.get(f"/app-module/{grant}/acme/ops/board/index.html")
    script = client.get(f"/app-module/{grant}/acme/ops/board/app.js")

    assert page.status_code == script.status_code == 200
    assert "app.js" in page.text and "board" in script.text
    _sandboxed(page)
    _sandboxed(script)
    assert "set-cookie" not in page.headers


def test_a_grant_opens_its_own_app_only():
    client = _client()
    grant = _link(BOARD)

    assert client.get(f"/app-module/{grant}/acme/ops/chart/index.html").status_code == 401
    assert client.get(f"/app-module/{_link(CHART)}/acme/ops/chart/index.html").status_code == 200


def test_no_other_credential_opens_a_grant_url():
    client = _client()
    remote = mint_remote_app_grant(user_id="u-1", module_id="acme.ops", app="board")
    for grant in (API_KEY, remote, "abi_gk_aaaaaaaaaaaaaaaa_nope", "nothing"):
        response = client.get(f"/app-module/{grant}/acme/ops/board/index.html")
        assert response.status_code == 401, grant
        _sandboxed(response)


def test_a_grant_url_serves_browser_files_only():
    client = _client()
    grant = _link()

    assert client.get(f"/app-module/{grant}/acme/ops/board/server.py").status_code == 404
    for sneaky in ("%2e%2e/chart/index.html", "..%5cchart/index.html"):
        assert client.get(f"/app-module/{grant}/acme/ops/board/{sneaky}").status_code == 404


def test_a_revoked_grant_stops_at_once(iam):
    from naas_abi_core.engine.call_context import (
        CallContext,
        service_account,
        use_call_context,
        user,
    )

    grant = _link()
    client = _client()
    assert client.get(f"/app-module/{grant}/acme/ops/board/index.html").status_code == 200
    with use_call_context(CallContext(principal=service_account("api"), on_behalf_of=user("u-1"))):
        iam.revoke_key("u-1", grant.split("_")[2])
    assert client.get(f"/app-module/{grant}/acme/ops/board/index.html").status_code == 401


def test_grant_paths_are_redacted_in_logs_and_traces():
    assert redact_grant_path("/app-module/abi_gk_x_y/acme/ops/board/") == (
        "/app-module/[grant]/acme/ops/board/"
    )


# -- Gn4: a link in a URL opens a grant URL, and only from Nexus ------------------


def test_a_users_link_is_sent_to_a_grant_url_without_its_token():
    link = _link()
    response = _client().get(
        f"/app-html/acme/ops/board/index.html?token={link}&view=week",
        headers={"Sec-Fetch-Site": "same-origin"},
    )

    assert response.status_code == 307
    location = response.headers["location"]
    assert location.startswith("/app-module/abi_gk_")
    assert location.endswith("/acme/ops/board/index.html?view=week")
    assert link not in location
    assert "set-cookie" not in response.headers
    grant = location.split("/")[2]
    followed = _client().get(location)
    assert followed.status_code == 200 and grant != link


def test_a_link_from_another_site_opens_nothing():
    """A crafted link carrying someone else's grant, clicked on another site,
    would sign its victim into that account's app: refused."""
    response = _client().get(
        f"/app-html/acme/ops/board/index.html?token={_link()}",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403
    assert "location" not in response.headers


def test_a_link_typed_or_sent_by_a_script_still_opens():
    for headers in ({"Sec-Fetch-Site": "none"}, {}):
        response = _client().get(
            f"/app-html/acme/ops/board/index.html?token={_link()}", headers=headers
        )
        assert response.status_code == 307, headers


def test_a_link_as_a_bearer_is_not_refused_from_another_site():
    """A header is set by a script the page runs, never by a crafted link."""
    response = _client().get(
        "/app-html/acme/ops/board/index.html",
        headers={"Authorization": f"Bearer {_link()}", "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 307


# -- a sandboxed page calls the API paths its app declares ------------------------


def _api_client() -> TestClient:
    from fastapi.middleware.cors import CORSMiddleware

    app = FastAPI()

    @app.get("/api/people/search")
    def search() -> dict[str, str]:
        return {"ok": "1"}

    @app.get("/api/workspaces")
    def workspaces() -> dict[str, str]:
        return {"ok": "1"}

    app.add_middleware(
        CORSMiddleware, allow_origins=["https://nexus.example"], allow_credentials=True
    )
    app.add_middleware(module_app_routes.AppApiFromSandbox, paths=lambda: ("/api/people",))
    return TestClient(app)


def test_a_sandboxed_page_may_call_its_apps_api():
    client = _api_client()
    preflight = client.options(
        "/api/people/search",
        headers={
            "Origin": "null",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type, x-evil",
        },
    )
    answer = client.get("/api/people/search", headers={"Origin": "null"})

    assert preflight.status_code == 204
    assert preflight.headers["access-control-allow-origin"] == "*"
    assert preflight.headers["access-control-allow-headers"] == "authorization, content-type"
    assert "access-control-allow-credentials" not in preflight.headers
    assert answer.status_code == 200
    assert answer.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in answer.headers


def test_no_other_api_path_answers_a_sandboxed_page():
    client = _api_client()
    preflight = client.options(
        "/api/workspaces",
        headers={"Origin": "null", "Access-Control-Request-Method": "GET"},
    )
    answer = client.get("/api/workspaces", headers={"Origin": "null"})
    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-origin" not in answer.headers


def test_nexus_itself_still_gets_its_credentialed_cors():
    answer = _api_client().get("/api/people/search", headers={"Origin": "https://nexus.example"})
    assert answer.headers["access-control-allow-origin"] == "https://nexus.example"
    assert answer.headers["access-control-allow-credentials"] == "true"


# What the web host's /app-html/ proxy forwards (W/src/app/app-html/[...path]/route.ts):
# the query as sent, ?token= copied into Authorization, and the Sec-Fetch-* headers.
def _through_the_web_proxy(link: str, site: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {link}", "Sec-Fetch-Site": site, "Sec-Fetch-Dest": "document"}


def test_a_link_from_another_site_opens_nothing_through_the_web_host():
    """Review of #911: the proxy copies ?token= into Authorization, which made
    the link look like a header a script set."""
    link = _link()
    response = _client().get(
        f"/app-html/acme/ops/board/index.html?token={link}",
        headers=_through_the_web_proxy(link, "cross-site"),
    )
    assert response.status_code == 403
    assert "location" not in response.headers


def test_a_link_opened_from_nexus_through_the_web_host_still_opens():
    link = _link()
    for site in ("same-origin", "same-site", "none"):
        response = _client().get(
            f"/app-html/acme/ops/board/index.html?token={link}",
            headers=_through_the_web_proxy(link, site),
        )
        assert response.status_code == 307, site


def test_a_link_to_every_app_is_not_turned_into_one_apps_grant(iam):
    """Review of #911: re-minting it would make a per-app grant, which acts as
    its user on the app's api_paths, without module:OpenApp on that app."""
    every, _ = app_html_access.mint_app_html_access_token(user_id="u-1")
    keys = len(iam.store.list_keys("u-1"))

    response = _client().get(
        f"/app-html/acme/ops/board/index.html?token={every}", headers={"Sec-Fetch-Site": "none"}
    )

    assert response.status_code == 401
    assert len(iam.store.list_keys("u-1")) == keys  # nothing minted


@pytest.mark.parametrize(
    "refusal, status",
    [("unavailable", 503), ("denied", 403), ("limit", 429), ("expired", 401)],
)
def test_a_link_that_cannot_be_made_is_answered_with_its_reason(monkeypatch, refusal, status):
    from naas_abi.apps.nexus.apps.api.app.services.apps import links
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    errors = {
        "unavailable": links.LinksUnavailable("no IAM"),
        "denied": PermissionDeniedError(message="A credential with a limit cannot make a link"),
        "limit": links.LinkLimitReached("too many"),
        "expired": ValueError("expired"),
    }
    link = _link()

    def refuse(**_fields):
        raise errors[refusal]

    monkeypatch.setattr(app_html_access, "mint_app_html_access_token", refuse)
    response = _client().get(f"/app-html/acme/ops/board/index.html?token={link}")
    assert response.status_code == status
    _sandboxed(response)


def test_a_sandboxed_page_reads_its_apis_server_error():
    """An unhandled error is answered by Starlette's outermost middleware: the
    page would see "Failed to fetch", not its API's 500."""
    from fastapi.middleware.cors import CORSMiddleware

    app = FastAPI()

    @app.get("/api/people/config")
    def broken() -> dict[str, str]:
        raise RuntimeError("Cannot read config.yaml")

    app.add_middleware(CORSMiddleware, allow_origins=["https://nexus.example"])
    app.add_middleware(module_app_routes.AppApiFromSandbox, paths=lambda: ("/api/people",))
    client = TestClient(app, raise_server_exceptions=False)

    answer = client.get("/api/people/config", headers={"Origin": "null"})

    assert answer.status_code == 500
    assert answer.headers["access-control-allow-origin"] == "*"
    assert "Cannot read" not in answer.text  # no detail of the error leaks
