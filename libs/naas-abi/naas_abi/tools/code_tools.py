"""CodeAgent tools for Nexus Code (repos, branches, pull requests).

Read side of ``/api/coding-environments`` (``/repos``, ``/branches``) and the
code review surface, through the engine ``source_control`` service (Forgejo in
production, ``local_git`` in dev), with the same checks: ``ReadCode`` in the
workspace (``guard("ReadCode")``), then only the repositories the workspace
owns (``belongs_to_workspace`` for the list, ``authorize_repo`` for a named one).
On the shared repository, another workspace's office branches, and the pull
requests from or into one, are left out, as the routes leave them out
(``repo_access.foreign_office_branch`` and ``foreign_proposal``).
Editing the open repo's sandbox checkout stays in ``coding_tools``
(``read_coding_file``, ``write_coding_file``, ``run_in_coding_sandbox``, ...),
which act on the repo/branch bound by ``context.coding``.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool
from naas_abi_core.services.agent.context import (
    coding_active_branch,
    coding_active_repo,
)

from naas_abi.agents.feature.context import active_feature_resource_id
from naas_abi.agents.feature.runtime import (
    clip,
    guarded,
    require_action,
    run,
    tool_context,
)

REPO_RESOURCE_KIND = "repo"
_FEATURE = "Code"


def _source_control() -> Any | None:
    from naas_abi import ABIModule

    try:
        return ABIModule.get_instance().engine.services.source_control
    except AssertionError:  # engine asserts when no git backend is configured
        return None


def _iam() -> Any | None:
    """The engine's IAM, or None when no engine is loaded (``get_iam``)."""
    from naas_abi import ABIModule

    try:
        services = ABIModule.get_instance().engine.services
        return services.iam if services.iam_available() else None
    except Exception:  # noqa: BLE001
        return None


def _default_repo() -> str:
    try:
        from naas_abi.apps.nexus.apps.api.app.core.config import settings

        return settings.coding_repo_id or ""
    except Exception:  # noqa: BLE001
        return ""


def _repo_id(repo_id: str) -> str:
    return (
        (repo_id or "").strip()
        or (coding_active_repo.get() or "").strip()
        or (active_feature_resource_id(REPO_RESOURCE_KIND) or "")
        or _default_repo()
    )


def _call(fn: Any, repo: str = "") -> Any:
    """``fn(source_control, in_workspace, workspace_id)`` once the routes' checks pass:
    ``ReadCode`` in the workspace, and ``repo``, when named, one the workspace
    owns and the user may read (``authorize_repo``, ``write=False``).
    ``in_workspace(repo_id)`` says whether the workspace owns a repository."""
    from naas_abi_core.engine.call_context import use_call_context

    from naas_abi.apps.nexus.apps.api.app.services.coding_environment import (
        repo_access,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

    ctx = tool_context()
    if isinstance(ctx, dict):
        return ctx
    user_id, workspace_id = ctx

    def _run() -> Any:
        denied = run(require_action(user_id, workspace_id, "ReadCode", id=()))
        if denied:
            return denied
        source_control = _source_control()
        if source_control is None:
            return {
                "error": "No git backend (source_control) is configured on this deployment."
            }
        iam = _iam()
        if iam is None:
            return {"error": "Authorization is unavailable."}
        # The kernel decides on repositories as the user, as in the route.
        with use_call_context(AUTHZ.context(user_id)):
            if repo:
                try:
                    repo_access.authorize_repo(iam, repo, workspace_id, write=False)
                except repo_access.RepoNotInWorkspace:
                    return {"error": "Repository not found."}
                except repo_access.RepoAccessDenied as exc:
                    return {"error": str(exc)}

            def _in_workspace(repo_id: str) -> bool:
                return repo_access.belongs_to_workspace(iam, repo_id, workspace_id)

            return fn(source_control, _in_workspace, workspace_id)

    return guarded(_FEATURE, _run)


def code_tools() -> list[BaseTool]:
    @tool
    def list_code_repositories() -> Any:
        """Repositories available in Nexus Code (the configured default first),
        plus the repo and branch open in the Code view, if any."""
        open_repo = (coding_active_repo.get() or "").strip() or None
        open_branch = (coding_active_branch.get() or "").strip() or None
        default = _default_repo()

        def _list(source_control: Any, in_workspace: Any, _workspace_id: str) -> Any:
            repos = [
                r
                for r in source_control.list_repos()
                if in_workspace(f"{r.owner}/{r.name}")
            ]
            rows = [
                {
                    "repo_id": f"{r.owner}/{r.name}",
                    "description": clip(r.description, 160),
                    "default_branch": r.default_branch,
                    "empty": r.empty,
                }
                for r in repos
            ]
            rows.sort(
                key=lambda r: (r["repo_id"] != default, str(r["repo_id"]).lower())
            )
            return {
                "default_repo": default or None,
                "open_repo": open_repo,
                "open_branch": open_branch,
                "repos": rows[:100],
            }

        return _call(_list)

    @tool
    def list_code_branches(repo_id: str = "") -> Any:
        """Branches of a repo (owner/name). Omit repo_id to use the open repo,
        else the configured default."""
        repo = _repo_id(repo_id)
        if not repo:
            return {
                "error": "No repo is open and no default is configured. Pass repo_id."
            }

        def _list(source_control: Any, _in_workspace: Any, workspace_id: str) -> Any:
            from naas_abi.apps.nexus.apps.api.app.services.coding_environment import (
                repo_access,
            )

            branches = [
                b
                for b in source_control.list_branches(repo_id=repo)
                if not repo_access.foreign_office_branch(repo, b.name, workspace_id)
            ]
            return {
                "repo_id": repo,
                "branches": [
                    {"name": b.name, "protected": getattr(b, "protected", False)}
                    for b in branches[:200]
                ],
            }

        return _call(_list, repo)

    @tool
    def list_pull_requests(repo_id: str = "", state: str = "open") -> Any:
        """Pull requests (proposals) of a repo: number, title, state, source and
        target branches, author. state is open, closed, or all. Omit repo_id to
        use the open repo."""
        repo = _repo_id(repo_id)
        if not repo:
            return {
                "error": "No repo is open and no default is configured. Pass repo_id."
            }
        wanted = state if state in {"open", "closed", "all"} else "open"

        def _list(source_control: Any, _in_workspace: Any, workspace_id: str) -> Any:
            from naas_abi.apps.nexus.apps.api.app.services.coding_environment import (
                repo_access,
            )

            proposals = [
                p
                for p in source_control.list_proposals(repo_id=repo, state=wanted)
                if not repo_access.foreign_proposal(repo, p, workspace_id)
            ]
            return {
                "repo_id": repo,
                "state": wanted,
                "pull_requests": [
                    {
                        "number": p.number,
                        "title": clip(p.title, 160),
                        "state": p.state,
                        "source_branch": p.source_branch,
                        "target_branch": p.target_branch,
                        "author": p.author,
                    }
                    for p in proposals[:60]
                ],
            }

        return _call(_list, repo)

    return [list_code_repositories, list_code_branches, list_pull_requests]
