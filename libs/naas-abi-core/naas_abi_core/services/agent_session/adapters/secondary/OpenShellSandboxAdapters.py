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
  it (``coding_environment.open_process``).

Each call to coding_environment acts for the session's owner: the engine's
service account on behalf of the owner, in the container of the session's
start. A call fails when the owner lost the right. No value goes to a log, an
event or an error.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from collections.abc import Callable
from typing import Any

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
    LaunchSpec,
    Profile,
    Session,
    SessionSandbox,
    SessionSandboxes,
    TerminalSize,
)
from naas_abi_core.services.agent_session.ProfilePorts import CredentialDelivery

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
            return f"{SANDBOX_HOME}/{session.repository.split('/')[1]}"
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
            )
            if not getattr(status, "agent_ready", True) or status.phase != "running":
                status = service.wait_until_ready(
                    workspace_id=status.id,
                    timeout_seconds=self.ready_timeout_seconds,
                )
        return SessionSandbox(environment_id=status.id, workdir=self.workdir(session))

    def delete(self, session: Session) -> None:
        """The session's sandbox: by its recorded id, or, when the session has
        none (a start that failed or was closed before ``ensure`` returned),
        the owner's marked sandbox of the session's name."""
        service = self.service
        with use_call_context(acting_for(session)):
            environment_id = session.environment_id
            if not environment_id:
                name = self.name_of(session.id)
                environment_id = next(
                    (
                        environment.id
                        for environment in service.list_environments()
                        if environment.name == name
                        and environment.purpose == SANDBOX_PURPOSE
                    ),
                    None,
                )
            if environment_id:
                service.delete(workspace_id=environment_id)

    def sweep(self, keep: Callable[[str], bool]) -> list[str]:
        """Lists every sandbox as the caller (the engine: ``ListAllEnvironments``),
        and deletes each of this adapter's (marked ``SANDBOX_PURPOSE``, named
        with the prefix) whose session ``keep`` refuses, for its owner. Not
        the template: a sandbox made before a change of it goes too. A refused
        list or delete is a warning: the next lease tries again."""
        service = self.service
        try:
            environments = service.list_all_environments()
        except Exception as exc:  # noqa: BLE001 - the start goes on
            logger.warning(
                f"agent_session: the sandboxes of closed sessions were not "
                f"listed ({type(exc).__name__}): they stay until the next sweep"
            )
            return []
        deleted: list[str] = []
        for environment in environments:
            if environment.purpose != SANDBOX_PURPOSE:
                continue  # not made by an agent session
            session_id = self.session_of(environment.name)
            if session_id is None or keep(session_id):
                continue
            owner = environment.owner
            try:
                with use_call_context(
                    CallContext(
                        principal=service_account("engine"),
                        on_behalf_of=user(owner) if owner else None,
                    )
                ):
                    service.delete(workspace_id=environment.id)
                deleted.append(session_id)
            except Exception as exc:  # noqa: BLE001 - one sandbox never stops the rest
                logger.warning(
                    f"agent_session {session_id}: its sandbox was not deleted "
                    f"({type(exc).__name__})"
                )
        return deleted


# -- the credentials of a session -------------------------------------------------------


class CredentialDeliveryOpenShellAdapter(_CodingEnvironment, CredentialDelivery):
    """The profile's secrets and the session's MCP key, granted to the
    session's own sandbox (``Session.environment_id``).

    * ``launch``: each filled slot's secret (``grant_secret``) with the
      provider type that the program's slot names, never a type of a request
      or of a workspace profile. It returns no value: the sandbox's processes
      see the placeholder in the slot's variable.
    * ``mcp_headers``: the key goes in its own provider (``abi-mcp``, whose
      endpoint is the host of ``mcp_url``), attached to this sandbox only. The
      header carries the placeholder, as the sandbox's processes see it.
    * ``rotate``: a new value under the same placeholder; a process that runs
      sends the new value at its next request.
    * ``revoke``: detach and delete each credential granted to the sandbox.

    It keeps nothing in memory: the grants are read from the sandbox
    (``credential_grants``), so an engine that takes the lease after a crash
    revokes what the crashed one granted.
    """

    # The key changes under the live agent (``rotate``); the runner keeps the
    # old key for its grace, longer than the agent takes to send the new one.
    rotates_live = True

    @staticmethod
    def _environment(session: Session) -> str:
        if not session.environment_id:
            raise SandboxUnavailableError(
                f"Session {session.id} has no sandbox to give credentials to"
            )
        return session.environment_id

    def launch(self, session: Session, profile: Profile) -> dict[str, str]:
        if not profile.secrets:
            return {}
        environment = self._environment(session)
        service = self.service
        with use_call_context(acting_for(session)):
            for env, provider, key in profile.secrets:
                service.grant_secret(
                    workspace_id=environment, key=key, profile=provider, env_var=env
                )
        return {}

    @staticmethod
    def _mcp_grant(service: Any, environment: str) -> str | None:
        """The provider of the sandbox's MCP key, when it holds one."""
        for grant in service.credential_grants(workspace_id=environment):
            if MCP_KEY_ENV in grant.env_vars:
                return str(grant.provider)
        return None

    def mcp_headers(self, session: Session, key: str | None) -> dict[str, str]:
        if not key:
            return {}
        environment = self._environment(session)
        service = self.service
        with use_call_context(acting_for(session)):
            held = self._mcp_grant(service, environment)
            if held is not None:
                service.rotate_credential(
                    workspace_id=environment, provider=held, value=key
                )
            else:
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
        """Each grant of the sandbox goes. A grant that does not go stays in
        the sandbox, so a later ``revoke`` tries it again; the last failure
        is raised after every grant was tried."""
        if not session.environment_id:
            return
        service = self.service
        failed: Exception | None = None
        with use_call_context(acting_for(session)):
            grants = service.credential_grants(workspace_id=session.environment_id)
            for grant in grants:
                try:
                    service.revoke_credential(
                        workspace_id=session.environment_id, provider=grant.provider
                    )
                except Exception as exc:  # noqa: BLE001 - every grant is tried
                    failed = exc
        if failed is not None:
            raise failed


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
