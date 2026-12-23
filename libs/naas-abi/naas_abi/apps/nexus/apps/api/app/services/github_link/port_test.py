"""The link's rules: what a repository, a folder and a review branch are."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.github_link.port import (
    GitHubLinkError,
    parse_folder,
    parse_repo,
    review_branch,
)


@pytest.mark.parametrize(
    ("value", "repo"),
    [
        ("acme/project", "acme/project"),
        (" acme/project ", "acme/project"),
        ("https://github.com/acme/project", "acme/project"),
        ("https://github.com/acme/project.git", "acme/project"),
        ("acme/my.project_2", "acme/my.project_2"),
    ],
)
def test_a_repository_is_owner_and_name(value: str, repo: str) -> None:
    assert parse_repo(value) == repo


@pytest.mark.parametrize(
    "value", ["", "acme", "acme/", "/project", "acme/pro/ject", "acme/..", "-x/y"]
)
def test_anything_else_is_not_a_repository(value: str) -> None:
    with pytest.raises(GitHubLinkError):
        parse_repo(value)


def test_a_folder_is_a_path_in_the_repository() -> None:
    assert parse_folder("/src/team/") == "src/team"
    assert parse_folder("modules") == "modules"
    for value in ("", "/", "src/../up", "src//team", ".git/hooks", "src/te am"):
        with pytest.raises(GitHubLinkError):
            parse_folder(value)


def test_the_review_branch_is_the_workspaces() -> None:
    assert review_branch("team-ws-1") == "nexus/team-ws-1"
    assert review_branch("Équipe ops") == "nexus/quipe-ops"
