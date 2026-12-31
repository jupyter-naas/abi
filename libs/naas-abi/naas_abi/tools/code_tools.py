"""CodeAgent tools for Nexus Code (repos, branches, pull requests, files).

Read side of ``/api/coding-environments`` (``/repos``, ``/branches``,
``/repo-contents``, ``/repo-file``) and the code review surface, through the
engine ``source_control`` service (Forgejo in production, ``local_git`` in dev),
with the same workspace membership check. They read the forge: no sandbox runs.

``list_repository_folder`` and ``read_repository_file`` take the checks of the
repository's page, in the chatting person's call: the ``ReadCode`` action (with
the ``code`` feature), then ``repo_access.authorize_repo`` for the workspace. A
repository the page does not open is not found here either.

No tool here changes code. ``agent_session_link`` gives the address of the form
that starts an agent session on a branch, filled in: the person reads it and
starts the session themselves.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlencode

from langchain_core.tools import BaseTool, tool
from naas_abi_core.services.agent.context import (
    coding_active_branch,
    coding_active_repo,
)

from naas_abi.agents.feature.context import active_feature_resource_id
from naas_abi.agents.feature.runtime import (
    check_member,
    clip,
    guarded,
    require_action,
    run,
    tool_context,
)

REPO_RESOURCE_KIND = "repo"
_FEATURE = "Code"
_NO_REPO = "No repo is open and no default is configured. Pass repo_id."
_NOT_FOUND = "Repository not found in this workspace, or you may not read it."
_NOTHING_THERE = (
    "Nothing at this path on this branch. Use list_repository_folder and "
    "list_code_branches to find it."
)
# What one answer gives the model of a file or a folder.
MAX_LINES = 800
MAX_CHARS = 60_000
MAX_ENTRIES = 400
# The first message a link carries: with the escapes, the address stays under
# what browsers and proxies take.
MAX_LINK_PROMPT = 1500


def _source_control() -> Any | None:
    from naas_abi import ABIModule

    try:
        return ABIModule.get_instance().engine.services.source_control
    except AssertionError:  # engine asserts when no git backend is configured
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


def _call(fn: Any) -> Any:
    ctx = tool_context()
    if isinstance(ctx, dict):
        return ctx
    user_id, workspace_id = ctx

    def _run() -> Any:
        role = check_member(user_id, workspace_id)
        if isinstance(role, dict):
            return role
        source_control = _source_control()
        if source_control is None:
            return {
                "error": "No git backend (source_control) is configured on this deployment."
            }
        return fn(source_control)

    return guarded(_FEATURE, _run)


def _iam() -> Any | None:
    from naas_abi import ABIModule

    services = ABIModule.get_instance().engine.services
    return services.iam if services.iam_available() else None


def _call_on_repo(repo: str, fn: Any) -> Any:
    """``fn(source_control, user_id, workspace_id)`` once the person may read ``repo`` on
    the page of this workspace; a refusal says no more than the page's 404."""
    ctx = tool_context()
    if isinstance(ctx, dict):
        return ctx
    user_id, workspace_id = ctx

    def _run() -> Any:
        from naas_abi_core.engine.call_context import current_call_context
        from naas_abi_core.services.iam.IAMPorts import (
            PermissionDeniedError,
            ResourceNotFoundError,
        )
        from naas_abi_core.services.source_control.SourceControlPorts import (
            AccessDeniedError,
            BranchNotFoundError,
            RepoNotFoundError,
            ValidationError,
        )

        from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
            AuthorizationUnavailable,
            RepoAccessDenied,
            RepoNotInWorkspace,
            authorize_repo,
        )

        denied = run(require_action(user_id, workspace_id, "ReadCode", id=()))
        if denied is not None:
            return denied
        if current_call_context().user is None:
            # Not a person's call: IAM would answer for the platform's account.
            return {"error": _NOT_FOUND}
        try:
            authorize_repo(_iam(), repo, workspace_id, write=False)
        except (RepoNotInWorkspace, RepoAccessDenied):
            return {"error": _NOT_FOUND}
        except AuthorizationUnavailable:
            return {"error": "Authorization is unavailable: nothing was read."}
        source_control = _source_control()
        if source_control is None:
            return {
                "error": "No git backend (source_control) is configured on this deployment."
            }
        try:
            return fn(source_control, user_id, workspace_id)
        except (PermissionDeniedError, ResourceNotFoundError, AccessDeniedError):
            return {"error": _NOT_FOUND}
        except (RepoNotFoundError, BranchNotFoundError):
            return {"error": _NOTHING_THERE}
        except ValidationError:
            return {"error": "Invalid path or branch name."}

    return guarded(_FEATURE, _run)


