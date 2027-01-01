from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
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

# Repository token permissions (``mint_repo_token``).
REPO_TOKEN_READ = "read"
REPO_TOKEN_WRITE = "write"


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
    # The named forge the repository is on (``forges:`` in the engine
    # config), empty on the default forge. Adapters leave it empty: the service
    # sets it. ``names.full_repo_id(repo)`` is the id operations take.
    forge: str = ""
    # The forge's own id of the account that owns it (``ForgeUser.id``). Empty: the
    # adapter does not say. In process only: it does not go over NATS.
    owner_id: str = ""


@dataclass(frozen=True)
class ContentEntry:
    """One entry in a repository directory listing."""

    name: str
    path: str
    type: str  # "file" | "dir" | "submodule" (no file: get_file refuses it)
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
    """The files changed. ``truncated``: the forge cut the list (GitHub's
    compare gives 300 files at most; GitLab says its diffs overflowed), so
    files that changed may be missing from ``files``."""

    files: tuple[DiffFile, ...] = field(default_factory=tuple)
    truncated: bool = False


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
    # The head commit of the source branch: the commit a merge pinned to a
    # head (``merge(head_sha=...)``) must name. None when the forge does not say.
    head_sha: str | None = None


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
class RepoToken:
    """A short git token for one repository (``mint_repo_token``).

    ``username`` is the git user name to send with ``token`` over HTTPS.
    ``expires_at`` is the true end of the token (ISO 8601, UTC), which the
    forge can set to another value than the life asked for. ``permission`` is
    ``read`` or ``write``. The token never shows in a repr.
    """

    token: str = field(repr=False)
    username: str
    expires_at: str | None
    permission: str


@dataclass(frozen=True)
class MergeResult:
    merged: bool
    sha: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class GitToken:
    """A git token of one forge user, and the name that revokes it
    (``revoke_git_token``). ``repr`` never shows the token."""

    name: str
    token: str = field(repr=False)


# What a forge lets a user do with a repository, from the least to the most.
ACCESS_LEVELS = ("read", "write", "admin")
# Every git token that ABI mints for a forge user has a name that starts so: a
# token with another name is a person's own, and ABI never revokes it.
GIT_TOKEN_PREFIX = "abi-"


@dataclass(frozen=True)
class Collaborator:
    """A forge user that a repository is open to, and how."""

    username: str
    permission: str  # one of ACCESS_LEVELS
    # The teams of the forge that give the access. Empty: the user is a direct
    # collaborator only.
    teams: tuple[str, ...] = ()
    # With ``teams``: what the user may do on the code. ``permission`` is the most in
    # any part of the repository (the wiki, the issues). Empty: nothing, or the
    # adapter does not say. In process only: it does not go over NATS.
    code: str = ""
    # The forge's own id of the account (``ForgeUser.id``). In process only too.
    user_id: str = ""


@dataclass(frozen=True)
class ForgeUser:
    """A forge user that ABI made (``ensure_user``) or minted tokens for."""

    username: str
    # The principal it is bound to. Empty when the forge does not tell: the account
    # predates the binding (only its email says whose it is), or its own name is the
    # principal's id.
    external_id: str = ""
    email: str = ""
    # The forge's own id of the account, which a rename does not change: a person can
    # rename their own at any moment. Empty: the adapter has none.
    id: str = ""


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


class ProposalHeadChangedError(SourceControlError):
    """The proposal's head is not the commit the merge was pinned to
    (``merge(head_sha=...)``): nothing was merged."""


class ProposalTargetChangedError(SourceControlError):
    """The proposal does not go into the branch the merge was meant for
    (``merge(target_branch=...)``): who can write can change the target."""


class ProposalMergedElsewhereError(ProposalTargetChangedError):
    """The proposal merged, but into another branch than the caller named: its
    target changed during the merge. Its code is on that branch now."""


def check_target(repo_id: str, number: int, target: str, expected: str | None) -> None:
    """``ProposalTargetChangedError`` when ``expected`` is given and the proposal
    goes into another branch."""
    if expected is not None and target != expected:
        raise ProposalTargetChangedError(
            f"{repo_id}#{int(number)} goes into {target or 'an unknown branch'}, "
            f"not {expected}: nothing merged"
        )


