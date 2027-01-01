from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar, cast

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    Principal,
    as_service_account,
    call_subject,
    current_call_context,
    engine_alone,
    service_account,
    use_call_context,
    user,
    vouched_by_first_party,
)
from naas_abi_core.services.iam.guard import NEW_ID, PLACEMENT_WRITER, ServiceGuard
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.listing import ResourceLister, named_lister
from naas_abi_core.services.ServiceBase import ServiceBase
from naas_abi_core.services.source_control.iam_catalog import CATALOG
from naas_abi_core.services.source_control.names import (
    commit_ok,
    file_path_ok,
    forge_ok,
    full_commit_ok,
    full_repo_id,
    join_repo_id,
    owner_ok,
    ref_ok,
    repo_id_ok,
    segment_ok,
    split_repo_id,
    username_ok,
)
from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    BranchChange,
    CommentAdded,
    FilesCommitted,
    GitTokenMinted,
    GitTokenRevoked,
    ProposalMergeBlocked,
    ProposalMerged,
    ProposalOpened,
    ProposalUpdated,
    RepoChange,
    RepoTokenMinted,
    RepoTokenRevoked,
    ReviewSubmitted,
)
from naas_abi_core.services.source_control.opener import (
    opened_for,
    person_name,
    with_opener,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    PROPOSAL_OPEN,
    REPO_TOKEN_READ,
    REPO_TOKEN_WRITE,
    REVIEW_CHANGES_REQUESTED,
    REVIEW_COMMENT,
    AccessDeniedError,
    Branch,
    BranchNotFoundError,
    Check,
    Collaborator,
    Comment,
    Commit,
    ContentEntry,
    Diff,
    FileContent,
    FileWrite,
    ForgeUser,
    GitToken,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeResult,
    Proposal,
    ProposalHeadChangedError,
    ProposalMergedElsewhereError,
    ProposalNotFoundError,
    ProposalTargetChangedError,
    Repo,
    RepoNotFoundError,
    RepoToken,
    Review,
    SourceControlError,
    ValidationError,
    WorkflowRun,
)

if TYPE_CHECKING:
    from naas_abi_core.services.iam.IAMService import IAMService

T = TypeVar("T")
# The review events that approve nothing. Any other one counts as an approval.
_NO_APPROVAL = frozenset({REVIEW_CHANGES_REQUESTED, "request_changes", REVIEW_COMMENT})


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


# The life a repository token may be asked for: one minute to one day.
REPO_TOKEN_TTL_MIN = 60
REPO_TOKEN_TTL_MAX = 86_400


def _check_repo_token_request(permission: str, ttl_seconds: int) -> None:
    if permission not in (REPO_TOKEN_READ, REPO_TOKEN_WRITE):
        raise _invalid("permission (read or write)", permission)
    if (
        isinstance(ttl_seconds, bool)
        or not isinstance(ttl_seconds, int)
        or not REPO_TOKEN_TTL_MIN <= ttl_seconds <= REPO_TOKEN_TTL_MAX
    ):
        raise _invalid(
            f"ttl_seconds ({REPO_TOKEN_TTL_MIN} to {REPO_TOKEN_TTL_MAX})", ttl_seconds
        )


def _check_token(token: str) -> None:
    """A token to revoke: a non-empty line. Its value never goes in the error."""
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 4096
        or any(ord(char) < 0x21 or ord(char) == 0x7F for char in token)
    ):
        raise ValidationError("Invalid token")


def _check_username(username: str) -> None:
    if not username_ok(username):
        raise _invalid("username", username)


# The name of a git token, as forges name them (``abi-<user>-<hex>``).
_TOKEN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _check_token_name(name: str) -> None:
    """Not in the error: it can be a token, given where its name goes."""
    if not isinstance(name, str) or not _TOKEN_NAME.fullmatch(name):
        raise ValidationError("Invalid token name")


def _repo_missing(repo_id: str):
    return lambda: RepoNotFoundError(f"Repository {repo_id} not found")


def _branch_missing(repo_id: str, name: str):
    return lambda: BranchNotFoundError(f"Branch {name} not found in {repo_id}")


def _proposal_missing(repo_id: str, number: int | str):
    return lambda: ProposalNotFoundError(f"Proposal {number} not found in {repo_id}")


def repo_key(repo_id: str) -> str:
    """A repository's full id as IAM names and places it: lowercase, because
    forges look repositories up case-insensitively (``Acme/Repo`` is
    ``acme/repo``). Forge names are lowercase already: ``github:acme/app``."""
    return repo_id.lower()


# ``list_repos(forge=ALL_FORGES)`` lists the repositories of every forge.
ALL_FORGES = "*"


class LandsTasks(Protocol):
    """What this service asks the work service of its engine, in process only."""

    def tasks_land_on(self, repository: str, branch: str) -> bool: ...


def _forwards_forges(adapter: object) -> bool:
    """``ISourceControlAdapter.forwards_forges``, False for an adapter that
    does not say (a test double)."""
    return getattr(adapter, "forwards_forges", False) is True


def _nested_owners(adapter: object) -> bool:
    """``ISourceControlAdapter.nested_owners``, False for an adapter that does
    not say."""
    return getattr(adapter, "nested_owners", False) is True


def _acts_as_users(adapter: object) -> bool:
    """``ISourceControlAdapter.acts_as_users``, False for an adapter that does
    not say."""
    return getattr(adapter, "acts_as_users", False) is True


def _refused(exc: SourceControlError) -> bool:
    """Whether the forge answered and said no, rather than failed to answer (no
    status, a 5xx, a timeout, too many requests) or refused the adapter's own
    login (401)."""
    status = exc.status
    return (
        status is not None
        and 400 <= status < 500
        and status not in (401, 408, 425, 429)
    )


def _branch(repo_id: str, name: str) -> list[str]:
    return [repo_key(repo_id), name]


def _proposal(repo_id: str, number: int | str) -> list[str]:
    return [repo_key(repo_id), str(number)]


