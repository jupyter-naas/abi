"""Git-backed projects: one branch per project, its files under one directory.

The shared layer of the features whose items live in a git repository (the Apps
builder's app projects, Slides' decks). A feature names its projects with a key
(``ProjectKey``: the branch, the directory and the settings file of one project)
and works through the port; only the adapter calls the source control service.

* ``ProjectRepositoryPort``: list, create, read and commit a project, and its
  history.
* ``ProjectFilesPort``: one file or one directory of a project, what changed
  between two of its commits, and publishing it onto the default branch.
* ``ReviewPublisherPort``: files sent to another repository (GitHub) as a review
  branch and a draft pull request, under one folder of it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar


class ProjectError(Exception):
    """Base error of git-backed projects."""


class ProjectNotFoundError(ProjectError):
    pass


class ProjectExistsError(ProjectError):
    pass


class ProjectConflictError(ProjectError):
    """A commit on ``base`` refused: the project's branch moved on. ``current`` is
    its head now (None when the branch is gone); nothing was committed."""

    def __init__(self, base: str, current: str | None) -> None:
        super().__init__(f"The project moved on from {base[:12]} (now {str(current or '')[:12]}).")
        self.base = base
        self.current = current


class ProjectKey(Protocol):
    """Where one project lives in its repository."""

    @property
    def slug(self) -> str: ...

    @property
    def branch(self) -> str:
        """The project's branch."""
        ...

    @property
    def root(self) -> str:
        """The directory holding exactly the project's files."""
        ...

    @property
    def meta_path(self) -> str:
        """The project's settings (JSON), inside or beside ``root``."""
        ...


K = TypeVar("K", bound=ProjectKey)


@dataclass(frozen=True)
class ProjectAuthor:
    user_id: str
    name: str
    email: str


@dataclass(frozen=True)
class ProjectCommit:
    sha: str
    message: str
    author: str
    date: str | None = None


@dataclass(frozen=True)
class ProjectEntry:
    """A file or directory of a project; ``path`` is relative to its root."""

    name: str
    path: str
    type: str  # "file" | "dir"
    size: int = 0


@dataclass(frozen=True)
class ProjectChange:
    """A file of a project changed between two commits (repository path)."""

    path: str
    status: str
    additions: int
    deletions: int
    old_path: str | None = None


class ProjectRepositoryPort(ABC, Generic[K]):
    @abstractmethod
    def list_projects(self, workspace_id: str) -> list[tuple[str, str]]:
        """``(slug, head_sha)`` of every project branch of the workspace."""

    @abstractmethod
    def create(self, key: K) -> None:
        """Create the project branch. Raises the repository's exists error."""

    @abstractmethod
    def read_meta(self, key: K) -> dict[str, Any] | None: ...

    @abstractmethod
    def head(self, key: K) -> str | None: ...

    @abstractmethod
    def read_files(self, key: K) -> dict[str, bytes]:
        """Every file of the saved project, keyed by path relative to ``key.root``."""

    @abstractmethod
    def commit(
        self,
        key: K,
        *,
        writes: dict[str, bytes],
        deletes: list[str],
        meta: dict[str, Any] | None,
        message: str,
        author: ProjectAuthor,
        base: str | None = None,
    ) -> str:
        """One commit on the project branch; returns its sha.

        With ``base`` (the head the writer read), the commit is conditional: it
        lands only if the branch is still at ``base``, compared and committed
        atomically by source control, so it holds across processes and API
        replicas. Otherwise ``ProjectConflictError`` and nothing is committed."""

    @abstractmethod
    def history(self, key: K, limit: int = 20) -> list[ProjectCommit]: ...


class ProjectFilesPort(ProjectRepositoryPort[K]):
    """A project read file by file, compared and published."""

    @abstractmethod
    def read_file(self, key: K, path: str) -> bytes | None:
        """The file at ``path`` (relative to ``key.root``) on the project branch;
        None when there is none."""

    @abstractmethod
    def read_version(self, key: K, path: str, ref: str) -> bytes | None:
        """The file at ``path`` (relative to ``key.root``) as it was at commit
        ``ref`` (a version of the project); None when it had none."""

    @abstractmethod
    def list_dir(self, key: K, path: str = "") -> list[ProjectEntry]:
        """The entries of a directory of the project (relative to ``key.root``);
        empty when there is none."""

    @abstractmethod
    def diff(self, key: K, base: str, head: str) -> list[ProjectChange]:
        """The project's files changed from commit ``base`` to ``head``; files of
        the repository outside the project are never reported."""

    @abstractmethod
    def publish(self, key: K, *, message: str, author: ProjectAuthor) -> str:
        """Bring the project's files as saved onto the default branch, in one
        commit (files the project no longer has are removed there); returns the
        default branch's head."""

    @abstractmethod
    def read_published(self, directories: Iterable[str]) -> dict[str, bytes]:
        """Every file under ``directories`` on the default branch (what publishing
        brought there), keyed by repository path; a missing directory has none."""


@dataclass(frozen=True)
class ProjectSubmission:
    """Files sent for review: the review branch, its commit and its pull request."""

    branch: str
    url: str | None
    commit_sha: str | None
    pull_request_url: str | None = None
    target_path: str = ""
    submitted_at: str | None = None


class ReviewPublisherPort(ABC):
    """Another repository the files go to for review: one commit on a review
    branch, under ``target_path``, and a draft pull request."""

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        """``{"configured": bool, "repo": str | None, "base_branch": str | None}``."""

    @abstractmethod
    def repository(self) -> dict[str, Any] | None:
        """The repository as the token sees it; None when it cannot see it."""

    @abstractmethod
    def publish(
        self,
        *,
        branch: str,
        target_path: str,
        writes: dict[str, bytes],
        deletes: list[str],
        message: str,
        author: ProjectAuthor,
        title: str,
        body: str,
        prune: Iterable[str] = (),
        unchanged_ok: bool = False,
    ) -> ProjectSubmission:
        """One commit on ``branch`` (made from the base branch, or moved forward)
        writing ``writes`` and removing ``deletes`` under ``target_path``.

        ``prune``: directories under ``target_path`` where any file ``writes`` does
        not hold is removed too. ``unchanged_ok``: when nothing differs and
        ``branch`` exists, answer it and its pull request instead of refusing."""
