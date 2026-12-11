"""The engine guards what modules mount on its API (``mount_module_apis``);
the Nexus API, mounted by the ``naas_abi`` module, checks its callers itself
and stays reachable as Nexus decides: sign-in pages open, protected routes on
Nexus's own credentials."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi import ABIModule, NexusConfig
from naas_abi_core.apps.api.module_routes import mount_module_apis

GUARD_REFUSAL = {"detail": "Invalid authentication credentials"}


def test_the_nexus_api_keeps_its_own_caller_checks(monkeypatch) -> None:
    monkeypatch.setenv("ABI_API_KEY", "deployment-key-5c1f8e2a9b7d4036e8a1")
    config = SimpleNamespace(configuration=SimpleNamespace(nexus_config=NexusConfig()))
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app import main

        # What ``naas_abi``'s api(app) mounts, with the module's own opt-out.
        nexus = SimpleNamespace(
            api=main._register_routes,
            api_checks_its_callers=ABIModule.api_checks_its_callers,
            unguarded_api_paths=ABIModule.unguarded_api_paths,
        )
        app = FastAPI()
        guarded = mount_module_apis(app, [nexus])

    assert ABIModule.api_checks_its_callers is True
    assert guarded == []
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/health").status_code == 200
    # A sign-in route and a protected route answer as Nexus decides: never the
    # engine guard's refusal.
    for method, path, headers in (
        ("GET", "/api/auth/oidc/providers", {}),
        ("GET", "/api/workspaces", {"Authorization": "Bearer abi_pk_example_secret"}),
    ):
        response = client.request(method, path, headers=headers)
        assert not (response.status_code == 401 and response.json() == GUARD_REFUSAL)


def test_a_bundled_apps_grant_reaches_its_declared_paths_on_a_guarded_module_route(
    monkeypatch,
) -> None:
    """Review of #911: a module route the engine guards (no unguarded_api_paths)
    refused an app's grant on the api_paths its manifest declares, though
    credentials.accepts takes it there. The guard now does too, as a bearer,
    and nowhere else."""
    from naas_abi.apps.nexus.apps.api.app.services.apps import app_html_access
    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
    from naas_abi_core.apps.api.abi_api_key_auth import clear_app_html_token_validators
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
    from naas_abi_core.services.iam.IAMService import IAMService

    monkeypatch.setenv("ABI_API_KEY", "deployment-key-5c1f8e2a9b7d4036e8a1")
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    previous_iam = credentials.configure_iam(lambda: iam)
    previous_paths = credentials.configure_app_api_paths(
        lambda root: ("/api/acme",) if root == "/app-html/acme/ops/board/" else ()
    )
    clear_app_html_token_validators()
    app_html_access.register_nexus_app_html_jwt_auth()
    try:

        def api(app: FastAPI) -> None:
            @app.get("/api/acme/report")
            def report() -> dict[str, str]:
                return {"ok": "report"}

            @app.post("/api/acme/report")
            def write() -> dict[str, str]:
                return {"ok": "written"}

            @app.get("/api/other/report")
            def other() -> dict[str, str]:
                return {"ok": "other"}

        module = SimpleNamespace(api=api)  # guarded: no opt-out
        app = FastAPI()
        assert len(mount_module_apis(app, [module])) == 3
        client = TestClient(app)
        grant, _ = app_html_access.mint_app_html_access_token(
            user_id="u-1", path_prefix="/app-html/acme/ops/board/"
        )
        other_app, _ = app_html_access.mint_app_html_access_token(
            user_id="u-1", path_prefix="/app-html/acme/ops/chart/"
        )
        bearer = {"Authorization": f"Bearer {grant}"}

        assert client.get("/api/acme/report", headers=bearer).json() == {"ok": "report"}
        assert client.post("/api/acme/report", headers=bearer).status_code == 200
        assert client.get("/api/other/report", headers=bearer).json() == GUARD_REFUSAL
        assert client.get(f"/api/acme/report?token={grant}").json() == GUARD_REFUSAL
        assert (
            client.get("/api/acme/report", headers={"Authorization": f"Bearer {other_app}"}).json()
            == GUARD_REFUSAL
        )
        assert client.get("/api/acme/report").json() == GUARD_REFUSAL
    finally:
        clear_app_html_token_validators()
        credentials.configure_app_api_paths(previous_paths)
        credentials.configure_iam(previous_iam)
