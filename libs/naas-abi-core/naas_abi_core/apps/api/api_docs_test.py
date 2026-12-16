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
