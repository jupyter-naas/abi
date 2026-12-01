"""Ports of runs: the stored runs, briefs, project recipes, landings and pull request records; the agent sessions the
stage engine starts (`Runs`); and what runs read of the board, the projects, the secrets and the workspace's offer.
Adapters in `adapters/`, shared tests in `adapters/contracts/`. The ports of landing come with it."""

from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import Protocol

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.runs.domain.models import (
    Brief,
    FileInfo,
    NoteInfo,
    OfferedModel,
    ProjectInfo,
    PullRequestRecord,
    Run,
    SecretInfo,
    SessionStart,
    SessionStarted,
    SessionState,
    StageAgent,
    StageOverride,
    StageRecipe,
    TaskInfo,
    TaskLanding,
    Workflow,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

# Called by the board while a task moves, after the move's events and before its card: with the task's card version as
# it was read and the move's op id. The stage engine writes the run that starts with the move there.
InFlight = Callable[[int, str], Awaitable[None]]


class Runs(Protocol):
    """The agent sessions of runs: the stage engine starts, prompts, resumes, cancels and stops an agent session here.
    The `agent_session` service's client binds it; `InMemoryRuns` is for tests. Shared tests in
    `adapters/contracts/runs_contract.py`."""

    async def start(self, spec: SessionStart) -> SessionStarted:
        """Starts an agent session for the run, in its task's sandbox, and gives it its brief as its first prompt. A
        repeat with the same `run_id` gives the same session. Raises SessionFailed."""
        ...

    async def resume(self, session_id: str, prompt: str) -> SessionStarted:
        """Starts the ended session's agent again with its conversation, then prompts it with `prompt` (none when
        empty). Raises SessionFailed."""
        ...

    async def prompt(self, session_id: str, text: str) -> None:
        """Sends one prompt to a live session. Raises SessionBlocked while it waits for an answer to a request,
        SessionFailed when it can't take it."""
        ...

    async def cancel(self, session_id: str) -> None:
        """Ends the turn in progress; the session stays open. Raises SessionFailed."""
        ...

    async def stop(self, session_id: str) -> None:
        """Stops the session's agent for good: its history stays. Stopping a session that ended does nothing. Raises
        SessionFailed."""
        ...

    async def state(self, session_id: str) -> SessionState | None:
        """The session's state as last reported; None for a session it doesn't know."""
        ...


class RunRepository(Protocol):
    """The runs of tasks, read by task or by project: never every run of the platform."""

    async def save(self, run: Run) -> Run:
        """Writes the run as read at `run.version` (0: a new run, create-only) and returns it with its new version.
        Raises RunChanged when it was saved since, or exists already for a new one."""
        ...

    async def get(self, run_id: str) -> Run | None: ...

    async def delete(self, run_id: str) -> None:
        """Deleting a run that is gone does nothing."""
        ...

    async def of_task(self, task_id: int) -> list[Run]:
        """Newest first."""
        ...

    async def of_tasks(self, task_ids: Iterable[int]) -> list[Run]:
        """The runs of each of these tasks, newest first, in one read."""
        ...

    async def of_project(self, project_id: int) -> list[Run]:
        """The runs of the project's tasks, newest first."""
        ...

    async def live_of_project(self, project_id: int) -> list[Run]:
        """The project's runs that are live: starting, running, or stopped at a request (`NEEDS_YOU`)."""
        ...


class LandingRepository(Protocol):
    async def save(self, landing: TaskLanding) -> None:
        """Inserts or replaces the task's landing: a task keeps its latest one."""
        ...

    async def get(self, task_id: int) -> TaskLanding | None: ...

    async def all(self) -> list[TaskLanding]: ...

    async def delete(self, task_id: int) -> None: ...


class PullRequestRepository(Protocol):
    """A task's pull request record."""

    async def save(self, record: PullRequestRecord) -> None:
        """Replaces the task's record."""
        ...

    async def get(self, task_id: int) -> PullRequestRecord | None: ...

    async def all(self) -> list[PullRequestRecord]: ...

    async def open_pulls(self) -> list[PullRequestRecord]:
        """The records whose pull request is open: what the refresh reads."""
        ...

    async def delete(self, task_id: int) -> None: ...


class RecipeRepository(Protocol):
    """What each project runs instead of its workflow agents' recipes: one document per project, written by CAS."""

    async def overrides(self, project_id: int) -> dict[str, StageOverride]:
        """The project's overrides, by agent id."""
        ...

    async def save_override(
        self, project_id: int, agent: str, override: StageOverride
    ) -> None:
        """Inherit forgets the project's override for that agent. Two saves at once both keep their change."""
        ...


class BriefRepository(Protocol):
    """One brief per agent session of a task: saving replaces that session's previous one. Read by task or by
    project."""

    async def save(self, brief: Brief) -> Brief:
        """Writes the brief as read at `brief.version` (0: whatever is stored) and returns it with its new version.
        Raises RunChanged when it was saved since."""
        ...

    async def of_task(self, task_id: int) -> list[Brief]:
        """Oldest first."""
        ...

    async def waiting(self, project_id: int) -> list[Brief]:
        """The project's briefs waiting for their agent's turn to end, oldest first."""
        ...

    async def sending(self, project_id: int) -> list[Brief]:
        """The project's briefs being sent, oldest first: the ones a stopped process left, which fail at start."""
        ...


class TaskSource(Protocol):
    """The tasks runs are for (the board, through an adapter)."""

    async def task(self, task_id: int) -> TaskInfo:
        """Any task, archived or not, with its effective family target and base. Raises LookupError."""
        ...

    async def project_ids(self) -> list[int]:
        """The projects of the board, for what is read project by project (`adopt`)."""
        ...

    async def tasks_in(self, project_id: int) -> list[TaskInfo]:
        """The project's tasks on the board, archived ones aside."""
        ...

    async def begin(
        self,
        task_id: int,
        waiting: str,
        column: str,
        by: Actor | None = None,
        in_flight: InFlight | None = None,
    ) -> datetime:
        """Moves a task waiting for you in `waiting` (Ready) into `column`, as a manual start of one of its agents:
        when it entered it. `in_flight` writes the run that starts with the move, by the stage-change protocol. Raises
        ValueError when the task left `waiting`."""
        ...

    async def take_over(self, task_id: int) -> None:
        """You started or resumed one of a held task's agents: the counts that held it reset."""
        ...

    async def link_agent(
        self,
        task_id: int,
        session_id: str,
        stage: str | None = None,
        since: datetime | None = None,
        agent: str | None = None,
    ) -> None:
        """Links an agent session to the task, for `stage`, asked for at `since`, as the workflow's agent `agent`.
        Raises LookupError for a task deleted or archived, ValueError for a session linked to another task."""
        ...

    async def unlink_agent(self, task_id: int, session_id: str) -> None: ...

    async def notes(self, task_id: int) -> list[NoteInfo]: ...

    async def files(self, task_id: int) -> list[FileInfo]: ...

    async def add_note(self, task_id: int, body: str) -> None:
        """A note signed by the work service."""
        ...

    async def record_base(
        self,
        task_id: int,
        base: str | None,
        family_base: str | None = None,
        made_from: str | None = None,
        base_remote: str | None = None,
        family_base_remote: str | None = None,
    ) -> None:
        """The task lands where its work was cut from: its branch can't change any more. Raises ValueError when that
        is not the branch its family lands on, LookupError for a task gone."""
        ...

    async def fix_family_branch(self, task_id: int) -> str | None:
        """A subtask's family branch, named once its first build starts: None for a family without one."""
        ...


class WorkflowSource(Protocol):
    """The workflows tasks follow, as runs read them: the workflows domain's, through an adapter. Shared tests in
    `adapters/contracts/workflow_source_contract.py`."""

    async def workflow(self, workflow_id: int) -> Workflow:
        """Raises LookupError for an unknown workflow."""
        ...


class ProjectSource(Protocol):
    async def project(self, project_id: int) -> ProjectInfo: ...


class RecipeSource(Protocol):
    async def recipe_for(
        self, project_id: int, agent: StageAgent, choice: AgentPreset | None = None
    ) -> StageRecipe:
        """What `agent` runs on the project's tasks: its recipe, the project's own for it, then the task's `choice`."""
        ...


class SecretSource(Protocol):
    """The secrets the agents of a project may use, by name: never their values."""

    async def secrets(self, project_id: int) -> list[SecretInfo]: ...


class OfferedModels(Protocol):
    """The models the workspace's offer gives its agents. The offer readers bind it; `InMemoryOfferedModels` is for
    tests."""

    async def models(
        self, workspace_id: str | None, provider: str
    ) -> tuple[OfferedModel, ...] | None:
        """The provider's models offered in the workspace; None when the offer doesn't list them (any model goes)."""
        ...
