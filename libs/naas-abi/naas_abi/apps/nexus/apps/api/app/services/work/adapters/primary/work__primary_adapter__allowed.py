"""What the caller may do: the ``allowed`` of a read of ``/api/work``.

A read of a project, a task, a workflow or a schedule gives, with each one, the ``work:`` actions
the caller may perform on it (the bare action names: ``UpdateProject``,
``MoveTask``...). The web pages hide the write actions that are not in it. The
service still decides each write: ``allowed`` only says what to show.

The decisions are IAM's ``filter``, as the caller (the context the routes' calls of
the service run in), on the names the service checks (``WorkService``): a project is
its container (``.../nexus:workspace/W/work:project/P``), a task and a schedule are in
their project's container, a workflow in its workspace's. A new task or project is the name the
service checks its create on (``-`` for the id). One ``filter`` for each action of a
read, whatever the number of items: a board of many tasks asks each action once.

The board gives them by project (``for_project_tasks``: the task actions on each
project's new task name, as roles give them), not for each task: a decision costs some
tens of microseconds, and a board of a thousand tasks would ask eleven thousand. A grant
or a refusal on one task alone shows in that task's own read (``for_tasks``).

A workspace that caps ``service:work`` at ``read`` (Access › Services) allows no write
action here either: IAM's ``filter`` applies the cap as its ``authorize`` does.

``StartRun`` shows only when the caller may also start an agent session under the
task's project (``agent_session:StartSession``): ``WorkService.start_run`` checks both.

``LandTask`` shows only when the caller holds the whole right to land there, as
``WorkService`` checks it: ``work:LandTask`` and the right to merge into the project's
repository (``source_control:Merge``, on its next pull request), or ``ApproveStage`` in a
project with no repository. A page needs no other rule: a move or an approval that lands
the task needs ``LandTask``, any other one over a gate needs ``ApproveStage``. A refusal
on one pull request alone shows when the service refuses the write.

The cost of a read: one ``filter`` for each action, and one lookup of each project's
container (``iam.container``) the read names, kept for that read only. A list of 300
projects makes 300 lookups, on each read of the list (each connect of the live board
reads it again).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi_core.engine.call_context import CallContext, call_subject, use_call_context
from naas_abi_core.services.iam.guard import NEW_ID, ServiceGuard
from naas_abi_core.services.iam.names import container_name, resource_name
from naas_abi_core.services.source_control.iam_catalog import CATALOG as SOURCE_CONTROL
from naas_abi_core.services.source_control.SourceControlService import repo_key
from naas_abi_core.services.work.iam_catalog import PROJECT, SCHEDULE, SERVICE, TASK, WORKFLOW

# The actions on a project, on its container.
PROJECT_ACTIONS: tuple[str, ...] = ("GetProject", "UpdateProject", "DeleteProject")
# The actions on a project's new task (``<project>/work:task/-``): may the caller make one there.
PROJECT_NEW_TASK_ACTIONS: tuple[str, ...] = ("CreateTask",)
# The actions on a project's new schedule (``<project>/work:schedule/-``).
PROJECT_NEW_SCHEDULE_ACTIONS: tuple[str, ...] = ("CreateSchedule",)
# The actions on a schedule: read it, change it (edit, pause, resume, run now, files, hand
# over), delete it.
SCHEDULE_ACTIONS: tuple[str, ...] = ("GetSchedule", "UpdateSchedule", "DeleteSchedule")
# The actions on a task: the task panel's and the board's.
TASK_ACTIONS: tuple[str, ...] = (
    "GetTask",
    "UpdateTask",
    "MoveTask",
    "ArchiveTask",
    "AddNote",
    "AddFile",
    "LinkTasks",
    "StartRun",
    "StopRun",
    "DeleteTask",
    "ApproveStage",
    "LandTask",
    "TakeOverWork",
)
# The actions on a workflow.
WORKFLOW_ACTIONS: tuple[str, ...] = ("GetWorkflow", "UpdateWorkflow", "DeleteWorkflow")
# A run starts an agent session: the caller must also start one under the task's project.
AGENT_SESSION = "agent_session"
SESSION_START_ACTIONS: tuple[str, ...] = ("StartSession",)
START_RUN = "StartRun"
# A landing merges: the caller must also hold the right to merge into the repository.
MERGE_ACTIONS: tuple[str, ...] = ("Merge",)
LAND, APPROVE = "LandTask", "ApproveStage"
# Each project's repository, by project id; none for a project that names none.
Repositories = Mapping[int, str | None]
# The actions on the workspace's new project and new workflow.
NEW_PROJECT_ACTIONS: tuple[str, ...] = ("CreateProject",)
NEW_WORKFLOW_ACTIONS: tuple[str, ...] = ("CreateWorkflow",)


@dataclass(frozen=True)
class Ask:
    """Which of ``actions`` (of ``service``) the caller may perform on ``name``."""

    actions: tuple[str, ...]
    name: str
    service: str = SERVICE


def _iam() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime  # noqa: PLC0415

    return runtime.iam()


def decide(asks: Sequence[Ask]) -> list[list[str]]:
    """For each ask, the actions allowed on its name, in the order it names them. One
    ``iam.filter`` for each action, in the current call context."""
    names_of: dict[str, list[str]] = {}
    for ask in asks:
        for action in ask.actions:
            names_of.setdefault(f"{ask.service}:{action}", []).append(ask.name)
    iam = _iam()
    allowed: dict[str, set[str]] = {}
    for action, names in names_of.items():
        unique = list(dict.fromkeys(names))
        allowed[action] = set(iam.filter(action, unique).allowed)
    return [[a for a in ask.actions if ask.name in allowed[f"{ask.service}:{a}"]] for ask in asks]


def _task_actions(task: list[str], session: list[str], merge: list[str]) -> list[str]:
    """A task's actions, without ``StartRun`` when the caller may not start its session, and
    without ``LandTask`` when they may not merge (``merge``: what they may do there)."""
    held = set(task)
    if not session:
        held.discard(START_RUN)
    if not merge:
        held.discard(LAND)
    return [a for a in task if a in held]


class Names:
    """The service's names in one workspace, looked up once (in the call's thread).
    ``repositories``: where each project's tasks land."""

    def __init__(self, workspace: str, repositories: Repositories | None = None) -> None:
        self.workspace = workspace
        self._repositories = repositories or {}
        self._projects: dict[int, str] = {}

    def project(self, project_id: int) -> str:
        """The project's container: the one IAM registered, else the one it gets in the
        workspace (as ``WorkService._project_name``)."""
        found = self._projects.get(project_id)
        if found is None:
            registered = _iam().container(SERVICE, PROJECT, str(project_id))
            found = registered or container_name(
                SERVICE, PROJECT, str(project_id), parent=self.workspace
            )
            self._projects[project_id] = found
        return found

    def task(self, project_id: int, task_id: int | None) -> str:
        item = NEW_ID if task_id is None else str(task_id)
        return resource_name(SERVICE, TASK, item, container=self.project(project_id))

    def schedule(self, project_id: int, schedule_id: int | None) -> str:
        item = NEW_ID if schedule_id is None else str(schedule_id)
        return resource_name(SERVICE, SCHEDULE, item, container=self.project(project_id))

    def workflow(self, workflow_id: int | None) -> str:
        item = NEW_ID if workflow_id is None else str(workflow_id)
        return resource_name(SERVICE, WORKFLOW, item, container=self.workspace)

    def new_project(self) -> str:
        return container_name(SERVICE, PROJECT, NEW_ID, parent=self.workspace)

    def new_session(self, project_id: int) -> str:
        """The caller's new agent session under the project (as ``WorkService``'s
        ``_require_session_start``)."""
        return resource_name(
            AGENT_SESSION,
            "session",
            [call_subject() or "anonymous", NEW_ID],
            kind="path",
            container=self.project(project_id),
        )

    def merge_ask(self, project_id: int, task_id: int | None) -> Ask:
        """What a landing in the project needs beside ``LandTask``: a merge into its repository
        (on its next pull request), else ``ApproveStage`` (no repository, or no
        ``source_control`` here: nothing lands, so nothing is merged)."""
        repository = self._repositories.get(project_id)
        if not repository or _iam().catalogs.get(SOURCE_CONTROL.service) is None:
            return Ask((APPROVE,), self.task(project_id, task_id))
        name = ServiceGuard(SOURCE_CONTROL, _iam).name("proposal", [repo_key(repository), NEW_ID])
        return Ask(MERGE_ACTIONS, name, SOURCE_CONTROL.service)

    def task_asks(self, project_id: int, task_id: int | None) -> list[Ask]:
        """A task's actions, then the session start its ``StartRun`` needs, then what its
        ``LandTask`` needs (``_task_actions``)."""
        return [
            Ask(TASK_ACTIONS, self.task(project_id, task_id)),
            Ask(SESSION_START_ACTIONS, self.new_session(project_id), AGENT_SESSION),
            self.merge_ask(project_id, task_id),
        ]


