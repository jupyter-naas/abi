"""Agents in an OpenShell sandbox, over ``services.coding_environment``.

Three adapters share one sandbox for each session:

* ``SessionSandboxesOpenShellAdapter`` (``SessionSandboxes``) finds or makes
  the session's sandbox (``coding_environment.provision``), with the clone of
  its repository on its branch, and deletes it;
* ``CredentialDeliveryOpenShellAdapter`` (``CredentialDelivery``) grants the
  profile's secrets and the session's MCP key to that one sandbox: its
  processes see placeholders only, and the sandbox's proxy puts the value in
  place at the provider's endpoints;
* ``AgentTransportOpenShellAdapter`` (``AgentTransport``) starts the agent in
  it (``coding_environment.open_process``), writes a person's files to
  ``/sandbox/.pastes/<session id>/<file id>/<name>``, outside the clone, and
  reads a file that the agent names under ``/sandbox`` or ``/tmp``.

Each call to coding_environment acts for the session's owner: the engine's
service account on behalf of the owner, in the container of the session's
start. A call fails when the owner lost the right, but for what ends: the
delete of a session's sandbox and the revoke of its credentials then go as the
engine alone (``_for_owner_or_engine``). No value goes to a log, an event or an
error.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any, NoReturn, TypeVar

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    PLACEMENT_ENVIRONMENT,
    PLACEMENT_WORKDIR,
    AgentConnection,
    AgentTransport,
    FileReadError,
    FileTarget,
    FileTooBigError,
    FileWriteError,
    InvalidContentError,
    LaunchSpec,
    Profile,
    SandboxFile,
    Session,
    SessionSandbox,
    SessionSandboxes,
    TerminalSize,
)
from naas_abi_core.services.agent_session.git_identity import GitIdentity
from naas_abi_core.services.agent_session.paste_files import (
    FILE_CHUNK_BYTES,
    PASTES_FOLDER,
    new_file_id,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    SECRET_USE,
    CredentialDelivery,
    LoginLaunch,
    SecretNotAvailableError,
    refuse_on_machine,
)
from naas_abi_core.services.agent_session.sandbox_files import (
    NO_FILE,
    NOT_REGULAR,
    OUTSIDE,
    checked_read_path,
    file_name,
    under,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    SecretNotGivenError,
    WorkspaceNotFoundError,
    repository_folder,
)
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError, PermissionDeniedError

# Where a sandbox's files are, and where a repository is cloned
# (``/sandbox/<name>``): coding_environment's OpenShell adapter.
SANDBOX_HOME = "/sandbox"
# ABI's MCP provider profile, and the variable that holds the session's key.
MCP_PROFILE = "abi-mcp"
MCP_KEY_ENV = "ABI_MCP_KEY"
MCP_KEY_HEADER = "Authorization"
# The mark of the sandboxes that this adapter makes (``provision(purpose=)``,
# which no NATS call sets): the sweep deletes only those.
SANDBOX_PURPOSE = "agent-session"
STDERR_TAIL_BYTES = 4096
CLOSE_GRACE_SECONDS = 5.0

# A person's files. Fixed scripts: the paths come as arguments (``$1``: the
# file's folder, ``$2``: the hidden part, ``$3``: the name, ``$4``: the size),
# relative to the sandbox's home; no name and no byte of a file goes in a
# script's text. The bytes come on stdin. The part is renamed only by a second
# script, once its size is the size sent: a stream cut before its end (stdin
# closed by a lost connection) never becomes the file.
FILE_WRITE_SCRIPT = 'umask 077 && mkdir -p -- "$1" && exec cat > "$1/$2"'
FILE_COMMIT_SCRIPT = (
    'size=$(wc -c < "$1/$2") && [ "$size" -eq "$4" ] && mv -f -- "$1/$2" "$1/$3"'
)
FILE_REMOVE_SCRIPT = 'rm -rf -- "$1"'
# How long a script that writes nothing waits for its end, and a read for
# each next piece of a file.
FILE_SCRIPT_SECONDS = 60.0

# A file that ABI reads (``get_file``): only under these folders of the
# sandbox, the path as given and once resolved (``realpath -e``). The script
# runs as the agent's own processes do, so it reads nothing that the agent
# cannot read: the folders keep ABI to the agent's work, not a secret from it.
READ_ROOTS = (SANDBOX_HOME, "/tmp")  # nosec B108 - the sandbox's /tmp, not this host's
# ``$1``: the path, ``$2``: the most bytes, then the roots. On stdout: the
# size and a line break, then exactly that many bytes. Its refusals are its
# exit codes 70 to 73 (``READ_OUTSIDE``...).
FILE_READ_SCRIPT = (
    "p=$1; max=$2; shift 2; "
    'under() { x=$1; shift; for r do case $x in "$r"/?*) return 0;; esac; done; '
    "return 1; }; "
    'under "$p" "$@" || exit 70; '
    'real=$(realpath -e -- "$p" 2>/dev/null) || exit 71; '
    'under "$real" "$@" || exit 70; '
    '[ -f "$real" ] || exit 72; '
    'n=$(wc -c < "$real") || exit 71; size=$((n)); '
    '[ "$size" -le "$max" ] || exit 73; '
    'printf "%s\\n" "$size" && exec head -c "$size" -- "$real"'
)
READ_OUTSIDE, READ_MISSING, READ_NOT_REGULAR, READ_TOO_BIG = 70, 71, 72, 73
# The first line of the script's output: a size, at most this long.
SIZE_LINE_BYTES = 24

T = TypeVar("T")


class SandboxUnavailableError(RuntimeError):
    """The engine has no ``coding_environment`` with sandboxes."""


def acting_for(session: Session) -> CallContext:
    """The engine, on behalf of the session's owner, in the container of the
    session's start. The trace of the surrounding call is kept."""
    return CallContext(
        principal=service_account("engine"),
        on_behalf_of=user(session.owner),
        container=session.container,
        trace_id=current_call_context().trace_id,
    )