class ProposalMergedError(SourceControlError):
    """The proposal is merged: ``update_proposal`` changes nothing on it."""


class AccessDeniedError(SourceControlError):
    """RBAC / scope denial (401/403)."""


class ValidationError(SourceControlError):
    """The request was rejected as invalid (422)."""


def proposal_update_steps(
    *,
    name: str,
    current: str,
    source_branch: str,
    state: str | None,
    target_branch: str | None,
) -> int:
    """How an adapter sends ``update_proposal`` to its forge: 1 request, or 2
    (reopen, then the new target). ``current`` is the proposal's state as the
    adapter read it (``PROPOSAL_*``); ``name`` says which proposal in an error.

    The rule, for every adapter, checked before anything is sent: a merged
    proposal does not change (ProposalMergedError); the target changes only
    when the proposal is open after the call, so a new target with
    ``state="closed"``, or on a closed proposal that is not reopened, is
    ValidationError (GitHub refuses the base of a closed pull request); and a
    target that is the proposal's own source branch is ValidationError. A
    reopen with a new target is 2 requests on every forge: when the second is
    refused, the proposal is open on its old target.
    """
    if current == PROPOSAL_MERGED:
        raise ProposalMergedError(f"{name} is merged")
    if target_branch is None:
        return 1
    open_after = state == PROPOSAL_OPEN or (state is None and current == PROPOSAL_OPEN)
    if not open_after:
        raise ValidationError(
            f"{name}: a closed proposal keeps its target branch; reopen it to"
            " change the target"
        )
    if target_branch == source_branch:
        raise ValidationError(f"{name}: the target is its own source branch")
    return 1 if current == PROPOSAL_OPEN else 2


class HeadMovedError(SourceControlError):
    """A conditional write (``expected_head``) was refused: the branch is no longer
    at the commit the writer started from. Nothing was committed. ``head`` is the
    branch's head now (None when the branch is gone)."""

    def __init__(
        self, message: str = "", *, head: str | None = None, status: int | None = None
    ) -> None:
        super().__init__(message, status=status)
        self.head = head