async def _run(
    user: Any, workspace_id: str, build: Any, repositories: Repositories | None = None
) -> list[list[str]] | None:
    """``build(names)`` gives the asks; their decisions, as the caller, in a worker
    thread. None when IAM does not know the workspace."""
    workspace = await authz.AUTHZ.container_of(workspace_id)
    if workspace is None:
        return None
    context: CallContext = authz.AUTHZ.context(user)

    def run() -> list[list[str]]:
        with use_call_context(context):
            return decide(build(Names(workspace, repositories)))

    return await run_in_threadpool(run)


async def for_projects(
    user: Any, workspace_id: str, project_ids: Iterable[int]
) -> dict[int, list[str]]:
    """Each project's allowed actions: its own, then ``CreateTask`` and ``CreateSchedule``
    in it."""
    ids = list(dict.fromkeys(project_ids))
    if not ids:
        return {}

    def build(names: Names) -> list[Ask]:
        asks: list[Ask] = []
        for pid in ids:
            asks.append(Ask(PROJECT_ACTIONS, names.project(pid)))
            asks.append(Ask(PROJECT_NEW_TASK_ACTIONS, names.task(pid, None)))
            asks.append(Ask(PROJECT_NEW_SCHEDULE_ACTIONS, names.schedule(pid, None)))
        return asks

    found = await _run(user, workspace_id, build)
    if found is None:
        return {pid: [] for pid in ids}
    return {pid: found[3 * i] + found[3 * i + 1] + found[3 * i + 2] for i, pid in enumerate(ids)}


