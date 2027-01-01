from __future__ import annotations

import asyncio
import contextvars
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Protocol

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    CallContext,
    as_service_account,
    call_subject,
    current_call_context,
    engine_alone,
    use_call_context,
    vouched_by_first_party,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GIT_BOT_TOKEN,
    GIT_REPO_TOKEN,
    GIT_USER_TOKEN,
    MAX_CUT_FROM,
    PHASE_ERROR,
    PHASE_RUNNING,
    PHASE_STOPPED,
    AccessDeniedError,
    CodingEnvironmentError,
    CredentialGrant,
    GitCredential,
    GitLoan,
    GitTokenStaysError,
    ICodingEnvironmentAdapter,
    InvalidRequestError,
    ISandboxAdapter,
    NotAloneError,
    ProvisionFailedError,
    ProvisionTimeoutError,
    SandboxProcess,
    SandboxRequest,
    SecretNotGivenError,
    WorkspaceAccess,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
    WorkspaceStatus,
    WorkspaceTemplate,
    branch_name_ok,
    environment_name_ok,
    purpose_ok,
    repository_ok,
    split_repository,
)
from naas_abi_core.services.coding_environment.iam_catalog import CATALOG
from naas_abi_core.services.coding_environment.ontologies.modules.CodingEnvironmentEventOntology import (
    CredentialGranted,
    CredentialRevoked,
    CredentialRotated,
    SandboxProcessOpened,
    WorkspaceAccessGranted,
    WorkspaceDeleted,
    WorkspaceProvisioned,
    WorkspaceProvisionFailed,
    WorkspaceStarted,
    WorkspaceStopped,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
)
from naas_abi_core.services.iam.listing import ResourceLister, named_lister
from naas_abi_core.services.iam.names import UNRESOLVED, parse_container
from naas_abi_core.services.ServiceBase import ServiceBase
from naas_abi_core.services.source_control.SourceControlPorts import (
    ValidationError as SourceControlValidationError,
)

if TYPE_CHECKING:
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        SandboxPolicySource,
        SandboxPolicyWriter,
    )

# The owner segment of an environment whose owner this service does not know:
# only grants on every environment (``environment/*``) reach it.
UNKNOWN_OWNER = "-"
# A git name or email is one line: no line break, no other control character.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Key-like strings that an error of a login grant never repeats.
_KEY_LIKE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")
# The life asked for a repository token (the forge may give another: GitHub
# gives one hour), and how long before its end it is renewed.
REPO_TOKEN_SECONDS = 3600
REPO_TOKEN_RENEW_BEFORE = timedelta(minutes=15)
# How long a sandbox may take to stop before it starts again (``hold``).
HOLD_STOP_SECONDS = 120.0


HELD = (
    "The work of this sandbox is being saved for somebody else: try again in a moment."
)


@dataclass
class _Use:
    """The short uses of one sandbox by the engine (``borrow``), in this process."""

    lock: threading.RLock = field(default_factory=threading.RLock)
    borrowers: int = 0
    # A borrower started it, and nobody else took it since: it stops with the last borrower.
    woken: bool = False
    waiting: int = 0  # the calls that hold the lock, or wait for it
    # Nobody but the engine uses it (``hold``), and whether that ends with its git credential.
    held: bool = False
    held_until_revoked: bool = False


@dataclass
class _RepoToken:
    """The ``repo`` token of one sandbox, in this process: to renew it before
    its end and to revoke it with the sandbox. ``context`` is the call that
    minted it (the sandbox's owner): a renewal runs as that call, so
    ``source_control`` checks ``MintRepoToken`` again each time."""

    repository: str
    token: str = field(repr=False)
    expires_at: datetime | None
    context: CallContext = field(repr=False)
    # A renewal IAM refused (the owner lost a right): it is not tried again. The token stays until its end, and is
    # still revoked with the sandbox.
    renewable: bool = True


def _end_of(expires_at: str | None) -> datetime | None:
    """An ISO 8601 end, in UTC; None when there is none or it does not read."""
    if not expires_at:
        return None
    try:
        end = datetime.fromisoformat(expires_at)
    except ValueError:
        return None
    return end if end.tzinfo is not None else end.replace(tzinfo=UTC)


class LoginTokenValue(Protocol):
    """A person's token, in process only: ``reveal()`` gives it; its ``repr``
    does not (``agent_session``'s ``LoginToken``)."""

    def reveal(self) -> str: ...


def _scrubbed(text: str, value: str) -> str:
    """``text`` without ``value`` and without ``sk-ant-`` forms."""
    if value:
        text = text.replace(value, "***")
    return _KEY_LIKE.sub("***", text)


def _missing(workspace_id: str):
    return lambda: WorkspaceNotFoundError(f"Workspace {workspace_id} not found")


def _placement() -> tuple[str, str, str]:
    """The ABI organization, workspace and work project ids of the call's
    container (empty for none): where a sandbox is made."""
    container = current_call_context().container
    if not container or container == UNRESOLVED:
        return "", "", ""
    try:
        steps = parse_container(container)
    except ValueError:
        return "", "", ""
    organization = next((s.value for s in steps if s.type == "organization"), "")
    workspace = next((s.value for s in steps if s.type == "workspace"), "")
    project = next(
        (s.value for s in steps if s.service == "work" and s.type == "project"), ""
    )
    return organization, workspace, project


def _same_purpose(existing: WorkspaceStatus, purpose: str | None) -> None:
    """An existing sandbox is adopted only for the purpose that marked it: a
    sandbox that the engine did not mark is never taken for one of its own,
    nor the reverse."""
    if existing.purpose != (purpose or ""):
        raise WorkspaceNameConflictError(
            f"Workspace '{existing.name}' already exists for another use"
        )