class ISourceControlAdapter(ABC):
    """Secondary (driven) port for a git forge with in-app code review.

    ``repo_id`` is always the ``"owner/name"`` string, without a forge: the
    service removes the forge of a full id (``github:owner/name``) before it
    calls the adapter of that forge. An adapter does not know its forge's name.
    """

    # True when an owner can have more than one segment (``group/sub``, up to
    # ``names.MAX_OWNER_SEGMENTS``), as GitLab's subgroups. Else an id with a
    # nested owner is not found, and a create with one is ``ValidationError``.
    nested_owners: bool = False
    # True for an adapter that calls another engine's service (the NATS
    # client): it takes full repository ids and the ``forge`` argument of
    # ``ensure_repo``, ``create_repo`` and ``list_repos``, and that service
    # checks and routes them. A service on such an adapter has no named forge.
    forwards_forges: bool = False

    # True for a forge with a user account for each person, on which the adapter can
    # act as one (``as_user``). Else the forge's own account (the bot) does each call,
    # and an ``as_user`` is ``NotImplementedError``.
    acts_as_users: bool = False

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

    def permission_of(self, *, repo_id: str, username: str) -> str | None:
        """What the forge says that ``username`` may do with the repository:
        ``read``, ``write`` or ``admin`` (its owner too), None for nothing. Only an
        adapter with ``acts_as_users`` has it."""
        raise NotImplementedError()

    @abstractmethod
    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        """Take the access to ``repo_id`` that ``username`` has as a collaborator.
        A user without access, or that the forge does not have, is not an error.
        Not reached: a repository that the user owns, an administrator of the
        forge, and what a team gives (``leave_teams``)."""
        raise NotImplementedError()

    def leave_teams(self, *, repo_id: str, username: str) -> None:
        """Take ``username`` out of each team that opens ``repo_id``. Such a team
        can open other repositories too, and the user loses these as well. Only a
        forge whose ``list_collaborators`` names teams has it."""
        raise NotImplementedError("leave_teams is not supported: no teams are known")

    def take_repo(self, *, repo: Repo) -> str:
        """Make the forge's own account the owner of ``repo``, which one of ABI's
        forge users owns, and close each way in that the owner could have opened: its
        collaborators, keys, webhooks, mirrors, open proposals, and what its CI runs
        and holds. Nothing in the repository is lost.
        Return its new ``<owner>/<name>``. Called again after an error, it finishes
        what it began. ``RepoNotFoundError``: it is gone, or has another owner now, and
        nothing else (not that a part of it was gone already). In
        process only."""
        raise NotImplementedError("take_repo is not supported: no user owns one")

    def find_repo(self, *, repo: Repo) -> Repo | None:
        """``repo`` as it is now, by its id: another owner and name, perhaps. None when
        it is not there any more. In process only."""
        raise NotImplementedError("find_repo is not supported: no user owns one")

    def present_name(self, *, repo_id: str) -> str:
        """The ``<owner>/<name>`` that the forge gives the repository now: a forge
        answers to the old name of one that was renamed or moved, and sends git to
        the new one. ``RepoNotFoundError``: no repository has this name. In process
        only."""
        raise NotImplementedError("present_name is not supported")

    def half_taken(self, *, repos: Sequence[Repo]) -> list[Repo]:
        """Those of ``repos`` that the forge's own account owns, and that a
        ``take_repo`` which was cut off did not close: call it again for each. In
        process only."""
        return []

    @contextmanager
    def name_held(self, user: ForgeUser) -> Iterator[str]:
        """The username that ``user`` has now. Until the end, this adapter gives the
        account no other one: what is done by the name is done to this account. An
        error when the account is not there any more. In process only."""
        yield user.username

    @abstractmethod
    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        """The forge users ``repo_id`` is open to, each once with the most that
        it may do: its collaborators, and the members of its teams. Never cut
        short: a list that cannot be read whole is an error."""
        raise NotImplementedError()

    @abstractmethod
    def list_forge_users(self) -> list[ForgeUser]:
        """The forge users that are ABI's: made by ``ensure_user``, or minted a
        token for before the accounts were bound to principals. Never an account
        that someone made on the forge, and never an administrator. A forge
        where ABI has no accounts raises NotImplementedError."""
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
        expected_head: str | None = None,
    ) -> Commit:
        """Create or update many files on ``branch`` in as few commits as possible.

        Backends that can write a tree (local git, in-memory, Forgejo
        ``POST /repos/{owner}/{repo}/contents`` change-files) should make one
        commit. A backend that only has the single-file Contents API may loop
        ``upsert_file``; that leftover is N commits and must be documented.

        ``expected_head`` makes the write conditional (compare-and-swap): the
        commit lands only if ``branch`` is still at that commit (its full id, as
        ``list_branches`` gives it), checked atomically with the commit, so two
        writers on the same head never both land, even from two processes.
        Otherwise ``HeadMovedError`` carrying the branch's head now, and nothing
        is committed. A conditional write is always one commit, never retried on
        a newer head. A backend that cannot make it conditional raises
        ``NotImplementedError`` rather than commit unconditionally.

        Local git and in-memory swap the ref itself. Forgejo has no ref
        compare-and-swap: it checks the head, then sends every file's blob as it
        was at ``expected_head`` (change-files ``sha``; ``create`` for a file it
        did not have), which Forgejo verifies in the commit it pushes. So a write
        lands only if the files it touches are as they were at ``expected_head``;
        a concurrent commit to other files only can land before it, and nothing
        is overwritten.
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
    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        raise NotImplementedError()

    @abstractmethod
    def delete_branch(self, *, repo_id: str, name: str) -> None:
        """Delete a branch; raise BranchNotFoundError if it does not exist."""
        raise NotImplementedError()

    @abstractmethod
    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        """Return the diff between ``base`` and ``head`` refs.

        A ``base`` or ``head`` the repository does not have raises
        ValidationError (RepoNotFoundError is for a missing repository).
        """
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
        as_user: str | None = None,
    ) -> Proposal:
        """Open a change proposal (pull/merge request).

        ``as_user``: the forge user (a username) who opens it, on an adapter with
        ``acts_as_users``; None is the forge's own account. ``AccessDeniedError`` when
        the forge does not let that user do it, or cannot act as them: nothing was
        opened then, and the caller may open it with the forge's own account. A forge
        that does not answer is another error. The service alone names the user, from
        the call's person: never a value that a caller gave.
        """
        raise NotImplementedError()

    def opened_by(self, *, repo_id: str, number: int, external_id: str) -> bool:
        """Whether a forge user bound to ``external_id`` (``ensure_user``) opened the
        proposal. By what a rename does not change (the forge's id of the account),
        never by a username: a person can rename their own at any moment. An answer
        without that id is ``SourceControlError``, not "no". Only an adapter with
        ``acts_as_users`` has it."""
        raise NotImplementedError()

    @abstractmethod
    def update_proposal(
        self,
        *,
        repo_id: str,
        number: int,
        state: str | None = None,
        target_branch: str | None = None,
        title: str | None = None,
        body: str | None = None,
    ) -> Proposal:
        """Change an open or closed proposal; return it as it is then.

        ``state`` is ``open`` (reopen) or ``closed`` (close); ``target_branch``
        moves it to another target; ``title`` and ``body`` replace its text.
        A field left None does not change, and at least one is set. Each
        adapter reads the proposal first and applies ``proposal_update_steps``:
        a merged proposal raises ProposalMergedError; a new target only for a
        proposal that is open after the call, never its own source branch,
        else ValidationError; nothing is sent then. A target the repository
        does not have is ValidationError, checked before anything is sent. A
        second open proposal for the same source and target is
        ValidationError from the forge.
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
    ) -> Comment:
        raise NotImplementedError()

    @abstractmethod
    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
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
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        """Protect a branch, or change the protection it has.

        ``required_approvals`` and ``required_checks``: what a merge into it
        needs; None keeps what the protection has (nothing for a new one).
        ``service_only``: only the account of this adapter pushes to it and
        merges into it on the forge, administrators of the repository too; a
        protection that is so stays so without it. Safe to repeat."""
        raise NotImplementedError()

    @abstractmethod
    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        head_sha: str | None = None,
        target_branch: str | None = None,
        as_user: str | None = None,
    ) -> MergeResult:
        """Merge a proposal; raise MergeBlockedError if protection forbids it.

        With ``head_sha`` (a full commit id, in lowercase), merge only while
        the proposal's head is that commit; else raise ProposalHeadChangedError
        and merge nothing. With ``target_branch``, merge only while the proposal
        goes into that branch; else raise ProposalTargetChangedError. No forge
        pins the target itself, so it is read right before each try.
        A proposal that is not open raises MergeBlockedError.
        ``as_user``: who merges, as for ``create_proposal``; ``AccessDeniedError``
        when the forge does not let that user merge it: nothing merged then.
        """
        raise NotImplementedError()

    @abstractmethod
    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        """List CI/CD workflow runs for a repo, newest first."""
        raise NotImplementedError()

    @abstractmethod
    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        """Mint a scoped git access token for the forge user ``user_id`` (a
        username), bound to the principal ``external_id``."""
        raise NotImplementedError()

    @abstractmethod
    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        """As ``mint_git_token``, with the token's name, which
        ``revoke_git_token`` takes to revoke it."""
        raise NotImplementedError()

    @abstractmethod
    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> bool | None:
        """Revoke the git token ``name`` of the forge user ``user_id``. A token
        that is gone already is not an error: False then. None: the adapter
        cannot tell (a client of the owner, which records it). ``external_id``:
        the principal that the user is bound to."""
        raise NotImplementedError()

    @abstractmethod
    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        """The names of the git tokens that ABI minted for the forge user
        ``user_id`` and that are not revoked (``GIT_TOKEN_PREFIX``); never a
        token, and never the name of one that a person made."""
        raise NotImplementedError()

    @abstractmethod
    def mint_repo_token(
        self,
        *,
        repo_id: str,
        permission: str = REPO_TOKEN_WRITE,
        ttl_seconds: int = 3600,
    ) -> RepoToken:
        """Mint a short git token for the repository ``repo_id`` only.

        ``permission`` is ``read`` or ``write``. The forge can give the token
        another life than ``ttl_seconds``: ``RepoToken.expires_at`` is its
        true end. An adapter that cannot mint one raises NotImplementedError
        with its reason.
        """
        raise NotImplementedError()

    @abstractmethod
    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        """Revoke a token that ``mint_repo_token`` gave for ``repo_id``.

        A token that is revoked or expired already is not an error, and
        neither is a token the adapter does not know for ``repo_id``: there is
        then nothing to revoke.
        """
        raise NotImplementedError()
