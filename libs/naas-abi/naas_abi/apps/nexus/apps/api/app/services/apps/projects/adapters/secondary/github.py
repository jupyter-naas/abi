"""Submit an app project to a GitHub repository as a review branch.

The shared GitHub publisher (``git_projects/adapters/secondary/github.py``) with
the Apps builder's errors and words. Configured by ``apps_submit_*`` settings;
the token comes from the environment (``APPS_SUBMIT_TOKEN``) and is never logged
or returned.
"""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.apps.projects.port import (
    AppProjectError,
    AppRepoPublisherPort,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.github import (
    GitHubRepoPublisher,
    git_blob_sha,
)

__all__ = ["GitHubAppRepoPublisher", "git_blob_sha"]


class GitHubAppRepoPublisher(GitHubRepoPublisher, AppRepoPublisherPort):
    error = AppProjectError
    verb = "submit"
    gerund = "Submitting"