def _for_owner_or_engine(
    service: Any,
    environment_id: str,
    action: str,
    owner: CallContext,
    clean_up: Callable[[], T],
) -> T:
    """``clean_up`` for the session's owner (``owner``), or as the engine
    alone when the owner may not do it any more: they lost the right to their
    environments (``action``), a sandbox that they may not see is not found to
    them, or IAM gives no key for them (they are not active, or their account
    is gone). The agent session service made the sandbox and its grants for the
    session, so it cleans them up. The owner goes first: the action log records
    what the engine does for a person, not what it does alone. Whether they may
    is asked, not tried: they did nothing, so the log has no refusal of theirs.
    Any other error is raised at once: it says nothing about the owner."""
    try:
        with use_call_context(owner):
            if service.may(action, workspace_id=environment_id):
                return clean_up()
    except (PermissionDeniedError, WorkspaceNotFoundError, KeyRefusedError):
        pass  # the right went meanwhile, or the person did
    with use_call_context(_engine_alone(owner)):
        return clean_up()


def _delete_ended(service: Any, environment_id: str, owner: CallContext) -> None:
    """Deletes the sandbox of a session that ended (closed, failed, or gone),
    with its grants (``_for_owner_or_engine``). Raises when the engine's delete
    fails too (a sandbox gone already is not found)."""
    _for_owner_or_engine(
        service,
        environment_id,
        "Delete",
        owner,
        lambda: service.delete(workspace_id=environment_id),
    )


def _engine_alone(owner: CallContext) -> CallContext:
    """The engine for no person, where ``owner`` acts."""
    return CallContext(
        principal=service_account("engine"),
        container=owner.container,
        trace_id=owner.trace_id,
    )


class _CodingEnvironment:
    """The engine's ``coding_environment``, wired at ``set_services``."""

    def __init__(self) -> None:
        self._service: Any = None

    def wire_services(self, services: Any) -> None:
        available = getattr(services, "coding_environment_available", None)
        if callable(available) and available():
            self._service = services.coding_environment

    @property
    def service(self) -> Any:
        if self._service is None:
            raise SandboxUnavailableError(
                "Agents in a sandbox need the engine's coding_environment "
                "service with the OpenShell adapter"
            )
        return self._service


# -- the sandbox of a session -----------------------------------------------------------


