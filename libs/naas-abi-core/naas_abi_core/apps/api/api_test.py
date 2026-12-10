import os

import pytest
from fastapi.testclient import TestClient


def test_import_fastapi_app():
    """Test that we can import the FastAPI app from naas_abi.api."""
    try:
        from naas_abi_core.apps.api.api import app

        assert app is not None
        assert hasattr(app, "title")
        print(f"✅ Successfully imported FastAPI app with title: {app.title}")
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"Failed to import FastAPI app: {e}")


def test_api_basic_endpoints():
    """Test basic endpoints of the API."""
    try:
        from naas_abi_core.apps.api.api import app

        client = TestClient(app)

        # Test root endpoint
        response = client.get("/")
        assert response.status_code == 200
        print("✅ API root endpoint works")

        # Test docs endpoint
        response = client.get("/docs")
        assert response.status_code == 200
        print("✅ API docs endpoint works")

        # Test redoc endpoint
        response = client.get("/redoc")
        assert response.status_code == 200
        print("✅ API redoc endpoint works")

        # Test OpenAPI schema
        response = client.get("/openapi.json")
        assert response.status_code == 200
        schema = response.json()
        assert "openapi" in schema
        assert "info" in schema
        print("✅ API OpenAPI schema works")

    except Exception as e:  # noqa: BLE001
        pytest.fail(f"Failed to test API basic endpoints: {e}")


def test_landing_page_uses_configured_title_and_description():
    """The landing page must render api.title and api.description, not engine copy."""
    from naas_abi_core.apps.api.api import DESCRIPTION, TITLE, app

    body = TestClient(app).get("/").text

    assert f"<title>{TITLE}</title>" in body
    assert f"<h1>Welcome to {TITLE}!</h1>" in body
    assert DESCRIPTION in body
    assert "ABI's capabilities" not in body or "ABI's capabilities" in DESCRIPTION


def test_render_landing_html_escapes_config_values():
    from naas_abi_core.apps.api.api import render_landing_html

    body = render_landing_html(
        title="<b>X</b> API",
        description='Say "hi" & <script>',
        logo="/static/logo.png",
        favicon='https://example.com/f.ico?a=1&b="2"',
    )

    assert "<b>X</b>" not in body
    assert "&lt;b&gt;X&lt;/b&gt; API" in body
    assert "&lt;script&gt;" in body
    assert 'href="https://example.com/f.ico?a=1&amp;b=&quot;2&quot;"' in body


def test_render_landing_html_links_the_docs_only_when_they_are_served():
    from naas_abi_core.apps.api.api import render_landing_html

    page = {
        "title": "X API",
        "description": "d",
        "logo": "/static/logo.png",
        "favicon": "/f.ico",
    }

    served = render_landing_html(**page, docs=True)
    assert '<a href="/redoc">Go to Documentation</a>' in served

    hidden = render_landing_html(**page, docs=False)
    assert "/redoc" not in hidden
    assert "Go to Documentation" not in hidden
    assert "<h1>Welcome to X API!</h1>" in hidden


def test_resolve_branding_asset(tmp_path):
    from naas_abi_core.apps.api.api import resolve_branding_asset

    # Remote URL: passed through, nothing to serve locally.
    url = "https://example.com/brand/favicon.ico"
    assert resolve_branding_asset(url) == (url, None)

    # Existing file: served from /branding/<basename>.
    logo = tmp_path / "acme-logo.png"
    logo.write_bytes(b"png")
    assert resolve_branding_asset(str(logo)) == (
        "/branding/acme-logo.png",
        str(logo.resolve()),
    )

    # Missing file: falls back to the bundled asset with the same basename.
    assert resolve_branding_asset("assets/logo.png") == ("/static/logo.png", None)


def test_branding_route_serves_only_configured_files(tmp_path):
    from naas_abi_core.apps.api import api as api_module

    client = TestClient(api_module.app)
    assert client.get("/branding/nothing.png").status_code == 404

    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG")
    original = dict(api_module._branding_files)
    api_module._branding_files["logo.png"] = str(logo)
    try:
        response = client.get("/branding/logo.png")
        assert response.status_code == 200
        assert response.content == b"\x89PNG"
    finally:
        api_module._branding_files.clear()
        api_module._branding_files.update(original)


