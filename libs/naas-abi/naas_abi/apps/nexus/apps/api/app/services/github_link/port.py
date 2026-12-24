"""A workspace linked to a GitHub repository: the link, its store and its rules.

The link names the repository (``owner/name``) and the folder of it that holds
the workspace's module (its module path there). The token is a workspace secret:
the store keeps it, and only ``token`` ever reads it back, for the publisher.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectError

# The workspace secret holding the token (Settings › Secrets lists it, masked).
TOKEN_SECRET = "GITHUB_PUBLISH_TOKEN"
# What the workspace module holds that Nexus writes: its decks (``slides/<deck>/``),
# their theme and layouts (``assets/slides/``). Publishing copies these and prunes
# them in the target folder; anything else there is the project's and stays.
MODULE_DIRS = ("slides", "assets/slides")
# The review branch of a workspace in the linked repository, the same at each publish.
REVIEW_BRANCH_PREFIX = "nexus/"

_OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
_NAME = r"[A-Za-z0-9._-]{1,100}"
_REPO_RE = re.compile(rf"^(?:https?://github\.com/)?({_OWNER}/{_NAME}?)(?:\.git)?/?$")
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class GitHubLinkError(ProjectError):
    """A link that cannot be saved (repository, folder or token)."""


class NotLinkedError(GitHubLinkError):
    """The workspace is linked to no GitHub repository."""


class NothingToPublishError(GitHubLinkError):
    """The workspace's module holds nothing yet."""


@dataclass(frozen=True)
class GitHubLink:
    repo: str
    folder: str
    token_set: bool


def parse_repo(value: str) -> str:
    """``owner/name`` (a GitHub URL is accepted)."""
    found = _REPO_RE.match((value or "").strip())
    if not found or found.group(1).endswith((".", "/")):
        raise GitHubLinkError("The repository is owner/name, for example acme/project.")
    return found.group(1)


def parse_folder(value: str) -> str:
    """The module's path in the repository, without leading or trailing slashes."""
    segments = (value or "").strip().strip("/").split("/")
    if segments == [""] or any(
        not _SEGMENT_RE.match(s) or s in {".", ".."} or s.startswith(".git") for s in segments
    ):
        raise GitHubLinkError("The folder is a path in the repository, for example src/team.")
    return "/".join(segments)


def review_branch(workspace_slug: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", workspace_slug).strip("-.") or "workspace"
    return f"{REVIEW_BRANCH_PREFIX}{slug}"


class GitHubLinkStorePort(ABC):
    @abstractmethod
    async def read(self, workspace_id: str) -> GitHubLink | None:
        """The workspace's link; None when it has none."""

    @abstractmethod
    async def save(self, workspace_id: str, *, repo: str, folder: str, token: str | None) -> None:
        """Save the link; ``token`` None keeps the one saved."""

    @abstractmethod
    async def clear(self, workspace_id: str) -> None:
        """Remove the link and its token."""

    @abstractmethod
    async def token(self, workspace_id: str) -> str | None:
        """The token, for the publisher only: never returned to a caller."""
