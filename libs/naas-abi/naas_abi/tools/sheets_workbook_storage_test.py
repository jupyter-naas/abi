import json

import pytest

from naas_abi.tools.sheets_workbook_storage import (
    branch_name,
    workbook_path,
)


def test_workbook_paths_are_namespaced_under_sheets() -> None:
    assert (
        workbook_path("budget-q1", "ws-abc") == "sheets/ws-abc/budget-q1/workbook.html"
    )
    assert branch_name("budget-q1", "ws-abc") == "sheets/ws-abc/budget-q1"


def test_viewer_agent_cannot_persist(monkeypatch):
    from naas_abi_core.services.agent.context import agent_container, agent_user_id

    from naas_abi.agents.feature import runtime
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
    from naas_abi.tools import sheets_workbook_storage as store

    user = agent_user_id.set("viewer")
    workspace = agent_container.set(workspace_container(None, "ws-test"))
    monkeypatch.setattr(runtime, "check_member", lambda *args: "viewer")

    def unexpected(*args, **kwargs):
        raise AssertionError("must not reach storage")

    monkeypatch.setattr(store, "get_source_control", unexpected)
    try:
        result = store.persist_workbook("demo", "changed", "edit", base=None)
        assert "writer role" in result["error"]
    finally:
        agent_user_id.reset(user)
        agent_container.reset(workspace)


@pytest.fixture
def shared_workbook(monkeypatch):
    """A workbook in git open in the agent, and what was copied to the sidecar."""
    from naas_abi_core.services.agent.context import agent_container, agent_user_id
    from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
        InMemoryAdapter,
    )
    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )

    from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
    from naas_abi.tools import sheets_workbook_storage as store

    sc = SourceControlService(InMemoryAdapter())
    sc.ensure_repo(owner="abi", name="monorepo")
    mirrored: list[str] = []
    monkeypatch.setattr(store, "get_source_control", lambda: sc)
    monkeypatch.setattr(store, "repo_id", lambda: "abi/monorepo")
    monkeypatch.setattr(store, "require_agent_access", lambda **_kwargs: None)
    monkeypatch.setattr(store, "resolve_slug", lambda slug: slug or "shared")
    monkeypatch.setattr(store, "_sidecar_available", lambda: True)
    monkeypatch.setattr(
        store,
        "_write_workbook_via_sidecar",
        lambda _slug, html: mirrored.append(html) or {"ok": True},
    )
    user = agent_user_id.set("user-1")
    workspace = agent_container.set(workspace_container(None, "ws-test"))
    try:
        assert not store.ensure_sheets_write_paths("shared").get("error")
        seeded = store.commit_workbook(
            "shared", store.load_seed_workbook_html(), "seed", base=None
        )
        assert "error" not in seeded, seeded
        yield store, mirrored
    finally:
        agent_user_id.reset(user)
        agent_container.reset(workspace)


def _sheets_tool(name: str):
    from naas_abi.tools.sheets_tools import sheets_tools

    return next(t for t in sheets_tools() if t.name == name)


def _someone_saves(store) -> None:
    html, revision = store.load_workbook_text("shared")
    saved = store.commit_workbook(
        "shared",
        html.replace("</body>", "<!-- theirs --></body>"),
        "their save",
        base=revision,
    )
    assert "error" not in saved, saved


def test_write_from_a_stale_read_is_refused(shared_workbook) -> None:
    store, mirrored = shared_workbook
    read = _sheets_tool("read_sheets_workbook").invoke({})
    model = {"title": "Mine", "sheets": [{"name": "Mine", "rows": [["1"]]}]}
    _someone_saves(store)

    write = _sheets_tool("write_sheets_workbook")
    refused = write.invoke(
        {"workbook_json": json.dumps(model), "revision": read["revision"]}
    )

    assert refused["conflict"] is True
    assert "<!-- theirs -->" in store.load_workbook_text("shared")[0]
    assert mirrored == []

    again = _sheets_tool("read_sheets_workbook").invoke({})
    saved = write.invoke(
        {"workbook_json": json.dumps(model), "revision": again["revision"]}
    )
    assert "error" not in saved, saved
    assert "Mine" in store.load_workbook_text("shared")[0]
    assert len(mirrored) == 1


@pytest.mark.parametrize("revision", ["", "sheets/ws-test/shared", "latest"])
def test_a_revision_that_is_not_a_commit_is_refused(shared_workbook, revision) -> None:
    store, _mirrored = shared_workbook
    before = store.load_workbook_text("shared")
    result = _sheets_tool("write_sheets_workbook").invoke(
        {
            "workbook_json": json.dumps({"title": "x", "sheets": []}),
            "revision": revision,
        }
    )
    assert "error" in result
    assert store.load_workbook_text("shared") == before


def test_a_save_between_a_tools_read_and_its_write_is_kept(
    shared_workbook, monkeypatch
) -> None:
    store, mirrored = shared_workbook
    load = store.load_workbook_text
    raced: list[bool] = []

    def load_then_race(slug):
        loaded = load(slug)
        if not raced:
            raced.append(True)
            _someone_saves(store)
        return loaded

    name = _sheets_tool("read_sheets_workbook").invoke({})["sheets"][0]["name"]
    monkeypatch.setattr(store, "load_workbook_text", load_then_race)
    result = _sheets_tool("update_sheets_cells").invoke(
        {"sheet_name": name, "cells_json": json.dumps({"A1": "Mine"})}
    )

    assert result["conflict"] is True, result
    assert "<!-- theirs -->" in load("shared")[0]
    assert mirrored == []
