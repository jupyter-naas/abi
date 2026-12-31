"""The Code agent reads what the repository's page shows, for the person who chats.

A real IAM and the kernel's ``source_control`` over an in-memory forge: ``acme/app``
is placed in ``ws-1``, ``acme/theirs`` in ``ws-2``. The tools run in the call of the
chat boundary (``api`` for the person), as a turn of the Code pane does.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent.context import (
    agent_container,
    agent_user_id,
    coding_active_branch,
    coding_active_repo,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    FileContent,
    SourceControlError,
)

from naas_abi.agents.CodeAgent import CodeAgent
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    code_iam,
    kernel_services,
    place_repo,
    principal_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.tools import code_tools

READ_TOOLS = ("list_repository_folder", "read_repository_file", "agent_session_link")


@pytest.fixture
def world(monkeypatch) -> Iterator[SimpleNamespace]:
    with code_iam(without_code=("viewer",)) as nexus:
        _, repos = kernel_services(nexus)
        for repo, workspace, text in (
            ("acme/app", "ws-1", "# App\nline two\nline three\n"),
            ("acme/theirs", "ws-2", "their secret"),
        ):
            place_repo(nexus, repos, repo, workspace)
            with as_service_account("engine"):
                repos.upsert_file(
                    repo_id=repo,
                    path="README.md",
                    content=text,
                    message="add",
                    branch="main",
                )
        with as_service_account("engine"):
            repos.upsert_file(
                repo_id="acme/app",
                path="logo.png",
                content=b"\x89PNG\xff\x00",
                message="add",
                branch="main",
            )
        monkeypatch.setattr(code_tools, "_source_control", lambda: repos)
        monkeypatch.setattr(code_tools, "_iam", lambda: nexus.iam)
        monkeypatch.setattr(code_tools, "_default_repo", lambda: "")
        yield SimpleNamespace(
            nexus=nexus,
            repos=repos,
            tools={tool.name: tool for tool in code_tools.code_tools()},
        )


@contextmanager
def chat(
    world: SimpleNamespace,
    name: str,
    *,
    workspace: str = "ws-1",
    repo: str = "acme/app",
    branch: str = "main",
) -> Iterator[None]:
    """A chat turn of ``name`` with ``repo`` open on ``branch``."""
    principal = principal_of(world.nexus, name)
    container = workspace_container("org-1", workspace)
    tokens = (
        (agent_user_id, agent_user_id.set(principal)),
        (agent_container, agent_container.set(container)),
        (coding_active_repo, coding_active_repo.set(repo)),
        (coding_active_branch, coding_active_branch.set(branch)),
    )
    context = CallContext(
        principal=service_account("api"),
        on_behalf_of=user(principal),
        container=container,
    )
    try:
        with use_call_context(context):
            yield
    finally:
        for variable, token in tokens:
            variable.reset(token)


def _use(world: SimpleNamespace, tool: str, **arguments: Any) -> Any:
    return world.tools[tool].invoke(arguments)


def test_the_agent_has_the_read_tools_and_none_that_starts_a_session() -> None:
    names = {tool.name for tool in code_tools.code_tools()}
    assert names == {
        "list_code_repositories",
        "list_code_branches",
        "list_pull_requests",
        *READ_TOOLS,
    }
    assert names <= {tool.name for tool in CodeAgent.get_tools()}
    for name in READ_TOOLS:
        assert name in CodeAgent.system_prompt


def test_it_reads_a_file_and_a_folder_of_the_open_repository(world) -> None:
    with chat(world, "member"):
        listed = _use(world, "list_repository_folder")
        assert (listed["repo_id"], listed["branch"], listed["path"]) == (
            "acme/app",
            "main",
            "/",
        )
        assert {e["path"] for e in listed["entries"]} >= {"README.md", "logo.png"}
        read = _use(world, "read_repository_file", path="/README.md")
        assert read["text"].startswith("# App\nline two")
        assert read["total_lines"] == 3 and "next_start_line" not in read
        part = _use(
            world, "read_repository_file", path="README.md", start_line=2, max_lines=1
        )
        assert (part["text"], part["next_start_line"]) == ("line two", 3)
        binary = _use(world, "read_repository_file", path="logo.png")
        assert binary["binary"] is True and "text" not in binary


def test_it_asks_the_forge_for_the_branch_that_is_open(world, monkeypatch) -> None:
    asked: list[tuple[str, str | None]] = []
    real = world.repos.get_file

    def get_file(*, repo_id: str, path: str, ref: str | None = None) -> Any:
        asked.append((repo_id, ref))
        return real(repo_id=repo_id, path=path, ref=None)

    monkeypatch.setattr(world.repos, "get_file", get_file)
    place_repo(world.nexus, world.repos, "acme/other", "ws-1")
    with chat(world, "member", branch="feat/x"):
        _use(world, "read_repository_file", path="README.md")
        _use(world, "read_repository_file", path="README.md", branch="release")
        # The open branch is the open repository's: another one has its own default.
        _use(world, "read_repository_file", path="README.md", repo_id="acme/other")
    assert asked == [
        ("acme/app", "feat/x"),
        ("acme/app", "release"),
        ("acme/other", None),
    ]


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_a_repository_the_page_does_not_open_is_not_found(world, tool) -> None:
    """``other`` is a member of the other workspace only; ``both`` reads both
    repositories, each on the page of its own workspace."""
    arguments = {"path": "README.md"} if tool == "read_repository_file" else {}
    refused = {"error": code_tools._NOT_FOUND}
    with chat(world, "member"):
        assert _use(world, tool, repo_id="acme/theirs", **arguments) == refused
        assert _use(world, tool, repo_id="acme/none", **arguments) == refused
        assert _use(world, tool, repo_id="github:acme/app", **arguments) == refused
    with chat(world, "both"):
        assert _use(world, tool, repo_id="acme/theirs", **arguments) == refused
    with chat(world, "both", workspace="ws-2", repo="acme/theirs"):
        assert "error" not in _use(world, tool, **arguments)
    # No ``code`` in the workspace: a person of the other one, and a level without it.
    for name in ("other", "stranger", "viewer"):
        with chat(world, name):
            answer = _use(world, tool, **arguments)
            assert set(answer) == {"error"}, (name, answer)


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_a_call_that_names_no_person_reads_nothing(world, tool) -> None:
    arguments = {"path": "README.md"} if tool == "read_repository_file" else {}
    with chat(world, "member"), as_service_account("engine"):
        assert set(_use(world, tool, **arguments)) == {"error"}


def test_what_is_not_there_and_what_is_no_path(world, monkeypatch) -> None:
    with chat(world, "member"):
        missing = _use(world, "read_repository_file", path="nope.md")
        assert missing == {"error": code_tools._NOTHING_THERE}
        for path in ("../up.md", ".git/config", "a?ref=x"):
            refused = _use(world, "read_repository_file", path=path)
            assert refused == {"error": "Invalid path or branch name."}, path
        option = _use(world, "read_repository_file", path="README.md", branch="-x")
        assert option == {"error": "Invalid path or branch name."}
        assert "error" in _use(world, "read_repository_file", path="/")

        def broken(**_: Any) -> Any:
            raise SourceControlError("http://forge.internal:3000 refused")

        # The forge's own words stay in the log.
        monkeypatch.setattr(world.repos, "get_file", broken)
        failed = _use(world, "read_repository_file", path="README.md")
        assert "forge.internal" not in failed["error"]


def test_a_long_file_comes_in_parts(world) -> None:
    text = "\n".join(f"line {n}" for n in range(1, 2001))
    with as_service_account("engine"):
        world.repos.upsert_file(
            repo_id="acme/app",
            path="long.txt",
            content=text,
            message="add",
            branch="main",
        )
        world.repos.upsert_file(
            repo_id="acme/app",
            path="wide.txt",
            content="x" * 200_000,
            message="add",
            branch="main",
        )
    with chat(world, "member"):
        got: list[str] = []
        start: int | None = 1
        while start:
            part = _use(
                world, "read_repository_file", path="long.txt", start_line=start
            )
            got += part["text"].split("\n")
            start = part.get("next_start_line")
        assert "\n".join(got) == text
        wide = _use(world, "read_repository_file", path="wide.txt")
        assert (
            len(wide["text"]) == code_tools.MAX_CHARS and "next_start_line" not in wide
        )
        assert wide["truncated"] is True and "truncated" not in part


@pytest.mark.parametrize("size", [0, 12])
def test_a_file_with_no_text_is_empty_or_cannot_be_shown(
    world, monkeypatch, size
) -> None:
    """A forge gives no text for an empty file, and for one it does not encode."""
    monkeypatch.setattr(
        world.repos,
        "get_file",
        lambda *, repo_id, path, ref=None: FileContent(
            path=path, name=path, size=size, text=None
        ),
    )
    with chat(world, "member"):
        read = _use(world, "read_repository_file", path="__init__.py")
    assert "binary" not in read
    if size:
        assert "cannot be shown" in read["error"] and "text" not in read
    else:
        assert (read["text"], read["total_lines"]) == ("", 0)


def test_a_change_is_a_link_to_the_form_filled_in(world) -> None:
    prompt = "Fix the title & the date\nin README.md?"
    with chat(world, "member", branch="feat/x#1"):
        answer = _use(world, "agent_session_link", prompt=prompt)
        assert answer["started"] is False
        url = urlsplit(answer["url"])
        assert url.scheme == url.netloc == url.fragment == ""
        assert url.path == "/workspace/ws-1/code/r/acme/app/sessions/new"
        assert parse_qs(url.query) == {"branch": ["feat/x#1"], "prompt": [prompt]}
        # Nothing in it ends a Markdown link.
        assert not set(" ()<>\n") & set(answer["url"])
        too_long = _use(
            world, "agent_session_link", prompt="x" * (code_tools.MAX_LINK_PROMPT + 1)
        )
        assert set(too_long) == {"error"}


def test_no_link_where_agent_sessions_are_not_offered(world) -> None:
    world.nexus.deny(
        "member",
        ["nexus:UseFeature"],
        ["${scope}/nexus:feature/agent_session"],
        workspace_container("org-1", "ws-1"),
    )
    with chat(world, "member"):
        answer = _use(world, "agent_session_link", prompt="Fix it")
        assert set(answer) == {"error"} and "not offered" in answer["error"]
        # Reading goes on.
        assert "text" in _use(world, "read_repository_file", path="README.md")


@pytest.mark.parametrize(("length", "cut"), [(0, False), (1, True)])
def test_a_line_as_long_as_the_limit_is_whole(length: int, cut: bool) -> None:
    line = "x" * (code_tools.MAX_CHARS + length)
    part = code_tools._lines(line, 1, 10)
    assert len(part["text"]) == code_tools.MAX_CHARS
    assert part.get("truncated", False) is cut
