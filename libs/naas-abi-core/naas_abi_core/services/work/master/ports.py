"""Ports of the master domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`."""

from typing import Any, Protocol, runtime_checkable

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import (
    ApiReply,
    GitResult,
    GitRun,
    Launched,
    MasterEvent,
    MasterKey,
    MasterLaunch,
    MasterProject,
    MasterRequest,
    MasterSession,
    MasterSettings,
    Place,
    SeenAgent,
)


@runtime_checkable
class MasterSessions(Protocol):
    """Every Master of one organisation, one per key: the owner's, and one per coordinator. Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/master_sessions_contract.py`."""

    async def get(self, key: MasterKey) -> MasterSession | None:
        """None before that Master was ever set up."""
        ...

    async def all(self) -> list[MasterSession]:
        """Every Master ever set up, by key: the owner's first."""
        ...

    async def save(self, session: MasterSession) -> None:
        """Replaces the Master of its key: one at a time each."""
        ...


@runtime_checkable
class MasterEvents(Protocol):
    """Hears a coordinator's Master start and end: starting, started, finished (with its outcome), idle, stopped by the
    owner, gone, or failed to start (with why). The owner's Master tells nothing. The coordinators tell its coordinator.
    Adapters in `adapters/secondary/`, shared tests in `adapters/contracts/master_events_contract.py`."""

    async def told(self, event: MasterEvent) -> None:
        """Raises nothing the Master's life depends on: a failure is logged."""
        ...


@runtime_checkable
class MasterSettingsStore(Protocol):
    """What Settings chose for the Masters of one organisation. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/master_settings_contract.py`."""

    async def get(self) -> MasterSettings:
        """The defaults (no project, Claude) before anything was chosen."""
        ...

    async def save(self, settings: MasterSettings) -> None: ...


@runtime_checkable
class MasterProjects(Protocol):
    """The projects the Master may run in. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/master_projects_contract.py`."""

    async def project(self, project_id: int) -> MasterProject:
        """Raises LookupError for an unknown project."""
        ...


@runtime_checkable
class MasterModels(Protocol):
    """Recipes checked as stage recipes are, against what the workspace offers. Adapters in `adapters/secondary/`,
    shared tests in `adapters/contracts/master_models_contract.py`."""

    async def check_recipe(
        self,
        provider: str,
        model: str | None,
        effort: str | None,
        workspace_id: str | None,
    ) -> tuple[str, str | None, str | None]:
        """The recipe as the work service keeps it (blank model or effort: the agent's default). Raises InvalidRequest
        unless the provider takes that effort and the workspace's offer lists the model (any workspace's when None)."""
        ...

    def label(self, provider: str) -> str:
        """How the work service names a provider (Claude)."""
        ...


@runtime_checkable
class AgentLauncher(Protocol):
    """Starts, stops and prompts the Masters' agent sessions, and tells their state: the `Runs` port binds it
    (`RunsAgentLauncher`). Adapters in `adapters/secondary/`, shared tests in `adapters/contracts/agent_launcher_contract.py`."""

    async def launch(self, launch: MasterLaunch) -> Launched:
        """Starts its agent session in its project's sandbox and gives it its brief, or resumes `launch.resume`. A repeat
        with the same `run_id` gives the same session. Raises StartRefused when the service refuses or fails."""
        ...

    async def stop(self, session_id: str) -> None:
        """Stops its agent session for good: its conversation stays, for a resume. Gone already is fine. Raises
        StartRefused when the service doesn't answer."""
        ...

    async def brief(self, session_id: str, text: str) -> bool:
        """Sends `text` as a prompt. False when the session waits at a request and took nothing. Raises StartRefused when
        the service doesn't take it."""
        ...

    async def seen(self, session_id: str) -> SeenAgent | None:
        """Its state as last reported; None for a session the service doesn't know."""
        ...

    async def close(self, session_id: str) -> bool:
        """Ends its agent session for good, for a Master no longer its person's to run (they left): its agent and its
        sandbox stop, and it never resumes. Whether it closed one still open: a session the agent session service
        stopped when idle is still open (its sandbox stays for a resume), though `seen` reports it ended. Closed or gone
        already is fine (False). Raises StartRefused when the service doesn't answer or refuses."""
        ...


@runtime_checkable
class RequestLog(Protocol):
    """Every request the Masters of one organisation made, kept as the log with which Master asked. Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/request_log_contract.py`."""

    async def add(self, request: MasterRequest) -> MasterRequest:
        """Stores a new request (its `id` is ignored) and gives it back with its id and version. Which Master asked is
        kept as it was added: `save` never changes it."""
        ...

    async def get(self, request_id: int) -> MasterRequest | None: ...

    async def save(self, request: MasterRequest) -> MasterRequest:
        """Saves a request already added, as read at `request.version`: it with its new version. Raises RequestChanged
        when it was saved since; a request never added is not saved (None version stays 0)."""
        ...

    async def pending(self) -> list[MasterRequest]:
        """The requests waiting for an answer, oldest first, whichever Master asked."""
        ...

    async def unfinished(self) -> list[MasterRequest]:
        """The approved requests with no outcome recorded."""
        ...

    async def latest(self, limit: int, outputs: bool = True) -> list[MasterRequest]:
        """The newest requests, newest first. Without `outputs`, each outcome's output is left out, never read
        (`output_omitted` says there was one)."""
        ...

    async def latest_of(
        self, person: str, limit: int, outputs: bool = True
    ) -> list[MasterRequest]:
        """The newest requests of `person`'s Masters (`master.person`: their own and their coordinators'), newest
        first: the `limit` counts theirs alone. `outputs` as for `latest`."""
        ...


