"""The landing scenario, live on a scratch GitLab project.

It runs only when these variables are set (else it is skipped):

- ``SOURCE_CONTROL_LIVE_GITLAB_TOKEN``: a token with the ``api`` scope of a
  bot that has the Maintainer role on the project;
- ``SOURCE_CONTROL_LIVE_GITLAB_PROJECT``: the project's path, ``owner/name``,
  with one commit on its default branch and no protection that stops the bot.

``SOURCE_CONTROL_LIVE_GITLAB_API_URL`` names another GitLab (default
``https://gitlab.com/api/v4``). The adapter runs with ``repo_tokens: false``
(gitlab.com Free): the repository token step is skipped, and
``repo_tokens: true`` is tested with a fake session only.

This scenario has not run on a real GitLab yet: until it does, only the fake
session of ``GitLabAdapter_test.py`` checks the adapter.
"""

from __future__ import annotations

import os

import pytest
from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
    GitLabAdapter,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
)

_TOKEN = "SOURCE_CONTROL_LIVE_GITLAB_TOKEN"
_PROJECT = "SOURCE_CONTROL_LIVE_GITLAB_PROJECT"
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
