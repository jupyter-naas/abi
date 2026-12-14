"""The landing scenario on a live GitHub repository, as a GitHub App.

It runs only when these variables are set, and is skipped otherwise:

- ``SOURCE_CONTROL_LIVE_GITHUB_APP_ID``: the App's id;
- ``SOURCE_CONTROL_LIVE_GITHUB_APP_KEY``: the App's private key (PEM);
- ``SOURCE_CONTROL_LIVE_GITHUB_REPO``: the scratch repository (``owner/name``),
  private, with one commit on its default branch and no branch protection;
- ``SOURCE_CONTROL_LIVE_GITHUB_API_URL`` (optional): the API of a GitHub
  Enterprise Server, ``https://api.github.com`` by default.

The App is installed on the scratch repository with: Metadata read, Contents
read and write, Pull requests read and write, Checks read, Commit statuses
read, Actions read. The scenario merges into the default branch of the
scratch repository: never point it at a repository that matters.

The scenario runs twice: with GitHub as the default forge, and as the named
forge ``github`` beside an in-memory default forge (``github:<owner>/<name>``).

The token step gives the token to git through the environment
(``GIT_CONFIG_*``), never in a URL or an argument, and runs git with no
configuration of the machine (no credential helper can answer for it).
"""

from __future__ import annotations

import base64
import os
import subprocess
import time
from pathlib import Path

import pytest
from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
    GitHubAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
)

APP_ID = "SOURCE_CONTROL_LIVE_GITHUB_APP_ID"
APP_KEY = "SOURCE_CONTROL_LIVE_GITHUB_APP_KEY"
REPO = "SOURCE_CONTROL_LIVE_GITHUB_REPO"
API_URL = "SOURCE_CONTROL_LIVE_GITHUB_API_URL"

# How long the token step waits for GitHub to refuse a revoked token.
REVOKED_WAIT_SECONDS = 20.0


def _live() -> dict[str, str]:
    missing = [name for name in (APP_ID, APP_KEY, REPO) if not os.environ.get(name)]
    if missing:
        pytest.skip(f"live GitHub test: set {', '.join(missing)}")
    return {name: os.environ[name] for name in (APP_ID, APP_KEY, REPO)}


class TestGitHubAdapterLive(GenericSourceControlSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return GitHubAdapter

    @pytest.fixture
    def scratch_repo(self) -> str:
        return _live()[REPO]

    @pytest.fixture
    def adapter(self, scratch_repo: str) -> GitHubAdapter:
        live = _live()
        return GitHubAdapter(
            api_url=os.environ.get(API_URL) or "https://api.github.com",
            auth="app",
            app_id=live[APP_ID],
            private_key=live[APP_KEY],
            organization=scratch_repo.split("/", 1)[0],
        )

    def test_repo_token_reaches_git_until_it_is_revoked(
        self, adapter: GitHubAdapter, scratch_repo: str, tmp_path: Path
    ) -> None:
        """Step 15 with git: a minted token reads the repository over HTTPS;
        once revoked, git is refused."""
        service = SourceControlService(adapter)
        clone_url = next(
            repo.clone_url
            for repo in service.list_repos()
            if f"{repo.owner}/{repo.name}".lower() == scratch_repo.lower()
        )
        minted = service.mint_repo_token(repo_id=scratch_repo, permission="write")
        try:
            listed = _ls_remote(clone_url, minted.username, minted.token, tmp_path)
            assert listed.returncode == 0, "git ls-remote with the minted token failed"
            assert b"HEAD" in listed.stdout, "git ls-remote listed no HEAD"
        finally:
            service.revoke_repo_token(repo_id=scratch_repo, token=minted.token)
        deadline = time.monotonic() + REVOKED_WAIT_SECONDS
        refused = _ls_remote(clone_url, minted.username, minted.token, tmp_path)
        while refused.returncode == 0 and time.monotonic() < deadline:
            time.sleep(2)
            refused = _ls_remote(clone_url, minted.username, minted.token, tmp_path)
        assert refused.returncode != 0, "git ls-remote still works after the revoke"


class TestGitHubAsANamedForgeLive(TestGitHubAdapterLive):
    """The scenario on the forge ``github`` of a service whose default forge
    is in memory. The token step runs with GitHub as the default forge only."""

    def landing_service(self, adapter) -> SourceControlService:
        return SourceControlService(InMemoryAdapter(), forges={"github": adapter})

    @pytest.fixture
    def scratch_repo(self) -> str:
        return f"github:{_live()[REPO]}"

    @pytest.fixture
    def adapter(self) -> GitHubAdapter:
        live = _live()
        return GitHubAdapter(
            api_url=os.environ.get(API_URL) or "https://api.github.com",
            auth="app",
            app_id=live[APP_ID],
            private_key=live[APP_KEY],
            organization=live[REPO].split("/", 1)[0],
        )

    def test_repo_token_reaches_git_until_it_is_revoked(self) -> None:  # type: ignore[override]
        pytest.skip("the git step runs in TestGitHubAdapterLive")


def _ls_remote(
    url: str, username: str, token: str, home: Path
) -> subprocess.CompletedProcess[bytes]:
    """``git ls-remote url HEAD``, the token in an HTTP header that git reads
    from its environment. No machine or user configuration, no credential
    helper, no prompt."""
    basic = base64.b64encode(f"{username}:{token}".encode()).decode()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_CONFIG_KEY_1": "credential.helper",
        "GIT_CONFIG_VALUE_1": "",
    }
    return subprocess.run(
        ["git", "ls-remote", "--", url, "HEAD"],
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
