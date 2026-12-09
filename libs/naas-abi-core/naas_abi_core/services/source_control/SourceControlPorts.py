from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Normalized, backend-agnostic DTOs
# ---------------------------------------------------------------------------
# These deliberately collapse the backing forge's enums into a small, stable
# vocabulary so a future adapter (GitHub, GitLab, Bitbucket, ...) can satisfy
# the same port without leaking Forgejo/Gitea concepts into the domain.

# Normalized proposal (pull/merge request) states.
PROPOSAL_OPEN = "open"
PROPOSAL_MERGED = "merged"
PROPOSAL_CLOSED = "closed"

# Normalized review states.
REVIEW_APPROVED = "approved"
REVIEW_CHANGES_REQUESTED = "changes_requested"
REVIEW_COMMENT = "comment"
REVIEW_PENDING = "pending"

# Normalized check states.
CHECK_SUCCESS = "success"
CHECK_FAILURE = "failure"
CHECK_PENDING = "pending"


@dataclass(frozen=True)
class Repo:
    id: str
    name: str
    owner: str
    default_branch: str
    clone_url: str
    html_url: str
    description: str = ""
    private: bool = True
    empty: bool = False
    updated_at: str | None = None


@dataclass(frozen=True)
class ContentEntry:
    """One entry in a repository directory listing."""

    name: str
    path: str
    type: str  # "file" | "dir"
    size: int = 0


@dataclass(frozen=True)
class FileContent:
    path: str
    name: str
    size: int
    text: str | None  # decoded UTF-8 text, or None for binary
    is_binary: bool = False
    data: bytes | None = None  # raw bytes when the adapter still has them


@dataclass(frozen=True)
class FileWrite:
    """One path to create or replace in a tree write, or to remove (``delete``).

    A delete of a path that does not exist is a no-op.
    """

    path: str
    content: str | bytes
    delete: bool = False


@dataclass(frozen=True)
class Commit:
    sha: str
    message: str
    author: str
    date: str | None = None


@dataclass(frozen=True)
class Branch:
    name: str
    commit_sha: str
    protected: bool = False


@dataclass(frozen=True)
class DiffFile:
    path: str
    status: str
    additions: int
    deletions: int
    patch: str | None = None
    old_path: str | None = None