def test_api_has_no_token_endpoint():
    """The API key is never handed out over HTTP: there is no /token route."""
    from naas_abi_core.apps.api.api import app

    client = TestClient(app)

    response = client.post("/token", data={"username": "user", "password": "abi"})
    assert response.status_code in (404, 405)
    assert "access_token" not in response.text
    assert not any(getattr(route, "path", None) == "/token" for route in app.routes)


def test_api_security_scheme_is_plain_bearer():
    """Swagger must ask for the API key, not point at a password-flow token URL."""
    from naas_abi_core.apps.api.api import api_key_scheme

    model = api_key_scheme.model.model_dump(mode="json", by_alias=True)
    assert model["type"] == "http"
    assert model["scheme"].lower() == "bearer"
    assert "flows" not in model


def test_oauth2_scheme_is_an_alias_of_api_key_scheme():
    from naas_abi_core.apps.api.api import api_key_scheme, oauth2_scheme

    assert oauth2_scheme is api_key_scheme


def test_api_agent_routes():
    """Test that each agent has both /completion and /stream-completion endpoints."""
    try:
        from fastapi import APIRouter
        from naas_abi_core.apps.api.api import app, engine

        client = TestClient(app)

        modules = engine.modules.values()

        # Get OpenAPI schema to check routes
        response = client.get("/openapi.json")
        assert response.status_code == 200
        schema = response.json()

        paths = schema.get("paths", {})

        # Look for agent routes
        agent_routes = [path for path in paths if path.startswith("/agents/")]

        print(f"📊 Found {len(agent_routes)} agent routes in API:")
        for route in sorted(agent_routes):
            print(f"  {route}")

        # Get loaded modules and agents
        loaded_modules = modules
        total_agents = 0
        agents_with_routes = {}

        print("\n📦 Loaded modules and their agents:")
        for module in loaded_modules:
            print(f"Module: {module.module_import_path}")
            print(f"Agents: {module.agents}")
            for agent in module.agents:
                # Skip None agents (when API keys are missing)
                if agent is not None:
                    total_agents += 1

                    # Create a temporary router to inspect what routes the agent would add
                    temp_router = APIRouter()
                    agent.as_api(temp_router)

                    # Extract route paths from the temporary router
                    agent_route_paths = []
                    for route in temp_router.routes:
                        if hasattr(route, "path"):
                            agent_route_paths.append(route.path)

                    agents_with_routes[agent.name] = agent_route_paths
                    print(f"  🤖 Agent: {agent.name} (routes: {agent_route_paths})")
                else:
                    print("  ⚠️ Skipped None agent (missing API key)")

        print("\n📈 Summary:")
        print(f"  - Total modules loaded: {len(loaded_modules)}")
        print(f"  - Total agents loaded: {total_agents}")
        print(f"  - Total agent routes in API: {len(agent_routes)}")

        # Verify we have some structure
        assert len(paths) > 0, f"No API paths found in the OpenAPI schema: {paths}"
        assert len(loaded_modules) > 0, f"No modules loaded: {loaded_modules}"

        # Check that each agent has both required endpoints
        if total_agents > 0:
            # # We expect at least 2 routes per agent (completion and stream-completion)
            # assert len(agent_routes) >= 2 * total_agents, \
            #     f"Expected at least {2 * total_agents} routes for {total_agents} agents, but found {len(agent_routes)}"

            # Check each agent has routes ending with /completion and /stream-completion
            agents_missing_routes = []
            agents_with_both_routes = []

            for agent_name in agents_with_routes:
                has_completion = False
                has_stream = False

                # Check in the actual API paths (with /agents prefix)
                for path in paths:
                    if path.startswith("/agents/"):
                        if path.endswith("/completion"):
                            has_completion = True
                        elif path.endswith("/stream-completion"):
                            has_stream = True

                if has_completion and has_stream:
                    agents_with_both_routes.append(agent_name)
                else:
                    missing = []
                    if not has_completion:
                        missing.append("completion")
                    if not has_stream:
                        missing.append("stream-completion")
                    agents_missing_routes.append((agent_name, missing))

            print("\n🔍 Route validation:")
            print(
                f"  - Agents with both endpoints: {len(agents_with_both_routes)}/{total_agents}"
            )
            print(
                f"  - Agents missing endpoints: {len(agents_missing_routes)}/{total_agents}"
            )

            # assert total_agents == len(agents_with_both_routes) + len(agents_missing_routes), f"Expected {total_agents} agents, but found {len(agents_with_both_routes) + len(agents_missing_routes)}"

            if agents_with_both_routes:
                print("  ✅ Agents with both endpoints:")
                for agent in agents_with_both_routes[:5]:  # Show first 5
                    print(f"    - {agent}")

            if agents_missing_routes:
                print("  ❌ Agents missing endpoints:")
                for agent, missing in agents_missing_routes[:5]:  # Show first 5
                    print(f"    - {agent}: missing {', '.join(missing)}")
                pytest.fail(
                    f"{len(agents_missing_routes)} agents are missing required endpoints"
                )

            print(
                "✅ All agents have both /completion and /stream-completion endpoints"
            )
        else:
            print("⚠️ No agents were loaded, so no agent routes expected")

    except Exception as e:  # noqa: BLE001
        pytest.fail(f"Failed to test API agent routes: {e}")