async def for_tasks(
    user: Any,
    workspace_id: str,
    tasks: Iterable[tuple[int, int]],
    repositories: Repositories,
) -> dict[int, list[str]]:
    """Each task's allowed actions; ``tasks`` are ``(project id, task id)`` pairs."""
    pairs = list(dict.fromkeys(tasks))
    if not pairs:
        return {}

    def build(names: Names) -> list[Ask]:
        return [ask for pid, tid in pairs for ask in names.task_asks(pid, tid)]

    found = await _run(user, workspace_id, build, repositories)
    if found is None:
        return {tid: [] for _, tid in pairs}
    return {tid: _task_actions(*found[3 * i : 3 * i + 3]) for i, (_, tid) in enumerate(pairs)}


async def for_project_tasks(
    user: Any, workspace_id: str, project_ids: Iterable[int], repositories: Repositories
) -> dict[int, list[str]]:
    """By project, the task actions the caller holds on its tasks (on its new task's
    name: what its roles give on every task of it)."""
    ids = list(dict.fromkeys(project_ids))
    if not ids:
        return {}

    def build(names: Names) -> list[Ask]:
        return [ask for pid in ids for ask in names.task_asks(pid, None)]

    found = await _run(user, workspace_id, build, repositories)
    if found is None:
        return {pid: [] for pid in ids}
    return {pid: _task_actions(*found[3 * i : 3 * i + 3]) for i, pid in enumerate(ids)}


async def for_schedules(
    user: Any, workspace_id: str, schedules: Iterable[tuple[int, int]]
) -> dict[int, list[str]]:
    """Each schedule's allowed actions; ``schedules`` are ``(project id, schedule id)``
    pairs."""
    pairs = list(dict.fromkeys(schedules))
    if not pairs:
        return {}

    def build(names: Names) -> list[Ask]:
        return [Ask(SCHEDULE_ACTIONS, names.schedule(pid, sid)) for pid, sid in pairs]

    found = await _run(user, workspace_id, build)
    if found is None:
        return {sid: [] for _, sid in pairs}
    return {sid: found[i] for i, (_, sid) in enumerate(pairs)}


async def for_workflows(
    user: Any, workspace_id: str, workflow_ids: Iterable[int]
) -> dict[int, list[str]]:
    """Each workflow's allowed actions."""
    ids = list(dict.fromkeys(workflow_ids))
    if not ids:
        return {}

    def build(names: Names) -> list[Ask]:
        return [Ask(WORKFLOW_ACTIONS, names.workflow(wid)) for wid in ids]

    found = await _run(user, workspace_id, build)
    if found is None:
        return {wid: [] for wid in ids}
    return {wid: found[i] for i, wid in enumerate(ids)}


async def for_new_project(user: Any, workspace_id: str) -> list[str]:
    """``CreateProject``, when the caller may make a project in the workspace."""
    found = await _run(
        user, workspace_id, lambda names: [Ask(NEW_PROJECT_ACTIONS, names.new_project())]
    )
    return found[0] if found else []


async def for_new_workflow(user: Any, workspace_id: str) -> list[str]:
    """``CreateWorkflow``, when the caller may make a workflow in the workspace."""
    found = await _run(
        user, workspace_id, lambda names: [Ask(NEW_WORKFLOW_ACTIONS, names.workflow(None))]
    )
    return found[0] if found else []