@dataclass(frozen=True)
class Diff:
    files: tuple[DiffFile, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Comment:
    id: str
    path: str | None
    line: int | None
    body: str
    author: str
    created_at: str | None = None


@dataclass(frozen=True)
class Review:
    id: str
    state: str  # one of REVIEW_*
    body: str
    author: str
    submitted_at: str | None = None


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # one of CHECK_*
    conclusion: str | None = None


@dataclass(frozen=True)
class Proposal:
    """A normalized pull/merge request ("change proposal")."""

    id: str
    number: int
    title: str
    body: str
    state: str  # one of PROPOSAL_*
    source_branch: str
    target_branch: str
    author: str
    mergeable: bool
    approvals: int
    html_url: str


@dataclass(frozen=True)
class WorkflowRun:
    """A CI/CD workflow run (Forgejo/Gitea Actions, GitHub Actions, ...).

    ``status`` carries the forge's run status verbatim (e.g. ``success``,
    ``failure``, ``running``, ``waiting``, ``cancelled``, ``skipped``). The UI
    maps it to icons/colors.
    """

    id: int
    name: str  # the workflow's display name
    workflow_id: str  # the workflow file (e.g. "ci.yml")
    display_title: str  # the triggering commit/PR title
    run_number: int
    event: str  # push | pull_request | ...
    status: str
    head_branch: str
    head_sha: str
    url: str  # web link to the run
    created_at: str | None = None
    run_started_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class MergeResult:
    merged: bool
    sha: str | None = None
    message: str | None = None


# ---------------------------------------------------------------------------
# Normalized error taxonomy (part of the port contract)
# ---------------------------------------------------------------------------
# A swappable port needs a normalized *error* contract, not just normalized
# states. Every adapter maps its backend's failures onto these.


class SourceControlError(Exception):
    def __init__(self, message: str = "", *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class RepoNotFoundError(SourceControlError):
    """The requested repository does not exist."""


class BranchNotFoundError(SourceControlError):
    """The requested branch does not exist."""


class ProposalNotFoundError(SourceControlError):
    """The requested proposal (pull/merge request) does not exist."""


class RepoExistsError(SourceControlError):
    """A repository with that id exists already, in any letter case."""


class BranchNameConflictError(SourceControlError):
    """A branch with that name already exists."""


class MergeConflictError(SourceControlError):
    """The proposal cannot be merged because of conflicting changes."""


class MergeBlockedError(SourceControlError):
    """The merge is blocked by branch protection (approvals/checks)."""


class AccessDeniedError(SourceControlError):
    """RBAC / scope denial (401/403)."""


class ValidationError(SourceControlError):
    """The request was rejected as invalid (422)."""


class ISourceControlAdapter(ABC):
    """Secondary (driven) port for a git forge with in-app code review.

    ``repo_id`` is always the ``"owner/name"`` string.
    """

    @abstractmethod
    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        """Idempotently ensure a forge user exists, bound to ``external_id`` (the
        principal it belongs to); return its id.

        A forge username belongs to one principal: an account bound to another
        principal, or an administrator, is never handed over
        (``AccessDeniedError``). A principal keeps one account: asked under a
        new username, its account is renamed when the backend can. An account
        bound to no principal (it predates the binding) is claimed only when
        ``vouched_email`` (a first-party caller verified ``email``) and the
        account's email is that one.
        """
        raise NotImplementedError()

    @abstractmethod
    def find_user(self, *, external_id: str) -> str | None:
        """The forge username ``ensure_user`` bound to ``external_id``, or None."""
        raise NotImplementedError()

    @abstractmethod
    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        """Idempotently ensure a repository exists; return it.

        ``auto_init=False`` creates a truly empty repo (no initial commit) so an
        existing local history can be pushed to it.
        """
        raise NotImplementedError()

    @abstractmethod
    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        """Create a new repository; return it.

        Never returns one that exists already: a repository with that id, in
        any letter case (forges look names up case-insensitively), raises
        ``RepoExistsError``. A caller that places or grants access to what it
        created relies on that.
        """
        raise NotImplementedError()

    @abstractmethod
    def list_repos(self) -> list[Repo]:
        """List the repositories the backend can manage."""
        raise NotImplementedError()

    @abstractmethod
    def delete_repo(self, *, repo_id: str) -> None:
        """Delete a repository and everything in it (platform admin operation).

        Irreversible. Raise RepoNotFoundError if it does not exist.
        """
        raise NotImplementedError()

    @abstractmethod
    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        """Idempotently grant ``username`` access to ``repo_id``.

        Required so per-user workspaces can push their branch-per-workspace
        changes to a shared monorepo they don't own.
        """
        raise NotImplementedError()

    @abstractmethod
    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        """Idempotently take ``username``'s access to ``repo_id`` away (a user
        who is no collaborator is no error)."""
        raise NotImplementedError()

    @abstractmethod
    def list_user_repos(self, *, username: str) -> list[str]:
        """The ids of the repositories the forge user ``username`` reaches as a
        collaborator (not the ones it owns): what IAM must still allow."""
        raise NotImplementedError()

    @abstractmethod
    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        """List the files/dirs at ``path`` on ``ref`` (default branch if None)."""
        raise NotImplementedError()

    @abstractmethod
    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        """Fetch a single file's content at ``path`` on ``ref``."""
        raise NotImplementedError()

    @abstractmethod
    def upsert_file(
        self,
        *,
        repo_id: str,
        path: str,
        content: str | bytes,
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        """Create or update a file on ``branch`` and return the commit.

        Backends that support the forge Contents API (Forgejo/Gitea) should
        create when the path is missing and update when it exists (using the
        current blob SHA). ``content`` is UTF-8 text or raw bytes for binary
        assets (PNG, JPEG, and similar).
        """
        raise NotImplementedError()

    @abstractmethod
    def upsert_files(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        """Create or update many files on ``branch`` in as few commits as possible.

        Backends that can write a tree (local git, in-memory, Forgejo
        ``POST /repos/{owner}/{repo}/contents`` change-files) should make one
        commit. A backend that only has the single-file Contents API may loop
        ``upsert_file``; that leftover is N commits and must be documented.
        """
        raise NotImplementedError()

    @abstractmethod
    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        raise NotImplementedError()

    @abstractmethod
    def list_branches(self, *, repo_id: str) -> list[Branch]:
        raise NotImplementedError()

    @abstractmethod
    def get_branch(self, *, repo_id: str, name: str) -> Branch:
        """The branch of that exact name (``refs/heads/<name>``, never a tag or
        another ref); raise BranchNotFoundError if it does not exist."""
        raise NotImplementedError()

    @abstractmethod
    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        raise NotImplementedError()

    @abstractmethod
    def delete_branch(self, *, repo_id: str, name: str) -> None:
        """Delete a branch; raise BranchNotFoundError if it does not exist."""
        raise NotImplementedError()

    @abstractmethod
    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        """Return the diff between ``base`` and ``head`` refs."""
        raise NotImplementedError()

    @abstractmethod
    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
        actor: str | None = None,
    ) -> Proposal:
        """Open a change proposal (pull/merge request).

        ``actor`` (here and in ``add_comment``, ``submit_review`` and
        ``merge``) is the forge username the operation is made as, so the
        forge records and checks the real author, reviewer or merger; None is
        the backend's own account.
        """
        raise NotImplementedError()

    @abstractmethod
    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        raise NotImplementedError()

    @abstractmethod
    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        raise NotImplementedError()

    @abstractmethod
    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        raise NotImplementedError()

    @abstractmethod
    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        """List the commits a proposal contributes (head..base), newest last."""
        raise NotImplementedError()

    @abstractmethod
    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        raise NotImplementedError()

    @abstractmethod
    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        """List submitted reviews (approvals / change-requests / comments)."""
        raise NotImplementedError()

    @abstractmethod
    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
        actor: str | None = None,
    ) -> Comment:
        raise NotImplementedError()

    @abstractmethod
    def submit_review(
        self,
        *,
        repo_id: str,
        number: int,
        event: str,
        body: str = "",
        actor: str | None = None,
    ) -> Review:
        """Submit a review with ``event`` mapped to a normalized REVIEW_* state."""
        raise NotImplementedError()

    @abstractmethod
    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        raise NotImplementedError()

    @abstractmethod
    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int,
        required_checks: list[str],
    ) -> None:
        raise NotImplementedError()

    @abstractmethod
    def required_approvals(self, *, repo_id: str, branch: str) -> int:
        """How many approvals a proposal into ``branch`` needs before it is
        merged (its branch protection; 0 without one)."""
        raise NotImplementedError()

    @abstractmethod
    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        actor: str | None = None,
    ) -> MergeResult:
        """Merge a proposal; raise MergeBlockedError if protection forbids it."""
        raise NotImplementedError()

    @abstractmethod
    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        """List CI/CD workflow runs for a repo, newest first."""
        raise NotImplementedError()

    @abstractmethod
    def mint_git_token(
        self, *, user_id: str, external_id: str | None = None, label: str = ""
    ) -> str:
        """Mint a short-lived git access token for the forge user ``user_id``
        (a username), bound to the principal ``external_id``. ``label`` names
        what it is for (an environment, a laptop), so ``revoke_git_tokens``
        can end that one alone. A backend whose tokens do not expire on their
        own removes the expired ones of the user here."""
        raise NotImplementedError()

    @abstractmethod
    def revoke_git_tokens(self, *, user_id: str, label: str | None = None) -> int:
        """Revoke the git tokens ``mint_git_token`` made for the forge user
        ``user_id``: those of ``label``, or every one; return how many."""
        raise NotImplementedError()

    @abstractmethod
    def sweep_git_tokens(self) -> int:
        """Revoke every expired token ``mint_git_token`` made, of every forge
        user bound to a principal (never an administrator's): a backend whose
        tokens do not expire on their own ends them here, whether or not their
        user mints again. Return how many. 0 where tokens expire on their own."""
        raise NotImplementedError()
