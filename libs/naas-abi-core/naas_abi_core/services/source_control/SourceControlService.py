from __future__ import annotations

from dataclasses import replace

from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    as_service_account,
    call_subject,
    current_call_context,
    use_call_context,
    vouched_by_first_party,
)
from naas_abi_core.services.iam.guard import PLACEMENT_WRITER, ServiceGuard
from naas_abi_core.services.iam.listing import ResourceLister, named_lister
from naas_abi_core.services.ServiceBase import ServiceBase
from naas_abi_core.services.source_control.iam_catalog import CATALOG
from naas_abi_core.services.source_control.names import (
    commit_ok,
    file_path_ok,
    new_branch_name_ok,
    ref_ok,
    repo_id_ok,
    segment_ok,
    username_ok,
)
from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    BranchChange,
    CommentAdded,
    FilesCommitted,
    GitTokenMinted,
    ProposalMergeBlocked,
    ProposalMerged,
    ProposalOpened,
    RepoChange,
    ReviewSubmitted,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    REVIEW_APPROVED,
    REVIEW_CHANGES_REQUESTED,
    AccessDeniedError,
    Branch,
    BranchNotFoundError,
    Check,
    Comment,
    Commit,
    ContentEntry,
    Diff,
    FileContent,
    FileWrite,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeResult,
    Proposal,
    ProposalNotFoundError,
    Repo,
    RepoNotFoundError,
    Review,
    ValidationError,
    WorkflowRun,
)


def _invalid(what: str, value: object) -> ValidationError:
    return ValidationError(f"Invalid {what}: {value!r}")


def _check_path(path: str, *, root_ok: bool = False) -> None:
    """A file path stays inside the repository's tree: no dot or empty
    segment, no ``.git``, no query, fragment or control character."""
    if not file_path_ok(path, root_ok=root_ok):
        raise _invalid("path", path)


def _check_ref(ref: str | None, what: str = "ref") -> None:
    """A branch, tag or commit by git's rules, never an option (``-x``)."""
    if ref is not None and not ref_ok(ref):
        raise _invalid(what, ref)


def _check_commit(sha: str, what: str) -> None:
    if not commit_ok(sha):
        raise _invalid(what, sha)


def _check_username(username: str) -> None:
    if not username_ok(username):
        raise _invalid("username", username)


def _repo_missing(repo_id: str):
    return lambda: RepoNotFoundError(f"Repository {repo_id} not found")


def _branch_missing(repo_id: str, name: str):
    return lambda: BranchNotFoundError(f"Branch {name} not found in {repo_id}")


def _proposal_missing(repo_id: str, number: int | str):
    return lambda: ProposalNotFoundError(f"Proposal {number} not found in {repo_id}")


# The review states that change a reviewer's verdict on a proposal; a dismissed
# review never reaches the service (the adapters drop it).
_VERDICTS = frozenset({REVIEW_APPROVED, REVIEW_CHANGES_REQUESTED})


def _approves(event: str) -> bool:
    return event.strip().lower() in ("approve", REVIEW_APPROVED)


def repo_key(repo_id: str) -> str:
    """A repository's id as IAM names and places it: lowercase, because forges
    look repositories up case-insensitively (``Acme/Repo`` is ``acme/repo``)."""
    return repo_id.lower()


def _branch(repo_id: str, name: str) -> list[str]:
    return [repo_key(repo_id), name]


def _proposal(repo_id: str, number: int | str) -> list[str]:
    return [repo_key(repo_id), str(number)]