def _branch(branch: str, repo: str) -> str | None:
    """The branch asked for, else the open one when ``repo`` is the open repo,
    else None: the repository's default branch."""
    asked = (branch or "").strip()
    if asked:
        return asked
    if repo == (coding_active_repo.get() or "").strip():
        return (coding_active_branch.get() or "").strip() or None
    return None


def _path(path: str) -> str:
    """A path of the repository, from its root: ``/``, ``.`` and ``./`` are how a
    model writes the root."""
    text = (path or "").strip()
    while text.startswith("./"):
        text = text[2:]
    text = text.strip("/")
    return "" if text == "." else text


def _lines(text: str, start_line: int, max_lines: int) -> dict[str, Any]:
    """A window of ``text``, whole lines, within ``MAX_LINES`` and ``MAX_CHARS``.
    ``truncated``: its one line is longer than that, and only its start is there."""
    lines = text.splitlines()
    first = max(1, start_line)
    wanted = lines[first - 1 : first - 1 + max(1, min(max_lines, MAX_LINES))]
    kept: list[str] = []
    size = 0
    truncated = False
    for line in wanted:
        if size + len(line) + 1 > MAX_CHARS:
            if not kept:  # one line over the limit: its start
                kept.append(clip(line, MAX_CHARS))
                truncated = len(line) > MAX_CHARS
            break
        kept.append(line)
        size += len(line) + 1
    last = first - 1 + len(kept)
    out: dict[str, Any] = {
        "start_line": first,
        "end_line": last,
        "total_lines": len(lines),
        "text": "\n".join(kept),
    }
    if truncated:
        out["truncated"] = True
    if last < len(lines) and kept:
        out["next_start_line"] = last + 1
    return out


def session_form_path(workspace_id: str, repo: str, branch: str, prompt: str) -> str:
    """The start form of an agent session, on the page of ``repo``, filled in."""
    owner, _, name = repo.partition("/")
    query = urlencode(
        {k: v for k, v in (("branch", branch), ("prompt", prompt)) if v},
        quote_via=quote,
    )
    page = (
        f"/workspace/{quote(workspace_id, safe='')}/code/r/"
        f"{quote(owner, safe='')}/{quote(name, safe='')}/sessions/new"
    )
    return f"{page}?{query}" if query else page


