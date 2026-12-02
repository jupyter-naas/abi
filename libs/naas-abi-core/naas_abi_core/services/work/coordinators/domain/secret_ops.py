"""What `secret.list` and `secret.run` do for a coordinator: it uses its scope's secrets the way a task's agents do.

`secrets` (`secret.list`) lists the names, levels and descriptions of those it may use; `secret_values` (`secret.run`)
hands the named secrets' values to one command, whose output the client masks. A coordinator never sees a value, and
never creates, changes or deletes a secret: no op does.

The requests come over the task agents' link: the `CoordinatorSecretRouting` adapter sends those from a live
coordinator's agent session here, and only a live coordinator's own session gets an answer, as with `coordinator.*`.
Its scope comes from that coordinator alone, and no argument names a coordinator:

- a project's coordinator gets what its project's task agents get (its own, its workspace's and its organisation's
  secrets, the narrowest winning by name); `project` may name its own project only;
- a workspace's coordinator gets its workspace's and its organisation's, its workspace's winning by name; with
  `project` naming one of its workspace's projects, exactly what that project's task agents get;
- the organisation coordinator uses none.

A thread's agent is its coordinator's, so it gets its coordinator's rule, `project` narrowed to the thread's own
projects, as its other ops act on them alone; its "Ran with …" entry goes in the thread's log, and its uses name the
thread beside the coordinator. The organisation coordinator's threads use none, as it doesn't.

`secret_values` checks the names, the project and the command (the leak guard: a command holding a value is refused),
records a use of each secret naming the coordinator and its agent session, logs one `action` entry in its chat with the
secrets' names and the command (never its output or status), then gives the values in its reply alone: never in a log
or an error. Its rights (`CoordinatorSecretRights`, the access port) may keep some from it."""

import shlex
from typing import Any

from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.coordinators import Coordinators
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorNotFound,
    CoordinatorSession,
    CoordinatorThread,
    Forbidden,
    InvalidRequest,
    Kind,
    NotCoordinator,
    Place,
)
from naas_abi_core.services.work.coordinators.domain.ops import named_project
from naas_abi_core.services.work.coordinators.domain.secret_guard import (
    SecretGuard,
    project_label,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ORGANISATION_NO_SECRETS,
    ScopeSecret,
    SecretsScope,
)
from naas_abi_core.services.work.coordinators.domain.threads import (
    Threads,
    acting_place,
)
from naas_abi_core.services.work.coordinators.ports import CoordinatorPlaces
from naas_abi_core.services.work.coordinators.secret_ports import (
    CoordinatorSecretRights,
    CoordinatorSecrets,
)

# The wire names, as the task agents' `secret.list` and `secret.run` send them (`board.domain.agent_ops`).
OPS = ("secrets", "secret_values")
# How much of the command a chat entry keeps: a command line, not a script.
COMMAND_IN_LOG = 2_000
NAMES = "secret_values takes the names of the secrets to hand out, at least one."
COMMAND = "secret_values takes the command to run, as its arguments, at least one."
NOT_A_COORDINATOR = "This agent session isn't a live coordinator's."