def test_api_protected_routes():
    """Test that protected routes require authentication."""
    try:
        from naas_abi_core.apps.api.api import app

        client = TestClient(app)

        # Get available agent routes first
        response = client.get("/openapi.json")
        schema = response.json()
        paths = schema.get("paths", {})
        agent_routes = [
            path
            for path in paths
            if path.startswith("/agents/") and not path.endswith("/stream-completion")
        ]

        if agent_routes:
            # Test first agent route without authentication
            test_route = agent_routes[0]
            response = client.get(test_route)

            # Should be 401 (unauthorized) or 405 (method not allowed for GET on POST endpoint)
            # Many agent routes are POST endpoints, so GET might return 405
            assert response.status_code in [401, 404, 405], (
                f"Expected 401, 404, or 405 but got {response.status_code}"
            )
            print(
                f"✅ Route {test_route} properly requires authentication or correct method"
            )

            # Test with valid authentication header
            headers = {"Authorization": f"Bearer {os.getenv('ABI_API_KEY', 'abi')}"}
            response = client.get(test_route, headers=headers)

            # Should still be 405 if it's a POST endpoint, or 422 if it needs request body
            assert response.status_code in [401, 404, 405, 422], (
                f"Route behavior: {response.status_code}"
            )
            print(f"✅ Route {test_route} responds appropriately with auth header")
        else:
            print("⚠️ No agent routes found to test authentication")

    except Exception as e:  # noqa: BLE001
        pytest.fail(f"Failed to test API protected routes: {e}")


def test_api_cors_configuration():
    """Test CORS configuration of the API."""
    try:
        from naas_abi_core.apps.api.api import app

        client = TestClient(app)

        # Test CORS headers with origin
        response = client.get("/", headers={"Origin": "http://localhost:9879"})
        assert response.status_code == 200

        # Check for CORS headers
        headers = response.headers
        cors_headers = [h for h in headers if h.lower().startswith("access-control")]

        if cors_headers:
            print(f"✅ CORS headers found: {cors_headers}")
        else:
            # CORS headers might not appear on simple requests
            print("⚠️ No CORS headers found (may be normal for simple requests)")

        print("✅ API CORS configuration tested")

    except Exception as e:  # noqa: BLE001
        pytest.fail(f"Failed to test API CORS: {e}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])


def test_forwarded_headers_are_trusted_only_from_private_proxies(monkeypatch):
    """A client reaching the API directly must not choose its own IP via X-Forwarded-For."""
    from naas_abi_core.apps.api.api import trusted_proxy_ips

    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    default = trusted_proxy_ips()
    assert "*" not in default
    assert "127.0.0.1" in default and "172.16.0.0/12" in default

    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "10.1.2.3")
    assert trusted_proxy_ips() == "10.1.2.3"


def test_an_api_key_caller_acts_as_the_api_account():
    """A verified ABI_API_KEY holder calls as ``api``,
    and a request already acting for a signed-in user keeps its context."""
    import contextvars

    from naas_abi_core.apps.api.api import _call_as_api_key_holder
    from naas_abi_core.engine.call_context import (
        CallContext,
        current_call_context,
        service_account,
        set_call_context,
        user,
    )

    def anonymous() -> str | None:
        _call_as_api_key_holder()
        return current_call_context().principal.name

    assert contextvars.copy_context().run(anonymous) == "api"

    nexus = CallContext(principal=service_account("api"), on_behalf_of=user("u-1"))

    def signed_in() -> CallContext:
        set_call_context(nexus)
        _call_as_api_key_holder()
        return current_call_context()

    assert contextvars.copy_context().run(signed_in) == nexus


# -- keys of IAM stay off the core API's invocation routes (delegated tokens and API keys) ----------------------------