class SessionSandboxesOpenShellAdapter(_CodingEnvironment, SessionSandboxes):
    """One sandbox for each session, named ``<name_prefix><session id>``,
    from the template ``template``, marked ``SANDBOX_PURPOSE``. Only the
    engine marks a sandbox, so a person's own environment whose name has the
    prefix is never taken for a session's, nor deleted by a sweep."""

    def __init__(
        self,
        *,
        template: str,
        name_prefix: str = "agent-",
        ready_timeout_seconds: float = 300.0,
    ) -> None:
        super().__init__()
        self.template = template
        self.name_prefix = name_prefix
        self.ready_timeout_seconds = ready_timeout_seconds

    def name_of(self, session_id: str) -> str:
        return f"{self.name_prefix}{session_id}"

    def session_of(self, name: str) -> str | None:
        """The session id in a sandbox name of this adapter, else None."""
        if not name.startswith(self.name_prefix):
            return None
        return name[len(self.name_prefix) :] or None

    @staticmethod
    def workdir(session: Session) -> str:
        if session.repository:
            return f"{SANDBOX_HOME}/{repository_folder(session.repository)}"
        return SANDBOX_HOME

    def ensure(self, session: Session) -> SessionSandbox:
        service = self.service
        with use_call_context(acting_for(session)):
            status = service.provision(
                template_id=self.template,
                name=self.name_of(session.id),
                repository=session.repository,
                branch=session.branch,
                purpose=SANDBOX_PURPOSE,
                cut_from=session.cut_from,
            )
            if not getattr(status, "agent_ready", True) or status.phase != "running":
                status = service.wait_until_ready(
                    workspace_id=status.id,
                    timeout_seconds=self.ready_timeout_seconds,
                )
        return SessionSandbox(
            environment_id=status.id,
            workdir=self.workdir(session),
            created_at=status.created_at,
        )

    def set_git_identity(self, session: Session, identity: GitIdentity) -> None:
        """In the global git configuration of the sandbox, for the processes
        that do not get the launch's environment. One that git refuses (the
        agent broke the file) is a warning: the launch still names the owner."""
        if not session.environment_id:
            raise SandboxUnavailableError(f"Session {session.id} has no sandbox")
        with use_call_context(acting_for(session)):
            written = self.service.set_git_identity(
                workspace_id=session.environment_id,
                name=identity.name,
                email=identity.email,
            )
        if not written:
            logger.warning(
                f"agent_session {session.id}: git refused its owner's name in the "
                "sandbox's configuration: only the agent's environment has it"
            )

    def delete(self, session: Session) -> None:
        """The session's sandbox: by its recorded id, or, when the session has
        none (a start that failed or was closed before ``ensure`` returned),
        the owner's marked sandbox of the session's name. One its owner may no
        longer delete goes as the engine's (``_delete_ended``)."""
        service = self.service
        owner = acting_for(session)
        environment_id = session.environment_id
        if not environment_id:
            name = self.name_of(session.id)
            # As the engine: an owner who left lists nothing.
            with use_call_context(_engine_alone(owner)):
                environment_id = next(
                    (
                        environment.id
                        for environment in service.list_all_environments()
                        if environment.name == name
                        and environment.purpose == SANDBOX_PURPOSE
                        and environment.owner == session.owner
                    ),
                    None,
                )
        if environment_id:
            _delete_ended(service, environment_id, owner)

    def renew_credentials(self) -> list[str]:
        """Renew the repository tokens of named forges that end soon
        (``coding_environment.renew_git_credentials``: each as the owner who
        minted it). Never raises: a failure is tried again at the next check."""
        try:
            renew = getattr(self.service, "renew_git_credentials", None)
            return list(renew()) if callable(renew) else []
        except Exception as exc:  # noqa: BLE001 - tried again at the next check
            logger.warning(
                f"agent_session: git credentials not renewed ({type(exc).__name__})"
            )
            return []

    def sweep(self, keep: Callable[[str], bool]) -> list[str]:
        """Lists every sandbox as the caller (the engine: ``ListAllEnvironments``),
        and deletes each of this adapter's (marked ``SANDBOX_PURPOSE``, named
        with the prefix) whose session ``keep`` refuses, for its owner. Not
        the template: a sandbox made before a change of it goes too. A list or
        a delete that failed raises once each sandbox was tried: the runner
        sweeps again."""
        service = self.service
        environments = service.list_all_environments()
        deleted: list[str] = []
        stayed = 0
        for environment in environments:
            if environment.purpose != SANDBOX_PURPOSE:
                continue  # not made by an agent session
            session_id = self.session_of(environment.name)
            if session_id is None or keep(session_id):
                continue
            owner = environment.owner
            try:
                _delete_ended(
                    service,
                    environment.id,
                    CallContext(
                        principal=service_account("engine"),
                        on_behalf_of=user(owner) if owner else None,
                    ),
                )
                deleted.append(session_id)
            except Exception as exc:  # noqa: BLE001 - one sandbox never stops the rest
                stayed += 1
                logger.warning(
                    f"agent_session {session_id}: its sandbox was not deleted "
                    f"({type(exc).__name__})"
                )
        if stayed:
            raise SandboxUnavailableError(f"{stayed} sandboxes were not deleted")
        return deleted