class CoordinatorSecretOps:
    def __init__(
        self,
        coordinators: Coordinators,
        places: CoordinatorPlaces,
        conversations: Conversations,
        secrets: CoordinatorSecrets,
        rights: CoordinatorSecretRights,
        threads: Threads | None = None,
    ) -> None:
        """`rights`: which of its scope's secrets a coordinator may use. `threads`: the coordinators' threads, whose
        agents' sessions are served as their coordinator's; refused without them."""
        self._threads = threads
        self._coordinators = coordinators
        self._places = places
        self._conversations = conversations
        self._secrets = secrets
        self._rights = rights
        self._guard = SecretGuard(secrets)

    def serves(self, session_id: str) -> bool:
        """Whether the agent session is a live coordinator's: its `secret.*` comes here, not to a task's."""
        return session_id in self._coordinators.live_sessions()

    async def handle(
        self, session_id: str, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        session = self._gate(session_id)
        try:
            place = await self._places.place(session.key)
        except LookupError:
            raise CoordinatorNotFound(
                f"Your {session.key.kind.value} is gone: you have no secrets to use."
            ) from None
        if place.key.kind is Kind.ORGANISATION or place.workspace_id is None:
            raise Forbidden(ORGANISATION_NO_SECRETS)
        thread = (
            await self._thread(session.thread_id)
            if session.thread_id is not None
            else None
        )
        match op:
            case "secrets":
                scope = await self._scope(place, thread, args.get("project"))
                listed = await self._usable(place, scope)
                return {
                    "coordinator": place.label,
                    "kind": place.key.kind.value,
                    "scope": scope.label,
                    "project": scope.project_id is not None,
                    "thread": thread.id if thread is not None else None,
                    "secrets": [
                        {"name": s.name, "level": s.level, "description": s.description}
                        for s in listed
                    ],
                }
            case "secret_values":
                return await self._values(session_id, place, thread, args)
        raise InvalidRequest(f"Unknown command {op!r}; use {' or '.join(OPS)}.")

    async def _values(
        self,
        session_id: str,
        place: Place,
        thread: CoordinatorThread | None,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        """The values of the named secrets of its scope, for one command, with a use of each recorded and its chat
        entry logged first. They go back to the asking session only, in this reply: never in a log or an error."""
        names = args.get("names")
        if (
            not isinstance(names, list)
            or not names
            or not all(isinstance(name, str) and name for name in names)
        ):
            raise InvalidRequest(NAMES)
        command = args.get("command")
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(part, str) for part in command)
        ):
            raise InvalidRequest(COMMAND)
        scope = await self._scope(place, thread, args.get("project"))
        # Each argument, and the line the chat logs (`ran`): a value split across arguments shows whole there.
        await self._guard.check(place, "command", [*command, shlex.join(command)])
        names = list(dict.fromkeys(names))
        usable = {secret.name for secret in await self._usable(place, scope)}
        if unknown := [name for name in names if name not in usable]:
            has = f"It has {', '.join(sorted(usable))}." if usable else "It has none."
            plural = "secrets" if len(unknown) > 1 else "secret"
            raise InvalidRequest(
                f"{scope.label} has no {plural} {', '.join(unknown)} you may use. {has}"
            )
        values = await self._secrets.values(scope, names)
        await self._secrets.record_use(
            scope, list(values), coordinator_label(place, thread), session_id
        )
        await self._conversations.action(
            place.key,
            ran(list(values), command),
            thread=thread.id if thread else None,
        )
        return {"scope": scope.label, "values": values}

    async def _usable(self, place: Place, scope: SecretsScope) -> list[ScopeSecret]:
        available = await self._secrets.available(scope)
        return [
            s
            for s, usable in zip(
                available, await self._rights.usable(place.key, available), strict=True
            )
            if usable
        ]

    async def _thread(self, thread_id: int) -> CoordinatorThread:
        """The thread whose agent asks, while it is open, as its other ops want it."""
        if self._threads is None:
            raise NotCoordinator(NOT_A_COORDINATOR)
        thread = await self._threads.get(thread_id)
        if not thread.is_open:
            raise InvalidRequest(
                f"Thread {thread.id} is {thread.status.value.replace('_', ' ')}: nothing more to do in it unless I "
                "write in it again."
            )
        return thread

    async def _scope(
        self, place: Place, thread: CoordinatorThread | None, wanted: object
    ) -> SecretsScope:
        """A project's coordinator's project, or a workspace's own; the project `wanted` names, in its scope, or a
        thread's in the thread's own projects."""
        assert place.workspace_id is not None
        text = str(wanted if wanted is not None else "").strip()
        if not text:
            if place.key.kind is Kind.PROJECT:
                project = place.projects[0]
                return SecretsScope(
                    place.workspace_id, project.id, project_label(place, project.name)
                )
            return SecretsScope(place.workspace_id, None, place.workspace)
        within = acting_place(place, thread) if thread is not None else place
        _, project = await named_project(
            self._places, within, text, "use the secrets of"
        )
        return SecretsScope(
            place.workspace_id, project.id, project_label(place, project.name)
        )

    def _gate(self, session_id: str) -> CoordinatorSession:
        session = self._coordinators.live_sessions().get(session_id)
        if session is None:
            raise NotCoordinator(NOT_A_COORDINATOR)
        return session


def coordinator_label(place: Place, thread: CoordinatorThread | None = None) -> str:
    """How a secret's uses name a coordinator: "the coordinator of acme / web", "the coordinator of acme", and its
    thread when its agent ran it: "the coordinator of acme, thread 3"."""
    label = f"the coordinator of {place.workspace}" + (
        f" / {place.project}" if place.project is not None else ""
    )
    return label + (f", thread {thread.id}" if thread is not None else "")


def ran(names: list[str], command: list[str]) -> str:
    """The chat entry of a hand-out: the secrets' names and the command, shell-quoted, cut short past COMMAND_IN_LOG."""
    line = shlex.join(command)
    if len(line) > COMMAND_IN_LOG:
        line = f"{line[:COMMAND_IN_LOG]} … (cut short: the command is {len(line):,} characters)"
    return f"Ran with {', '.join(names)}: {line}"