class SourceControlService(ServiceBase):
    """Domain service for git + in-app code review.

    Business logic knows nothing about Forgejo/Gitea; it depends only on the
    port. The operation is always the source of truth — event publishing is
    fail-safe and must never break a (potentially expensive) forge call.

    Every operation is authorized (``source_control:*``) once the
    service is wired with IAM: a repository is a placed container
    (``repo/<owner>%2F<name>``) holding its branches and proposals; a forge user
    is personal (``forge_user/<principal id>``). The principal an operation
    concerns is the call's user, or the actor when the call is on behalf of no
    one, never a request field.
    """

    def __init__(self, adapter: ISourceControlAdapter):
        super().__init__()
        self._adapter = adapter
        self._guard = ServiceGuard.of(CATALOG, self)

    @property
    def adapter(self) -> ISourceControlAdapter:
        """The wrapped secondary adapter -- public so callers (e.g.
        ``EngineNATSLoader``) can check what kind of adapter this service is
        backed by, mirroring ``ObjectStorageService.adapter``."""
        return self._adapter

    def __publish_event(self, event: object) -> None:
        if not self.services_wired:
            return
        if not self.services.events_available():
            return
        # The forge call is the source of truth; emit never raises.
        self.services.events.emit(event)

    def __repo_changed(self, operation: str, repo_id: str, **fields: object) -> None:
        self.__publish_event(
            RepoChange(operation=operation, repo_id=repo_id, **fields)  # type: ignore[arg-type]
        )

    def __files_committed(
        self, repo_id: str, branch: str, commit: Commit, file_count: int
    ) -> None:
        # The commit and how many paths, never their content.
        self.__publish_event(
            FilesCommitted(
                repo_id=repo_id, branch=branch, sha=commit.sha, file_count=file_count
            )
        )

    @staticmethod
    def _principal() -> str:
        """Whom a personal operation concerns (``call_subject``); an anonymous
        call concerns the anonymous principal, which IAM allows nothing."""
        return call_subject() or ANONYMOUS_PRINCIPAL.id

    # -- checks -----------------------------------------------------------------

    @staticmethod
    def _known_repo_id(repo_id: str) -> None:
        """No repository has an id that is not ``<owner>/<name>`` of plain
        segments: it is not found, whatever the caller may do."""
        if not repo_id_ok(repo_id):
            raise _repo_missing(repo_id)()

    def _repo(self, action: str, repo_id: str) -> None:
        self._known_repo_id(repo_id)
        self._guard.require(
            action, "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )

    def _on_branch(self, action: str, repo_id: str, name: str) -> None:
        self._known_repo_id(repo_id)
        self._guard.require(
            action,
            "branch",
            _branch(repo_id, name),
            not_found=_branch_missing(repo_id, name),
        )

    def _on_proposal(self, action: str, repo_id: str, number: int | str) -> None:
        self._known_repo_id(repo_id)
        self._guard.require(
            action,
            "proposal",
            _proposal(repo_id, number),
            not_found=_proposal_missing(repo_id, number),
        )

    def _visible_repo(self, repo_id: str) -> None:
        """A repository's items are listed only once the repository itself is
        visible: not found otherwise."""
        self._known_repo_id(repo_id)
        iam = self._guard.iam
        if iam is None:
            return
        name = self._guard.name("repo", repo_key(repo_id))
        if not iam.authorize("source_control:ListContents", name).visible:
            raise _repo_missing(repo_id)()

    # -- forge users ---------------------------------------------------------------

    def ensure_user(
        self, *, email: str, username: str, external_id: str | None = None
    ) -> str:
        """Ensure the forge user ``username`` of the call's principal.

        ``external_id`` is ignored once the service checks: the principal is the
        call's (``EnsureUser`` on its own ``forge_user``, which every user holds).
        """
        _check_username(username)
        if not self._guard.enforcing:
            # A facade: the owner it calls binds the call's principal.
            return self._adapter.ensure_user(
                external_id=external_id or self._principal(),
                email=email,
                username=username,
            )
        principal = self._principal()
        self._guard.require("EnsureUser", "forge_user", principal)
        return self._adapter.ensure_user(
            external_id=principal,
            email=email,
            username=username,
            # Only a first party's word about its user's email can claim an
            # account that predates the binding.
            vouched_email=vouched_by_first_party(),
        )

    def mint_git_token(self, *, user_id: str | None = None, label: str = "") -> str:
        """A short-lived git token for the call's principal's forge user
        (``ensure_user`` first). ``user_id`` is ignored: never take the user
        from a request. ``label`` names what the token is for
        (``revoke_git_tokens``).

        The token reaches what IAM lets its user write, and nothing else: the
        collaborations IAM no longer allows are dropped first."""
        if not self._guard.enforcing:
            # A facade: the owner it calls binds the call's principal, so a
            # missing user is its to fill; a given one is checked here.
            if user_id:
                _check_username(user_id)
            token = self._adapter.mint_git_token(user_id=user_id or "", label=label)
            self.__publish_event(GitTokenMinted(username=user_id or None))
            return token
        principal, username = self._own_forge_user()
        if username is None:
            raise ValidationError(
                "The caller has no forge user yet: call ensure_user first"
            )
        self._drop_collaborations(username)
        token = self._adapter.mint_git_token(
            user_id=username, external_id=principal, label=label
        )
        # Whose token, never the token.
        self.__publish_event(GitTokenMinted(username=username))
        return token

    def revoke_git_tokens(self, *, label: str | None = None) -> int:
        """Revoke the git tokens of the call's principal's forge user: those of
        ``label``, or every one. Returns how many."""
        if not self._guard.enforcing:
            return self._adapter.revoke_git_tokens(user_id="", label=label)
        _, username = self._own_forge_user()
        if username is None:
            return 0
        return self._adapter.revoke_git_tokens(user_id=username, label=label)

    def reconcile_forge_user(self) -> list[str]:
        """Put the call's principal's forge access in step with IAM: drop each
        collaboration IAM no longer allows (``source_control:UpsertFile`` on the
        repository), and when one is dropped, every git token of the user too
        (a token reaches every repository of its user). Returns the
        repositories dropped. Nexus calls it, acting for the person, when a
        membership or a role of theirs changes."""
        if not self._guard.enforcing:
            return []  # nothing to put in step with: the owner it calls does
        _, username = self._own_forge_user()
        if username is None:
            return []
        dropped = self._drop_collaborations(username)
        if dropped:
            self._adapter.revoke_git_tokens(user_id=username)
        return dropped

    def end_forge_access(self, *, principal_id: str) -> list[str]:
        """End every forge access of ``principal_id``: each collaboration and
        each git token, whatever IAM would answer for them (their account is
        deactivated or deleted, and may no longer be asked for). An admin action
        on their forge user (``EnsureUser``): Nexus makes it as ``api``. Returns
        the repositories dropped."""
        if not self._guard.enforcing:
            raise NotImplementedError("end_forge_access is the owner's")
        self._guard.require("EnsureUser", "forge_user", principal_id)
        username = self._adapter.find_user(external_id=principal_id)
        if username is None:
            return []
        _check_username(username)
        dropped: list[str] = []
        for repo_id in self._adapter.list_user_repos(username=username):
            self._adapter.remove_collaborator(repo_id=repo_id, username=username)
            dropped.append(repo_id)
        self._adapter.revoke_git_tokens(user_id=username)
        return dropped

    def sweep_git_tokens(self) -> int:
        """Revoke the expired git tokens of every forge user (the backend's
        ``sweep_git_tokens``), so a token ends with its life even when its user
        never mints again. The platform's: an admin action on every forge
        user."""
        if not self._guard.enforcing:
            return self._adapter.sweep_git_tokens()
        self._guard.require("EnsureUser", "forge_user", "-")
        return self._adapter.sweep_git_tokens()

    def _own_forge_user(self) -> tuple[str, str | None]:
        """The call's principal and its forge username (None without one),
        once ``MintGitToken`` on its own forge user is allowed."""
        principal = self._principal()
        self._guard.require("MintGitToken", "forge_user", principal)
        username = self._adapter.find_user(external_id=principal)
        if username is not None:
            _check_username(username)
        return principal, username

    def _drop_collaborations(self, username: str) -> list[str]:
        """Remove ``username`` from each repository it reaches that IAM no
        longer lets the call's principal write. Runs in that principal's call."""
        iam = self._guard.iam
        if iam is None:
            return []
        # The person's rights decide, not the reach of the credential that
        # asked: a key narrowed to one workspace keeps the others' access.
        person = replace(current_call_context(), scope=None)
        dropped: list[str] = []
        for repo_id in self._adapter.list_user_repos(username=username):
            if repo_id_ok(repo_id):
                name = self._guard.name("repo", repo_key(repo_id))
                with use_call_context(person):
                    if iam.authorize("source_control:UpsertFile", name).allowed:
                        continue
            self._adapter.remove_collaborator(repo_id=repo_id, username=username)
            dropped.append(repo_id)
        return dropped

    def _forge_actor(self) -> str | None:
        """The forge user an operation the forge records (a proposal, a
        comment, a review, a merge) is made as: the call's user's own. A call
        for a user with no forge user is refused rather than made as the
        forge's administrator; a service acting for no one acts as itself
        (None)."""
        if not self._guard.enforcing:
            return None
        username = self._adapter.find_user(external_id=self._principal())
        if username is not None:
            _check_username(username)
            return username
        if current_call_context().user is not None:
            raise ValidationError(
                "The caller has no forge user yet: call ensure_user first"
            )
        return None

    # -- repositories ----------------------------------------------------------------

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        """Create the repository, placed in the container of the call.

        Re-ensuring a repository that exists is not a create: it needs
        ``EnsureRepo`` on the repository as placed. One with no placement
        predates IAM: it is recorded on the platform, so no container claims it.
        """
        repo_id = self._new_repo_id(owner, name)
        iam = self._guard.iam
        if iam is not None and self._exists(repo_id):
            # Not a create: an existing repository is ensured where it is
            # placed, whatever the container of the call.
            canonical = self._guard.canonical_id("repo", repo_key(repo_id))
            if iam.placement_of("source_control", canonical) is None:
                # It predates IAM: the platform's, so no container claims it.
                with as_service_account(PLACEMENT_WRITER):
                    iam.put_placement("source_control", canonical)
                    iam.put_placement("source_control", f"{canonical}/*")
            self._repo("EnsureRepo", repo_id)
            repo = self._adapter.ensure_repo(
                owner=owner, name=name, private=private, auto_init=auto_init
            )
            self.__repo_changed("ensure_repo", repo_id)
            return repo
        creation = self._guard.create(
            "EnsureRepo", "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )
        repo = self._adapter.ensure_repo(
            owner=owner, name=name, private=private, auto_init=auto_init
        )
        creation.record()
        self.__repo_changed("ensure_repo", repo_id)
        return repo

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        """Create a new repository, placed in the container of the call.

        Unlike ``ensure_repo``, it never hands back a repository that exists:
        one with that id in any letter case raises ``RepoExistsError``, and
        nothing is placed. A caller may then place or grant access to what it
        gets back, knowing it created it.
        """
        repo_id = self._new_repo_id(owner, name)
        creation = self._guard.create(
            "EnsureRepo", "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )
        repo = self._adapter.create_repo(
            owner=owner, name=name, private=private, auto_init=auto_init
        )
        creation.record()
        self.__repo_changed("create_repo", repo_id)
        return repo

    @staticmethod
    def _new_repo_id(owner: str, name: str) -> str:
        if not (segment_ok(owner) and segment_ok(name)):
            raise ValidationError(
                "A repository's owner and name are letters, digits, '.', '_' "
                "and '-', starting with a letter or a digit"
            )
        return f"{owner}/{name}"

    def _exists(self, repo_id: str) -> bool:
        try:
            self._adapter.list_branches(repo_id=repo_id)
        except RepoNotFoundError:
            return False
        return True

    def iam_listers(self) -> dict[tuple[str, str], ResourceLister]:
        """What IAM lists of this service for the policy builder: its repositories.
        Read unchecked: IAM filters it as the caller (``list_resources``)."""
        return {
            (CATALOG.service, "repo"): named_lister(
                lambda query: self._adapter.list_repos(),
                lambda repo: self._guard.name(
                    "repo", repo_key(f"{repo.owner}/{repo.name}")
                ),
                lambda repo: f"{repo.owner}/{repo.name}",
            )
        }

    def list_repos(self) -> list[Repo]:
        return self._guard.filter(
            "ListRepos",
            "repo",
            self._adapter.list_repos(),
            lambda repo: repo_key(f"{repo.owner}/{repo.name}"),
        )

    def delete_repo(self, *, repo_id: str) -> None:
        self._repo("DeleteRepo", repo_id)
        self._adapter.delete_repo(repo_id=repo_id)
        self._guard.forget("repo", repo_key(repo_id))
        self.__repo_changed("delete_repo", repo_id)

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        """Grant a forge user access: ``AddCollaborator``, an admin action."""
        _check_username(username)
        self._repo("AddCollaborator", repo_id)
        self._adapter.add_collaborator(
            repo_id=repo_id, username=username, permission=permission
        )
        self.__repo_changed(
            "add_collaborator", repo_id, collaborator=username, permission=permission
        )

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        _check_path(path, root_ok=True)
        _check_ref(ref)
        self._repo("ListContents", repo_id)
        return self._adapter.list_contents(repo_id=repo_id, path=path, ref=ref)

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        _check_path(path)
        _check_ref(ref)
        self._repo("GetFile", repo_id)
        return self._adapter.get_file(repo_id=repo_id, path=path, ref=ref)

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
        _check_path(path)
        _check_ref(branch, "branch")
        self._on_branch("UpsertFile", repo_id, branch)
        commit = self._adapter.upsert_file(
            repo_id=repo_id,
            path=path,
            content=content,
            message=message,
            branch=branch,
            author_name=author_name,
            author_email=author_email,
        )
        self.__files_committed(repo_id, branch, commit, 1)
        return commit

    def upsert_files(
        self,
        *,
        repo_id: str,
        files: list[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        for item in files:
            if item.path:  # an empty path is no write: adapters skip it
                _check_path(item.path)
        _check_ref(branch, "branch")
        self._on_branch("UpsertFiles", repo_id, branch)
        commit = self._adapter.upsert_files(
            repo_id=repo_id,
            files=files,
            message=message,
            branch=branch,
            author_name=author_name,
            author_email=author_email,
        )
        self.__files_committed(
            repo_id, branch, commit, sum(1 for item in files if item.path)
        )
        return commit

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        _check_ref(ref)
        self._repo("ListCommits", repo_id)
        return self._adapter.list_commits(repo_id=repo_id, ref=ref, limit=limit)

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        self._visible_repo(repo_id)
        return self._guard.filter(
            "ListBranches",
            "branch",
            self._adapter.list_branches(repo_id=repo_id),
            lambda branch: _branch(repo_id, branch.name),
        )

    def get_branch(self, *, repo_id: str, name: str) -> Branch:
        """The branch of that exact name, or BranchNotFoundError."""
        _check_ref(name, "branch")
        self._on_branch("GetBranch", repo_id, name)
        return self._adapter.get_branch(repo_id=repo_id, name=name)

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        # Never a name git reads elsewhere first (``pull/1/head``, ``ORIG_HEAD``).
        if not new_branch_name_ok(name):
            raise _invalid("branch", name)
        _check_ref(from_ref)
        self._on_branch("CreateBranch", repo_id, name)
        created = self._adapter.create_branch(
            repo_id=repo_id, name=name, from_ref=from_ref
        )
        self.__publish_event(
            BranchChange(operation="create_branch", repo_id=repo_id, branch=name)
        )
        return created

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        _check_ref(name, "branch")
        self._on_branch("DeleteBranch", repo_id, name)
        self._adapter.delete_branch(repo_id=repo_id, name=name)
        self.__publish_event(
            BranchChange(operation="delete_branch", repo_id=repo_id, branch=name)
        )

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        """Files changed between two commits, named by their ids."""
        _check_commit(base, "base")
        _check_commit(head, "head")
        self._repo("GetDiff", repo_id)
        return self._adapter.get_diff(repo_id=repo_id, base=base, head=head)

    # -- proposals ----------------------------------------------------------------------

    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
    ) -> Proposal:
        _check_ref(source_branch, "source branch")
        _check_ref(target_branch, "target branch")
        for reviewer in reviewers or []:
            _check_username(reviewer)
        # Inside an existing repository: it takes the repository's placement.
        self._on_proposal("CreateProposal", repo_id, "-")
        proposal = self._adapter.create_proposal(
            repo_id=repo_id,
            title=title,
            body=body,
            source_branch=source_branch,
            target_branch=target_branch,
            reviewers=reviewers,
            actor=self._forge_actor(),
        )
        self.__publish_event(
            ProposalOpened(
                repo_id=repo_id,
                number=proposal.number,
                title=proposal.title,
                source_branch=proposal.source_branch,
                target_branch=proposal.target_branch,
                author=proposal.author,
            )
        )
        return proposal

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        self._visible_repo(repo_id)
        return self._guard.filter(
            "ListProposals",
            "proposal",
            self._adapter.list_proposals(repo_id=repo_id, state=state),
            lambda proposal: _proposal(repo_id, proposal.number),
        )

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        self._on_proposal("GetProposal", repo_id, number)
        return self._adapter.get_proposal(repo_id=repo_id, number=number)

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        self._on_proposal("GetProposalDiff", repo_id, number)
        return self._adapter.get_proposal_diff(repo_id=repo_id, number=number)

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        self._on_proposal("ListProposalCommits", repo_id, number)
        return self._adapter.list_proposal_commits(repo_id=repo_id, number=number)

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        self._on_proposal("ListComments", repo_id, number)
        return self._adapter.list_comments(repo_id=repo_id, number=number)

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        self._on_proposal("ListReviews", repo_id, number)
        return self._adapter.list_reviews(repo_id=repo_id, number=number)

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        self._repo("ListWorkflowRuns", repo_id)
        return self._adapter.list_workflow_runs(repo_id=repo_id, limit=limit)

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Comment:
        if path is not None:
            _check_path(path)
        self._on_proposal("AddComment", repo_id, number)
        comment = self._adapter.add_comment(
            repo_id=repo_id,
            number=number,
            body=body,
            path=path,
            line=line,
            actor=self._forge_actor(),
        )
        # Which comment, never its body.
        self.__publish_event(
            CommentAdded(repo_id=repo_id, number=number, comment_id=comment.id)
        )
        return comment

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        self._on_proposal("SubmitReview", repo_id, number)
        actor = self._forge_actor()
        if actor is not None and _approves(event):
            proposal = self._adapter.get_proposal(repo_id=repo_id, number=number)
            if proposal.author == actor:
                raise AccessDeniedError(
                    "The author of a proposal cannot approve it", status=403
                )
        review = self._adapter.submit_review(
            repo_id=repo_id, number=number, event=event, body=body, actor=actor
        )
        self.__publish_event(
            ReviewSubmitted(
                repo_id=repo_id,
                number=number,
                state=review.state,
                author=review.author,
            )
        )
        return review

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        self._on_proposal("ListChecks", repo_id, number)
        return self._adapter.list_checks(repo_id=repo_id, number=number)

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int,
        required_checks: list[str],
    ) -> None:
        _check_ref(branch, "branch")
        self._on_branch("SetBranchProtection", repo_id, branch)
        self._adapter.set_branch_protection(
            repo_id=repo_id,
            branch=branch,
            required_approvals=required_approvals,
            required_checks=required_checks,
        )
        self.__repo_changed(
            "set_branch_protection",
            repo_id,
            branch=branch,
            required_approvals=required_approvals,
        )

    def merge(self, *, repo_id: str, number: int, method: str = "merge") -> MergeResult:
        """Merge a proposal as the call's forge user. Its author merges it into
        a branch that needs approvals only with that many approvals of others:
        the author's own never count."""
        self._on_proposal("Merge", repo_id, number)
        actor = self._forge_actor()
        try:
            if actor is not None:
                self._require_approvals_of_others(repo_id, number, actor)
            result = self._adapter.merge(
                repo_id=repo_id, number=number, method=method, actor=actor
            )
        except MergeBlockedError as exc:
            self.__publish_event(
                ProposalMergeBlocked(repo_id=repo_id, number=number, reason=str(exc))
            )
            raise
        if result.merged:
            self.__publish_event(
                ProposalMerged(repo_id=repo_id, number=number, sha=result.sha)
            )
        return result

    def _require_approvals_of_others(
        self, repo_id: str, number: int, actor: str
    ) -> None:
        proposal = self._adapter.get_proposal(repo_id=repo_id, number=number)
        if proposal.author != actor:
            return  # the forge checks the approvals of a merge by someone else
        required = self._adapter.required_approvals(
            repo_id=repo_id, branch=proposal.target_branch
        )
        if required <= 0:
            return
        # Each reviewer's latest verdict counts, once: a second approval adds
        # nothing, and one its reviewer replaced (changes requested) is none.
        # A comment or a pending review changes no verdict (an inline comment
        # is a COMMENT review): the forge still shows the approval.
        latest: dict[str, str] = {}
        for review in self._adapter.list_reviews(repo_id=repo_id, number=number):
            if review.state in _VERDICTS:
                latest[review.author] = review.state
        approvals = sum(
            1
            for author, state in latest.items()
            if state == REVIEW_APPROVED and author != actor
        )
        if approvals < required:
            raise MergeBlockedError(
                f"merge blocked: {approvals}/{required} approvals by others than "
                "the author",
                status=405,
            )