# -- the credentials of a session -------------------------------------------------------


class CredentialDeliveryOpenShellAdapter(_CodingEnvironment, CredentialDelivery):
    """The profile's secrets and the session's MCP key, granted to the
    session's own sandbox (``Session.environment_id``).

    * ``launch``: first every grant that the sandbox still holds goes (a
      revoke that failed at the last stop). Then each filled slot's secret
      (``grant_secret``) with the provider type that the program's slot names,
      never a type of a request or of a workspace profile. It returns no
      value: the sandbox's processes see the placeholder in the slot's
      variable.
    * ``launch_login``: the same, with the session owner's own login
      (``grant_login``: only to a sandbox of the login's owner), as the
      provider type of the program's login source, in place of the slot's
      secret: a sandbox never holds a login and the key it replaces.
    * ``mcp_headers``: the key goes in its own provider (``abi-mcp``, whose
      endpoint is the host of ``mcp_url``), attached to this sandbox only.
      Always a new grant, which waits until the sandbox has applied it: the
      agent's first call has this key. The header carries the placeholder, as
      the sandbox's processes see it.
    * ``rotate``: a new value under the same placeholder, for an agent that
      runs: it sends the new value once the sandbox has applied it, some
      seconds later. Nothing waits for that, so no start uses it.
    * ``revoke``: detach and delete each credential granted to the sandbox,
      for the session's owner, or as the engine alone when the owner lost the
      right.

    It keeps nothing in memory: the grants are read from the sandbox
    (``credential_grants``), so an engine that takes the lease after a crash
    revokes what the crashed one granted.
    """

    # The key changes under the live agent (``rotate``); the runner keeps the
    # old key for its grace, longer than the agent takes to send the new one.
    rotates_live = True
    # A login reaches the agent as a placeholder only.
    takes_logins = True

    @staticmethod
    def _environment(session: Session) -> str:
        if not session.environment_id:
            raise SandboxUnavailableError(
                f"Session {session.id} has no sandbox to give credentials to"
            )
        return session.environment_id

    def usable(self, session: Session, profile: Profile) -> tuple[str, ...] | None:
        """As ``grant_secret`` checks ``secret:Use``: for the session's owner,
        in its start's container. None without the secret service."""
        if not getattr(self.service, "services_wired", False):
            return None  # grant_secret refuses the launch then
        services = self.service.services
        if not services.secret_available():
            return None
        with use_call_context(acting_for(session)):
            return tuple(
                services.secret.usable([key for _e, _p, key in profile.secrets])
            )

    def launch(self, session: Session, profile: Profile) -> dict[str, str]:
        # Before anything: no grant_secret for a session on a machine.
        refuse_on_machine(session)
        environment = self._environment(session)
        service = self.service
        with use_call_context(acting_for(session)):
            # Also with no secret now: the profile may have lost one.
            self._take_all(service, environment)
            for env, provider, key in profile.secrets:
                self._grant_secret(service, environment, env, provider, key)
        return {}

    @staticmethod
    def _grant_secret(
        service: Any, environment: str, env: str, provider: str, key: str
    ) -> None:
        """One slot's secret. One with no value, or that the owner may not
        ``Use`` (they may see it or not): ``SecretNotAvailableError``, with the
        key's name. A refusal of the environment or of the sandbox gateway stays
        as it is: the secret is not its reason."""
        try:
            service.grant_secret(
                workspace_id=environment, key=key, profile=provider, env_var=env
            )
        except SecretNotGivenError as exc:
            raise SecretNotAvailableError(key) from exc
        except PermissionDeniedError as exc:
            if exc.action != SECRET_USE:
                raise
            raise SecretNotAvailableError(key) from exc

    def launch_login(
        self, session: Session, profile: Profile, login: LoginLaunch
    ) -> dict[str, str]:
        refuse_on_machine(session)
        environment = self._environment(session)
        service = self.service
        with use_call_context(acting_for(session)):
            # The organisation's key that this login replaces too (never both
            # for one agent), and an older login or token.
            self._take_all(service, environment)
            for env, provider, key in profile.secrets:
                if env != login.replaces:
                    self._grant_secret(service, environment, env, provider, key)
            service.grant_login(
                workspace_id=environment,
                login_owner=login.owner,
                profile=login.provider,
                env_var=login.env,
                token=login.token,
                label=f"login/{login.login_id}",
            )
        return {}

    @staticmethod
    def _take_all(service: Any, environment: str) -> None:
        """Detach and delete each grant of the sandbox. Every grant is tried,
        then a failure is raised: a refusal of the caller's right before any
        other, so that ``revoke`` goes on as the engine with what is left. So is
        a sandbox that a person does not find. For the engine alone it is gone,
        and never hides a real failure."""
        refused: Exception | None = None
        failed: Exception | None = None
        gone: Exception | None = None
        for grant in service.credential_grants(workspace_id=environment):
            try:
                service.revoke_credential(
                    workspace_id=environment, provider=grant.provider
                )
            except PermissionDeniedError as exc:
                refused = exc
            except WorkspaceNotFoundError as exc:
                gone = exc
            except Exception as exc:  # noqa: BLE001 - every grant is tried
                failed = exc
        engine_alone = current_call_context().on_behalf_of is None
        error = refused or (failed or gone if engine_alone else gone or failed)
        if error is not None:
            raise error

    @staticmethod
    def _mcp_grant(service: Any, environment: str) -> str | None:
        """The provider of the sandbox's MCP key, when it holds one."""
        for grant in service.credential_grants(workspace_id=environment):
            if MCP_KEY_ENV in grant.env_vars:
                return str(grant.provider)
        return None

    def mcp_headers(self, session: Session, key: str | None) -> dict[str, str]:
        refuse_on_machine(session)
        if not key:
            return {}
        environment = self._environment(session)
        service = self.service
        with use_call_context(acting_for(session)):
            service.grant_credential(
                workspace_id=environment,
                profile=MCP_PROFILE,
                env_var=MCP_KEY_ENV,
                value=key,
                label=f"agent_session/{session.id}",
            )
            placeholder = service.credential_placeholder(
                workspace_id=environment, env_var=MCP_KEY_ENV
            )
        return {MCP_KEY_HEADER: f"Bearer {placeholder}"}

    def rotate(self, session: Session, key: str) -> bool:
        refuse_on_machine(session)
        if not session.environment_id:
            return False
        service = self.service
        with use_call_context(acting_for(session)):
            held = self._mcp_grant(service, session.environment_id)
            if held is None:
                return False
            service.rotate_credential(
                workspace_id=session.environment_id, provider=held, value=key
            )
        return True

    def revoke(self, session: Session) -> None:
        """Each grant of the sandbox goes, also when the owner lost the right
        (``_for_owner_or_engine``). A sandbox that is gone holds none: that is
        no failure. One that does not go stays in the sandbox,
        and a failure is raised after every grant was tried: the runner tries
        again at its checks, and the next start and the close take it too."""
        environment = session.environment_id
        if not environment:
            return
        service = self.service
        try:
            _for_owner_or_engine(
                service,
                environment,
                "GrantSecret",
                acting_for(session),
                lambda: self._take_all(service, environment),
            )
        except WorkspaceNotFoundError:
            pass  # not found to the engine itself: gone, with all that it held


