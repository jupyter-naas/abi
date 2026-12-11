from __future__ import annotations

import contextvars
from pathlib import Path
from typing import Any

import pytest
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

from naas_abi.agents.feature.context import bind_feature_context
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.apps.projects.adapters.secondary.object_storage import (
    AppDraftStoreObjectStorage,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.projects.adapters.secondary.source_control import (
    AppProjectRepositoryGit,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.projects.port import AppAuthor
from naas_abi.apps.nexus.apps.api.app.services.apps.projects.service import (
    AppProjectsService,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.tools import app_builder_tools as tools_module

WS = "ws-1"


@pytest.fixture
def tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    sc = SourceControlService(InMemoryAdapter())
    sc.ensure_repo(owner="abi", name="monorepo")
    service = AppProjectsService(
        repository=AppProjectRepositoryGit(sc, "abi/monorepo"),
        drafts=AppDraftStoreObjectStorage(
            ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
        ),
    )
    author = AppAuthor("u-1", "Alice", "alice@example.com")
    monkeypatch.setattr(tools_module, "_caller", lambda: (WS, "u-1", author))
    monkeypatch.setattr(tools_module, "_service", lambda: service)
    monkeypatch.setattr(tools_module, "_authorize", lambda *args, **kwargs: None)
    return {t.name: t for t in tools_module.app_builder_tools()}


def _in_editor(slug: str, errors: list[str] | None = None) -> None:
    bind_feature_context(
        {
            "feature": {
                "key": "apps",
                "resource": {"kind": "app_project", "id": slug},
                **({"errors": errors} if errors else {}),
            }
        }
    )


def test_builder_flow_defaults_to_the_open_project(tools: dict[str, Any]) -> None:
    def _run() -> None:
        created = tools["create_app_project"].invoke({"title": "Budget Tracker"})
        assert (
            created["created"]
            and created["editor"] == f"/workspace/{WS}/apps/p/budget-tracker"
        )
        _in_editor("budget-tracker")

        listed = tools["list_app_files"].invoke({})
        assert {f["path"] for f in listed["files"]} >= {"index.html", "styles.css"}

        write = tools["write_app_file"].invoke(
            {"path": "js/chart.js", "content": "export {}"}
        )
        assert write == {"written": "js/chart.js", "size": 9, "saved": False}
        assert (
            tools["read_app_file"].invoke({"path": "js/chart.js"})["content"]
            == "export {}"
        )

        saved = tools["save_app_project"].invoke({"message": "feat(apps): chart"})
        assert saved["saved"] and saved["message"] == "feat(apps): chart"
        assert tools["save_app_project"].invoke({})["saved"] is False

    contextvars.copy_context().run(_run)


def test_replace_needs_exactly_one_match(tools: dict[str, Any]) -> None:
    def _run() -> None:
        tools["create_app_project"].invoke({"title": "Demo"})
        _in_editor("demo")
        tools["write_app_file"].invoke({"path": "a.css", "content": "h1{} h1{}"})
        twice = tools["replace_in_app_file"].invoke(
            {"path": "a.css", "old": "h1{}", "new": "h2{}"}
        )
        assert "2 times" in twice["error"]
        once = tools["replace_in_app_file"].invoke(
            {"path": "a.css", "old": "h1{} h1{}", "new": "h1{color:red}"}
        )
        assert once["written"] == "a.css"
        assert (
            tools["read_app_file"].invoke({"path": "a.css"})["content"]
            == "h1{color:red}"
        )

    contextvars.copy_context().run(_run)


def test_check_reports_the_preview_errors(tools: dict[str, Any]) -> None:
    def _run() -> None:
        tools["create_app_project"].invoke({"title": "Demo"})
        _in_editor("demo", errors=["ReferenceError: chart is not defined (app.js:4)"])
        result = tools["check_app"].invoke({})
        assert result["preview_errors"] == [
            "ReferenceError: chart is not defined (app.js:4)"
        ]
        assert result["ok"] is False

    contextvars.copy_context().run(_run)


def test_rules_come_back_as_tool_errors(tools: dict[str, Any]) -> None:
    def _run() -> None:
        bind_feature_context({})
        assert "No app project is open" in tools["list_app_files"].invoke({})["error"]
        tools["create_app_project"].invoke({"title": "Demo"})
        _in_editor("demo")
        refused = tools["write_app_file"].invoke({"path": ".env", "content": "KEY=1"})
        assert "Dotfiles" in refused["error"]
        submit = tools["submit_app_project"].invoke({})
        assert "not configured" in submit["error"]

    contextvars.copy_context().run(_run)


# -- IAM: each tool asks what /api/app-projects asks ---------------------------


@pytest.fixture
def as_user(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Tools for a user of ``ws-1`` (a real IAM: a member and a viewer), over a
    project ``demo`` made beforehand."""
    sc = SourceControlService(InMemoryAdapter())
    sc.ensure_repo(owner="abi", name="monorepo")
    service = AppProjectsService(
        repository=AppProjectRepositoryGit(sc, "abi/monorepo"),
        drafts=AppDraftStoreObjectStorage(
            ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
        ),
    )
    owner = AppAuthor("owner", "Owner", "owner@example.com")
    service.create_project(WS, title="Demo", author=owner)
    monkeypatch.setattr(tools_module, "_service", lambda: service)
    # Every role holds the apps section, so only the action's level decides.
    nexus = NexusIam(
        FeatureFlagsConfig(
            enabled_features=["apps", "chat"],
            role_baseline={role: ["apps", "chat"] for role in ("member", "viewer")},
        )
    )
    with nexus.installed():
        scope = nexus.workspace("org-1", WS)
        for user in ("member", "viewer"):
            nexus.grant(user, user, scope)
        nexus.scope = scope

        def _tools(user: str) -> dict[str, Any]:
            author = AppAuthor(user, user, f"{user}@example.com")
            monkeypatch.setattr(tools_module, "_caller", lambda: (WS, user, author))
            return {t.name: t for t in tools_module.app_builder_tools()}

        _tools.iam = nexus  # type: ignore[attr-defined]
        yield _tools


def _in(slug: str, fn: Any) -> Any:
    def _run() -> Any:
        _in_editor(slug)
        return fn()

    return contextvars.copy_context().run(_run)


def test_a_viewer_reads_an_app_project_and_cannot_change_it(as_user) -> None:
    tools = as_user("viewer")

    read = _in("demo", lambda: tools["read_app_file"].invoke({"path": "index.html"}))
    assert read["path"] == "index.html"
    write = {"path": "a.js", "content": "x"}
    assert "error" in _in("demo", lambda: tools["write_app_file"].invoke(write))
    assert "error" in _in(
        "demo", lambda: tools["delete_app_file"].invoke({"path": "index.html"})
    )
    assert "error" in _in("demo", lambda: tools["save_app_project"].invoke({}))
    assert "error" in _in("demo", lambda: tools["submit_app_project"].invoke({}))
    assert "error" in tools["create_app_project"].invoke({"title": "Mine"})


def test_a_member_with_a_project_deny_cannot_change_it(as_user) -> None:
    tools = as_user("member")
    as_user.iam.deny(
        "member",
        ["nexus:UpdateAppProject", "nexus:GetAppProject"],
        ["${scope}/nexus:app_project/demo"],
        as_user.iam.scope,
    )

    write = {"path": "a.js", "content": "x"}
    assert "error" in _in("demo", lambda: tools["write_app_file"].invoke(write))
    assert "error" in _in(
        "demo", lambda: tools["read_app_file"].invoke({"path": "index.html"})
    )
    created = tools["create_app_project"].invoke({"title": "Mine"})
    assert created["created"], created
    assert _in("mine", lambda: tools["write_app_file"].invoke(write))["written"]


@pytest.mark.parametrize(
    ("tool_name", "args", "action", "resource"),
    [
        ("list_app_projects", {}, "ListAppProjects", "-"),
        ("create_app_project", {"title": "Demo"}, "CreateAppProject", "-"),
        ("edit_module_app", {"app_id": "bob:budget"}, "CreateAppProject", "-"),
        ("list_app_files", {}, "GetAppProject", "demo"),
        ("read_app_file", {"path": "index.html"}, "GetAppProject", "demo"),
        ("check_app", {}, "GetAppProject", "demo"),
        (
            "write_app_file",
            {"path": "a.js", "content": "x"},
            "UpdateAppProject",
            "demo",
        ),
        (
            "replace_in_app_file",
            {"path": "a.js", "old": "x", "new": "y"},
            "UpdateAppProject",
            "demo",
        ),
        ("delete_app_file", {"path": "a.js"}, "UpdateAppProject", "demo"),
        ("save_app_project", {}, "UpdateAppProject", "demo"),
        ("submit_app_project", {}, "SubmitAppProject", "demo"),
    ],
)
def test_each_tool_asks_its_routes_action_on_the_project(
    monkeypatch, as_user, tool_name, args, action, resource
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    calls: list[tuple[str, dict[str, Any]]] = []

    async def refuse(asked: str, **target: Any) -> None:
        calls.append((asked, target))
        raise authz.AuthzDenied(403, detail="refused")

    tools = as_user("member")
    monkeypatch.setattr(authz.AUTHZ, "require", refuse)

    assert "error" in _in("demo", lambda: tools[tool_name].invoke(args))
    asked, target = calls[0]
    assert (asked, target["workspace"], target["id"]) == (action, WS, resource)


def test_edit_module_app_asks_to_open_the_app_as_its_route_does(
    as_user, monkeypatch
) -> None:
    """Security review of #911: the tool imported with CreateAppProject alone,
    though /api/app-projects/import asks module:OpenApp on the app too."""
    from pathlib import Path as _Path

    from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary import (
        apps__primary_adapter__FastAPI as catalog,
    )

    app = catalog._build_app_info("bob", _Path("/modules/budget"), {"name": "Budget"})
    monkeypatch.setattr(catalog, "_scan_apps_catalog", lambda: (app,))
    service = tools_module._service()
    imported: list[str] = []
    monkeypatch.setattr(
        service, "import_module_app", lambda *a, **k: imported.append(k.get("app_id"))
    )
    tools = as_user("member")  # holds CreateAppProject, not bob:budget

    refused = tools["edit_module_app"].invoke({"app_id": "bob:budget"})
    resplit = tools["edit_module_app"].invoke({"app_id": "bob/x:budget"})

    assert "error" in refused and "error" in resplit
    assert imported == []
