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


# -- the engine has no invocation routes and no shared key -------------------------------

ROUTER_PREFIXES = ("/agents", "/pipelines", "/workflows", "/tools")
OLD_KEY = "an-old-deployment-key"
LINK = "abi_gk_link"


class _Agent:
    """An agent class with an intent mapper, whose ``as_api`` would add routes,
    if the kernel called it. The boot builds it once (``build_boot_agents``)."""

    name = "fixture_agent"

    def __init__(self) -> None:
        from unittest.mock import MagicMock

        from naas_abi_core.services.agent.beta.IntentMapper import IntentMapper

        self.mapper = IntentMapper([], embedding_model=MagicMock(), model=MagicMock())

    @classmethod
    def New(cls) -> "_Agent":
        return cls()

    def as_api(self, router, **_):
        raise AssertionError("the kernel does not mount as_api")


class _Process:
    """A workflow, a pipeline or a tool with a live ``as_api``."""

    def as_api(self, router, **_):
        raise AssertionError("the kernel does not mount as_api")


class _Module:
    module_root_path = "/nonexistent"
    agents = [_Agent]
    workflows = [_Process()]
    pipelines = [_Process()]
    tools = [_Process()]
    unguarded_api_paths: tuple[str, ...] = ()
    api_checks_its_callers = False

    def api(self, app) -> None:
        app.add_api_route("/api/fixture/rows", lambda: {"rows": []})
        app.add_api_route("/app-html/fixture/{path:path}", lambda path: {"path": path})


@pytest.fixture
def runtime_app(monkeypatch):
    """The routes ``_load_runtime_routes`` mounts, on a fresh app, for an
    engine with one module that has agents, workflows, pipelines and tools.
    A link validator is registered; the old key is still in the environment."""
    from types import SimpleNamespace

    from fastapi import FastAPI
    from naas_abi_core.apps.api import api, app_html_auth

    fresh = FastAPI()
    runtime = SimpleNamespace(modules={"fixture": _Module()})
    monkeypatch.setattr(api, "app", fresh)
    monkeypatch.setattr(api, "engine", SimpleNamespace(get=lambda: runtime))
    monkeypatch.setattr(
        app_html_auth,
        "_EXTRA_APP_HTML_TOKEN_VALIDATORS",
        [lambda token, request: token == LINK],
    )
    monkeypatch.setenv("ABI_API" + "_KEY", OLD_KEY)
    from naas_abi_core.services.agent.beta.IntentMapper import IntentMapper

    warmed: list = []

    def _warm_all() -> None:
        # What the warmup thread would see when it starts.
        with IntentMapper._instances_lock:
            warmed.extend(IntentMapper._instances)

    monkeypatch.setattr(IntentMapper, "warm_all_in_background", _warm_all)
    api._load_runtime_routes()
    fresh.state.warmed_mappers = warmed
    return fresh


def test_the_engine_serves_no_invocation_routes(runtime_app):
    paths = [getattr(route, "path", "") for route in runtime_app.routes]
    assert not [p for p in paths if p.startswith(ROUTER_PREFIXES)], paths

    client = TestClient(runtime_app)
    for prefix in ROUTER_PREFIXES:
        for path in (f"{prefix}/", f"{prefix}/fixture_agent/completion"):
            for token in (OLD_KEY, LINK):
                headers = {"Authorization": f"Bearer {token}"}
                assert client.post(path, headers=headers).status_code == 404, path
                assert client.get(path, headers=headers).status_code == 404, path


def test_the_boot_builds_each_agent_once_and_keeps_it_for_the_warmup(runtime_app):
    """No route, but every agent is built at start and kept, so the intent
    index warmup finds its mapper alive."""
    import gc

    from naas_abi_core.services.agent.beta.IntentMapper import IntentMapper

    agents = runtime_app.state.boot_agents
    assert [type(agent) for agent in agents] == [_Agent]
    assert agents[0].mapper in runtime_app.state.warmed_mappers
    del runtime_app.state.warmed_mappers
    gc.collect()
    with IntentMapper._instances_lock:
        assert agents[0].mapper in set(IntentMapper._instances)


def test_the_old_key_gets_401_on_module_routes_and_app_html(runtime_app):
    client = TestClient(runtime_app)
    for path in ("/api/fixture/rows", "/app-html/fixture/index.html"):
        old = {"Authorization": f"Bearer {OLD_KEY}"}
        assert client.get(path, headers=old).status_code == 401, path
        assert client.get(f"{path}?token={OLD_KEY}").status_code == 401, path
        # A credential that a registered validator accepts still passes.
        link = {"Authorization": f"Bearer {LINK}"}
        assert client.get(path, headers=link).status_code == 200, path


def test_the_api_has_no_key_check_left():
    from naas_abi_core.apps.api import api

    for name in (
        "QueryOrHeaderBearer",
        "api_key_scheme",
        "oauth2_scheme",
        "is_token_valid",
        "_call_as_api_key_holder",
        "agents_router",
        "pipelines_router",
        "workflows_router",
        "tools_router",
    ):
        assert not hasattr(api, name), name


class _Warnings:
    def __init__(self, logger):
        self._logger = logger
        self.messages: list[str] = []

    def warning(self, message, *args, **kwargs):
        self.messages.append(str(message))

    def __getattr__(self, name):
        return getattr(self._logger, name)


@pytest.mark.parametrize("value", ["an-old-deployment-key", "x9-retired-value", ""])
def test_the_api_starts_with_ABI_API_KEY_set_and_logs_one_warning(monkeypatch, value):
    """Any value of the variable, a retired one too: the start goes on, one
    warning names the variable and never its value."""
    from naas_abi_core.apps.api import api as api_module

    loaded: list[bool] = []
    warnings = _Warnings(api_module.logger)
    monkeypatch.setattr(api_module, "logger", warnings)
    monkeypatch.setattr(api_module, "_load_runtime_routes", lambda: loaded.append(True))
    monkeypatch.setattr(api_module, "_report_database_pools", lambda: None)
    monkeypatch.setenv("ABI_API_KEY", value)

    assert api_module.get_app() is api_module.app

    assert loaded == [True]
    key_warnings = [m for m in warnings.messages if "ABI_API_KEY" in m]
    assert len(key_warnings) == 1
    assert "ignores it" in key_warnings[0]
    if value:
        assert value not in key_warnings[0]


def test_no_warning_without_ABI_API_KEY(monkeypatch):
    from naas_abi_core.apps.api import api as api_module

    warnings = _Warnings(api_module.logger)
    monkeypatch.setattr(api_module, "logger", warnings)
    monkeypatch.delenv("ABI_API_KEY", raising=False)

    assert api_module.warn_if_retired_key_is_set() is False
    assert warnings.messages == []