# -- the agent process ------------------------------------------------------------------


class _SandboxConnection(AgentConnection):
    """An agent process in a sandbox: one pump task reads the process's
    stream, puts stdout in a queue, keeps a tail of stderr and the exit code."""

    def __init__(self, process: Any, cwd: str, *, terminal: bool = False) -> None:
        self._process = process
        self._cwd = cwd
        # On a PTY, all output is the terminal's (no stderr tail is kept).
        self._terminal = terminal
        self._stdout: asyncio.Queue[bytes] = asyncio.Queue()
        self._stderr: deque[bytes] = deque()
        self._stderr_size = 0
        self._exit: int | None = None
        self._ended = asyncio.Event()
        self._closed = False
        self._pump = asyncio.ensure_future(self._read_all())

    @property
    def cwd(self) -> str:
        return self._cwd

    async def _read_all(self) -> None:
        try:
            while (item := await self._process.read()) is not None:
                if item.stream == "stdout" or (
                    self._terminal and item.stream == "stderr"
                ):
                    if item.data:
                        self._stdout.put_nowait(item.data)
                elif item.stream == "stderr":
                    self._stderr.append(item.data)
                    self._stderr_size += len(item.data)
                    while (
                        self._stderr_size > STDERR_TAIL_BYTES and len(self._stderr) > 1
                    ):
                        self._stderr_size -= len(self._stderr.popleft())
                elif item.stream == "exit":
                    self._exit = item.exit_code if item.exit_code is not None else -1
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a lost stream ends the agent
            logger.warning(
                f"agent_session: a sandbox stream ended ({type(exc).__name__})"
            )
        finally:
            if self._exit is None:
                self._exit = -1  # the stream was lost with no exit item
            self._stdout.put_nowait(b"")
            self._ended.set()

    async def read(self) -> bytes:
        data = await self._stdout.get()
        if not data:
            self._stdout.put_nowait(b"")  # every later read ends too
        return data

    async def write(self, data: bytes) -> None:
        if self._closed or self._ended.is_set():
            raise ConnectionError("The agent process has stopped")
        try:
            await self._process.write(data)
        except Exception as exc:
            raise ConnectionError("The agent process has stopped") from exc

    def stderr_tail(self) -> str:
        return b"".join(self._stderr)[-STDERR_TAIL_BYTES:].decode(
            "utf-8", errors="replace"
        )

    async def resize(self, cols: int, rows: int) -> None:
        if not self._terminal:
            raise NotImplementedError("This agent process has no terminal")
        if self._closed or self._ended.is_set():
            raise ConnectionError("The agent process has stopped")
        await self._process.resize(cols, rows)

    @property
    def exit_status(self) -> int | None:
        return self._exit if self._ended.is_set() else None

    async def wait(self) -> int:
        await self._ended.wait()
        assert self._exit is not None
        return self._exit

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # The sandbox's wrapper stops the agent and every process it left.
        with contextlib.suppress(Exception):
            await self._process.kill()
        try:
            await asyncio.wait_for(
                asyncio.shield(self._ended.wait()), CLOSE_GRACE_SECONDS
            )
        except TimeoutError:
            self._pump.cancel()
            with contextlib.suppress(BaseException):
                await self._pump