class SourceControlService(ServiceBase):
    """Domain service for git + in-app code review.

    Business logic knows nothing about Forgejo/Gitea; it depends only on the
    port. The operation is always the source of truth — event publishing is
    fail-safe and must never break a (potentially expensive) forge call.

    One service serves several forges: ``adapter`` is the default forge, and
    ``forges`` names the others (``{"github": GitHubAdapter(...)}``). A full
    repository id names its forge (``github:acme/app``); a bare
    ``<owner>/<name>`` is on the default forge. The service removes the forge
    and calls that forge's adapter with ``<owner>/<name>``. An id on a forge
    this service does not have is not found, as an invalid id.

    Every operation is authorized (``source_control:*``) once the
    service is wired with IAM: a repository is a placed container
    (``repo/<full id, encoded>``: ``repo/acme%2Fapp``,
    ``repo/github%3Aacme%2Fapp``) holding its branches and proposals; a forge
    user is personal (``forge_user/<principal id>``). The principal an
    operation concerns is the call's user, or the actor when the call is on
    behalf of no one, never a request field.
    """

    def __init__(
        self,
        adapter: ISourceControlAdapter,
        *,
        forges: Mapping[str, ISourceControlAdapter] | None = None,
    ):
        super().__init__()
        named = dict(forges or {})
        for name, forge_adapter in named.items():
            if not forge_ok(name):
                raise ValueError(
                    f"Invalid forge name {name!r}: 1 to 32 lowercase letters, "
                    "digits and '-', starting with a letter"
                )
            if _forwards_forges(forge_adapter):
                raise ValueError(
                    f"The forge {name!r} cannot be an adapter that calls "
                    "another engine (nats_rpc)"
                )
        if named and _forwards_forges(adapter):
            raise ValueError(
                "A service on an adapter that calls another engine (nats_rpc) "
                "has no named forge: that engine checks and routes them"
            )
        self._adapter = adapter
        self._forges = named
        self._guard = ServiceGuard.of(CATALOG, self)

    @property
    def adapter(self) -> ISourceControlAdapter:
        """The default forge's secondary adapter -- public so callers (e.g.
        ``EngineNATSLoader``) can check what kind of adapter this service is
        backed by, mirroring ``ObjectStorageService.adapter``."""
        return self._adapter

    @property
    def forges(self) -> Mapping[str, ISourceControlAdapter]:
        """The named forges' adapters, by forge name (read only). The default
        forge is ``adapter``: it has no name."""
        return MappingProxyType(self._forges)

    @property
    def _forwarding(self) -> bool:
        """A facade on another engine's service (the NATS client): that service
        checks and routes the full ids and the ``forge`` arguments."""
        return _forwards_forges(self._adapter)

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

    def _route(self, repo_id: str) -> tuple[ISourceControlAdapter, str]:
        """The adapter of a full repository id's forge, and the id that adapter
        takes (``<owner>/<name>``). An id that names no repository of this
        service (not ``[<forge>:]<owner>/<name>`` of plain segments, a forge it
        does not have, a nested owner on a forge without them) is not found,
        whatever the caller may do."""
        parts = split_repo_id(repo_id)
        if parts is None:
            raise _repo_missing(repo_id)()
        forge, local = parts
        if self._forwarding:
            # The service it calls routes the full id: only its form is
            # checked here, any owner depth a forge could accept.
            if not repo_id_ok(local, nested=True):
                raise _repo_missing(repo_id)()
            return self._adapter, repo_id
        adapter = self._forges.get(forge) if forge else self._adapter
        if adapter is None or not repo_id_ok(local, nested=_nested_owners(adapter)):
            raise _repo_missing(repo_id)()
        return adapter, local

    def _repo(self, action: str, repo_id: str) -> tuple[ISourceControlAdapter, str]:
        routed = self._route(repo_id)
        self._guard.require(
            action, "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )
        return routed

    def _on_branch(
        self, action: str, repo_id: str, name: str
    ) -> tuple[ISourceControlAdapter, str]:
        routed = self._route(repo_id)
        self._guard.require(
            action,
            "branch",
            _branch(repo_id, name),
            not_found=_branch_missing(repo_id, name),
        )
        return routed

    def _tasks_land_on(self, repo_id: str, name: str) -> bool:
        """Whether the work service of this engine lands tasks on the branch.
        Asked at each write: the services wired here hold the work service
        itself, with or without NATS, and it answers before it serves too."""
        if not self.services_wired or not self.services.work_available():
            return False
        return cast(LandsTasks, self.services.work).tasks_land_on(repo_id, name)

    def _writes_branch(
        self, action: str, repo_id: str, name: str
    ) -> tuple[ISourceControlAdapter, str]:
        """``_on_branch`` for a write. On a branch where the work service lands
        tasks, a write is a landing with no pull request: it also needs
        ``Merge`` on the repository. When nobody can say whether tasks land
        there, the write is refused for now (503). A facade does not check:
        the service it calls does."""
        if name.startswith("refs/"):
            # A forge may read `refs/heads/main` as `main`: one name for a branch.
            raise ValidationError(f"Name the branch without refs/: {name}")
        routed = self._on_branch(action, repo_id, name)
        if self._forwarding:
            return routed
        merges = _proposal(repo_id, NEW_ID)
        if self._guard.allowed("Merge", "proposal", merges):
            return routed
        try:
            lands = self._tasks_land_on(repo_id, name)
        except Exception as exc:
            logger.warning(
                "source_control: could not read whether tasks land on "
                f"{repo_id}@{name} ({type(exc).__name__}: {exc}); write refused"
            )
            raise SourceControlError(
                f"Could not check whether tasks land on {name}: try again shortly",
                status=503,
            ) from exc
        if lands:
            raise PermissionDeniedError(
                self._guard.action("Merge"),
                self._guard.name("proposal", merges),
                message=(
                    f"Tasks land on {name} in {repo_id}: a write there needs the "
                    "right to merge (source_control:Merge). An administrator of "
                    "its workspace can give you that right."
                ),
            )
        return routed

    def _on_proposal(
        self, action: str, repo_id: str, number: int | str
    ) -> tuple[ISourceControlAdapter, str]:
        routed = self._route(repo_id)
        self._guard.require(
            action,
            "proposal",
            _proposal(repo_id, number),
            not_found=_proposal_missing(repo_id, number),
        )
        return routed

    def _visible_repo(self, repo_id: str) -> tuple[ISourceControlAdapter, str]:
        """A repository's items are listed only once the repository itself is
        visible: not found otherwise."""
        routed = self._route(repo_id)
        iam = self._guard.iam
        if iam is None:
            return routed
        name = self._guard.name("repo", repo_key(repo_id))
        if not iam.authorize("source_control:ListContents", name).visible:
            raise _repo_missing(repo_id)()
        return routed

    def _forge_adapter(self, forge: str | None) -> ISourceControlAdapter:
        """The adapter of the forge named in a create or a list (None or
        ``""``: the default forge). A forge this service does not have is
        ``ValidationError``."""
        if forge is None or forge == "":
            return self._adapter
        adapter = self._forges.get(forge) if isinstance(forge, str) else None
        if adapter is None:
            raise _invalid("forge", forge)
        return adapter

    @staticmethod
    def _on_forge(repo: Repo, forge: str) -> Repo:
        """``repo`` as the service returns it: with its forge's name."""
        return repo if repo.forge == forge else replace(repo, forge=forge)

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
        self._check_not_anothers_id(username, principal)
        return self._adapter.ensure_user(
            external_id=principal,
            email=email,
            username=username,
            # Only a first party's word about its user's email can claim an
            # account that predates the binding.
            vouched_email=vouched_by_first_party(),
        )

    def _check_not_anothers_id(self, username: str, principal: str) -> None:
        """An account whose name is the id of a principal is that principal's, when the
        forge does not tell its binding (``forge_access``): nobody else takes the name."""
        # Only a service that checks asks, and its engine holds IAM itself.
        iam = cast("IAMService", self._guard.iam)
        if username.lower() == principal.lower():
            return
        kinds: tuple[Literal["user", "service_account"], ...]
        kinds = ("user", "service_account")
        for kind in kinds:
            # By the id only: an account of ABI can have a person's name.
            found = iam.resolve_principal(Principal(id=username.lower(), kind=kind))
            if found is None or found.id == principal:
                continue  # nobody's, or the caller's own id
            if username.lower() in (found.id.lower(), iam.user_name(found).lower()):
                raise AccessDeniedError(
                    f"Forge user {username} belongs to another principal"
                )

    def own_forge_user(self) -> str | None:
        """The forge username bound to the call's principal now (``ensure_user``
        bound it; a later ``ensure_user`` under another name renamed it), or None
        before any. Checked as ``ensure_user`` (``EnsureUser`` on the principal's
        own ``forge_user``): a caller reads only its own."""
        principal = self._principal()
        if self._guard.enforcing:
            self._guard.require("EnsureUser", "forge_user", principal)
        username = self._adapter.find_user(external_id=principal)
        if username is not None:
            _check_username(username)
        return username

    def mint_git_token(self, *, user_id: str | None = None) -> str:
        """A git token for the call's principal's forge user (``ensure_user``
        first). ``user_id`` is ignored: never take the user from a request."""
        if not self._guard.enforcing:
            # A facade: the owner it calls binds the call's principal, so a
            # missing user is its to fill; a given one is checked here.
            if user_id:
                _check_username(user_id)
            token = self._adapter.mint_git_token(user_id=user_id or "")
            self.__publish_event(GitTokenMinted(username=user_id or None))
            return token
        principal = self._principal()
        self._guard.require("MintGitToken", "forge_user", principal)
        username = self._adapter.find_user(external_id=principal)
        if username is None:
            raise ValidationError(
                "The caller has no forge user yet: call ensure_user first"
            )
        _check_username(username)
        token = self._adapter.mint_git_token(user_id=username, external_id=principal)
        # Whose token, never the token.
        self.__publish_event(GitTokenMinted(username=username))
        return token

    def mint_revocable_git_token(self, *, user_id: str | None = None) -> GitToken:
        """A git token for the call's principal's forge user, with the name that
        ``revoke_git_token`` takes. Checked as ``mint_git_token``
        (``MintGitToken`` on the principal's own ``forge_user``). ``user_id``
        is ignored: never take the user from a request."""
        if not self._guard.enforcing:
            # A facade: the owner it calls mints for the call's principal.
            minted = self._adapter.mint_revocable_git_token(user_id=user_id or "")
            # As `mint_git_token` on this path: whose token, never the token.
            self.__publish_event(GitTokenMinted(username=user_id or None))
            return minted
        principal, username = self._own_forge_user("MintGitToken")
        token = self._adapter.mint_revocable_git_token(
            user_id=username, external_id=principal
        )
        # Whose token, never the token.
        self.__publish_event(GitTokenMinted(username=username))
        return token

    def revoke_git_token(
        self, *, name: str, user_id: str | None = None, holder: str | None = None
    ) -> None:
        """Revoke a git token of the call's principal's own forge user, by its
        name: a token of another user is not reached (``RevokeGitToken`` on the
        principal's own ``forge_user``). A token that is gone is not an error.
        ``user_id`` is ignored, as for ``mint_git_token``.

        ``holder``: the principal whose token it is, for the engine's own account
        alone (a sandbox that it takes the token out of): any other caller is
        refused, one that acts for that principal too. The holder can be
        suspended or deleted: they are not asked."""
        _check_token_name(name)
        if not self._guard.enforcing:
            revoked = self._adapter.revoke_git_token(
                user_id=user_id or "", name=name, external_id=holder
            )
            if revoked is not False:
                self.__publish_event(
                    GitTokenRevoked(username=user_id or None, token_name=name)
                )
            return
        if holder is None:
            principal, username = self._own_forge_user("RevokeGitToken")
        else:
            if not engine_alone():
                raise PermissionDeniedError("RevokeGitToken", "forge_user")
            principal = holder
            self._guard.require("RevokeGitToken", "forge_user", principal)
            found = self._adapter.find_user(external_id=principal)
            if found is None:
                logger.warning(
                    f"source_control: {principal} has no forge user: git token {name} "
                    "went with it, there is nothing to revoke"
                )
                return
            _check_username(found)
            username = found
        revoked = self._adapter.revoke_git_token(
            user_id=username, name=name, external_id=principal
        )
        # Whose token and which, never the token; a token gone already: nothing.
        if revoked is not False:
            self.__publish_event(GitTokenRevoked(username=username, token_name=name))

    def _own_forge_user(self, action: str) -> tuple[str, str]:
        """The call's principal and its forge user, once ``action`` is allowed
        on the principal's own ``forge_user``."""
        principal = self._principal()
        self._guard.require(action, "forge_user", principal)
        username = self._adapter.find_user(external_id=principal)
        if username is None:
            raise ValidationError(
                "The caller has no forge user yet: call ensure_user first"
            )
        _check_username(username)
        return principal, username

    def list_git_tokens(self, *, user_id: str | None = None) -> list[str]:
        """The names of the git tokens that ABI minted for the call's principal's
        own forge user and that are not revoked (``ListGitTokens`` on its own
        ``forge_user``); never a token. None for a principal with no forge user.
        ``user_id`` is ignored, as for ``mint_git_token``."""
        if not self._guard.enforcing:
            return self._adapter.list_git_tokens(user_id=user_id or "")
        principal = self._principal()
        self._guard.require("ListGitTokens", "forge_user", principal)
        username = self._adapter.find_user(external_id=principal)
        if username is None:
            return []
        _check_username(username)
        return self._adapter.list_git_tokens(user_id=username, external_id=principal)

    def present_name(self, *, repo_id: str) -> str:
        """The full id of the repository under the name that its forge gives it now:
        ``repo_id`` itself, unless it was renamed or moved on the forge. For the
        network policy of a sandbox that has a clone of it: the engine's own read, so
        IAM is not asked, and the name goes to no caller. In process only, on the
        engine that serves the forges: no operation of the wire contract reaches
        it."""
        if self._forwarding:
            raise NotImplementedError("Only the engine that serves the forges knows")
        adapter, local = self._route(repo_id)
        now = adapter.present_name(repo_id=local)
        forge = repo_id.removesuffix(local)  # ``<forge>:``, or nothing
        # A forge has no case in its names: this is no other name.
        return repo_id if now.lower() == local.lower() else f"{forge}{now}"

    def end_git_token(
        self, *, user: ForgeUser, person: str, name: str, reason: str, repo_id: str = ""
    ) -> bool:
        """Revoke a git token of another person's forge user, when their access
        ends or no sandbox uses it (``forge_access``): ``RevokeGitToken`` on
        ``person``'s ``forge_user``, which a person holds on their own only.
        Recorded with the person and the reason. False when it was gone. In
        process only: no operation of the wire contract reaches it."""
        username = user.username
        _check_username(username)
        _check_token_name(name)
        self._guard.require("RevokeGitToken", "forge_user", person or username)
        revoked = self._adapter.revoke_git_token(
            user_id=username, name=name, external_id=user.external_id or None
        )
        if revoked is False:
            return False
        self.__publish_event(
            GitTokenRevoked(
                username=username,
                token_name=name,
                person=person or None,
                reason=reason,
                repo_id=repo_id or None,
            )
        )
        return True

    # -- the call's person on the forge ------------------------------------------------

    def _person(self) -> str | None:
        """The person the call acts for: its verified user, never a request field.
        None for an account that acts for no one, and on a service that checks
        nothing (a facade: the owner it calls knows the person)."""
        if self._forwarding or not self._guard.enforcing:
            return None
        person = current_call_context().user
        return person.id if person is not None else None

    def _as_person(
        self,
        adapter: ISourceControlAdapter,
        repo_id: str,
        act: Callable[[str], T],
        by_the_bot: Callable[[], T],
    ) -> T:
        """``act`` as the forge user of the call's person, once IAM allowed the
        operation; else ``by_the_bot``, as the forge's own account.

        The account of the forge acts only on an answer that says so: the forge has
        no users, the person has none there, IAM or the forge does not let them write
        to the repository. An error that is no answer (IAM or the forge does not
        answer) is raised: it never changes who acts."""
        username = self._writer(adapter, repo_id)
        if username is None:
            return by_the_bot()
        try:
            return act(username)
        except AccessDeniedError as refused:
            if refused.status == 401:
                raise
            logger.info(
                f"source_control: the forge did not let {username} act on {repo_id} "
                f"({refused}): its own account does"
            )
        return by_the_bot()

    def _writer(self, adapter: ISourceControlAdapter, repo_id: str) -> str | None:
        """The forge user bound to the call's person now, with the write access to
        the repository that IAM lets them have; None when the forge's own account
        acts. Forge users are on the default forge only."""
        person = self._person()
        if (
            person is None
            or adapter is not self._adapter
            or not _acts_as_users(adapter)
        ):
            return None
        try:
            # By the person's id. No action of its own: it is how the operation that
            # IAM allowed is done, also for an account that acts for the person.
            username = adapter.find_user(external_id=person)
        except AccessDeniedError as refused:
            if refused.status != 403:
                raise
            # The adapter's token is not an administrator's: it acts as no user.
            logger.warning(
                "source_control: the forge's token may not read its users "
                f"({refused}): proposals are its own account's"
            )
            return None
        if username is None:
            return None
        _check_username(username)
        may = self._may_write(adapter, person, username, repo_id)
        return username if may else None

    def _may_write(
        self,
        adapter: ISourceControlAdapter,
        person: str,
        username: str,
        repo_id: str,
    ) -> bool:
        """Whether IAM lets the person write to the repository (``repo_access``: their
        own rights, never those of an account that acts for them). Their forge user
        then gets write access, unless it has that or more now: the next sweep lowers
        what IAM does not give (``forge_access``)."""
        from naas_abi_core.services.source_control.repo_access import (
            WRITE,
            RepositoryAccessRefused,
            grant_repository_access,
            repository_access,
        )

        iam = self._guard.iam
        assert iam is not None  # `_person` found one on a service that checks
        themself = replace(
            current_call_context(),
            principal=service_account("engine"),
            on_behalf_of=user(person),
            audience=None,
            token_id=None,
            token_issued_at=None,
            scope=None,
            delegated_token=None,
        )
        try:
            with use_call_context(themself):
                if repository_access(iam, repo_id) != WRITE:
                    return False
                held = adapter.permission_of(repo_id=repo_id, username=username)
                if held not in ("write", "admin"):
                    grant_repository_access(self, iam, repo_id, username, need=WRITE)
        except RepositoryAccessRefused:
            return False
        except (PermissionDeniedError, ResourceNotFoundError, RepoNotFoundError) as no:
            # Not granted by us: the forge says whether they have the access.
            logger.info(f"source_control: no grant on {repo_id} for {username}: {no}")
        except SourceControlError as exc:
            if not _refused(exc):
                raise
            logger.info(f"source_control: no grant on {repo_id} for {username}: {exc}")
        return True

    def _check_not_own(
        self, adapter: ISourceControlAdapter, repo_id: str, number: int
    ) -> None:
        """Refuse to approve a proposal that the call's person opened. The forge's own
        account submits each review, so the forge cannot see that it is their own. A
        read that fails is raised: nothing is approved. A proposal that the forge's
        account opened needs no check: the forge refuses its approval itself. The
        adapter compares accounts, not usernames: a person can rename their own."""
        person = self._person()
        if (
            person is None
            or adapter is not self._adapter
            or not _acts_as_users(adapter)
        ):
            return
        if adapter.opened_by(repo_id=repo_id, number=number, external_id=person):
            raise ValidationError(
                "You opened this proposal: another person must approve it", status=422
            )

    def _opener_line(self) -> str | None:
        """The line that names the call's person in what the forge's own account
        opens; None for no person, or one with no name to show."""
        person, iam = self._person(), self._guard.iam
        if person is None or iam is None:
            return None
        with as_service_account("engine"):
            try:
                record = iam.resolve_user(person) or iam.get_principal(person)
            except IAMNotFoundError:
                return None
        name = person_name(record.display_name, record.email)
        return opened_for(name) if name else None

    # -- repositories ----------------------------------------------------------------

    def ensure_repo(
        self,
        *,
        owner: str,
        name: str,
        private: bool = True,
        auto_init: bool = True,
        forge: str | None = None,
    ) -> Repo:
        """Create the repository, placed in the container of the call.

        ``forge`` names the forge (None: the default forge); a forge this
        service does not have is ``ValidationError``.

        Re-ensuring a repository that exists is not a create: it needs
        ``EnsureRepo`` on the repository as placed. One with no placement
        predates IAM (every repository of an outside forge, the first time):
        it is recorded on the platform, so no container claims it.
        """
        adapter, forge, repo_id = self._new_repo(owner, name, forge)
        iam = self._guard.iam
        if iam is not None and self._exists(adapter, self._adapter_id(repo_id)):
            # Not a create: an existing repository is ensured where it is
            # placed, whatever the container of the call.
            canonical = self._guard.canonical_id("repo", repo_key(repo_id))
            if iam.placement_of("source_control", canonical) is None:
                # It predates IAM: the platform's, so no container claims it.
                with as_service_account(PLACEMENT_WRITER):
                    iam.put_placement("source_control", canonical)
                    iam.put_placement("source_control", f"{canonical}/*")
            self._repo("EnsureRepo", repo_id)
            repo = self._make_repo(
                adapter, "ensure_repo", owner, name, private, auto_init, forge
            )
            self.__repo_changed("ensure_repo", repo_id)
            return repo
        creation = self._guard.create(
            "EnsureRepo", "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )
        repo = self._make_repo(
            adapter, "ensure_repo", owner, name, private, auto_init, forge
        )
        creation.record()
        self.__repo_changed("ensure_repo", repo_id)
        return repo

    def create_repo(
        self,
        *,
        owner: str,
        name: str,
        private: bool = True,
        auto_init: bool = True,
        forge: str | None = None,
    ) -> Repo:
        """Create a new repository, placed in the container of the call.

        ``forge`` names the forge (None: the default forge); a forge this
        service does not have is ``ValidationError``.

        Unlike ``ensure_repo``, it never hands back a repository that exists:
        one with that id in any letter case raises ``RepoExistsError``, and
        nothing is placed. A caller may then place or grant access to what it
        gets back, knowing it created it.
        """
        adapter, forge, repo_id = self._new_repo(owner, name, forge)
        creation = self._guard.create(
            "EnsureRepo", "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )
        repo = self._make_repo(
            adapter, "create_repo", owner, name, private, auto_init, forge
        )
        creation.record()
        self.__repo_changed("create_repo", repo_id)
        return repo

    def _new_repo(
        self, owner: str, name: str, forge: str | None
    ) -> tuple[ISourceControlAdapter, str, str]:
        """The adapter, the forge (``""``: the default one) and the full id of
        a repository to ensure or create. A facade checks only the forms: the
        service it calls has the forges."""
        if self._forwarding:
            if forge and not forge_ok(forge):
                raise _invalid("forge", forge)
            adapter, nested = self._adapter, True
        else:
            adapter = self._forge_adapter(forge)
            nested = _nested_owners(adapter)
        forge = forge or ""
        return (
            adapter,
            forge,
            join_repo_id(forge, self._new_repo_id(owner, name, nested=nested)),
        )

    def _adapter_id(self, repo_id: str) -> str:
        """The id an adapter takes for a full id that ``_new_repo`` made: the
        full id on a facade, ``<owner>/<name>`` on a forge's own adapter."""
        return repo_id if self._forwarding else repo_id.partition(":")[2] or repo_id

    def _make_repo(
        self,
        adapter: ISourceControlAdapter,
        method: str,
        owner: str,
        name: str,
        private: bool,
        auto_init: bool,
        forge: str,
    ) -> Repo:
        """``ensure_repo`` or ``create_repo`` on the forge's adapter; a facade
        also passes the forge to the service it calls."""
        call = getattr(cast(Any, adapter), method)
        extra = {"forge": forge or None} if self._forwarding else {}
        repo = call(
            owner=owner, name=name, private=private, auto_init=auto_init, **extra
        )
        return self._on_forge(repo, forge)

    @staticmethod
    def _new_repo_id(owner: str, name: str, *, nested: bool = False) -> str:
        if not (owner_ok(owner, nested=nested) and segment_ok(name)):
            raise ValidationError(
                "A repository's owner and name are letters, digits, '.', '_' "
                "and '-', starting with a letter or a digit"
                + (
                    " (an owner of this forge may have up to 20 segments joined by '/')"
                    if nested
                    else ""
                )
            )
        return f"{owner}/{name}"

    @staticmethod
    def _exists(adapter: ISourceControlAdapter, adapter_id: str) -> bool:
        try:
            adapter.list_branches(repo_id=adapter_id)
        except RepoNotFoundError:
            return False
        return True

    def _forges_of(self, forge: str | None) -> list[tuple[str, ISourceControlAdapter]]:
        """The forges a list reads: the default one (None or ``""``), a named
        one, or all of them (``ALL_FORGES``), the default forge first."""
        if forge == ALL_FORGES:
            return [("", self._adapter), *self._forges.items()]
        return [(forge or "", self._forge_adapter(forge))]

    def _all_repos(self) -> list[Repo]:
        """Every forge's repositories, for IAM's listers. A named forge that
        fails is left out with a warning, so the policy builder stays usable;
        the default forge's error is raised. Through a NATS facade, the remote
        engine raises when one of its forges fails: the list is then the
        default forge's only."""
        if self._forwarding:
            remote = cast(Any, self._adapter)
            try:
                return remote.list_repos(forge=ALL_FORGES)
            except Exception as exc:  # noqa: BLE001 - one forge must not break the list
                logger.warning(
                    "source_control: the remote engine could not list all its "
                    f"forges ({type(exc).__name__}: {exc}); listing its default "
                    "forge only"
                )
                return remote.list_repos(forge=None)
        repos = [self._on_forge(r, "") for r in self._adapter.list_repos()]
        for forge, adapter in self._forges.items():
            try:
                listed = adapter.list_repos()
            except Exception as exc:  # noqa: BLE001 - one forge must not break the list
                logger.warning(
                    f"source_control: forge {forge!r} left out of the repository "
                    f"list ({type(exc).__name__}: {exc})"
                )
                continue
            repos.extend(self._on_forge(r, forge) for r in listed)
        return repos

    def iam_listers(self) -> dict[tuple[str, str], ResourceLister]:
        """What IAM lists of this service for the policy builder: the
        repositories of all its forges, by their full ids. Read unchecked: IAM
        filters it as the caller (``list_resources``)."""
        return {
            (CATALOG.service, "repo"): named_lister(
                lambda query: self._all_repos(),
                lambda repo: self._guard.name("repo", repo_key(full_repo_id(repo))),
                full_repo_id,
            )
        }

    def list_repos(self, *, forge: str | None = None) -> list[Repo]:
        """The repositories the caller may list, each with its ``forge``.
        ``forge``: None (the default forge only), a forge's name (that forge
        only), or ``ALL_FORGES`` (``"*"``: every forge; an error of one forge
        is raised). A forge this service does not have is ``ValidationError``.
        """
        if self._forwarding:
            if forge not in (None, "", ALL_FORGES) and not forge_ok(forge):
                raise _invalid("forge", forge)
            repos = cast(Any, self._adapter).list_repos(forge=forge or None)
        else:
            repos = [
                self._on_forge(repo, name)
                for name, adapter in self._forges_of(forge)
                for repo in adapter.list_repos()
            ]
        return self._guard.filter(
            "ListRepos", "repo", repos, lambda repo: repo_key(full_repo_id(repo))
        )

    def delete_repo(self, *, repo_id: str) -> None:
        adapter, local = self._repo("DeleteRepo", repo_id)
        adapter.delete_repo(repo_id=local)
        self._guard.forget("repo", repo_key(repo_id))
        self.__repo_changed("delete_repo", repo_id)

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        """Grant a forge user access: ``AddCollaborator``, an admin action."""
        _check_username(username)
        adapter, local = self._repo("AddCollaborator", repo_id)
        adapter.add_collaborator(
            repo_id=local, username=username, permission=permission
        )
        self.__repo_changed(
            "add_collaborator", repo_id, collaborator=username, permission=permission
        )

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        """Take a forge user's access to a repository: ``RemoveCollaborator``, an
        admin action, for whoever may give the access too (``AddCollaborator``: a
        permission that was approved with a Deny of that one, before this action
        existed, does not open this one). A user without access is not an error.
        One who has the access through a team of the forge is refused, and nothing
        changes: a team can open other repositories, that the caller may not touch.
        Only the Forgejo adapter names teams: on GitHub and GitLab, an access through a
        team or a group is not refused, and stays."""
        _check_username(username)
        self._repo("AddCollaborator", repo_id)
        adapter, local = self._repo("RemoveCollaborator", repo_id)
        # A service that forwards leaves this to the owner of the forge.
        known = [] if self._forwarding else adapter.list_collaborators(repo_id=local)
        for held in known:
            if held.teams and held.username.lower() == username.lower():
                raise ValidationError(
                    f"{username} has access to {repo_id} through a team of the forge "
                    f"({', '.join(held.teams)}): an administrator of the forge must "
                    "change the team"
                )
        adapter.remove_collaborator(repo_id=local, username=username)
        self.__repo_changed("remove_collaborator", repo_id, collaborator=username)

    def reduce_access(
        self,
        *,
        repo_id: str,
        username: str,
        permission: str | None,
        person: str,
        reason: str,
        leave_teams: bool = False,
    ) -> None:
        """Bring a forge user's access down to ``permission`` (None: no access),
        because the right of ``person`` changed (``forge_access``). Checked as
        ``remove_collaborator`` and ``add_collaborator``, and recorded with the
        person and the reason. ``leave_teams``: a team of the forge gives access
        too. The user leaves it last: a call that fails before that leaves more
        access, which the next pass takes, and never less than ``permission``.
        ``repo_id`` is as the forge lists it, also a name that no other operation
        accepts. In process only, as ``end_git_token``."""
        _check_username(username)
        if permission is None:
            self._listed_repo("RemoveCollaborator", repo_id)
            self._adapter.remove_collaborator(repo_id=repo_id, username=username)
        else:
            self._listed_repo("AddCollaborator", repo_id)
            self._adapter.add_collaborator(
                repo_id=repo_id, username=username, permission=permission
            )
        if leave_teams:
            self._listed_repo("RemoveCollaborator", repo_id)
            self._adapter.leave_teams(repo_id=repo_id, username=username)
        self.record_reduced_access(
            repo_id=repo_id,
            username=username,
            permission=permission,
            person=person,
            reason=reason,
        )

    def keep_access(self, *, repo_id: str, username: str, permission: str) -> None:
        """Make a forge user a direct collaborator, before they leave a team that
        gives them the access now. In process only, as ``reduce_access``."""
        _check_username(username)
        self._listed_repo("AddCollaborator", repo_id)
        self._adapter.add_collaborator(
            repo_id=repo_id, username=username, permission=permission
        )
        self.__repo_changed(
            "add_collaborator", repo_id, collaborator=username, permission=permission
        )

    def take_repository(
        self, *, repo: Repo, owner: str | None, person: str, reason: str
    ) -> str:
        """Take a repository of the default forge from the forge user who owns it, for
        whom IAM gives no right to it (``forge_access``): the forge's own account is its
        owner then, and nobody else has access. Checked as ``remove_collaborator``, and
        recorded with the person, the reason and ``owner``, the username that it is taken
        from (None: not known any more). In process only, as ``reduce_access``."""
        repo_id = full_repo_id(repo)
        self._listed_repo("RemoveCollaborator", repo_id)
        taken = self._adapter.take_repo(repo=repo)
        self.__repo_changed(
            "take_repository",
            repo_id,
            collaborator=owner,
            person=person or None,
            reason=reason,
        )
        return taken

    def _listed_repo(self, action: str, repo_id: str) -> None:
        """The check of ``action`` on a repository of the default forge that the
        forge itself listed: its name is not limited to the segments that a
        caller may name (``.profile``)."""
        self._guard.require(
            action, "repo", repo_key(repo_id), not_found=_repo_missing(repo_id)
        )

    def record_reduced_access(
        self,
        *,
        repo_id: str,
        username: str,
        permission: str | None,
        person: str,
        reason: str,
    ) -> None:
        """Record what ``reduce_access`` did. Also for one that raised, once the forge
        shows that it was made. In process only."""
        self.__repo_changed(
            "remove_collaborator" if permission is None else "add_collaborator",
            repo_id,
            collaborator=username,
            permission=permission,
            person=person or None,
            reason=reason,
        )

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        """The forge users a repository is open to, with what each may do."""
        adapter, local = self._repo("ListCollaborators", repo_id)
        return adapter.list_collaborators(repo_id=local)

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        _check_path(path, root_ok=True)
        _check_ref(ref)
        adapter, local = self._repo("ListContents", repo_id)
        return adapter.list_contents(repo_id=local, path=path, ref=ref)

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        _check_path(path)
        _check_ref(ref)
        adapter, local = self._repo("GetFile", repo_id)
        return adapter.get_file(repo_id=local, path=path, ref=ref)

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
        adapter, local = self._writes_branch("UpsertFile", repo_id, branch)
        commit = adapter.upsert_file(
            repo_id=local,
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
        expected_head: str | None = None,
    ) -> Commit:
        """See ``ISourceControlAdapter.upsert_files``; ``expected_head`` makes the
        commit conditional on the branch's head (``HeadMovedError`` otherwise)."""
        for item in files:
            if item.path:  # an empty path is no write: adapters skip it
                _check_path(item.path)
        _check_ref(branch, "branch")
        if expected_head is not None:
            _check_commit(expected_head, "expected_head")
        adapter, local = self._writes_branch("UpsertFiles", repo_id, branch)
        conditional = {} if expected_head is None else {"expected_head": expected_head}
        commit = adapter.upsert_files(
            repo_id=local,
            files=files,
            message=message,
            branch=branch,
            author_name=author_name,
            author_email=author_email,
            **conditional,
        )
        self.__files_committed(
            repo_id, branch, commit, sum(1 for item in files if item.path)
        )
        return commit

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        _check_ref(ref)
        adapter, local = self._repo("ListCommits", repo_id)
        return adapter.list_commits(repo_id=local, ref=ref, limit=limit)

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        adapter, local = self._visible_repo(repo_id)
        return self._guard.filter(
            "ListBranches",
            "branch",
            adapter.list_branches(repo_id=local),
            lambda branch: _branch(repo_id, branch.name),
        )

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        _check_ref(name, "branch")
        _check_ref(from_ref)
        adapter, local = self._writes_branch("CreateBranch", repo_id, name)
        created = adapter.create_branch(repo_id=local, name=name, from_ref=from_ref)
        self.__publish_event(
            BranchChange(operation="create_branch", repo_id=repo_id, branch=name)
        )
        return created

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        _check_ref(name, "branch")
        adapter, local = self._writes_branch("DeleteBranch", repo_id, name)
        adapter.delete_branch(repo_id=local, name=name)
        self.__publish_event(
            BranchChange(operation="delete_branch", repo_id=repo_id, branch=name)
        )

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        """Files changed between two commits, named by their ids."""
        _check_commit(base, "base")
        _check_commit(head, "head")
        adapter, local = self._repo("GetDiff", repo_id)
        return adapter.get_diff(repo_id=local, base=base, head=head)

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
        """Open a proposal, as the forge user of the call's person where the forge
        can (``_as_person``). Else the forge's own account opens it, and the text
        ends with a line that names the person (``opener.py``)."""
        _check_ref(source_branch, "source branch")
        _check_ref(target_branch, "target branch")
        for reviewer in reviewers or []:
            _check_username(reviewer)
        # Inside an existing repository: it takes the repository's placement.
        adapter, local = self._on_proposal("CreateProposal", repo_id, "-")

        def by_the_bot() -> Proposal:
            # The name is read before anything opens: a read that fails opens nothing.
            return opened(body=with_opener(body, self._opener_line()))

        opened = partial(
            adapter.create_proposal,
            repo_id=local,
            title=title,
            source_branch=source_branch,
            target_branch=target_branch,
            reviewers=reviewers,
        )
        proposal = self._as_person(
            adapter,
            repo_id,
            lambda username: opened(body=body, as_user=username),
            by_the_bot,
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
        """Close (``state="closed"``) or reopen (``"open"``) a proposal, move it
        to another target branch, or change its title or body: ``UpdateProposal``
        (write) on the proposal. A field left None does not change; at least
        one is set. A merged proposal raises ``ProposalMergedError``."""
        if state is None and target_branch is None and title is None and body is None:
            raise ValidationError(
                "update_proposal needs state, target_branch, title or body"
            )
        if state is not None and state not in (PROPOSAL_OPEN, PROPOSAL_CLOSED):
            raise _invalid("state (open or closed)", state)
        if target_branch is not None:
            _check_ref(target_branch, "target branch")
            if state == PROPOSAL_CLOSED:
                # The target changes only when the proposal stays open.
                raise ValidationError(
                    "update_proposal: a closed proposal keeps its target branch"
                )
        if title is not None and (not isinstance(title, str) or not title.strip()):
            raise _invalid("title", title)
        if body is not None and not isinstance(body, str):
            raise _invalid("body", body)
        adapter, local = self._on_proposal("UpdateProposal", repo_id, number)
        updated = adapter.update_proposal(
            repo_id=local,
            number=number,
            state=state,
            target_branch=target_branch,
            title=title,
            body=body,
        )
        changed = [
            name
            for name, value in (
                ("state", state),
                ("target_branch", target_branch),
                ("title", title),
                ("body", body),
            )
            if value is not None
        ]
        # What changed, never the body's text.
        self.__publish_event(
            ProposalUpdated(
                repo_id=repo_id,
                number=number,
                state=state,
                target_branch=target_branch,
                title=title,
                changed=",".join(changed),
            )
        )
        return updated

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        adapter, local = self._visible_repo(repo_id)
        return self._guard.filter(
            "ListProposals",
            "proposal",
            adapter.list_proposals(repo_id=local, state=state),
            lambda proposal: _proposal(repo_id, proposal.number),
        )

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        adapter, local = self._on_proposal("GetProposal", repo_id, number)
        return adapter.get_proposal(repo_id=local, number=number)

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        adapter, local = self._on_proposal("GetProposalDiff", repo_id, number)
        return adapter.get_proposal_diff(repo_id=local, number=number)

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        adapter, local = self._on_proposal("ListProposalCommits", repo_id, number)
        return adapter.list_proposal_commits(repo_id=local, number=number)

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        adapter, local = self._on_proposal("ListComments", repo_id, number)
        return adapter.list_comments(repo_id=local, number=number)

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        adapter, local = self._on_proposal("ListReviews", repo_id, number)
        return adapter.list_reviews(repo_id=local, number=number)

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        adapter, local = self._repo("ListWorkflowRuns", repo_id)
        return adapter.list_workflow_runs(repo_id=local, limit=limit)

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
        adapter, local = self._on_proposal("AddComment", repo_id, number)
        comment = adapter.add_comment(
            repo_id=local, number=number, body=body, path=path, line=line
        )
        # Which comment, never its body.
        self.__publish_event(
            CommentAdded(repo_id=repo_id, number=number, comment_id=comment.id)
        )
        return comment

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        """Review a proposal, as the forge's own account. A person cannot approve a
        proposal that they opened, also through an account that acts for them
        (``ValidationError``)."""
        adapter, local = self._on_proposal("SubmitReview", repo_id, number)
        if event.lower() not in _NO_APPROVAL:
            self._check_not_own(adapter, local, number)
        review = adapter.submit_review(
            repo_id=local, number=number, event=event, body=body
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
        adapter, local = self._on_proposal("ListChecks", repo_id, number)
        return adapter.list_checks(repo_id=local, number=number)

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        """Protect a branch, or change its protection
        (``ISourceControlAdapter.set_branch_protection``): an admin action."""
        _check_ref(branch, "branch")
        adapter, local = self._on_branch("SetBranchProtection", repo_id, branch)
        adapter.set_branch_protection(
            repo_id=local,
            branch=branch,
            required_approvals=required_approvals,
            required_checks=required_checks,
            service_only=service_only,
        )
        self.__repo_changed(
            "set_branch_protection",
            repo_id,
            branch=branch,
            required_approvals=required_approvals,
            service_only=service_only,
        )

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        head_sha: str | None = None,
        target_branch: str | None = None,
    ) -> MergeResult:
        """Merge a proposal. With ``head_sha``, only while the proposal's head
        is that commit: else ``ProposalHeadChangedError``, and nothing merges.

        ``head_sha`` is a full commit id (40 or 64 hexadecimal digits, as
        ``Proposal.head_sha`` gives it): a short one could never match. The
        adapter gets it in lowercase.

        With ``target_branch``, only while the proposal goes into that branch:
        else ``ProposalTargetChangedError``. Who can write to the repository can
        change the target, also between the approval and the merge. One that
        merged into another branch all the same (the target changed during the
        merge) gives ``ProposalMergedElsewhereError``: its code is there.

        It merges as the forge user of the call's person where the forge can,
        else as the forge's own account (``_as_person``). When the forge refuses
        the person, its own account merges into a branch where tasks land only,
        as far as ``target_branch`` says where the merge goes: the protection
        of such a branch names that account alone. The refusal of any other
        branch stands, since the target can have changed to a protected one."""
        if head_sha is not None:
            if not full_commit_ok(head_sha):
                raise _invalid("head_sha (a full commit id)", head_sha)
            head_sha = head_sha.lower()
        if target_branch is not None:
            _check_ref(target_branch, "target branch")
        adapter, local = self._on_proposal("Merge", repo_id, number)
        merged = partial(
            adapter.merge,
            repo_id=local,
            number=number,
            method=method,
            head_sha=head_sha,
            **({} if target_branch is None else {"target_branch": target_branch}),
        )

        def as_person(username: str) -> MergeResult:
            try:
                return merged(as_user=username)
            except AccessDeniedError as refused:
                if (
                    target_branch is not None
                    and refused.status != 401
                    and not self._tasks_land_on(repo_id, target_branch)
                ):
                    raise MergeBlockedError(
                        f"The forge did not let {username} merge into "
                        f"{target_branch}: {refused}",
                        status=refused.status,
                    ) from refused
                raise

        try:
            result = self._as_person(adapter, repo_id, as_person, merged)
        except (
            MergeBlockedError,
            ProposalHeadChangedError,
            ProposalTargetChangedError,
        ) as exc:
            self.__publish_event(
                ProposalMergeBlocked(repo_id=repo_id, number=number, reason=str(exc))
            )
            raise
        if result.merged:
            self.__publish_event(
                ProposalMerged(repo_id=repo_id, number=number, sha=result.sha)
            )
            if target_branch is not None:
                self._check_merged_into(adapter, local, repo_id, number, target_branch)
        return result

    @staticmethod
    def _check_merged_into(
        adapter: ISourceControlAdapter,
        local: str,
        repo_id: str,
        number: int,
        target_branch: str,
    ) -> None:
        """A merged proposal keeps its target: one that is not ``target_branch``
        changed between the last look and the merge, and is an error to act on."""
        try:
            into = adapter.get_proposal(repo_id=local, number=number).target_branch
        except (SourceControlError, OSError) as exc:
            logger.warning(
                f"source_control: {repo_id}#{number} merged, and the forge did not "
                f"say into which branch ({type(exc).__name__})"
            )
            return
        if into != target_branch:
            logger.error(
                f"source_control: {repo_id}#{number} merged into {into}, not "
                f"{target_branch}: its target changed during the merge"
            )
            raise ProposalMergedElsewhereError(
                f"{repo_id}#{number} merged into {into}, not {target_branch}: its "
                f"target changed during the merge. Look at {into} now"
            )

    # -- repository tokens -----------------------------------------------------------

    def mint_repo_token(
        self,
        *,
        repo_id: str,
        permission: str = "write",
        ttl_seconds: int = 3600,
    ) -> RepoToken:
        """A short git token for the repository ``repo_id`` only:
        ``MintRepoToken`` (write) on the repository as placed.

        ``permission`` is ``read`` or ``write``; ``ttl_seconds`` is 60 to
        86,400. The forge can give the token another life:
        ``RepoToken.expires_at`` is its true end. The audit event never holds
        the token.
        """
        _check_repo_token_request(permission, ttl_seconds)
        adapter, local = self._repo("MintRepoToken", repo_id)
        token = adapter.mint_repo_token(
            repo_id=local, permission=permission, ttl_seconds=ttl_seconds
        )
        self.__publish_event(
            RepoTokenMinted(
                repo_id=repo_id,
                permission=token.permission,
                expires_at=token.expires_at,
            )
        )
        return token

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        """Revoke a token that ``mint_repo_token`` gave: ``MintRepoToken`` on
        the repository. A token revoked or expired already is not an error.

        The audit event ``RepoTokenRevoked`` records the request the forge
        accepted: the port does not say if there was a token to revoke."""
        _check_token(token)
        adapter, local = self._repo("MintRepoToken", repo_id)
        adapter.revoke_repo_token(repo_id=local, token=token)
        self.__publish_event(RepoTokenRevoked(repo_id=repo_id))