def code_tools() -> list[BaseTool]:
    @tool
    def list_code_repositories() -> Any:
        """Repositories available in Nexus Code (the configured default first),
        plus the repo and branch open in the Code view, if any."""
        open_repo = (coding_active_repo.get() or "").strip() or None
        open_branch = (coding_active_branch.get() or "").strip() or None
        default = _default_repo()

        def _list(source_control: Any) -> Any:
            repos = source_control.list_repos()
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
            return {"error": _NO_REPO}

        def _list(source_control: Any) -> Any:
            branches = source_control.list_branches(repo_id=repo)
            return {
                "repo_id": repo,
                "branches": [
                    {"name": b.name, "protected": getattr(b, "protected", False)}
                    for b in branches[:200]
                ],
            }

        return _call(_list)

    @tool
    def list_pull_requests(repo_id: str = "", state: str = "open") -> Any:
        """Pull requests (proposals) of a repo: number, title, state, source and
        target branches, author. state is open, closed, or all. Omit repo_id to
        use the open repo."""
        repo = _repo_id(repo_id)
        if not repo:
            return {"error": _NO_REPO}
        wanted = state if state in {"open", "closed", "all"} else "open"

        def _list(source_control: Any) -> Any:
            proposals = source_control.list_proposals(repo_id=repo, state=wanted)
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

        return _call(_list)

    @tool
    def list_repository_folder(
        path: str = "", branch: str = "", repo_id: str = ""
    ) -> Any:
        """Files and folders at a path of a repo, on a branch, as the Code page
        shows them. path is from the repo's root (empty: the root). Omit repo_id
        and branch to use the open repo and branch."""
        repo = _repo_id(repo_id)
        if not repo:
            return {"error": _NO_REPO}
        ref, folder = _branch(branch, repo), _path(path)

        def _list(source_control: Any, _user: str, _workspace: str) -> Any:
            entries = source_control.list_contents(repo_id=repo, path=folder, ref=ref)
            return {
                "repo_id": repo,
                "branch": ref or "(default branch)",
                "path": folder or "/",
                "entries": [
                    {"path": e.path, "type": e.type}
                    if e.type == "dir"
                    else {"path": e.path, "type": e.type, "bytes": e.size}
                    for e in entries[:MAX_ENTRIES]
                ],
                "truncated": len(entries) > MAX_ENTRIES,
            }

        return _call_on_repo(repo, _list)

    @tool
    def read_repository_file(
        path: str,
        branch: str = "",
        repo_id: str = "",
        start_line: int = 1,
        max_lines: int = MAX_LINES,
    ) -> Any:
        """Text of a file of a repo, on a branch, as the Code page shows it. path
        is from the repo's root. A long file comes in parts: call again with
        next_start_line. truncated: the line is too long, and only its start is
        given. Omit repo_id and branch to use the open repo and branch."""
        repo = _repo_id(repo_id)
        if not repo:
            return {"error": _NO_REPO}
        ref, name = _branch(branch, repo), _path(path)
        if not name:
            return {"error": "Pass the path of a file."}

        def _read(source_control: Any, _user: str, _workspace: str) -> Any:
            found = source_control.get_file(repo_id=repo, path=name, ref=ref)
            about = {
                "repo_id": repo,
                "branch": ref or "(default branch)",
                "path": found.path,
                "bytes": found.size,
            }
            if found.is_binary:
                return {**about, "binary": True}
            text = found.text
            if text is None:
                if found.size:
                    return {**about, "error": "This file cannot be shown as text."}
                text = ""  # an empty file: a forge may give no text for it
            return {**about, **_lines(text, start_line, max_lines)}

        return _call_on_repo(repo, _read)

    @tool
    def agent_session_link(
        prompt: str = "", branch: str = "", repo_id: str = ""
    ) -> Any:
        """Link to the form that starts an agent session on a repo's branch, filled
        in with the first message for that agent. Use it when the user wants a
        change in the code. It starts nothing: the user opens the link, reads the
        form and starts. Give the link as a Markdown link. Omit repo_id and branch
        to use the open repo and branch."""
        repo = _repo_id(repo_id)
        if not repo:
            return {"error": _NO_REPO}
        text = (prompt or "").strip()
        if len(text) > MAX_LINK_PROMPT:
            return {
                "error": f"The prompt is over {MAX_LINK_PROMPT} characters: make it shorter."
            }
        ref = _branch(branch, repo) or ""

        def _link(_source_control: Any, user_id: str, workspace_id: str) -> Any:
            from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

            if not run(
                AUTHZ.allowed(
                    "UseFeature",
                    user=user_id,
                    workspace=workspace_id,
                    id="agent_session",
                )
            ):
                return {
                    "error": "Agent sessions are not offered to this user in this workspace."
                }
            return {
                "url": session_form_path(workspace_id, repo, ref, text),
                "repo_id": repo,
                "branch": ref or "(default branch)",
                "started": False,
            }

        return _call_on_repo(repo, _link)

    return [
        list_code_repositories,
        list_code_branches,
        list_pull_requests,
        list_repository_folder,
        read_repository_file,
        agent_session_link,
    ]