@runtime_checkable
class ApiDispatcher(Protocol):
    """The work API, called in-process: a Master's approved write runs as a `work` operation through it. Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/api_dispatcher_contract.py`."""

    async def call(
        self, method: str, path: str, body: Any = None, as_actor: Actor | None = None
    ) -> ApiReply:
        """`path` as checked by `check_route`, `body` JSON or None. The route runs as `as_actor`, the one who approved
        the call, or as the Master itself for its own reads (None)."""
        ...


@runtime_checkable
class MasterBoard(Protocol):
    """Every task of every project, and where git runs for them. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/master_board_contract.py`."""

    async def tasks(self, project: str | None = None) -> list[dict[str, Any]]:
        """The tasks on the board, of one project (by id or name) or all. Raises InvalidRequest for an unknown project."""
        ...

    async def show(self, task_id: int) -> dict[str, Any]:
        """One task, archived or not, with its notes, sessions, branch, base and family branch. Raises InvalidRequest
        for an unknown task."""
        ...

    async def task_place(self, task_id: int) -> Place:
        """Its sandbox. Raises InvalidRequest for an unknown task."""
        ...

    async def project_place(self, project: str) -> Place:
        """The project's checkout, by its id or name."""
        ...


@runtime_checkable
class StageGates(Protocol):
    """Whether a Master's write approves a stage, as the board's own move checks it (`workflow.crosses_a_gate`): such a
    write needs `work:ApproveStage` too (`approvers.APPROVE`). And whether it lands the task: it then needs the right to
    land (`approvers.LAND`), which stands for the approval of the column that lands. The work host binds it to the
    organisation's boards."""

    async def gate(
        self, task_id: int, *, stage: str | None = None, agent: str | None = None
    ) -> str | None:
        """The column a move of the task to `stage`, or a start of its `agent` (which moves it to the agent's column),
        approves: None when it approves none (only the column that lands, for a move that lands the task, counts as
        none), or for no such task, column or agent."""
        ...

    async def approval(self, task_id: int, stage: str | None = None) -> str | None:
        """The column an approval of the task's gate moves it to (`stage`: that one): None when it waits for no
        approval, for more than one with no `stage`, or for no such task."""
        ...

    async def lands(
        self, task_id: int, *, stage: str | None = None, agent: str | None = None
    ) -> str | None:
        """The column a move of the task to `stage`, or a start of its `agent` (which moves it to the agent's column),
        lands it in, in its repository, as the person's own move or start reads it (`host/landing_rules.py`): None when
        it lands nothing, or for no such task, column or agent."""
        ...

    async def create_gate(
        self, project_id: int, stage: str, workflow_id: int | None = None
    ) -> str | None:
        """The column a task made in the project at `stage` approves (made past a gate, as a move there from the
        workflow's first column), in the workflow `workflow_id` names, else the project's (as the create reads it):
        None when it approves none, or for no such project or column."""
        ...


@runtime_checkable
class MasterGit(Protocol):
    """git for the Master, in a task's sandbox or a project's checkout: the sandboxes of the agent sessions bind it
    (`SandboxMasterGit`). Adapters in `adapters/secondary/`, shared tests in `adapters/contracts/master_git_contract.py`."""

    async def run(
        self, place: Place, run: GitRun, *, by: Actor | None = None
    ) -> GitResult:
        """Runs git there. `by`: who approved the write (None: a read, which the Master runs at once). Raises
        GitUnavailable when the sandbox can't run it now, PlaceRefused when there is no such sandbox or checkout, or
        when it is not the Master's person's. An adapter passes each pair of `run.config` as `-c name=value` before the subcommand
        (`git -c log.diffMerges=separate log ...`), never after it: the safety of a read (`READ_CONFIG`) depends on it,
        and the shared contract can't check it without a real git.

        A read (`run.read`) runs only in a git work tree: elsewhere, `git diff a b` compares two files wherever they
        are. Refuse it with PlaceRefused when the place is not one. A read runs no program that the repository
        configures: no clean, smudge or process filter, and no file system monitor."""
        ...


@runtime_checkable
class MasterCoordinators(Protocol):
    """Coordinators as a Master reaches them: one person's coordinators alone, the Master's person's. Each one's state
    and chat, and its instructions, which need no approval: a coordinator only acts within its own limits. A coordinator
    is named as `master_coordinator_send` takes it: a workspace's or project's name, `workspace/project`,
    `workspace:<id|name>`, `project:<id|name>` or `organisation`. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/master_coordinators_contract.py`."""

    async def overview(self, person: str) -> list[dict[str, Any]]:
        """Every coordinator of the person: its name, whether it is on, live or starting, its counts, and its own Master
        while one runs (`master`, `{request_id, live, starting}`, else None)."""
        ...

    async def log(
        self, target: str, before: int | None, limit: int, person: str
    ) -> dict[str, Any]:
        """The person's coordinator's chat: `{coordinator, entries, more}`, entries oldest first. Raises
        InvalidRequest."""
        ...

    async def send(self, target: str, text: str, by: MasterSession) -> dict[str, Any]:
        """Wakes `by`'s person's coordinator with `text`, which its chat shows as the Master's: `{coordinator, entry}`.
        `by`, the Master that sends it: from a coordinator's Master to its own coordinator, it reads as from "your
        Master (request N)"; to another, as from the Master of its coordinator; a person's own, as "the Master". Raises
        InvalidRequest, or MasterError when it is off or can't start."""
        ...
