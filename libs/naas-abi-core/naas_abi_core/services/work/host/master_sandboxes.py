"""The sandboxes where one organisation's Masters run git (`SandboxMasterGit`'s `Sandboxes`): those of the agent
sessions, which the `coding_environment` service runs.

**A task's sandbox** is the sandbox of the task's newest run session that holds a clone of its project's repository
(`/sandbox/<name>`, as the session's start cloned it). It must be the task's person's: the session's owner is the
task's owner. The Master's domain checked first that the task is its person's (and, for a write, that it still was
when it was approved).

**A project's checkout** is the clone in the asking Master's own sandbox (`Place.session_id`): a Master runs in the
home project and its session starts with the home project's repository cloned. Only the home project has one, and
only while that Master's session is live.

**Who.** A read reads the session as the call's own context: the Master's account, for its person (its narrow
policy and its person's rights decide). A write reads it as the work service's account: its approver (`by`) was
checked by the approvers rule (`work.approvers`), the right of its step on the task. git runs as a process of the
sandbox for the sandbox's owner, the Master's person: the engine's account on behalf of the owner, in the container of
the session's start, as the agent session service runs every process of a sandbox. A sandbox is personal: IAM gives
its processes to its owner alone."""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    GitIdentityNotReadError,
    NoGitIdentityError,
    ServiceNotRunningError,
    SessionNotFoundError,
)
from naas_abi_core.services.agent_session.git_identity import (
    GitIdentityReader,
    read_git_identity,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    repository_folder,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.host.organisation_adapters import Scope
from naas_abi_core.services.work.master.adapters.secondary.sandbox_master_git import (
    Sandbox,
)
from naas_abi_core.services.work.master.domain.models import (
    GitUnavailable,
    Place,
    PlaceRefused,
)

log = logging.getLogger(__name__)

# Where a session's start clones its repository: `/sandbox/<name>` (`coding_environment.SandboxRequest`).
CLONES = "/sandbox"

NO_TASK = "There is no task {task} here."
NO_ONE_S = "Task {task} is no one's: its sandbox is no Master's."
NO_SANDBOX = (
    "Task {task} has no sandbox with its repository yet: a run on its branch makes one."
)
NOT_THEIRS = "Task {task}'s sandbox is not its person's: a Master runs git only in its person's sandboxes."
NOT_READ = "Task {task}'s sandbox can't be read for the Master: {why}"
NO_CHECKOUT = "A project's checkout is the clone in its Master's own sandbox: name the Master that asks."
ONLY_HOME = (
    "Only the home project has a checkout for the Masters: run git in a task's sandbox (`task`), or in the home "
    "project's checkout."
)
NO_HOME = (
    "No home project is chosen: an Org Admin chooses it in Settings › Coordinators."
)
MASTER_GONE = "The Master that asked has stopped: its sandbox, with the home project's checkout, is gone."
NO_REPOSITORY = "The home project names no repository: it has no checkout."
OTHER_CLONE = "The Master's sandbox holds another clone than the home project's repository: start the Master again."
NO_SANDBOXES = "This engine runs no sandboxes: the Masters' git needs the coding environment service."
UNAVAILABLE = "The agent sessions can't be read now: try again soon."
REFUSED = "IAM refused git in {label}: {why}"
NO_NAME = (
    "The name and email of the sandbox's person, which a commit carries, can't be read now: git didn't run, try again "
    "soon."
)

# The seconds between the tries of a read of that name: its approver waits for the answer.
IDENTITY_WAITS = (0.5, 1.0, 2.0)


class AgentSessionSandboxes:
    """`Sandboxes` of the organisation of `scope`. `home()`: the home project, as (workspace, project id); None while
    none is chosen. `masters()`: the live Masters' agent sessions, by session id. `sessions`: the `agent_session`
    service (sync, called in a worker thread). `environments()`: the `coding_environment` service, in process; None
    where this engine runs no sandboxes. `person()`: the git name and email of a person, from IAM; None for nobody to
    name."""

    def __init__(
        self,
        scope: Scope,
        home: Callable[[], Awaitable[tuple[str, int] | None]],
        masters: Callable[[], Mapping[str, Any]],
        sessions: Any,
        environments: Callable[[], Any | None],
        person: GitIdentityReader,
    ) -> None:
        self._scope = scope
        self._home = home
        self._masters = masters
        self._sessions = sessions
        self._environments = environments
        self._person = person

    async def sandbox(self, place: Place, *, by: Actor | None = None) -> Sandbox:
        if place.task_id is None:
            return await self._checkout(place, by)
        return await self._task_sandbox(place, place.task_id, by)

    async def _task_sandbox(
        self, place: Place, task_id: int, by: Actor | None
    ) -> Sandbox:
        work = await self._scope.of_task(task_id)
        if work is None:
            raise PlaceRefused(NO_TASK.format(task=task_id))
        task = await work.tasks.get(task_id)
        if task is None or task.project_id != place.project_id:
            raise PlaceRefused(NO_TASK.format(task=task_id))
        if task.owner_id is None:
            raise PlaceRefused(NO_ONE_S.format(task=task_id))
        for run in await work.runs.sessions(task_id):
            if run.session_id is None:
                continue
            session = await self._session(run.session_id, by, task_id)
            if session is None or not session.environment_id or not session.repository:
                continue
            # The newest sandbox with a clone: the one with the task's latest work.
            if session.owner != task.owner_id:
                raise PlaceRefused(NOT_THEIRS.format(task=task_id))
            return _sandbox(session)
        raise PlaceRefused(NO_SANDBOX.format(task=task_id))

    async def _checkout(self, place: Place, by: Actor | None) -> Sandbox:
        if place.session_id is None:
            raise PlaceRefused(NO_CHECKOUT)
        home = await self._home()
        if home is None:
            raise PlaceRefused(NO_HOME)
        if home[1] != place.project_id:
            raise PlaceRefused(ONLY_HOME)
        if place.session_id not in self._masters():
            raise PlaceRefused(MASTER_GONE)
        work = await self._scope.of_project(place.project_id)
        if work is None:
            raise PlaceRefused(NO_HOME)
        try:
            project = await work.projects.project(place.project_id)
        except LookupError:
            raise PlaceRefused(NO_HOME) from None
        if not project.repository:
            raise PlaceRefused(NO_REPOSITORY)
        session = await self._session(place.session_id, by, None)
        if session is None or not session.environment_id:
            raise PlaceRefused(MASTER_GONE)
        if session.repository != project.repository:
            raise PlaceRefused(OTHER_CLONE)
        return _sandbox(session)

    async def _session(
        self, session_id: str, by: Actor | None, task_id: int | None
    ) -> Any | None:
        """The session as a read reads it (the call's own context) or as a write does (the work service's account);
        None when it is gone."""

        def get() -> Any:
            if by is None:
                return self._sessions.get(session_id)
            with as_service_account(WORK_ACCOUNT):
                return self._sessions.get(session_id)

        try:
            return await asyncio.to_thread(contextvars.copy_context().run, get)
        except SessionNotFoundError:
            return None
        except ServiceNotRunningError:
            raise GitUnavailable(UNAVAILABLE) from None
        except PermissionDeniedError as denied:
            what = (
                f"task {task_id}'s sandbox"
                if task_id is not None
                else "the Master's sandbox"
            )
            raise PlaceRefused(REFUSED.format(label=what, why=denied)) from None

    async def identity(self, sandbox: Sandbox) -> Mapping[str, str]:
        try:
            person = await read_git_identity(
                self._person, sandbox.owner, IDENTITY_WAITS
            )
        except NoGitIdentityError as refused:
            raise PlaceRefused(str(refused)) from None
        except GitIdentityNotReadError:
            raise GitUnavailable(NO_NAME) from None
        return {} if person is None else person.environment()

    async def open_process(
        self, sandbox: Sandbox, argv: Sequence[str], env: Mapping[str, str]
    ) -> Any:
        environments = self._environments()
        if environments is None:
            raise GitUnavailable(NO_SANDBOXES)
        context = CallContext(
            principal=service_account("engine"),
            on_behalf_of=user(sandbox.owner),
            container=sandbox.container,
            trace_id=current_call_context().trace_id,
        )
        try:
            with use_call_context(context):
                return await environments.open_process(
                    workspace_id=sandbox.environment_id,
                    argv=list(argv),
                    env=dict(env),
                    workdir=sandbox.folder,
                )
        except NotImplementedError:
            raise GitUnavailable(NO_SANDBOXES) from None
        except PermissionDeniedError as denied:
            raise PlaceRefused(
                REFUSED.format(label="the sandbox", why=denied)
            ) from None


def _sandbox(session: Any) -> Sandbox:
    return Sandbox(
        session.environment_id,
        f"{CLONES}/{repository_folder(session.repository)}",
        session.owner,
        session.container,
    )