class AgentTransportOpenShellAdapter(_CodingEnvironment, AgentTransport):
    """Starts the agent in the session's sandbox: the runner gives its
    environment id and working folder in the launch spec's placement
    (``environment_id``, ``workdir``). The argv is the command then its
    arguments; the env is the launch spec's own, written in full: no value
    of the engine's environment goes in. A launch spec that holds a secret
    value is refused: the sandbox's credentials are placeholders."""

    async def open(
        self, spec: LaunchSpec, *, terminal: TerminalSize | None = None
    ) -> AgentConnection:
        if any(spec.secret_env.values()):
            raise ValueError(
                "A sandbox agent gets its secrets as the sandbox's placeholders, "
                "never as values in its launch"
            )
        environment = spec.placement.get(PLACEMENT_ENVIRONMENT)
        if not environment:
            raise SandboxUnavailableError(
                f"Session {spec.session_id} has no sandbox to start its agent in"
            )
        workdir = spec.placement.get(PLACEMENT_WORKDIR) or SANDBOX_HOME
        if spec.cwd:
            # Relative to the session's folder: no absolute path, no ``..``.
            if spec.cwd.startswith("/"):
                raise ValueError("The launch spec's cwd is relative to the sandbox")
            parts = [part for part in spec.cwd.split("/") if part not in ("", ".")]
            if ".." in parts:
                raise ValueError("The launch spec's cwd leaves the session's folder")
            if parts:
                workdir = f"{workdir.rstrip('/')}/{'/'.join(parts)}"
        service = self.service
        context = CallContext(
            principal=service_account("engine"),
            on_behalf_of=user(spec.owner),
            container=spec.container,
            trace_id=current_call_context().trace_id,
        )
        env = dict(spec.env)
        on_pty = {}
        if terminal is not None:
            # ``ExecSandboxInteractive`` with a PTY of that size; a TUI needs
            # a terminal type (the program's ``terminal_env`` may set one).
            on_pty = {"tty": True, "cols": terminal.cols, "rows": terminal.rows}
            env.setdefault("TERM", "xterm-256color")
        with use_call_context(context):
            process = await service.open_process(
                workspace_id=environment,
                argv=[spec.command, *spec.args],
                env=env,
                workdir=workdir,
                **on_pty,
            )
        return _SandboxConnection(process, workdir, terminal=terminal is not None)

    # -- a person's files -------------------------------------------------------------

    @staticmethod
    def _pastes(session_id: str) -> str:
        """The session's paste folder, relative to the sandbox's home."""
        if not session_id or "/" in session_id or session_id in (".", ".."):
            raise ValueError("Invalid session id for a folder name")
        return f"{PASTES_FOLDER}/{session_id}"

    def paste_folder(self, target: FileTarget) -> str | None:
        return f"{SANDBOX_HOME}/{self._pastes(target.session_id)}"

    async def _script(self, target: FileTarget, script: str, *args: str) -> Any:
        """Start a fixed ``sh`` script in the session's sandbox, as its owner,
        in the sandbox's home; ``args`` are its ``$1``..."""
        environment = target.placement.get(PLACEMENT_ENVIRONMENT)
        if not environment:
            raise SandboxUnavailableError(
                f"Session {target.session_id} has no sandbox for its files"
            )
        context = CallContext(
            principal=service_account("engine"),
            on_behalf_of=user(target.owner),
            container=target.container,
            trace_id=current_call_context().trace_id,
        )
        with use_call_context(context):
            return await self.service.open_process(
                workspace_id=environment,
                argv=["sh", "-c", script, "sh", *args],
                env={},
                workdir=SANDBOX_HOME,
            )

    @staticmethod
    async def _exit_of(process: Any) -> int:
        """Read the process to its end: its exit code (-1 when lost). Its
        output is dropped: it is never logged."""
        code = -1
        while (item := await process.read()) is not None:
            if item.stream == "exit":
                code = item.exit_code if item.exit_code is not None else -1
        return code

    async def _run(self, target: FileTarget, script: str, *args: str) -> int:
        """Run a script with no input: its exit code. A failure to run it is
        ``FileWriteError``, by its type only."""
        try:
            process = await self._script(target, script, *args)
        except Exception as exc:  # noqa: BLE001 - its type only: no data
            raise FileWriteError(
                f"The sandbox did not run the file script ({type(exc).__name__})"
            ) from None
        try:
            await process.close_stdin()
            return await asyncio.wait_for(self._exit_of(process), FILE_SCRIPT_SECONDS)
        except TimeoutError:
            raise FileWriteError("The sandbox did not end the file script") from None
        except Exception as exc:  # noqa: BLE001 - its type only: no data
            raise FileWriteError(
                f"The sandbox did not end the file script ({type(exc).__name__})"
            ) from None
        finally:
            with contextlib.suppress(Exception):
                await process.kill()

    async def put_file(
        self, target: FileTarget, *, name: str, chunks: AsyncIterator[bytes]
    ) -> str:
        if not name or "/" in name or name in (".", ".."):
            raise FileWriteError("The name of a file is one clean name")
        folder = f"{self._pastes(target.session_id)}/{new_file_id()}"
        part = f".part-{secrets.token_hex(6)}"
        try:
            process = await self._script(target, FILE_WRITE_SCRIPT, folder, part)
        except Exception as exc:  # noqa: BLE001 - its type only: no data
            raise FileWriteError(
                f"The sandbox did not take the file ({type(exc).__name__})"
            ) from None
        size = 0
        written = False
        try:
            try:
                async for chunk in chunks:
                    for offset in range(0, len(chunk), FILE_CHUNK_BYTES):
                        piece = chunk[offset : offset + FILE_CHUNK_BYTES]
                        try:
                            await process.write(piece)
                        except Exception as exc:  # noqa: BLE001 - its type only
                            raise FileWriteError(
                                f"The sandbox did not take the file ({type(exc).__name__})"
                            ) from None
                        size += len(piece)
                try:
                    await process.close_stdin()
                    code = await asyncio.wait_for(
                        self._exit_of(process), FILE_SCRIPT_SECONDS
                    )
                except TimeoutError:
                    raise FileWriteError("The sandbox did not end the file") from None
                except Exception as exc:  # noqa: BLE001 - its type only: no data
                    raise FileWriteError(
                        f"The sandbox did not end the file ({type(exc).__name__})"
                    ) from None
            finally:
                with contextlib.suppress(Exception):
                    await process.kill()
            if code != 0:
                raise FileWriteError(f"The sandbox did not take the file (exit {code})")
            code = await self._run(
                target, FILE_COMMIT_SCRIPT, folder, part, name, str(size)
            )
            if code != 0:
                raise FileWriteError(f"The sandbox did not take the file (exit {code})")
            written = True
        finally:
            if not written:
                # Nothing stays of a file that did not end: its folder goes.
                try:
                    await asyncio.shield(self._run(target, FILE_REMOVE_SCRIPT, folder))
                except Exception as exc:  # noqa: BLE001 - logged by type only
                    logger.warning(
                        f"agent_session {target.session_id}: a cut file was not "
                        f"removed from its sandbox ({type(exc).__name__})"
                    )
        return f"{SANDBOX_HOME}/{folder}/{name}"

    # Where ``get_file`` reads (a test of the fake gateway gives its own).
    read_roots: tuple[str, ...] = READ_ROOTS

    def _refused(self, code: int, max_bytes: int) -> NoReturn:
        """The error of the read script's exit ``code`` (before any byte)."""
        if code == READ_OUTSIDE:
            roots = " and ".join(self.read_roots)
            raise InvalidContentError(OUTSIDE.format(roots=roots))
        if code == READ_MISSING:
            raise InvalidContentError(NO_FILE)
        if code == READ_NOT_REGULAR:
            raise InvalidContentError(NOT_REGULAR)
        if code == READ_TOO_BIG:
            raise FileTooBigError(f"A file has at most {max_bytes} bytes here")
        raise FileReadError(f"The sandbox did not give the file (exit {code})")

    @staticmethod
    async def _next(process: Any) -> Any:
        """The process's next item, in ``FILE_SCRIPT_SECONDS``; a stream that
        is lost or late is ``FileReadError``, by its type only."""
        try:
            return await asyncio.wait_for(process.read(), FILE_SCRIPT_SECONDS)
        except TimeoutError:
            raise FileReadError("The sandbox did not give the file in time") from None
        except Exception as exc:  # noqa: BLE001 - its type only: no data
            raise FileReadError(
                f"The sandbox did not give the file ({type(exc).__name__})"
            ) from None

    @contextlib.asynccontextmanager
    async def get_file(
        self, target: FileTarget, path: str, *, max_bytes: int
    ) -> AsyncIterator[SandboxFile]:
        checked_read_path(path)
        if not under(path, self.read_roots):
            self._refused(READ_OUTSIDE, max_bytes)
        try:
            process = await self._script(
                target, FILE_READ_SCRIPT, path, str(max_bytes), *self.read_roots
            )
        except Exception as exc:  # noqa: BLE001 - its type only: no data
            raise FileReadError(
                f"The sandbox did not run the file script ({type(exc).__name__})"
            ) from None
        try:
            with contextlib.suppress(Exception):
                await process.close_stdin()
            head = b""
            while b"\n" not in head:
                item = await self._next(process)
                if item is None:
                    raise FileReadError("The sandbox did not give the file")
                if item.stream == "exit":
                    self._refused(
                        item.exit_code if item.exit_code is not None else -1,
                        max_bytes,
                    )
                if item.stream == "stdout":
                    head += item.data
                    if len(head) > SIZE_LINE_BYTES and b"\n" not in head:
                        raise FileReadError("The sandbox gave no size for the file")
            line, _, first = head.partition(b"\n")
            if not line.isdigit() or int(line) > max_bytes:
                raise FileReadError("The sandbox gave no size for the file")
            size = int(line)

            async def chunks() -> AsyncIterator[bytes]:
                got = 0
                pending = first
                while True:
                    if pending:
                        got += len(pending)
                        if got > size:
                            raise FileReadError("The sandbox gave more than the file")
                        yield pending
                        pending = b""
                    item = await self._next(process)
                    if item is None:
                        raise FileReadError("The sandbox did not give the file")
                    if item.stream == "stdout":
                        pending = item.data
                    elif item.stream == "exit":
                        if item.exit_code != 0 or got != size:
                            raise FileReadError(
                                "The sandbox did not give the whole file "
                                f"(exit {item.exit_code})"
                            )
                        return

            yield SandboxFile(name=file_name(path), size=size, chunks=chunks())
        finally:
            with contextlib.suppress(Exception):
                await process.kill()

    async def remove_files(self, target: FileTarget) -> None:
        if not target.placement.get(PLACEMENT_ENVIRONMENT):
            return  # no sandbox: no file
        code = await self._run(
            target, FILE_REMOVE_SCRIPT, self._pastes(target.session_id)
        )
        if code != 0:
            raise FileWriteError(f"The session's files were not removed (exit {code})")
