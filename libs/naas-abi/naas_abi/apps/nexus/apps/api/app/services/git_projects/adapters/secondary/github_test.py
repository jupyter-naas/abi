"""The shared GitHub review publisher, on the GitHub test double."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.github import (
    GitHubRepoPublisher,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectAuthor,
    ProjectError,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.testing import FakeGitHub

ALICE = ProjectAuthor(user_id="u-1", name="Alice", email="alice@example.com")


def _publisher(github: FakeGitHub, **kwargs) -> GitHubRepoPublisher:
    return GitHubRepoPublisher(
        repo=github.repo, token=github.token, base_branch=None, opener=github, **kwargs
    )


def _send(publisher: GitHubRepoPublisher, writes: dict[str, bytes], **kwargs):
    return publisher.publish(
        branch="nexus/team",
        target_path="src/team",
        writes=writes,
        deletes=[],
        message="feat: from Nexus",
        author=ALICE,
        title="Team module",
        body="From Nexus",
        **kwargs,
    )


def test_the_base_branch_is_the_repositorys_default_when_none_is_named() -> None:
    github = FakeGitHub(default_branch="dev")
    publisher = _publisher(github)
    assert publisher.describe()["base_branch"] is None
    submission = _send(publisher, {"slides/a/deck.json": b"{}"})
    assert github.pulls[0]["base"] == "dev"
    assert github.pulls[0]["draft"] is True
    assert submission.pull_request_url == "https://github.com/acme/project/pull/1"
    assert publisher.describe()["base_branch"] == "dev"


def test_prune_removes_only_what_the_directories_no_longer_hold() -> None:
    github = FakeGitHub(
        files={
            "src/team/slides/old/deck.json": b"{}",
            "src/team/slides/kept/deck.json": b'{"v": 1}',
            "src/team/agents/agent.py": b"# the project's own",
        }
    )
    _send(
        _publisher(github),
        {"slides/kept/deck.json": b'{"v": 2}', "slides/new/deck.json": b"{}"},
        prune=["slides"],
    )
    assert github.files("nexus/team") == {
        "src/team/slides/kept/deck.json": b'{"v": 2}',
        "src/team/slides/new/deck.json": b"{}",
        "src/team/agents/agent.py": b"# the project's own",
    }


def test_sending_again_moves_the_same_branch_and_keeps_one_pull_request() -> None:
    github = FakeGitHub()
    publisher = _publisher(github)
    first = _send(publisher, {"slides/a/deck.json": b"{}"})
    second = _send(publisher, {"slides/a/deck.json": b'{"v": 2}'})
    assert second.branch == first.branch
    assert second.pull_request_url == first.pull_request_url
    assert len(github.pulls) == 1
    assert github.history("nexus/team")[:2] == ["feat: from Nexus", "feat: from Nexus"]

    # Nothing new: refused, unless the caller takes the branch as it is.
    with pytest.raises(ProjectError, match="Nothing to publish"):
        _send(publisher, {"slides/a/deck.json": b'{"v": 2}'})
    same = _send(publisher, {"slides/a/deck.json": b'{"v": 2}'}, unchanged_ok=True)
    assert same.commit_sha == second.commit_sha
    assert same.pull_request_url == first.pull_request_url
    assert len(github.history("nexus/team")) == 3


def test_the_token_is_never_in_a_repr_or_an_error() -> None:
    github = FakeGitHub()
    publisher = GitHubRepoPublisher(repo=github.repo, token="ghp_wrong_token_42", opener=github)
    assert "ghp_wrong_token_42" not in repr(publisher)
    with pytest.raises(ProjectError) as refused:
        _send(publisher, {"a.txt": b"a"})
    assert "ghp_wrong_token_42" not in str(refused.value)
    assert "401" in str(refused.value)