class CodingEnvironmentService(ServiceBase):
    """Domain service for orchestrating per-user coding environments.

    Business logic knows nothing about Coder; it depends only on the port.
    The operation is always the source of truth — event publishing is
    fail-safe and must never break a (long, expensive) provision.

    Every operation is authorized (``coding_environment:*``) once the
    service is wired with IAM. An environment is personal:
    ``environment/<owner principal id>/<environment id>``, placed in the
    container of the call when it is provisioned. The principal an operation
    concerns is the call's user, or the actor when the call is on behalf of no
    one; ``user_id`` arguments are ignored then. The owner of an environment
    comes from the orchestrator's records: the environments it lists for the
    principal's orchestrator user.
    """

    def __init__(self, adapter: ICodingEnvironmentAdapter):
        super().__init__()
        self._adapter = adapter
        self._guard = ServiceGuard.of(CATALOG, self)
        # Environment ownership is read from the
        # orchestrator for the calling principal and cached per process, and
        # the Coder adapter keeps its principal bindings per process too. After
        # a restart, or on another replica, an environment is found again once
        # its owner's orchestrator user is ensured (Nexus ensures it before each
        # per-user operation); until then it answers as not found. Persisting
        # the bindings is not done yet.
        self._owners: dict[str, str] = {}  # environment id -> owner principal
        # The repository token of each sandbox of this process (environment id).
        self._repo_tokens: dict[str, _RepoToken] = {}
        self._repo_tokens_lock = threading.Lock()
        # One lock for each sandbox: a renewal, a renewal on adopt and a delete of the same sandbox run one at a
        # time, so none keeps a token the other revoked or replaced.
        self._sandbox_token_locks: dict[str, threading.Lock] = {}
        # Who uses a sandbox that was stopped (``borrow``), and one lock for each: a stop and a start of the same
        # sandbox run one at a time.
        self._uses: dict[str, _Use] = {}
        self._uses_lock = threading.Lock()
        # The name that the forge gives a repository now (``use_repository_names``).
        self._present_name: Callable[[str], str] | None = None

    def set_services(self, services: IEngine.Services) -> None:
        super().set_services(services)
        if isinstance(self._adapter, ISandboxAdapter):
            # The adapter's own credentials (its gateway's TLS material) come
            # from the secret service by name, read as the engine.
            use_secrets = getattr(self._adapter, "use_secrets", None)
            if callable(use_secrets) and services.secret_available():
                use_secrets(self._engine_secret)

    def _engine_secret(self, key: str) -> str | None:
        with as_service_account("engine"):
            value = self.services.secret.get(key)
        return value if isinstance(value, str) else None

    @property
    def adapter(self) -> ICodingEnvironmentAdapter:
        """The wrapped secondary adapter -- public so callers (e.g.
        ``EngineNATSLoader``) can check what kind of adapter this service is
        backed by, mirroring ``ObjectStorageService.adapter``."""
        return self._adapter

    def __publish_event(self, event: object) -> None:
        if not self.services_wired:
            return
        if not self.services.events_available():
            return
        # The orchestration call is the source of truth; emit never raises.
        self.services.events.emit(event)

    # -- who ------------------------------------------------------------------------

    @staticmethod
    def _principal() -> str:
        """Whom a personal operation concerns (``call_subject``); an anonymous
        call concerns the anonymous principal, which IAM allows nothing."""
        return call_subject() or ANONYMOUS_PRINCIPAL.id

    def _orchestrator_user(self, principal: str) -> str:
        found = self._adapter.find_user(external_id=principal)
        if found is None:
            raise AccessDeniedError(
                "The caller has no orchestrator user yet: call ensure_user first"
            )
        return found

    def _owner(self, workspace_id: str) -> str:
        """The principal owning an environment, from the orchestrator's records."""
        owner = self._owners.get(workspace_id)
        if owner is not None:
            return owner
        if isinstance(self._adapter, ISandboxAdapter):
            # A sandbox carries its owner (a gateway label): another process,
            # or an administrator, finds it there.
            try:
                found = self._adapter.get_status(workspace_id=workspace_id).owner
            except WorkspaceNotFoundError:
                found = ""
            if found:
                self._owners[workspace_id] = found
                return found
            return UNKNOWN_OWNER
        principal = self._principal()
        user = self._adapter.find_user(external_id=principal)
        if user is not None:
            for env in self._adapter.list_environments(user_id=user):
                self._owners[env.id] = principal
        return self._owners.get(workspace_id, UNKNOWN_OWNER)

    def _check(self, action: str, workspace_id: str) -> None:
        if not self._guard.enforcing:
            return
        self._guard.require(
            action,
            "environment",
            [self._owner(workspace_id), workspace_id],
            not_found=_missing(workspace_id),
        )

    def may(self, action: str, *, workspace_id: str) -> bool:
        """Whether the caller may perform ``action`` on the environment. It
        asks only: nothing is done, and IAM's action log records nothing. False
        too for an environment that is gone. In process only."""
        return self._guard.allowed(
            action, "environment", [self._owner(workspace_id), workspace_id]
        )

    # -- operations ---------------------------------------------------------------

    def ensure_user(
        self, *, email: str, username: str, external_id: str | None = None
    ) -> str:
        """Ensure the orchestrator user of the call's principal; ``external_id``
        is ignored once the service checks."""
        if not self._guard.enforcing:
            return self._adapter.ensure_user(
                external_id=external_id or self._principal(),
                email=email,
                username=username,
            )
        principal = self._principal()
        self._guard.require("EnsureUser", "coder_user", principal)
        return self._adapter.ensure_user(
            external_id=principal,
            email=email,
            username=username,
            # Only a first party's word about its user's email can claim an
            # existing orchestrator user.
            vouched_email=vouched_by_first_party(),
        )

    def iam_listers(self) -> dict[tuple[str, str], ResourceLister]:
        """What IAM lists of this service for the policy builder: its templates.
        Read unchecked: IAM filters it as the caller (``list_resources``)."""
        return {
            (CATALOG.service, "template"): named_lister(
                lambda query: self._adapter.list_templates(),
                lambda template: self._guard.name("template", template.id),
                lambda template: template.id,
                lambda template: getattr(template, "name", "") or "",
            )
        }

    def list_templates(self) -> list[WorkspaceTemplate]:
        return self._guard.filter(
            "ListTemplates",
            "template",
            self._adapter.list_templates(),
            lambda template: template.id,
        )

    def provision(
        self,
        *,
        template_id: str,
        name: str,
        params: dict[str, str] | None = None,
        user_id: str | None = None,
        repository: str | None = None,
        branch: str | None = None,
        purpose: str | None = None,
        cut_from: Sequence[str] = (),
    ) -> WorkspaceStatus:
        """Provision an environment for the call's principal, placed in the
        container of the call. ``user_id`` is ignored once the service checks.

        A sandbox adapter clones ``repository`` (a ``source_control`` id) into
        ``/sandbox/<name>``, with a git credential of its forge
        (``_mint_git_credential``), revoked when the environment is deleted;
        on ``branch`` when given: checked out, or made from the first branch
        of ``cut_from`` that the remote has (none of them: the provision
        fails; empty: the default branch). An existing environment of the same
        name keeps its clone and its branch.

        ``purpose`` (in process only: no NATS field sets it) marks a sandbox
        that the engine makes for its own use, such as an agent session's
        (``WorkspaceStatus.purpose``): a sweep of the engine deletes only the
        environments that carry its mark. An existing environment of the same
        name with another mark is ``WorkspaceNameConflictError``."""
        if not environment_name_ok(name):
            raise InvalidRequestError(
                "An environment's name is lowercase letters, digits and '-', "
                "starting with a letter or a digit"
            )
        if repository is not None and not repository_ok(repository):
            raise InvalidRequestError(
                "A repository is <owner>/<name>, or <forge>:<owner>/<name>"
            )
        if branch is not None and (repository is None or not branch_name_ok(branch)):
            raise InvalidRequestError(
                "A branch is letters, digits, '.', '_', '-' and '/', with a repository"
            )
        cut_from = tuple(cut_from)
        if cut_from and (
            branch is None
            or len(cut_from) > MAX_CUT_FROM
            or not all(branch_name_ok(b) for b in cut_from)
        ):
            raise InvalidRequestError(
                f"A branch is cut from 1 to {MAX_CUT_FROM} valid branch names, "
                "with a branch"
            )
        if repository is not None and not isinstance(self._adapter, ISandboxAdapter):
            raise InvalidRequestError("This adapter does not clone a repository")
        if purpose is not None and (
            not purpose_ok(purpose) or not isinstance(self._adapter, ISandboxAdapter)
        ):
            raise InvalidRequestError(
                "A purpose is lowercase letters, digits and '-', for a sandbox"
            )
        owner = user_id or ""
        if self._guard.enforcing:
            principal = self._principal()
            # Checked on the name as placed; the real id comes from the backend.
            self._guard.create(
                "Provision",
                "environment",
                [principal, "-"],
                not_found=_missing(name),
            )
            owner, user_id = principal, self._orchestrator_user(principal)
        try:
            if isinstance(self._adapter, ISandboxAdapter):
                status = self._provision_sandbox(
                    self._adapter,
                    owner=owner or self._principal(),
                    template_id=template_id,
                    name=name,
                    repository=repository,
                    branch=branch,
                    purpose=purpose,
                    cut_from=cut_from,
                )
            else:
                status = self._adapter.provision(
                    user_id=user_id or "",
                    template_id=template_id,
                    name=name,
                    params=params,
                )
        except WorkspaceNameConflictError:
            if isinstance(self._adapter, ISandboxAdapter):
                raise  # adopted in its own place only (_provision_sandbox)
            # Idempotent ensure: adopt the existing workspace by name instead of
            # failing callers that re-open a deck / reopen an IDE session.
            status = self._adopt_existing(user_id=user_id or "", name=name)
        except Exception as exc:
            # workspace_id is unknown on failure; record the requested name.
            self.__publish_event(
                WorkspaceProvisionFailed(
                    user=owner, workspace_id=name, message=str(exc)
                )
            )
            raise
        if self._guard.enforcing:
            if status.id not in self._owners:
                self._owners[status.id] = owner
                self._guard.place_new(
                    "environment", [owner, status.id], action="Provision"
                )
        self.__publish_event(
            WorkspaceProvisioned(
                user=owner,
                workspace_id=status.id,
                workspace_name=status.name,
                template_id=template_id,
                phase=status.phase,
            )
        )
        return status

    def _provision_sandbox(
        self,
        adapter: ISandboxAdapter,
        *,
        owner: str,
        template_id: str,
        name: str,
        repository: str | None,
        branch: str | None = None,
        purpose: str | None = None,
        cut_from: tuple[str, ...] = (),
    ) -> WorkspaceStatus:
        organization, workspace, project = _placement()
        request = SandboxRequest(
            owner=owner,
            organization=organization,
            workspace=workspace,
            project=project,
            template_id=template_id,
            name=name,
            repository=repository,
            branch=branch,
            purpose=purpose,
            cut_from=cut_from,
        )
        existing = adapter.find_sandbox(request)
        if existing is not None:
            _same_purpose(existing, purpose)
            # Idempotent ensure, in the call's own place: this owner's sandbox
            # of this name in this ABI workspace. It keeps its clone: a
            # repository asked now is not cloned into it.
            return self._adopt_sandbox(existing, repository)
        git = (
            self._mint_git_credential(adapter, repository)
            if repository is not None
            else None
        )
        if repository is not None:
            request = replace(
                request, git_repositories=self._names_of(repository) or (repository,)
            )
        try:
            status = adapter.provision_sandbox(replace(request, git=git))
        except WorkspaceNameConflictError:
            # Made meanwhile by another call: adopt it; this token goes.
            if git is not None:
                self._discard_git_credential(repository or "", git)
            existing = adapter.find_sandbox(request)
            if existing is None:
                raise
            _same_purpose(existing, purpose)
            return self._adopt_sandbox(existing, repository)
        except BaseException:
            # The adapter left no sandbox and no provider: the token goes too.
            if git is not None:
                self._discard_git_credential(repository or "", git)
            raise
        if git is not None and git.kind == GIT_REPO_TOKEN and repository:
            self._keep_repo_token(status.id, repository, git)
        return status

    def _adopt_sandbox(
        self, existing: WorkspaceStatus, repository: str | None = None
    ) -> WorkspaceStatus:
        with self._using(existing.id) as use:
            self._refuse_held(existing.id)
            use.woken = False  # from now on it is its owner's again
            status = self.get_status(workspace_id=existing.id)
            if status.phase in (PHASE_STOPPED, "stopping"):
                status = self.start(workspace_id=existing.id)
            else:
                self._sandbox_started(existing.id)
        self._renew_on_adopt(existing.id)
        self._give_git_again(existing.id, repository)
        return status

    def _give_git_again(self, workspace_id: str, repository: str | None) -> None:
        """A sandbox taken again whose git credential was taken away
        (``revoke_git_credential``: its owner had left): its owner, who takes it
        now, gives theirs. Never raises: the agent then says what git answers."""
        adapter = self._adapter
        if repository is None or not isinstance(adapter, ISandboxAdapter):
            return
        try:
            if (
                adapter.git_grant(workspace_id=workspace_id) is not None
                or adapter.cloned_repository(workspace_id=workspace_id) != repository
            ):
                return
            self.lend_git_credential(
                workspace_id=workspace_id,
                repository=repository,
                lender=current_call_context(),
            )
        except Exception as exc:  # noqa: BLE001 - the sandbox is still taken
            logger.warning(
                f"coding_environment: {workspace_id} got no git credential again "
                f"({type(exc).__name__})"
            )

    def use_repository_names(self, present_name: Callable[[str], str]) -> None:
        """Where the present name of a repository is read: the forge renames one,
        and sends git from its old name to the new one. ``present_name`` takes and
        gives a ``source_control`` id, and raises when the forge does not answer. The
        engine that serves ``source_control`` sets it. In process only."""
        self._present_name = present_name

    def _names_of(self, repository: str) -> tuple[str, ...] | None:
        """``repository``, and the name that the forge gives it now when that is
        another one: what the git of its sandbox opens. None when the forge did not
        say, which changes nothing of a sandbox."""
        if self._present_name is None:
            return None
        try:
            now = self._present_name(repository)
        except NotImplementedError:
            return (repository,)  # a forge with no answer to this, at any time
        except Exception as exc:  # noqa: BLE001 - a failed read decides nothing
            logger.warning(
                f"coding_environment: the present name of {repository} was not read "
                f"({type(exc).__name__})"
            )
            return None
        if now == repository or not repository_ok(now):
            return (repository,)
        return (repository, now)

    def _sandbox_started(self, workspace_id: str) -> None:
        """A sandbox starts or is taken again: the backend writes its sandbox
        policy again, for the repository of its clone under the name that it has now
        (never raises)."""
        if not isinstance(self._adapter, ISandboxAdapter):
            return
        try:
            cloned = self._adapter.cloned_repository(workspace_id=workspace_id)
            self._adapter.sandbox_started(
                workspace_id=workspace_id,
                repositories=self._names_of(cloned) if cloned else None,
            )
        except Exception as exc:  # noqa: BLE001 - the start goes on
            logger.warning(
                f"coding_environment: the policy of {workspace_id} was not "
                f"written at its start ({type(exc).__name__})"
            )

    def _source_control(self):
        if not self.services_wired or not self.services.source_control_available():
            raise InvalidRequestError("Cloning a repository needs source_control")
        return self.services.source_control

    def _mint_git_credential(
        self, adapter: ISandboxAdapter, repository: str
    ) -> GitCredential:
        """The git credential of a clone of ``repository``, for the call's
        principal:

        - the default forge (``<owner>/<name>``): a revocable token of the
          principal's forge user (``source_control`` checks ``MintGitToken``
          on it);
        - a named forge (``<forge>:<owner>/<name>``): a token for that one
          repository (``mint_repo_token``: ``MintRepoToken``, write, on the
          repository), renewed before its end;
        - a named forge that mints no repository token
          (``NotImplementedError``): the forge's bot token, from the secret
          service by the key the backend names (``forge_token_secret``),
          read with ``secret:Use`` for the principal (a secret grant).
        """
        forge, _local = split_repository(repository) or ("", repository)
        if not forge:
            return self._mint_user_token()
        if forge not in adapter.git_forges():
            raise InvalidRequestError(
                f"This sandbox backend reaches no forge {forge}: name its git_url "
                "in the adapter's forges"
            )
        try:
            minted = self._source_control().mint_repo_token(
                repo_id=repository, permission="write", ttl_seconds=REPO_TOKEN_SECONDS
            )
        except NotImplementedError:
            return self._bot_token(adapter, forge)
        return GitCredential(
            name="",
            username=minted.username,
            token=minted.token,
            kind=GIT_REPO_TOKEN,
            expires_at=minted.expires_at,
            principal=self._principal(),
        )

    def _mint_user_token(self) -> GitCredential:
        """A revocable git token of the call's principal (``source_control``
        checks ``MintGitToken`` on the principal's own forge user)."""
        try:
            minted = self._source_control().mint_revocable_git_token()
        except SourceControlValidationError as exc:
            # The forge user is made with the user's email and name, which this
            # service does not have: Nexus ensures it first.
            raise InvalidRequestError(
                "Cloning a repository needs the caller's forge user: call "
                "source_control.ensure_user before provisioning"
            ) from exc
        # Git sends the token as the password; the forge checks the token, not
        # the user name.
        return GitCredential(
            name=minted.name,
            username="abi",
            token=minted.token,
            principal=self._principal(),
        )

    def _bot_token(self, adapter: ISandboxAdapter, forge: str) -> GitCredential:
        """The bot token of a forge that mints no repository token, read from
        the secret service with ``secret:Use`` for the call's principal. It
        reaches each repository of the bot: see ``AGENTS.md``."""
        key = adapter.forge_token_secret(forge)
        if not key:
            raise InvalidRequestError(
                f"Forge {forge} mints no repository token, and the sandbox backend "
                "names no token secret for it"
            )
        if not self.services_wired or not self.services.secret_available():
            raise InvalidRequestError("A forge's bot token needs the secret service")
        value = self.services.secret.use(key)
        if not isinstance(value, str) or not value:
            raise SecretNotGivenError(f"Secret {key} is not available to grant")
        return GitCredential(
            name=key,
            username="abi",
            token=value.strip(),
            kind=GIT_BOT_TOKEN,
            principal=self._principal(),
        )

    def _discard_git_credential(self, repository: str, git: GitCredential) -> None:
        """A credential that no sandbox holds: revoked (never raises). A bot
        token is the forge's own: it stays."""
        if git.kind == GIT_USER_TOKEN:
            self._revoke_git_tokens([git.name], strict=False)
        elif git.kind == GIT_REPO_TOKEN:
            self._revoke_repo_token(repository, git.token)

    def _revoke_repo_token(self, repository: str, token: str) -> bool:
        """Revoke a repository token in the current call (never raises): whether
        it did."""
        try:
            self._source_control().revoke_repo_token(repo_id=repository, token=token)
            return True
        except Exception as exc:  # noqa: BLE001 - it ends at its expiry
            logger.warning(
                f"coding_environment: a token of {repository} was not revoked "
                f"({type(exc).__name__}): it ends at its expiry"
            )
            return False

    # -- repository tokens: kept, renewed, revoked --------------------------------

    def _keep_repo_token(
        self, workspace_id: str, repository: str, git: GitCredential
    ) -> None:
        with self._repo_tokens_lock:
            self._repo_tokens[workspace_id] = _RepoToken(
                repository=repository,
                token=git.token,
                expires_at=_end_of(git.expires_at),
                context=current_call_context(),
            )

    def _renew_on_adopt(self, workspace_id: str) -> None:
        """A sandbox taken again: its repository token is renewed when it is
        due, or when this process does not hold it (a restart: the old one ends
        at its expiry). Never raises: the clone works until the token ends."""
        if not isinstance(self._adapter, ISandboxAdapter):
            return
        try:
            grant = self._adapter.git_grant(workspace_id=workspace_id)
            if grant is None or grant.kind != GIT_REPO_TOKEN:
                return
            with self._sandbox_token_lock(workspace_id):
                with self._repo_tokens_lock:
                    held = self._repo_tokens.get(workspace_id)
                if held is not None and not self._due(held, datetime.now(UTC)):
                    return
                self._renew(workspace_id, grant.repository, held)
        except Exception as exc:  # noqa: BLE001 - the sandbox is still taken
            logger.warning(
                f"coding_environment: the git token of {workspace_id} was not "
                f"renewed ({type(exc).__name__})"
            )

    def _sandbox_token_lock(self, workspace_id: str) -> threading.Lock:
        with self._repo_tokens_lock:
            return self._sandbox_token_locks.setdefault(workspace_id, threading.Lock())

    @staticmethod
    def _due(held: _RepoToken, now: datetime) -> bool:
        return (
            held.renewable
            and held.expires_at is not None
            and (held.expires_at - now <= REPO_TOKEN_RENEW_BEFORE)
        )

    @staticmethod
    def _ended(held: _RepoToken, now: datetime) -> bool:
        return held.expires_at is not None and held.expires_at <= now

    def _renew(
        self, workspace_id: str, repository: str, held: _RepoToken | None
    ) -> None:
        """A new repository token for the sandbox, in the current call: the
        provider gets it under the same placeholder, then the old one is
        revoked. ``GrantSecret`` on the environment and ``MintRepoToken`` on
        the repository are checked again."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        minted = self._source_control().mint_repo_token(
            repo_id=repository, permission="write", ttl_seconds=REPO_TOKEN_SECONDS
        )
        try:
            adapter.update_git_credential(workspace_id=workspace_id, token=minted.token)
        except BaseException:
            self._revoke_repo_token(repository, minted.token)
            raise
        self._keep_repo_token(
            workspace_id,
            repository,
            GitCredential(
                name="",
                username=minted.username,
                token=minted.token,
                kind=GIT_REPO_TOKEN,
                expires_at=minted.expires_at,
            ),
        )
        if held is not None:
            self._revoke_repo_token(repository, held.token)

    def renew_git_credentials(self) -> list[str]:
        """Renew each repository token of this process's sandboxes that ends
        in less than ``REPO_TOKEN_RENEW_BEFORE``, as the call that minted it
        (the sandbox's owner): a refusal (the owner lost the right) leaves the
        token to its end, and it is not tried again. A token past its end is
        forgotten: there is nothing left to renew or to revoke. The ids of the
        sandboxes renewed. In process only: the engine's ``agent_session``
        calls it from its checks.

        Each sandbox's renewal holds its lock, as its delete and its renewal on
        adopt do, and reads the token again under it: a token that a delete
        revoked, or that another renewal replaced, meanwhile is left as it is."""
        now = datetime.now(UTC)
        with self._repo_tokens_lock:
            for workspace_id, token in list(self._repo_tokens.items()):
                if self._ended(token, now):
                    del self._repo_tokens[workspace_id]
            due = [
                (workspace_id, token)
                for workspace_id, token in self._repo_tokens.items()
                if self._due(token, now)
            ]
        renewed: list[str] = []
        for workspace_id, seen in due:
            with self._sandbox_token_lock(workspace_id):
                with self._repo_tokens_lock:
                    held = self._repo_tokens.get(workspace_id)
                if held is not seen:
                    continue  # deleted, or renewed by another call, meanwhile
                try:
                    with use_call_context(held.context):
                        self._renew(workspace_id, held.repository, held)
                    renewed.append(workspace_id)
                except WorkspaceNotFoundError:
                    with self._repo_tokens_lock:
                        self._repo_tokens.pop(workspace_id, None)
                except PermissionDeniedError as exc:
                    # Refused: tried no more. The token stays until its end and goes with the sandbox.
                    with self._repo_tokens_lock:
                        if self._repo_tokens.get(workspace_id) is held:
                            self._repo_tokens[workspace_id] = replace(
                                held, renewable=False
                            )
                    logger.warning(
                        f"coding_environment: the git token of {workspace_id} was not "
                        f"renewed ({type(exc).__name__}); it is not tried again and "
                        "ends at its expiry"
                    )
                except Exception as exc:  # noqa: BLE001 - tried again at the next check
                    logger.warning(
                        f"coding_environment: the git token of {workspace_id} was not "
                        f"renewed ({type(exc).__name__})"
                    )
        return renewed

    def _forget_repo_token(self, workspace_id: str) -> None:
        """The sandbox goes: its repository token is revoked as the call that
        minted it (a revocation only takes a right away), whoever deletes the
        sandbox. A token this process does not hold (a restart) ends at its
        expiry. It waits for a renewal of the sandbox that runs: the token it
        revokes is the one the sandbox holds after it."""
        with self._sandbox_token_lock(workspace_id):
            with self._repo_tokens_lock:
                held = self._repo_tokens.pop(workspace_id, None)
                self._sandbox_token_locks.pop(workspace_id, None)
            if held is None:
                return
            with use_call_context(held.context):
                revoked = self._revoke_repo_token(held.repository, held.token)
            if not revoked:
                # Its owner may no longer: the engine revokes what it minted.
                with as_service_account("engine"):
                    self._revoke_repo_token(held.repository, held.token)

    def _revoke_held_tokens(
        self, adapter: ISandboxAdapter, workspace_id: str, owner: str | None
    ) -> None:
        """Revoke each user token that the sandbox holds at its forge: the
        caller's own, and for the engine's own account, alone, those of another
        principal, by their name and holder as the gateway keeps them. The
        engine asks as itself: a person who is suspended or deleted has no
        identity that a call can carry. Another caller may not revoke them:
        they stay, named in a warning. Any other failure raises, with the token
        that stays: the caller tries again, and the sandbox still names it."""
        names = adapter.git_token_names(workspace_id=workspace_id)
        if not names:
            return
        if not self._guard.enforcing:
            self._revoke_git_tokens(names, strict=True)
            return
        principals = adapter.git_token_principals(workspace_id=workspace_id)
        caller, as_engine = self._principal(), engine_alone()
        failed: Exception | None = None
        for name in names:
            holder = principals.get(name) or owner
            if holder == caller:
                self._revoke_git_tokens([name], strict=True)
                continue
            if not as_engine:
                logger.warning(
                    f"coding_environment: git token {name} of environment "
                    f"{workspace_id} is another principal's: it stays until its "
                    f"owner or the engine's forge access sweep revokes it"
                )
                continue
            try:
                if holder is None or holder == UNKNOWN_OWNER:
                    raise CodingEnvironmentError("nobody knows whose it is")
                self._revoke_git_tokens([name], strict=True, holder=holder)
            except Exception as exc:  # noqa: BLE001 - each token is tried
                stays = GitTokenStaysError(name, workspace_id, exc)
                stays.__cause__ = exc
                failed = failed or stays
        if failed is not None:
            raise failed

    def _revoke_git_tokens(
        self, names: list[str], *, strict: bool, holder: str | None = None
    ) -> None:
        """``holder``: whose tokens, when they are not the caller's (the engine
        alone)."""
        if not names:
            return
        if not self.services_wired or not self.services.source_control_available():
            if strict:
                raise CodingEnvironmentError(
                    "The environment holds a git token and source_control is not "
                    "available to revoke it"
                )
            return
        for token_name in names:
            try:
                self.services.source_control.revoke_git_token(
                    name=token_name, holder=holder
                )
            except Exception as exc:
                if strict:
                    raise
                logger.warning(
                    f"coding_environment: git token {token_name} not revoked: "
                    f"{type(exc).__name__}"
                )

    def _adopt_existing(self, *, user_id: str, name: str) -> WorkspaceStatus:
        envs = self._adapter.list_environments(user_id=user_id)
        existing = next((env for env in envs if env.name == name), None)
        if existing is None:
            raise WorkspaceNameConflictError(
                f"Workspace '{name}' already exists but could not be listed"
            )
        if existing.phase in (PHASE_STOPPED, "stopping"):
            return self.start(workspace_id=existing.id)
        return self.get_status(workspace_id=existing.id)

    def start(
        self, *, workspace_id: str, params: dict[str, str] | None = None
    ) -> WorkspaceStatus:
        self._check("Start", workspace_id)
        with self._using(workspace_id) as use:
            self._refuse_held(workspace_id)
            use.woken = False
            status = self._adapter.start(workspace_id=workspace_id, params=params)
        self._sandbox_started(workspace_id)
        self.__publish_event(
            WorkspaceStarted(workspace_id=workspace_id, phase=status.phase)
        )
        return status

    def stop(self, *, workspace_id: str) -> WorkspaceStatus:
        self._check("Stop", workspace_id)
        status = self._adapter.stop(workspace_id=workspace_id)
        self.__publish_event(
            WorkspaceStopped(workspace_id=workspace_id, phase=status.phase)
        )
        return status

    @contextmanager
    def _using(self, workspace_id: str) -> Iterator[_Use]:
        """The sandbox's own lock, and what is known of its use."""
        with self._uses_lock:
            use = self._uses.setdefault(workspace_id, _Use())
            use.waiting += 1
        try:
            with use.lock:
                yield use
        finally:
            with self._uses_lock:
                use.waiting -= 1
                if not (use.waiting or use.borrowers or use.woken or use.held):
                    self._uses.pop(workspace_id, None)

    def borrow(self, *, workspace_id: str) -> None:
        """The sandbox runs, for a short use of the engine (a look into it, a save) that is not its agent's: one that
        is stopped starts. Each ``borrow`` has a ``give_back``. Checks ``GetStatus`` and ``Start``. In process only."""
        with self._using(workspace_id) as use:
            status = self.get_status(workspace_id=workspace_id)
            if status.phase == PHASE_ERROR:
                self.stop(workspace_id=workspace_id)
            if status.phase in (PHASE_ERROR, PHASE_STOPPED, "stopping"):
                self.start(workspace_id=workspace_id)
                use.woken = True
            use.borrowers += 1

    def give_back(self, *, workspace_id: str, idle: Callable[[], bool]) -> None:
        """The end of a ``borrow``. A sandbox that one started stops again with the last of them, unless its owner took
        it meanwhile (a start, a ``provision``: an agent that resumes) or ``idle`` says that it is in use. A resume that
        comes during the stop waits for it, and starts the sandbox again. Checks ``Stop``. In process only."""
        with self._using(workspace_id) as use:
            use.borrowers -= 1
            if use.borrowers or not use.woken:
                return
            use.woken = False
            if idle():
                self.stop(workspace_id=workspace_id)

    def hold(
        self,
        *,
        workspace_id: str,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """The sandbox for the engine alone, until ``release``: before the credential of another person comes in
        (``lend_git_credential``). It stops, then starts again, so no process from before is alive: a process of its
        owner that is only stopped can wake by itself (a timer that sends SIGCONT). From then on its owner can't take
        it, start it, or start a process in it. Ready when it returns.

        ``NotAloneError``: its start can run a file of its owner (``starts_alone``: a sandbox made before the backend
        chose the main process), so it was not touched. A sandbox that is held is refused, and one that did not stop is
        not held. Checks ``GetStatus``, ``Stop`` and ``Start``. In process only."""
        self._check("GetStatus", workspace_id)
        if not self._sandbox_adapter().starts_alone(workspace_id=workspace_id):
            raise NotAloneError(f"Workspace {workspace_id} starts files of its owner")
        with self._using(workspace_id) as use:
            if use.held:
                raise ProvisionFailedError(HELD)
            woken, use.held = use.woken, True
            try:
                self.stop(workspace_id=workspace_id)
                deadline = monotonic() + HOLD_STOP_SECONDS
                while self.get_status(workspace_id=workspace_id).phase != PHASE_STOPPED:
                    if monotonic() >= deadline:
                        raise ProvisionTimeoutError(
                            f"Workspace {workspace_id} did not stop"
                        )
                    sleep(0.5)
                self.start(workspace_id=workspace_id)
                self.wait_until_ready(
                    workspace_id=workspace_id, poll_interval_seconds=0.5, sleep=sleep
                )
            except BaseException:
                use.held = False
                raise
            finally:
                use.woken = woken

    def release(self, *, workspace_id: str) -> None:
        """The end of a ``hold``. A sandbox that has a git credential still (a revoke that failed), or whose
        credentials can't be read, stays held until ``revoke_git_credential`` succeeds. In process only."""
        with self._using(workspace_id) as use:
            if not use.held:
                return
            try:
                kept = self.git_credential_held(workspace_id=workspace_id)
            except WorkspaceNotFoundError:
                kept = False
            except Exception:  # noqa: BLE001 - in doubt, it stays held
                kept = True
            use.held = use.held_until_revoked = kept

    def _refuse_held(self, workspace_id: str) -> None:
        """Refuses everybody but the engine alone while a sandbox is held (``hold``), or has a git credential of
        somebody else than its owner: an engine that stopped before it took a loan back does not know the hold."""
        adapter = self._adapter
        if engine_alone(current_call_context()) or not isinstance(
            adapter, ISandboxAdapter
        ):
            return
        with self._uses_lock:
            use = self._uses.get(workspace_id)
        if use is not None and use.held:
            raise ProvisionFailedError(HELD)
        holders = adapter.git_credential_holders(workspace_id=workspace_id)
        if holders - {self._owner(workspace_id)}:
            raise ProvisionFailedError(HELD)

    def delete(self, *, workspace_id: str) -> None:
        """Delete an environment. A sandbox's git tokens are revoked first: by
        their owner, or by the engine's own account for an owner who left.
        Another caller (an administrator) cannot revoke them; they are named in
        a warning. Its repository token is revoked as the call that minted it."""
        self._check("Delete", workspace_id)
        owner = self._owners.get(workspace_id)
        if isinstance(self._adapter, ISandboxAdapter):
            # The owner from the gateway, not only this process's cache.
            if self._guard.enforcing:
                owner = self._owner(workspace_id)
            self._revoke_held_tokens(self._adapter, workspace_id, owner)
            self._forget_repo_token(workspace_id)
        self._adapter.delete(workspace_id=workspace_id)
        if owner is not None and owner != UNKNOWN_OWNER:
            self._guard.forget("environment", [owner, workspace_id])
            self._owners.pop(workspace_id, None)
        self.__publish_event(WorkspaceDeleted(workspace_id=workspace_id))

    def list_environments(self, *, user_id: str | None = None) -> list[WorkspaceStatus]:
        """The call's principal's environments it may list. ``user_id`` is
        ignored once the service checks."""
        if not self._guard.enforcing:
            return self._adapter.list_environments(user_id=user_id or "")
        principal = self._principal()
        user = self._adapter.find_user(external_id=principal)
        if user is None:
            return []
        envs = self._adapter.list_environments(user_id=user)
        for env in envs:
            self._owners[env.id] = principal
        return self._guard.filter(
            "ListEnvironments",
            "environment",
            envs,
            lambda env: [principal, env.id],
        )

    def list_all_environments(self) -> list[WorkspaceStatus]:
        return self._guard.filter(
            "ListAllEnvironments",
            "environment",
            self._adapter.list_all_environments(),
            lambda env: [self._owners.get(env.id, UNKNOWN_OWNER), env.id],
        )

    def clones_from_params(self) -> bool:
        """Whether a provision can clone the ``repo_url`` of its ``params``: a git token
        in that URL is then in use. A sandbox adapter reads no ``params``: it clones
        ``repository``, with a credential that the service mints. In process only: a
        facade on another engine's service says True."""
        return not isinstance(self._adapter, ISandboxAdapter)

    def held_git_tokens(self) -> set[str]:
        """The names of the ``user`` git tokens in every sandbox of this backend, for
        the engine's own sweep of the unused ones (``source_control.forge_access``).
        In process only, and not filtered by IAM: a token that this leaves out is
        revoked. So a facade on another engine's service, which cannot name them
        all, raises. A backend without sandboxes is given no token by name."""
        if isinstance(self._adapter, ISandboxAdapter):
            return {
                name
                for environment in self._adapter.list_all_environments()
                for name in self._adapter.git_token_names(workspace_id=environment.id)
            }
        if not self._guard.enforcing:
            raise CodingEnvironmentError(
                "Only the engine that owns the environments knows their git tokens"
            )
        return set()

    def get_status(self, *, workspace_id: str) -> WorkspaceStatus:
        self._check("GetStatus", workspace_id)
        return self._adapter.get_status(workspace_id=workspace_id)

    def get_logs(self, *, workspace_id: str) -> list[str]:
        self._check("GetLogs", workspace_id)
        return self._adapter.get_logs(workspace_id=workspace_id)

    def get_access(
        self, *, workspace_id: str, app_slug: str, user_id: str | None = None
    ) -> WorkspaceAccess:
        """Access for the call's principal; ``user_id`` is ignored once the
        service checks."""
        owner = user_id or ""
        if self._guard.enforcing:
            self._check("GetAccess", workspace_id)
            owner = self._principal()
            user_id = self._orchestrator_user(owner)
        access = self._adapter.get_access(
            workspace_id=workspace_id, user_id=user_id or "", app_slug=app_slug
        )
        self.__publish_event(
            WorkspaceAccessGranted(
                user=owner,
                workspace_id=workspace_id,
                app_slug=app_slug,
                token_expires_at=access.expires_at,
            )
        )
        return access

    def get_workspace_ui_url(self, *, workspace_id: str) -> str | None:
        """Coder dashboard URL when the adapter supports it; else None."""
        fn = getattr(self._adapter, "get_workspace_ui_url", None)
        if not callable(fn):
            return None
        try:
            self._check("GetStatus", workspace_id)
            return fn(workspace_id=workspace_id)
        except Exception:  # noqa: BLE001 - optional enrichment; never fail callers
            return None

    def get_runtime_binding(self, *, workspace_id: str) -> tuple[str, str] | None:
        """Return (sidecar_base, sidecar_secret) when the adapter exposes a runtime."""
        fn = getattr(self._adapter, "get_runtime_binding", None)
        if not callable(fn):
            return None
        try:
            # A sidecar secret: a credential, as GetAccess returns.
            self._check("GetAccess", workspace_id)
            return fn(workspace_id=workspace_id)
        except Exception:  # noqa: BLE001
            return None

    # -- sandboxes ---------------------------------------------------------------

    def _sandbox_adapter(self) -> ISandboxAdapter:
        if not isinstance(self._adapter, ISandboxAdapter):
            # The NATS client among them: a process stream and a credential
            # grant are in process only.
            raise NotImplementedError(
                f"{type(self._adapter).__name__} runs no sandbox processes"
            )
        return self._adapter

    async def open_process(
        self,
        *,
        workspace_id: str,
        argv: Sequence[str],
        env: Mapping[str, str] | None = None,
        workdir: str = "",
        tty: bool = False,
        cols: int = 0,
        rows: int = 0,
    ) -> SandboxProcess:
        """Start ``argv`` in the sandbox ``workspace_id`` and return its typed
        process stream (``SandboxProcess``). Checks ``Exec`` on the
        environment. In process only: no NATS subject."""
        adapter = self._sandbox_adapter()
        # The check may read the backend: off the event loop, in this context.
        await asyncio.to_thread(self._check, "Exec", workspace_id)
        await asyncio.to_thread(self._refuse_held, workspace_id)
        process = await adapter.open_process(
            workspace_id=workspace_id,
            argv=argv,
            env=env,
            workdir=workdir,
            tty=tty,
            cols=cols,
            rows=rows,
        )
        # The program and how many arguments: never the arguments or the env.
        event = SandboxProcessOpened(
            workspace_id=workspace_id,
            program=PurePosixPath(argv[0]).name if argv else None,
            argument_count=max(len(argv) - 1, 0),
            tty=tty,
        )
        # The emit writes the event store and broadcasts: in a worker thread, in
        # this context, never on the event loop. Not awaited: a cancel of this
        # call never loses the process it opened.
        asyncio.get_running_loop().run_in_executor(
            None, contextvars.copy_context().run, self.__publish_event, event
        )
        return process

    def grant_secret(
        self,
        *,
        workspace_id: str,
        key: str,
        profile: str,
        env_var: str | None = None,
    ) -> CredentialGrant:
        """Give the secret ``key`` to the one sandbox ``workspace_id`` as a
        credential of the provider profile ``profile``: its processes see only
        a placeholder. Checks ``GrantSecret`` on the environment and
        ``secret:Use`` on the key (``Get`` is not needed). The value goes only
        to the sandbox backend; it is never returned, logged or raised."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        if not self.services_wired or not self.services.secret_available():
            raise InvalidRequestError("Granting a secret needs the secret service")
        value = self.services.secret.use(key)
        if value is None:
            raise SecretNotGivenError(f"Secret {key} is not available to grant")
        try:
            grant = adapter.grant_credential(
                workspace_id=workspace_id,
                profile=profile,
                value=value,
                label=key,
                env_var=env_var,
            )
        finally:
            del value
        self._granted(grant, "secret", key)
        return grant

    def grant_credential(
        self,
        *,
        workspace_id: str,
        profile: str,
        env_var: str,
        value: str,
        label: str,
    ) -> CredentialGrant:
        """Give the caller's own credential ``value`` (not a secret of the
        secret service: a key that the caller made, such as an agent session's
        MCP key) to the one sandbox ``workspace_id``, as ``env_var`` of the
        provider profile ``profile``: its processes see only a placeholder.
        ``label`` says where the value comes from, never the value. Checks
        ``GrantSecret`` on the environment. In process only: no NATS subject."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        try:
            grant = adapter.grant_credential(
                workspace_id=workspace_id,
                profile=profile,
                value=value,
                label=label,
                env_var=env_var,
            )
        finally:
            del value
        self._granted(grant, "credential", label)
        return grant

    def _granted(self, grant: CredentialGrant, kind: str, source: str) -> None:
        """The record of a credential given to a sandbox: where it comes from,
        never the value."""
        self.__publish_event(
            CredentialGranted(
                workspace_id=grant.workspace_id,
                provider=grant.provider,
                profile=grant.profile,
                kind=kind,
                source=source,
            )
        )

    def grant_login(
        self,
        *,
        workspace_id: str,
        login_owner: str,
        profile: str,
        env_var: str,
        token: LoginTokenValue,
        label: str,
    ) -> CredentialGrant:
        """Give a person's own login (``token``, from ``agent_session``: never
        from a request) to the one sandbox ``workspace_id``, as ``env_var`` of
        the provider profile ``profile``: its processes see only a
        placeholder. Checks ``GrantSecret`` on the environment, and that the
        environment's owner (as the backend records it: OpenShell's
        ``abi.owner`` label) is ``login_owner``: a login never reaches another
        person's sandbox. ``label`` names the login, never its value. In
        process only: no NATS subject. It never returns the value; its errors
        are scrubbed of it."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        try:
            owner = adapter.get_status(workspace_id=workspace_id).owner
        except WorkspaceNotFoundError:
            owner = ""
        if not login_owner or owner != login_owner:
            raise AccessDeniedError(
                f"A login goes only to a sandbox of its owner: {workspace_id} is not"
            )
        value = token.reveal()
        try:
            grant = adapter.grant_credential(
                workspace_id=workspace_id,
                profile=profile,
                value=value,
                label=label,
                env_var=env_var,
            )
        except CodingEnvironmentError as exc:
            raise type(exc)(_scrubbed(str(exc), value), status=exc.status) from None
        except Exception as exc:  # noqa: BLE001 - never the value in an error
            raise CodingEnvironmentError(
                f"The login was not granted to {workspace_id}: "
                f"{_scrubbed(str(exc), value)[:400]}"
            ) from None
        finally:
            del value
        self._granted(grant, "login", label)
        return grant

    def rotate_credential(
        self, *, workspace_id: str, provider: str, value: str
    ) -> None:
        """A new value of a credential the sandbox holds (``CredentialGrant.provider``).
        A credential with a stable placeholder (``abi-mcp``) reaches the
        processes that run, under the placeholder they hold. Checks
        ``GrantSecret``. In process only."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        try:
            adapter.update_credential(
                workspace_id=workspace_id, provider=provider, value=value
            )
        finally:
            del value
        self.__publish_event(
            CredentialRotated(workspace_id=workspace_id, provider=provider)
        )

    def revoke_credential(self, *, workspace_id: str, provider: str) -> None:
        """Detach and delete a credential of the sandbox. Checks
        ``GrantSecret``. Safe to repeat. In process only."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        if adapter.revoke_credential(workspace_id=workspace_id, provider=provider):
            # Not there (revoked already, or its sandbox gone): nothing changed.
            self.__publish_event(
                CredentialRevoked(workspace_id=workspace_id, provider=provider)
            )

    def credential_grants(self, *, workspace_id: str) -> list[CredentialGrant]:
        """The credentials granted to the sandbox (``grant_secret``,
        ``grant_credential``) that are still attached: no value. Checks
        ``GrantSecret``. In process only: the engine finds what to revoke after
        a restart."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        return adapter.credential_grants(workspace_id=workspace_id)

    def revoke_git_credential(self, *, workspace_id: str) -> None:
        """Take the git credential away from the sandbox, which stays: its
        processes hold it no longer, then its token is revoked at the forge,
        then nothing names it. Safe to repeat: a revoke that failed raises, and
        the next call finishes it. Checks ``GrantSecret``. In process only."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        held = adapter.detach_git_credential(workspace_id=workspace_id)
        self._revoke_held_tokens(adapter, workspace_id, self._owner(workspace_id))
        self._forget_repo_token(workspace_id)
        adapter.forget_git_credential(workspace_id=workspace_id)
        with self._using(workspace_id) as use:
            if use.held_until_revoked:
                use.held = use.held_until_revoked = False
        if held:
            self.__publish_event(
                CredentialRevoked(workspace_id=workspace_id, provider="git")
            )

    def git_credential_held(self, *, workspace_id: str) -> bool:
        """Whether the sandbox has a git credential still, or one whose token is
        not revoked yet. Checks ``GrantSecret``. In process only."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        return adapter.git_grant(workspace_id=workspace_id) is not None

    def lend_git_credential(
        self, *, workspace_id: str, repository: str, lender: CallContext
    ) -> GitLoan:
        """Give the sandbox a git credential of ``lender`` for ``repository``,
        for one push of a person who is not the sandbox's owner. The caller
        needs ``GrantSecret`` on the environment; the token is minted as
        ``lender`` (``_mint_git_credential``: their own rights at the forge).
        ``revoke_git_credential`` ends the loan. A sandbox gets a credential
        of somebody else than its owner only while it is held (``hold``). In
        process only."""
        adapter = self._sandbox_adapter()
        self._check("GrantSecret", workspace_id)
        with use_call_context(lender):
            person = self._principal()
        with self._using(workspace_id) as use:
            if not use.held and person != self._owner(workspace_id):
                raise InvalidRequestError(
                    "Another person's credential goes only in a sandbox that is held"
                )
        with use_call_context(lender):
            git = self._mint_git_credential(adapter, repository)
        try:
            loan = adapter.attach_git_credential(
                workspace_id=workspace_id,
                repository=repository,
                git=git,
                repositories=self._names_of(repository) or (),
            )
        except BaseException:
            with use_call_context(lender):
                self._discard_git_credential(repository, git)
            raise
        if git.kind == GIT_REPO_TOKEN:
            with use_call_context(lender):
                self._keep_repo_token(workspace_id, repository, git)
        self.__publish_event(
            CredentialGranted(
                workspace_id=workspace_id,
                provider=loan.provider,
                profile="git",
                kind="git",
                source=repository,
            )
        )
        return loan

    def credential_placeholder(self, *, workspace_id: str, env_var: str) -> str:
        """The placeholder the sandbox's processes see in ``env_var``: what a
        caller gives a process where the credential goes (a header). Checks
        ``Exec``. In process only."""
        adapter = self._sandbox_adapter()
        self._check("Exec", workspace_id)
        return adapter.credential_placeholder(
            workspace_id=workspace_id, env_var=env_var
        )

    def set_git_identity(self, *, workspace_id: str, name: str, email: str) -> bool:
        """The person that git names in the sandbox: its global ``user.name``
        and ``user.email``. Checks ``Exec``. False when git refused. In process
        only."""
        adapter = self._sandbox_adapter()
        if not all(v.strip() and not _CONTROL.search(v) for v in (name, email)):
            raise InvalidRequestError("A git name and email are one line of text each")
        self._check("Exec", workspace_id)
        return adapter.set_git_identity(
            workspace_id=workspace_id, name=name, email=email
        )

    def sandbox_policy_writer(self) -> SandboxPolicyWriter | None:
        """The backend's writer of the sandboxes' network policies, or None
        (a backend with no policy, the NATS client). In process only, for the
        engine's ``agent_session``."""
        if not isinstance(self._adapter, ISandboxAdapter):
            return None
        return self._adapter.sandbox_policy_writer()

    def use_sandbox_policy(self, source: SandboxPolicySource) -> None:
        """Where a new sandbox's policy comes from (``agent_session``'s
        sandbox policy service). In process only."""
        if isinstance(self._adapter, ISandboxAdapter):
            self._adapter.use_sandbox_policy(source)

    def use_mcp_endpoint(self, url: str) -> None:
        """ABI's MCP endpoint as a sandbox reaches it: on the allow-list of new
        sandboxes, for the agent binaries, with its provider profile
        (``abi-mcp``). The engine's ``agent_session`` sets it from its
        ``mcp_url``. In process only, for the engine's own wiring."""
        self._sandbox_adapter().use_mcp_endpoint(url)

    def wait_until_ready(
        self,
        *,
        workspace_id: str,
        timeout_seconds: float = 300.0,
        poll_interval_seconds: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> WorkspaceStatus:
        """Poll the workspace until its agent is ready (the §4b state machine).

        ``sleep`` and ``monotonic`` are injectable so the poll loop is fully
        deterministic under test.
        """
        self._check("GetStatus", workspace_id)
        deadline = monotonic() + timeout_seconds
        while True:
            status = self._adapter.get_status(workspace_id=workspace_id)
            if status.phase == PHASE_RUNNING and status.agent_ready:
                return status
            if status.phase == PHASE_ERROR:
                raise ProvisionFailedError(
                    f"Workspace {workspace_id} entered error state"
                )
            if monotonic() >= deadline:
                raise ProvisionTimeoutError(
                    f"Workspace {workspace_id} not ready within "
                    f"{timeout_seconds}s (phase={status.phase}, "
                    f"agent_ready={status.agent_ready})"
                )
            sleep(poll_interval_seconds)
