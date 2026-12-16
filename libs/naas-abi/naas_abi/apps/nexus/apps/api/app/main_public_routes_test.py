"""Every Nexus route needs a signed-in caller unless it is listed here.

A new route that forgets its auth dependency fails this test instead of
shipping open to the internet. So do a new mount (static files, an ASGI app)
and a module path left outside the engine's credential check
(``unguarded_api_paths``, ``api_checks_its_callers``): #904 An5.
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from naas_abi import ABIModule, NexusConfig

# (method, path) -> why it is reachable without a session.
PUBLIC_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/health"): "liveness probe",
    ("GET", "/api/tenant"): "branding for the login page",
    ("GET", "/api/organizations/slug/{slug}/branding"): "org login page branding",
    ("POST", "/api/iam/token"): "OAuth2 token endpoint: a personal API key is the credential",
    ("GET", "/api/auth/avatar/{filename}"): "avatar images used in <img> tags",
    ("GET", "/api/auth/oidc/providers"): "the identity providers a login page offers",
    ("POST", "/api/auth/oidc/route"): "which identity provider an email signs in with",
    ("GET", "/api/auth/oidc/login"): "starts a sign-in at an identity provider",
    ("GET", "/api/auth/oidc/callback"): "the identity provider's redirect back",
    ("GET", "/api/auth/oidc/session"): "the session cookie's user, checked by the route",
    ("POST", "/api/auth/oidc/logout"): "ends the session cookie's session, CSRF-checked",
    ("POST", "/api/auth/oidc/web-pass"): (
        "a pass for the web app's server routes, for the session cookie's user, CSRF-checked"
    ),
    ("GET", "/api/auth/oidc/web-pass"): "whose web pass this is: the pass is the credential",
    ("GET", "/api/auth/avatar/user/{user_id}"): "account pictures (My Files) in <img> tags",
    ("GET", "/api/auth/avatar/user/{user_id}/org"): "organization member pictures (My Files)",
    ("GET", "/api/auth/avatar/user/{user_id}/org/{org_id}"): "per-org member pictures",
    (
        "GET",
        "/api/workspaces/{workspace_id}/logo",
    ): "workspace logos (Workspace Files) in <img> tags",
    (
        "GET",
        "/api/organizations/{org_id}/logo/{kind}",
    ): "organization logos (Organization Files) in <img> tags and the login page",
    ("GET", "/app-preview/{token}"): "capability URL (signed preview token)",
    ("GET", "/app-preview/{token}/{path:path}"): "capability URL (signed preview token)",
    **{
        (method, "/app-remote/{grant}/{module_id}/{app}/{path:path}"): (
            "capability URL (signed remote app grant)"
        )
        for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
    },
    ("GET", "/app-remote/{grant}/{module_id}/{app}"): "capability URL (signed remote app grant)",
    ("HEAD", "/app-remote/{grant}/{module_id}/{app}"): "capability URL (signed remote app grant)",
    **{
        (method, path): (
            "capability URL (signed app-html access token, checked by its middleware); "
            "every method: the user's request is redirected to a grant link, a request "
            "with no user is refused"
        )
        for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
        for path in (
            "/app-html/remote/{module_id}/{app}/{path:path}",
            "/app-html/remote/{module_id}/{app}",
        )
    },
    ("GET", "/app-html/{path:path}"): (
        "capability URL (signed app-html access token, checked by its middleware)"
    ),
    **{
        (method, "/app-module/{grant}/{path:path}"): (
            "capability URL (an app's grant, in its path: a bundled app, sandboxed)"
        )
        for method in ("GET", "HEAD")
    },
    ("GET", "/provider-logos/{provider_id}"): "static provider logos",
    ("GET", "/logos/{path:path}"): (
        "the platform's logos: package files and storage/logos, nothing a user uploads"
    ),
    ("GET", "/api/apps/pages-sso/jwks.json"): (
        "the public keys Pages portals verify their tokens with (a JWKS is public)"
    ),
    **{
        (method, "/idp/{path:path}"): (
            "the built-in identity provider's pages and endpoints (a login has no user yet)"
        )
        for method in ("GET", "POST")
    },
}

# Mounted ASGI apps, which no route dependency guards: path -> why it is open.
PUBLIC_MOUNTS: dict[str, str] = {
    "/avatars": "the default avatars shipped in the package (api/public/avatars)",
    "/organizations": "the organization logos shipped in the package (api/public/organizations)",
    "/uploads": (
        "legacy branding files (fonts, logos) an operator placed in api/uploads; "
        "no route writes there"
    ),
    "/ws": (
        "Socket.IO: its connect handler takes a session and nothing else, every "
        "room join asks IAM, and connected sockets are checked again on a schedule"
    ),
}

# Modules whose own API is outside the engine's credential check, by the path
# they declare in ``unguarded_api_paths`` (module, path) -> why.
PUBLIC_MODULE_PATHS: dict[tuple[str, str], str] = {
    (
        "naas_abi_marketplace.domains.intelligence.modules.people",
        "/api/people/portraits",
    ): "portraits pages embed in <img> tags",
    (
        "naas_abi_marketplace.domains.intelligence.modules.people.apps.people",
        "/api/people",
    ): "the people app's router checks its caller itself",
    (
        "naas_abi_marketplace.domains.intelligence.modules.organizations",
        "/api/organizations/logos",
    ): "organization logos pages embed in <img> tags",
    (
        "naas_abi_marketplace.domains.personnel",
        "/api/personnel-cockpit",
    ): "the cockpit router checks its caller (a member of the workspace)",
    (
        "naas_abi_marketplace.domains.personnel.apps.cockpit",
        "/api/personnel-cockpit",
    ): "the cockpit router checks its caller (a member of the workspace)",
}

# Modules that check every caller of their API themselves (``api_checks_its_callers``).
MODULES_CHECKING_THEIR_CALLERS: dict[str, str] = {
    "naas_abi": "Nexus: its routes and mounts are the ones this test checks",
}

# The packages whose modules a deployment of this repository loads.
MODULE_PACKAGES = (
    "naas_abi",
    "naas_abi_core",
    "naas_abi_marketplace",
    "naas_abi_sdk",
    "naas_abi_idp",
    "naas_abi_apps",
    "naas_abi_platform",
)

SUPERADMIN_ONLY = {
    ("POST", "/api/ollama/pull"),
    ("POST", "/api/ollama/ensure-ready"),
}


def _dependency_calls(dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependency_calls(dependency)


@pytest.fixture(scope="module")
def app() -> FastAPI:
    """Nexus as ``create_app`` builds it: its routes, its static mounts and the
    Socket.IO app."""
    config = SimpleNamespace(configuration=SimpleNamespace(nexus_config=NexusConfig()))
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app import main

        app = FastAPI()
        main._register_routes(app)
        main._mount_static_assets(app)
        main.init_websocket(app)
    return app


@pytest.fixture(scope="module")
def routes(app: FastAPI) -> dict[tuple[str, str], set]:
    table: dict[tuple[str, str], set] = {}
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                table[(method, route.path)] = set(_dependency_calls(route.dependant))
    return table


def _auth_guards() -> set:
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
        get_current_user_released,
        get_current_user_required,
    )
    from naas_abi_core.apps.api.app_html_auth import require_app_html_token

    # get_current_user_released checks the same token on its own session.
    return {get_current_user_required, get_current_user_released, require_app_html_token}


def test_every_route_requires_a_signed_in_caller_unless_listed(routes) -> None:
    guards = _auth_guards()
    open_routes = sorted(
        key for key, calls in routes.items() if not calls & guards and key not in PUBLIC_ROUTES
    )

    assert open_routes == []


def test_the_public_allowlist_has_no_stale_entries(routes) -> None:
    assert sorted(set(PUBLIC_ROUTES) - set(routes)) == []


def test_every_route_is_a_checked_route_or_a_listed_mount(app: FastAPI) -> None:
    """Nothing serves outside the two tables: no plain Starlette route, and no
    mount that is not listed."""
    from starlette.routing import Mount

    unknown = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            continue
        if isinstance(route, Mount):
            if route.path not in PUBLIC_MOUNTS:
                unknown.append(route.path)
            continue
        if getattr(route, "path", "") in (
            "/openapi.json",
            "/docs",
            "/docs/oauth2-redirect",
            "/redoc",
        ):
            continue
        unknown.append(f"{type(route).__name__} {getattr(route, 'path', route)}")

    assert unknown == []


def test_the_mount_list_has_no_stale_entries(app: FastAPI) -> None:
    from starlette.routing import Mount

    mounted = {route.path for route in app.routes if isinstance(route, Mount)}
    assert sorted(set(PUBLIC_MOUNTS) - mounted) == []


def _declared_openings() -> tuple[set[tuple[str, str]], set[str]]:
    """What the module classes of ``MODULE_PACKAGES`` declare, read from their
    source: (module, path) of each ``unguarded_api_paths`` entry, and the
    modules with ``api_checks_its_callers = True``."""
    paths: set[tuple[str, str]] = set()
    checking: set[str] = set()
    for package in MODULE_PACKAGES:
        spec = importlib.util.find_spec(package)
        if spec is None or not spec.submodule_search_locations:
            continue
        for root in spec.submodule_search_locations:
            for file in Path(root).rglob("*.py"):
                if file.name.endswith("_test.py") or file.name.startswith("test_"):
                    continue
                source = file.read_text(encoding="utf-8", errors="replace")
                if "unguarded_api_paths" not in source and "api_checks_its_callers" not in source:
                    continue
                relative = file.relative_to(root).with_suffix("")
                parts = [package, *relative.parts]
                if parts[-1] == "__init__":
                    parts.pop()
                module = ".".join(parts)
                for node in ast.walk(ast.parse(source)):
                    if not isinstance(node, ast.ClassDef):
                        continue
                    for statement in node.body:
                        target = None
                        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
                            target = statement.targets[0]
                        elif isinstance(statement, ast.AnnAssign):
                            target = statement.target
                        if (
                            not isinstance(target, ast.Name)
                            or target.id not in ("unguarded_api_paths", "api_checks_its_callers")
                            or statement.value is None
                        ):
                            continue
                        # A literal, so that this test reads what the module declares.
                        value = ast.literal_eval(statement.value)
                        if target.id == "unguarded_api_paths":
                            paths.update((module, path) for path in value)
                        elif target.id == "api_checks_its_callers" and value is True:
                            checking.add(module)
    return paths, checking


def test_every_module_path_outside_the_engine_check_is_listed() -> None:
    """A module that opens a path of the engine's API to anonymous callers, or
    checks its callers itself, is listed here with the reason."""
    paths, checking = _declared_openings()

    assert sorted(paths ^ set(PUBLIC_MODULE_PATHS)) == []
    assert sorted(checking ^ set(MODULES_CHECKING_THEIR_CALLERS)) == []


def test_ollama_control_routes_are_superadmin_only(routes) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
        require_superadmin,
    )

    for key in SUPERADMIN_ONLY:
        assert require_superadmin in routes[key], key


def test_sysadmin_routes_are_superadmin_only(routes) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
        require_superadmin,
    )

    sysadmin = [key for key in routes if key[1].startswith("/api/admin/system/")]
    assert sysadmin, "the SysAdmin router is not mounted"
    for key in sysadmin:
        assert require_superadmin in routes[key], key


def test_workflow_routes_are_superadmin_only(routes) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
        require_superadmin,
    )

    workflows = [key for key in routes if key[1].startswith("/api/workflows")]
    assert sorted(workflows) == [
        ("GET", "/api/workflows"),
        ("GET", "/api/workflows/{module_id}/runs/{run_id}"),
        ("POST", "/api/workflows/{module_id}/runs/{run_id}/cancel"),
        ("POST", "/api/workflows/{module_id}/{name}/runs"),
    ]
    for key in workflows:
        assert require_superadmin in routes[key], key


def test_the_trace_viewer_is_mounted_under_sysadmin(routes) -> None:
    for path in ("", "/services", "/operations", "/{trace_id}"):
        assert ("GET", f"/api/admin/system/traces{path}") in routes, path


@pytest.mark.asyncio
async def test_the_abi_server_routes_are_gone(routes) -> None:
    """``/api/abi/.../abi-servers`` is removed (#1458): nothing is mounted there."""
    from httpx import ASGITransport, AsyncClient

    assert [key for key in routes if key[1].startswith("/api/abi/")] == []
    config = SimpleNamespace(configuration=SimpleNamespace(nexus_config=NexusConfig()))
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app import main

        app = FastAPI()
        main._register_routes(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        for method in ("GET", "POST"):
            answer = await http.request(method, "/api/abi/workspaces/ws-1/abi-servers")
            assert answer.status_code == 404, method


@pytest.mark.asyncio
async def test_the_old_shared_key_gets_401_on_nexus_app_html(monkeypatch) -> None:
    """Nexus ``/app-html/{path}`` and ``/app-html/remote/...`` take links only:
    the old shared key gets 401, also when its variable is still set."""
    from httpx import ASGITransport, AsyncClient
    from naas_abi_core.apps.api import app_html_auth

    old_key = "an-old-deployment-key"
    # Spelled in two parts: nothing reads the variable now.
    monkeypatch.setenv("ABI_API" + "_KEY", old_key)
    monkeypatch.setattr(
        app_html_auth,
        "_EXTRA_APP_HTML_TOKEN_VALIDATORS",
        [lambda token, request: token == "abi_gk_link"],
    )
    config = SimpleNamespace(configuration=SimpleNamespace(nexus_config=NexusConfig()))
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app import main

        app = FastAPI()
        main._register_routes(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        for path in ("/app-html/acme/report/index.html", "/app-html/remote/acme/console/"):
            by_header = await http.get(path, headers={"Authorization": f"Bearer {old_key}"})
            assert by_header.status_code == 401, path
            by_query = await http.get(f"{path}?token={old_key}")
            assert by_query.status_code == 401, path
            assert (await http.get(path)).status_code == 401, path
