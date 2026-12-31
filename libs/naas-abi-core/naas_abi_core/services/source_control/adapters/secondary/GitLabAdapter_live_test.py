"""The landing scenario, live on a scratch GitLab project.

It runs only when these variables are set (else it is skipped):

- ``SOURCE_CONTROL_LIVE_GITLAB_TOKEN``: a token with the ``api`` scope of a
  bot that has the Maintainer role on the project;
- ``SOURCE_CONTROL_LIVE_GITLAB_PROJECT``: the project's path, ``owner/name``,
  with one commit on its default branch and no protection that stops the bot.

``SOURCE_CONTROL_LIVE_GITLAB_API_URL`` names another GitLab (default
``https://gitlab.com/api/v4``).

The scenario runs twice: with GitLab as the default forge, and as the named
forge ``gitlab`` beside an in-memory default forge (``gitlab:<project>``).
``SOURCE_CONTROL_LIVE_GITLAB_SUBGROUP_PROJECT`` (optional, the path of a project
in a subgroup, ``group/sub/name``, with the same setup) runs it a third time,
on that project, as ``gitlab:group/sub/name``.

The adapter runs with ``repo_tokens: false`` (gitlab.com Free): the repository
token step is skipped, and ``repo_tokens: true`` is tested with a fake session
only.

The landing scenario has not run on a real GitLab yet: until it does, only the fake
session of ``GitLabAdapter_test.py`` checks the adapter.
"""

from __future__ import annotations

import contextlib
import os
import uuid

import pytest
from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
    GitLabAdapter,
    _seg,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    SourceControlError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
)

_TOKEN = "SOURCE_CONTROL_LIVE_GITLAB_TOKEN"
_PROJECT = "SOURCE_CONTROL_LIVE_GITLAB_PROJECT"
_SUBGROUP_PROJECT = "SOURCE_CONTROL_LIVE_GITLAB_SUBGROUP_PROJECT"
_API_URL = "SOURCE_CONTROL_LIVE_GITLAB_API_URL"


def _live() -> tuple[str, str] | None:
    token = os.environ.get(_TOKEN, "").strip()
    project = os.environ.get(_PROJECT, "").strip()
    return (token, project) if token and project else None


class TestGitLabAdapterLive(GenericSourceControlSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return GitLabAdapter

    @pytest.fixture
    def adapter(self):
        live = _live()
        if live is None:
            pytest.skip(f"set {_TOKEN} and {_PROJECT} to run the live landing scenario")
        return GitLabAdapter(
            api_url=os.environ.get(_API_URL, "").strip() or "https://gitlab.com/api/v4",
            token=live[0],
            repo_tokens=False,
        )

    @pytest.fixture
    def scratch_repo(self):
        live = _live()
        if live is None:
            pytest.skip(f"set {_TOKEN} and {_PROJECT} to run the live landing scenario")
        return live[1]


class TestGitLabAsANamedForgeLive(TestGitLabAdapterLive):
    """The scenario on the forge ``gitlab`` of a service whose default forge
    is in memory."""

    def landing_service(self, adapter) -> SourceControlService:
        return SourceControlService(InMemoryAdapter(), forges={"gitlab": adapter})

    @pytest.fixture
    def scratch_repo(self):
        live = _live()
        if live is None:
            pytest.skip(f"set {_TOKEN} and {_PROJECT} to run the live landing scenario")
        return f"gitlab:{live[1]}"


class TestGitLabSubgroupAsANamedForgeLive(TestGitLabAsANamedForgeLive):
    """The scenario on a project in a subgroup (``gitlab:group/sub/name``)."""

    @pytest.fixture
    def scratch_repo(self):
        token = os.environ.get(_TOKEN, "").strip()
        project = os.environ.get(_SUBGROUP_PROJECT, "").strip()
        if not token or not project:
            pytest.skip(
                f"set {_TOKEN} and {_SUBGROUP_PROJECT} to run the live landing "
                "scenario on a project in a subgroup"
            )
        return f"gitlab:{project}"

    @pytest.fixture
    def adapter(self):
        token = os.environ.get(_TOKEN, "").strip()
        if not token:
            pytest.skip(f"set {_TOKEN} to run the live landing scenario")
        return GitLabAdapter(
            api_url=os.environ.get(_API_URL, "").strip() or "https://gitlab.com/api/v4",
            token=token,
            repo_tokens=False,
        )


def test_live_branch_protection_for_the_service_only() -> None:
    """On GitLab Free (a protection is replaced): no level goes down, a second
    call changes nothing, and a wider pattern that opens the branch is said."""
    live = _live()
    if live is None:
        pytest.skip(f"set {_TOKEN} and {_PROJECT} to run the live protection test")
    repo = live[1]
    adapter = GitLabAdapter(
        api_url=os.environ.get(_API_URL, "").strip() or "https://gitlab.com/api/v4",
        token=live[0],
        repo_tokens=False,
    )
    run = uuid.uuid4().hex[:12]
    branch, pattern = f"protect-{run}/1", f"protect-{run}/*"
    rules = adapter._project(repo, "/protected_branches")
    one = f"{rules}/{_seg(branch)}"

    def protect() -> tuple[int, list[int], list[int]]:
        adapter.set_branch_protection(repo_id=repo, branch=branch, service_only=True)
        read = adapter._request("GET", one)
        return (
            read["id"],
            [e["access_level"] for e in read["push_access_levels"]],
            [e["access_level"] for e in read["merge_access_levels"]],
        )

    default = next(
        b.name
        for b in adapter.list_branches(repo_id=repo)
        if b.name in ("main", "master")
    )
    adapter.create_branch(repo_id=repo, name=branch, from_ref=default)
    try:
        first = protect()
        assert first[1:] == ([40], [40])
        assert protect() == first

        adapter._request("DELETE", one)
        adapter._request(
            "POST",
            rules,
            json={"name": branch, "push_access_level": 0, "merge_access_level": 30},
        )
        strict = protect()
        assert strict[1:] == ([0], [40])
        assert protect() == strict

        adapter._request(
            "POST",
            rules,
            json={"name": pattern, "push_access_level": 30, "merge_access_level": 30},
        )
        for _ in range(2):
            with pytest.raises(SourceControlError, match="most permissive"):
                protect()
    finally:
        for name in (branch, pattern):
            with contextlib.suppress(Exception):
                adapter._request("DELETE", f"{rules}/{_seg(name)}")
        with contextlib.suppress(Exception):
            adapter.delete_branch(repo_id=repo, name=branch)
