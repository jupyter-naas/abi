from __future__ import annotations

import contextvars
from typing import Any

import pytest
from naas_abi_core.services.agent.context import agent_container, agent_user_id

from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.tools import sheets_workbook_storage as store
from naas_abi.tools.sheets_workbook_storage import (
    branch_name,
    workbook_path,
)

_WORKBOOK = ["${scope}/nexus:project/sheets/demo"]


def test_workbook_paths_are_namespaced_under_sheets() -> None:
    assert (
        workbook_path("budget-q1", "ws-abc") == "sheets/ws-abc/budget-q1/workbook.html"
    )
    assert branch_name("budget-q1", "ws-abc") == "sheets/ws-abc/budget-q1"


@pytest.fixture
def iam():
    nexus = NexusIam()
    with nexus.installed():
        scope = nexus.workspace(None, "ws-test")
        for user in ("member", "viewer"):
            nexus.grant(user, user, scope)
        nexus.scope = scope
        yield nexus


@pytest.fixture
def storage(monkeypatch) -> list[str]:
    """What reached git: the workbook as loaded is ``<html/>``, a commit is noted."""
    reached: list[str] = []

    def _load(slug: str) -> str:
        reached.append(f"load {slug}")
        return "<html/>"

    def _commit(slug: str, html: str, message: str, **_: Any) -> dict[str, Any]:
        reached.append(f"commit {slug}")
        return {"ok": True}

    monkeypatch.setattr(store, "_load_workbook_via_forgejo", _load)
    monkeypatch.setattr(store, "_commit_workbook_forgejo", _commit)
    monkeypatch.setattr(store, "_sidecar_available", lambda: False)
    return reached


def _as(user: str, fn: Any, *args: Any) -> Any:
    def _run() -> Any:
        agent_user_id.set(user)
        agent_container.set(workspace_container(None, "ws-test"))
        return fn(*args)

    return contextvars.copy_context().run(_run)


def test_a_viewer_agent_reads_and_cannot_persist(iam, storage) -> None:
    result = _as("viewer", store.persist_workbook, "demo", "changed", "edit")

    assert "error" in result
    assert storage == []
    html, _source = _as("viewer", store.load_workbook_text, "demo")
    assert html == "<html/>"


def test_a_member_with_a_workbook_deny_cannot_read_or_persist_it(iam, storage) -> None:
    iam.deny("member", ["nexus:GetProject", "nexus:SaveProject"], _WORKBOOK, iam.scope)

    assert "error" in _as("member", store.persist_workbook, "demo", "x", "edit")
    html, _source = _as("member", store.load_workbook_text, "demo")
    assert "error" in html
    assert storage == []
    assert _as("member", store.persist_workbook, "other", "x", "edit")["ok"]
    assert storage == ["commit other"]


def test_storage_asks_the_sheets_routes_action_on_the_workbook(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    calls: list[tuple[str, dict[str, Any]]] = []

    async def refuse(action: str, **target: Any) -> None:
        calls.append((action, target))
        raise authz.AuthzDenied(403, detail="refused")

    monkeypatch.setattr(authz.AUTHZ, "require", refuse)

    _as("member", store.load_workbook_text, "demo")
    _as("member", store.persist_workbook, "demo", "x", "edit")
    _as("member", store.require_agent_access, "CreateProject")

    assert [(a, t["workspace"], tuple(t["id"]), t["feature"]) for a, t in calls] == [
        ("GetProject", "ws-test", ("sheets", "demo"), "sheets"),
        ("SaveProject", "ws-test", ("sheets", "demo"), "sheets"),
        ("CreateProject", "ws-test", ("sheets", "-"), "sheets"),
    ]