ROUTER_PREFIXES = ("/agents", "/pipelines", "/workflows", "/tools")


@pytest.fixture
def keyed_api(monkeypatch):
    """The four invocation routers, each with a route behind the real check, and
    keys of a real IAM that its engine holds."""
    from types import SimpleNamespace

    from fastapi import APIRouter, FastAPI
    from naas_abi_core.apps.api import api
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.IAMService import IAMService

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    services = SimpleNamespace(iam_available=lambda: True, iam=iam)
    monkeypatch.setattr(
        api, "engine", SimpleNamespace(get=lambda: SimpleNamespace(services=services))
    )
    monkeypatch.setenv("ABI_API_KEY", "deployment-key-5c1f8e2a9b7d4036e8a1")
    app = FastAPI()
    for router in (
        api.agents_router,
        api.pipelines_router,
        api.workflows_router,
        api.tools_router,
    ):
        # The router's own prefix and dependencies, with a route that records
        # that it ran: whatever the check lets through.
        copy = APIRouter(prefix=router.prefix, dependencies=router.dependencies)
        copy.post("/thing")(lambda: {"ran": True})
        app.include_router(copy)
    return TestClient(app), iam


def _post(client, prefix, token):
    return client.post(f"{prefix}/thing", headers={"Authorization": f"Bearer {token}"})


def test_every_invocation_route_is_behind_the_deployment_key_check():
    from fastapi.routing import APIRoute
    from naas_abi_core.apps.api import api

    routes = [
        route
        for route in api.app.routes
        if isinstance(route, APIRoute) and route.path.startswith(ROUTER_PREFIXES)
    ]
    for route in routes:
        assert any(
            d.call is api.is_token_valid for d in route.dependant.dependencies
        ), route.path


def test_a_personal_key_is_refused_on_every_invocation_route(keyed_api):
    from naas_abi_core.engine.call_context import (
        CallContext,
        as_service_account,
        service_account,
        use_call_context,
        user,
    )

    client, iam = keyed_api
    with as_service_account("engine"):
        ada = iam.ensure_user("https://idp.example", "ada")
    scope = (
        {"effect": "Allow", "actions": ["triple_store:Query"], "resources": ["*"]},
    )
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user(ada.id))
    ):
        full = iam.create_key(ada.id).value
        read_only = iam.create_key(ada.id, scope=scope).value
    for prefix in ROUTER_PREFIXES:
        for key in (full, read_only):
            assert _post(client, prefix, key).status_code == 401, prefix


def test_a_modules_or_a_ci_accounts_service_key_is_refused_on_every_invocation_route(
    keyed_api,
):
    from naas_abi_core.engine.call_context import as_service_account

    client, iam = keyed_api
    with as_service_account("engine"):
        module = iam.create_service_account("module/acme/people")
        ci = iam.create_service_account("ci/nightly")
        keys = [iam.create_key(module.id).value, iam.create_key(ci.id).value]
    for prefix in ROUTER_PREFIXES:
        for key in keys:
            assert _post(client, prefix, key).status_code == 401, prefix


def test_a_coding_agents_key_and_garbage_are_refused_too(keyed_api):
    from datetime import UTC, datetime, timedelta

    from naas_abi_core.engine.call_context import (
        CallContext,
        as_service_account,
        service_account,
        use_call_context,
        user,
    )
    from naas_abi_core.engine.nats_auth import CODING_AUDIENCE

    client, iam = keyed_api
    with as_service_account("engine"):
        ada = iam.ensure_user("https://idp.example", "ada")
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user(ada.id))
    ):
        coding = iam.create_key(
            ada.id,
            audience=CODING_AUDIENCE,
            resource="http://coder:8378",
            expires_at=datetime.now(UTC) + timedelta(days=1),
        ).value
    for token in (
        coding,
        "abi_pk_aaaaaaaaaaaaaaaa_nope",
        "abi_sk_aaaaaaaaaaaaaaaa_nope",
        "x",
    ):
        for prefix in ROUTER_PREFIXES:
            assert _post(client, prefix, token).status_code == 401, prefix


def test_the_deployment_key_still_runs_on_every_invocation_route_as_api(keyed_api):
    client, _ = keyed_api
    for prefix in ROUTER_PREFIXES:
        response = _post(client, prefix, "deployment-key-5c1f8e2a9b7d4036e8a1")
        assert (response.status_code, response.json()) == (200, {"ran": True}), prefix
    assert client.post("/agents/thing").status_code == 401  # no credential at all
