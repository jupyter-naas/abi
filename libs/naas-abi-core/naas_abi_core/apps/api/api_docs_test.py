import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
)

DOC_PATHS = ("/openapi.json", "/docs", "/redoc")


@pytest.mark.parametrize("env", [None, "", "local", "dev", "LOCAL"])
def test_docs_default_on_for_local_development(env):
    from naas_abi_core.apps.api.api import api_docs_enabled

    assert api_docs_enabled(ApiConfiguration(), env) is True


@pytest.mark.parametrize("env", ["dokploy", "prod", "remote", "staging"])
def test_docs_default_off_for_deployed_stacks(env):
    from naas_abi_core.apps.api.api import api_docs_enabled

    assert api_docs_enabled(ApiConfiguration(), env) is False


@pytest.mark.parametrize("env", [None, "local", "dev", "dokploy", "prod"])
@pytest.mark.parametrize("docs_enabled", [True, False])
def test_docs_enabled_setting_wins_over_env(env, docs_enabled):
    from naas_abi_core.apps.api.api import api_docs_enabled

    configuration = ApiConfiguration(docs_enabled=docs_enabled)
    assert api_docs_enabled(configuration, env) is docs_enabled


@pytest.mark.parametrize("env", [None, "local", "dev"])
@pytest.mark.parametrize("environment", ["production", "PRODUCTION", " production "])
def test_docs_default_off_in_production_whatever_the_config_file(env, environment):
    """A2: a deployed stack selects its config file with ENV (``local`` in the
    `abi deploy local` stack) and says it is production with ENVIRONMENT, as
    Nexus reads it: the pages are off."""
    from naas_abi_core.apps.api.api import api_docs_enabled

    assert api_docs_enabled(ApiConfiguration(), env, environment) is False
    # An explicit setting still decides.
    assert (
        api_docs_enabled(ApiConfiguration(docs_enabled=True), env, environment) is True
    )


@pytest.mark.parametrize("environment", [None, "", "development"])
def test_docs_default_on_for_development(environment):
    from naas_abi_core.apps.api.api import api_docs_enabled

    assert api_docs_enabled(ApiConfiguration(), "local", environment) is True


def test_docs_enabled_reads_from_api_config():
    assert ApiConfiguration().docs_enabled is None
    assert (
        ApiConfiguration.model_validate({"docs_enabled": False}).docs_enabled is False
    )


def _app_with_route() -> FastAPI:
    app = FastAPI(title="Docs test", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    return app


def test_app_without_docs_serves_none_of_the_pages():
    client = TestClient(_app_with_route())

    for path in DOC_PATHS:
        assert client.get(path).status_code == 404, path
    assert client.get("/ping").status_code == 200


def test_mount_api_docs_serves_schema_swagger_and_redoc():
    from naas_abi_core.apps.api.api import mount_api_docs

    app = _app_with_route()
    mount_api_docs(app, title="Docs test", favicon_url="/static/favicon.ico")
    client = TestClient(app)

    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    body = schema.json()
    assert "openapi" in body
    assert "/ping" in body["paths"]
    # The doc routes themselves stay out of the schema.
    assert not any(path in body["paths"] for path in DOC_PATHS)

    for path in ("/docs", "/redoc"):
        page = client.get(path)
        assert page.status_code == 200, path
        assert "/openapi.json" in page.text
        assert "/static/favicon.ico" in page.text


def test_no_schema_and_no_pages_when_the_docs_are_off(monkeypatch):
    """Docs off: ``/openapi.json`` is not mounted, for any credential."""
    from naas_abi_core.apps.api.api import mount_api_docs_if_enabled

    app = _app_with_route()
    mount_api_docs_if_enabled(
        app, enabled=False, title="Docs test", favicon_url="/static/favicon.ico"
    )
    client = TestClient(app)

    for path in DOC_PATHS:
        assert client.get(path).status_code == 404, path
        response = client.get(path, headers={"Authorization": "Bearer abi"})
        assert response.status_code == 404, path
    assert client.get("/ping").status_code == 200


def test_schema_and_pages_when_the_docs_are_on():
    from naas_abi_core.apps.api.api import mount_api_docs_if_enabled

    app = _app_with_route()
    mount_api_docs_if_enabled(
        app, enabled=True, title="Docs test", favicon_url="/static/favicon.ico"
    )
    client = TestClient(app)

    for path in DOC_PATHS:
        assert client.get(path).status_code == 200, path


def test_the_reference_puts_no_credential_in_a_url():
    """F7: no example puts a caller's own credential in a URL (an app link
    opens from one, by design)."""
    from naas_abi_core.apps.api.openapi_doc import API_LANDING_HTML, TAGS_METADATA

    text = API_LANDING_HTML + "".join(tag["description"] for tag in TAGS_METADATA)
    assert "?token=<token>" not in text


def test_the_landing_page_carries_a_policy_that_allows_its_own_style():
    """Review of #914: a deployed stack sends a strict CSP. The landing page's
    own policy allows its inline style by hash, and no script."""
    import base64
    import hashlib
    import re

    from naas_abi_core.apps.api import api as api_module

    response = TestClient(api_module.app).get("/")
    assert response.status_code == 200
    policy = response.headers["content-security-policy"]
    style = re.search(r"<style>(.*?)</style>", response.text, re.DOTALL).group(1)
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    assert f"style-src 'sha256-{digest}'" in policy
    assert "default-src 'none'" in policy
    assert "script-src" not in policy or "script-src 'none'" in policy
    assert "frame-ancestors 'none'" in policy
