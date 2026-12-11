"""The Code agent's tools ask what the code routes ask, as the chatting user.

``GET /api/coding-environments/repos`` and ``/branches`` and ``GET
/api/code-review/proposals`` are behind ``guard("ReadCode")`` (the ``code``
feature of the request's workspace), then name only repositories the workspace
owns: the list keeps those (``belongs_to_workspace``), a repository named by
the request goes through ``authorize_repo(..., write=False)``.
"""

from __future__ import annotations

import contextvars
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi_core.services.agent.context import agent_container, agent_user_id

from naas_abi.agents.feature.context import nexus_feature_context
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import repo_access
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.tools import code_tools as tools_module

IAM = object()


class _SourceControl:
    def list_repos(self) -> list[Any]:
        return [
            SimpleNamespace(
                owner=owner,
                name="app",
                description="",
                default_branch="main",
                empty=False,
            )
            for owner in ("ws-1", "ws-2")
        ]

    def list_branches(self, repo_id: str) -> list[Any]:
        return [SimpleNamespace(name="main", protected=False)]

    def list_proposals(self, repo_id: str, state: str) -> list[Any]:
        return []


@pytest.fixture
def code(monkeypatch) -> list[tuple[str, str, bool]]:
    """Repositories of ``ws-1`` only; the repository checks made are recorded."""
    checked: list[tuple[str, str, bool]] = []

    def _authorize_repo(iam: Any, repo_id: str, workspace_id: str, *, write: bool):
        assert iam is IAM
        checked.append((repo_id, workspace_id, write))
        if not repo_id.startswith(f"{workspace_id}/"):
            raise repo_access.RepoNotInWorkspace(repo_id)

    monkeypatch.setattr(tools_module, "_source_control", lambda: _SourceControl())
    monkeypatch.setattr(tools_module, "_iam", lambda: IAM)
    monkeypatch.setattr(tools_module, "_default_repo", lambda: "")
    monkeypatch.setattr(repo_access, "authorize_repo", _authorize_repo)
    monkeypatch.setattr(
        repo_access,
        "belongs_to_workspace",
        lambda iam, repo_id, workspace_id: repo_id.startswith(f"{workspace_id}/"),
    )
    return checked


@pytest.fixture
def world():
    # The code section is off by default: every role here holds it.
    nexus = NexusIam(
        FeatureFlagsConfig(
            enabled_features=["code", "chat"],
            role_baseline={role: ["code", "chat"] for role in ("member", "viewer")},
        )
    )
    with nexus.installed():
        scope = nexus.workspace("org-1", "ws-1")
        for user in ("member", "viewer"):
            nexus.grant(user, user, scope)
        nexus.user("stranger")
        yield nexus


def _as(user: str, tool_name: str, args: dict[str, Any]) -> Any:
    def _run() -> Any:
        agent_user_id.set(user)
        agent_container.set(workspace_container("org-1", "ws-1"))
        nexus_feature_context.set(None)
        tool = next(t for t in tools_module.code_tools() if t.name == tool_name)
        return tool.invoke(args)

    return contextvars.copy_context().run(_run)


def test_a_viewer_lists_the_workspaces_repositories_only(world, code) -> None:
    repos = _as("viewer", "list_code_repositories", {})["repos"]

    assert [r["repo_id"] for r in repos] == ["ws-1/app"]


def test_a_stranger_reads_no_code(world, code) -> None:
    assert "error" in _as("stranger", "list_code_repositories", {})
    assert "error" in _as("stranger", "list_code_branches", {"repo_id": "ws-1/app"})
    assert code == []


def test_another_workspaces_repository_is_refused(world, code) -> None:
    assert "error" in _as("member", "list_code_branches", {"repo_id": "ws-2/app"})
    assert "error" in _as("member", "list_pull_requests", {"repo_id": "ws-2/app"})
    branches = _as("member", "list_code_branches", {"repo_id": "ws-1/app"})
    assert branches["branches"] == [{"name": "main", "protected": False}]
    assert code == [
        ("ws-2/app", "ws-1", False),
        ("ws-2/app", "ws-1", False),
        ("ws-1/app", "ws-1", False),
    ]


def test_the_tools_ask_read_code_in_the_workspace(monkeypatch, code) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    calls: list[tuple[str, dict[str, Any]]] = []

    async def refuse(action: str, **target: Any) -> None:
        calls.append((action, target))
        raise authz.AuthzDenied(403, detail="refused")

    monkeypatch.setattr(authz.AUTHZ, "require", refuse)

    assert "error" in _as("member", "list_code_repositories", {})
    assert "error" in _as("member", "list_code_branches", {"repo_id": "ws-1/app"})
    assert "error" in _as("member", "list_pull_requests", {"repo_id": "ws-1/app"})
    assert [(a, t["workspace"], tuple(t["id"])) for a, t in calls] == [
        ("ReadCode", "ws-1", ()),
    ] * 3
    assert code == []


SHARED = "nexus/shared"


class _SharedSourceControl(_SourceControl):
    """The shared repository, with the office branches of two workspaces."""

    def list_branches(self, repo_id: str) -> list[Any]:
        names = [
            "main",
            "feature/x",
            "documents/ws-1/notes",
            "documents/ws-2/plans",
            "Documents/ws-2/upper",
            "sheets/WS-2/budget",
            "apps/before-workspaces",
        ]
        return [SimpleNamespace(name=n, protected=False) for n in names]

    def list_proposals(self, repo_id: str, state: str) -> list[Any]:
        def _p(number: int, source: str, target: str) -> Any:
            return SimpleNamespace(
                number=number,
                title=f"#{number}",
                state="open",
                source_branch=source,
                target_branch=target,
                author="someone",
            )

        return [
            _p(1, "documents/ws-1/notes", "main"),
            _p(2, "documents/ws-2/plans", "main"),
            _p(3, "feature/x", "documents/ws-2/plans"),
            _p(4, "refs/pull/4/head", "sheets/ws-2/budget"),
            _p(5, "refs/pull/5/head", "main"),
        ]


@pytest.fixture
def shared(monkeypatch, code) -> None:
    """The shared repository is the default, and every workspace may read it."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "coding_repo_id", SHARED)
    monkeypatch.setattr(tools_module, "_default_repo", lambda: SHARED)
    monkeypatch.setattr(tools_module, "_source_control", lambda: _SharedSourceControl())
    monkeypatch.setattr(
        repo_access, "authorize_repo", lambda iam, repo_id, workspace_id, *, write: None
    )


def test_the_shared_repository_lists_no_branch_of_another_workspace(
    world, shared
) -> None:
    """As ``GET /api/coding-environments/branches``: another workspace's office
    branches (whatever their case) and those of before workspaces are hidden."""
    listed = _as("member", "list_code_branches", {})

    assert listed["repo_id"] == SHARED
    assert [b["name"] for b in listed["branches"]] == [
        "main",
        "feature/x",
        "documents/ws-1/notes",
    ]


def test_the_shared_repository_lists_no_pull_request_of_another_workspace(
    world, shared
) -> None:
    """As ``GET /api/code-review/proposals``: a proposal from or into another
    workspace's office branch is hidden."""
    listed = _as("member", "list_pull_requests", {"state": "all"})

    assert [p["number"] for p in listed["pull_requests"]] == [1, 5]
