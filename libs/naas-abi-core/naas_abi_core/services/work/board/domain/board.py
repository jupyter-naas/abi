import asyncio
import dataclasses
import hashlib
import logging
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, TypeAlias
from urllib.parse import urlsplit

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.files import (
    Placement,
    check_room,
    clean_content_type,
    clean_name,
    place,
    unique_name,
)
from naas_abi_core.services.work.board.domain.models import (
    BY_WORK,
    MAX_ARCHIVE_DAYS,
    MAX_DESCRIPTION,
    MAX_TITLE,
    WORK,
    YOU,
    AddedSubtask,
    AddedTask,
    AgentChoice,
    AgentLink,
    AgentStay,
    Archived,
    Attached,
    Ballot,
    Doer,
    Edge,
    EventKind,
    FileUpload,
    InvalidTask,
    LineComment,
    NewTaskPlan,
    NoteKind,
    ProposedTask,
    Retarget,
    Retargeted,
    Reviewed,
    Round,
    StagedFile,
    StaleEdit,
    SubtaskDraft,
    Taken,
    Task,
    TaskArchived,
    TaskChanged,
    TaskEvent,
    TaskExists,
    TaskFile,
    TaskFileNotFound,
    TaskNote,
    TaskNotFound,
    UnknownProject,
    Upload,
    Workflow,
    WorkflowSettings,
    by_hand,
)
from naas_abi_core.services.work.board.domain.refusals import DISCARDING
from naas_abi_core.services.work.board.domain.retarget import (
    moved_note,
    refused_meanwhile,
)
from naas_abi_core.services.work.board.domain.subtasks import (
    MAX_SUBTASKS,
    Archiving,
    adding,
    archiving,
    check_after,
    check_parallel,
    loop,
    not_a_parent,
)
from naas_abi_core.services.work.board.domain.workflow import (
    agent_edge,
    agent_may_choose,
    agent_of,
    approved,
    approving_edge,
    build_column,
    check_agent_writes,
    check_column,
    check_note,
    coordinator_column,
    family_signer,
    has_agent,
    hold_reason,
    lands_agent,
    onward,
    split_columns,
    starts,
    stays_held,
    taken,
    tally,
    voters,
    workflow_fixed,
)
from naas_abi_core.services.work.board.ports import (
    ArchiveRules,
    BoardSettings,
    ColumnSessions,
    ProjectDirectory,
    Retargets,
    TargetRules,
    TaskEventRepository,
    TaskFileRepository,
    TaskNoteRepository,
    TaskProposals,
    TaskRepository,
    WorkflowSource,
)
from naas_abi_core.services.work.branches import (
    branch_name,
    new_branch_name,
    new_branch_refusal,
    target_refusal,
)
from naas_abi_core.services.work.store.ops import (
    is_real,
    kept_stage_ops,
    new_op_id,
    stage_op,
    stage_op_parts,
)

log = logging.getLogger(__name__)

# The most tasks an agent's `work task new` makes from one task.
MAX_AGENT_TASKS = 10
MAX_LINKS = 20
MAX_NOTE = 20_000
GAP = 1024.0
MIN_GAP = 1e-6
# What a move writes between its events and its task's card, by the stage-change protocol: the run that starts with it.
# Called with the card version as read and the move's op id.
InFlight: TypeAlias = Callable[[int, str], Awaitable[None]]
# What an agent's move asks just before the task enters a column (the task, its workflow, the column): it raises to
# refuse the move, which then changed nothing.
Entering: TypeAlias = Callable[[Task, Workflow, str], Awaitable[None]]
# The fields whose edits carry the version they started from.
TEXT_FIELDS = ("title", "description")


def _title(value: str) -> str:
    """One line: agents and coordinators read it inside their own text, where a line of it would look like one more line
    of what the person or the work service says."""
    title = " ".join(part for line in value.splitlines() if (part := line.strip()))
    if not title or len(title) > MAX_TITLE:
        raise InvalidTask(f"A title needs 1 to {MAX_TITLE} characters.")
    return title


def _description(value: str) -> str:
    if len(value) > MAX_DESCRIPTION:
        raise InvalidTask(
            f"The description is limited to {MAX_DESCRIPTION} characters."
        )
    return value


def _summary(value: str) -> str:
    """A summary as you write it: "" clears it."""
    summary = value.strip()
    if len(summary) > MAX_DESCRIPTION:
        raise InvalidTask(f"The summary is limited to {MAX_DESCRIPTION:,} characters.")
    return summary


def _agent_summary(value: str) -> str:
    """A summary as an agent writes it: it can't clear it."""
    summary = value.strip()
    if not summary or len(summary) > MAX_DESCRIPTION:
        raise InvalidTask(f"A summary needs 1 to {MAX_DESCRIPTION:,} characters.")
    return summary


def _note(value: str, comments: Sequence[LineComment] = ()) -> str:
    """A note's text: 1 to MAX_NOTE characters, or none when it holds comments."""
    body = value.strip()
    if len(body) > MAX_NOTE or not (body or comments):
        raise InvalidTask(f"A note needs 1 to {MAX_NOTE} characters.")
    return body


def _target(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    if refusal := target_refusal(branch := value.strip()):
        raise InvalidTask(refusal)
    return branch


def _new_branch(value: str | None) -> str | None:
    """The name of a new branch a task makes to land on; None to name it after the task."""
    if value is None or not value.strip():
        return None
    if refusal := new_branch_refusal(branch := value.strip()):
        raise InvalidTask(refusal)
    return branch


def _branch_choice(
    target: str | None, new_branch: bool, new_from: str | None
) -> tuple[str | None, str | None]:
    """The target and the branch to make it from, checked: a From means something only for a new branch."""
    if new_branch:
        return _new_branch(target), _target(new_from)
    return _target(target), None


def _place(task: Task, workflow: Workflow) -> tuple[float, float]:
    """Where a task sits in its column. A final column (Done) lists the newest arrival first, and you can't reorder it
    . A task with no record of entering its stage counts from its last change. The other columns keep the
     order you gave them."""
    if _final(workflow, task.stage):
        return -(task.stage_since or task.updated_at).timestamp(), -task.id
    return task.rank, task.id


def _final(workflow: Workflow, stage: str) -> bool:
    return (column := workflow.column(stage)) is not None and column.final


def _check_one_level(task: Task) -> None:
    if task.parent_id is not None:
        raise InvalidTask(not_a_parent(task))


def _untouched(subtask: Task, workflow: Workflow) -> bool:
    """In the first column of its workflow (Ready) since it was added, with no agent on it."""
    return (
        subtask.stage == workflow.first
        and subtask.stage_since == subtask.created_at
        and subtask.in_progress_since is None
        and not subtask.agents
    )


def _agent_named(workflow: Workflow, name: str) -> str:
    """The agent a choice is for, named by its id or its column (`Workflow.named`). Raises InvalidTask."""
    if (agent := workflow.named(name)) is None:
        raise InvalidTask(f"Only agent columns have a choice, not {name!r}.")
    return agent.id


def _signer(task: Task, agent: AgentLink, workflow: Workflow, doing: str) -> str:
    """Who signs what the agent hands over: its id in the workflow it acts as (see `agent_of`), never `you`. A
    workflow saved before agent ids were kept from `you` would make its summary and files pass for mine."""
    by = agent_of(task, agent, workflow)
    if by == YOU:
        raise InvalidTask(
            f"This agent's id in {workflow.name} is {YOU}, which signs my own changes: give it another id in its "
            f"workflow to {doing}."
        )
    return by


def _actor(workflow: Workflow, task: Task, by: AgentLink | None) -> str:
    """Who adds a subtask, for the note it leaves: "You", or the agent by its column, "Review agent", "QA agent"; the
    builder is "Builder agent"."""
    if by is None:
        return "You"
    return _agent_label(workflow, agent_of(task, by, workflow))


def _agent_label(workflow: Workflow, who: str) -> str:
    """An agent of the workflow by its column: "Review agent"; the builder is "Builder agent"."""
    for column in workflow.columns:
        for agent in column.agents:
            if agent.id == who:
                return "Builder agent" if agent.builds else f"{column.label} agent"
    return who if who == "agent" else f"{who} agent"  # "agent": the column has none


def _added_note(
    who: str, subtask: Task, parent: Task, workflow: Workflow, family: str | None
) -> str:
    """The note on a task that went back for a subtask: who added it, and what the task does meanwhile."""
    then = (
        "gets its final review again"
        if workflow.final_review is not None
        else "goes on"
    )
    note = (
        f'{who} added #{subtask.id} "{subtask.title}": #{parent.id} waits in {workflow.label(parent.stage)} for it to '
        f"land, then {then}."
    )
    return f"{note} Its branch {family} is now its family branch." if family else note


NOT_LANDED = "Its work hasn't landed: archive it yourself once you have looked at it."
ONLY_COPY = "Its sandbox and files hold the only copy of its work: archive it yourself."


def _ids(ids: Sequence[int]) -> str:
    """Task numbers with a `#` each, separated by commas, or 'first to last' for three or more in a row."""
    if len(ids) >= 3 and ids[-1] - ids[0] == len(ids) - 1:
        return f"#{ids[0]} to #{ids[-1]}"
    return ", ".join(f"#{id}" for id in ids)


def _replaced_note(
    who: str,
    kept: Sequence[tuple[Task, str]],
    removed: Sequence[Task],
    added: Sequence[Task],
    cut: Mapping[int, Sequence[int]],
) -> str:
    """The note on a task whose plan a split replaced: who, what was kept (with its stage), removed and added,
    and the links a kept subtask lost with a removed one."""
    parts = []
    if kept:
        parts.append("kept " + ", ".join(f"#{t.id} ({stage})" for t, stage in kept))
    if removed:
        parts.append("removed " + _ids([t.id for t in removed]))
    parts.append("added " + _ids([t.id for t in added]))
    note = f"{who} replaced the plan: " + "; ".join(parts) + "."
    for task_id, gone in cut.items():
        note += f" #{task_id} no longer comes after {_ids(list(gone))}."
    return note


def _links(values: Iterable[str]) -> tuple[str, ...]:
    links = tuple(value.strip() for value in values)
    if len(links) > MAX_LINKS:
        raise InvalidTask(f"A task can have at most {MAX_LINKS} links.")
    for link in links:
        parts = urlsplit(link)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise InvalidTask(f"Links must be http(s) URLs: {link!r}")
    return links


def _unknown_workflow(workflow_id: int) -> str:
    return f"There is no workflow {workflow_id}: Settings → Workflows lists them."


ChoiceValidator: TypeAlias = Callable[[Task, str, AgentChoice], Awaitable[AgentChoice]]
# Attempts of a stage change whose task was saved by another change in between (a rank, a title, an agent key): each one
# reads the task again and keeps the same op and target. A change with history in between wins, and is never retried.
MAX_STAGE_ATTEMPTS = 5
# How long an event of a change may stay in flight before the sweep takes it for an orphan: longer than a statement.
EVENT_LEASE = timedelta(seconds=60)


async def _any_choice(task: Task, stage: str, choice: AgentChoice) -> AgentChoice:
    return choice


FIND_ONE_BY_ONE = 12  # `TaskBoard.find` reads more tasks than this in one read of the board's projects


class TaskBoard:
    """Tasks moving through the columns of their workflow, ordered within each column, with the notes written on them.
    Each task follows the workflow it was created on, whose rules say where its agents may move it.

    It is the board of one workspace: it reads its projects' tasks, project by project. Finished tasks leave the board
    once archived, by you or by the work service after a delay. An archived task stays in its final column, off the
    board, and can't change until you unarchive it.

    Changes to tasks happen one at a time in a process: each reads a task, then writes it back. Across processes, the
    store refuses a save of a task changed since it was read (`TaskChanged`), so nothing is lost: a stage change reads
    the task again and tries again with the same op; any other change is refused, and its caller reads it again."""

    def __init__(
        self,
        tasks: TaskRepository,
        notes: TaskNoteRepository,
        projects: ProjectDirectory,
        archive_rules: ArchiveRules,
        settings: BoardSettings,
        workflows: WorkflowSource,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        validate_choice: ChoiceValidator | None = None,
        target_rules: TargetRules | None = None,
        files: TaskFileRepository | None = None,
        sessions: ColumnSessions | None = None,
        retargets: Retargets | None = None,
        events: TaskEventRepository | None = None,
    ) -> None:
        """`archive_rules` say what landings allow to archive. `workflows` are the ones tasks follow. `validate_choice`
        checks an agent choice for a task's column (the runs domain knows which ones an agent accepts), and
        returns it as it should be saved. `target_rules` say whether a build holds a task's branch (none does without
        them). Without `files`, tasks have no files and take none. `sessions` say which agents of a task's column
        the work service started during its stay, whose votes a forward move waits for: without them, the first vote moves it.
        `retargets` move a started task's work onto another branch: without them, its branch is fixed once
        its build starts cutting its checkout. `events` keep each task's history: without them, tasks have none,
        and no edit is ever stale."""
        self._events = events
        self._sessions = sessions
        self._retargets = retargets
        self._proposals: TaskProposals | None = (
            None  # where agents' new tasks go once coordinators exist
        )
        self._retargeting: set[int] = (
            set()
        )  # tasks whose change of branch is being checked now
        self._tasks = tasks
        self._notes = notes
        self._files = files
        self._projects = projects
        self._target_rules = target_rules
        self._clock = clock
        self._workflows = workflows
        self._orphans: set[int] = (
            set()
        )  # tasks whose workflow is gone, logged once each
        self._validate_choice = validate_choice or _any_choice
        self._rules = archive_rules
        self._settings = settings
        self._lock = asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []
        self._move_listeners: list[Callable[[Task, Task], None]] = []
        self._note_listeners: list[Callable[[Task, TaskNote], None]] = []
        self._link_listeners: list[Callable[[Task, AgentLink], None]] = []
        self._unlink_listeners: list[Callable[[Task, AgentLink], None]] = []
        self._create_listeners: list[Callable[[Task], None]] = []
        self._delete_listeners: list[Callable[[Task], None]] = []
        self._archive_listeners: list[Callable[[Task], None]] = []
        self._unarchive_listeners: list[Callable[[Task], None]] = []
        self._family_listeners: list[Callable[[int], None]] = []
        self._halt_listeners: list[Callable[[Task], None]] = []
        self._landing_listeners: list[Callable[[Task], None]] = []
        self._target_listeners: list[Callable[[Task], None]] = []
        self._base_listeners: list[Callable[[Task], None]] = []
        self._workflow_listeners: list[Callable[[Task, Task], None]] = []
        self._owner_listeners: list[Callable[[Task, str | None], None]] = []
        self._landing_head: Callable[[int], Awaitable[str | None]] | None = None
        self._leaving_listeners: list[
            Callable[[int, Sequence[str]], Awaitable[None]]
        ] = []

    def read_landing_heads(self, read: Callable[[int], Awaitable[str | None]]) -> None:
        """`read(task_id)` gives the head commit of the task's branch: asked before each move into the column that lands,
        and kept on the move (`TaskEvent.head`), so that only what its mover approved lands. None: not read."""
        self._landing_head = read

    async def _approved_head(self, task: Task, stage: str | None) -> str | None:
        """The head of the task's branch, read before its move into `stage` (None: an agent's edge, not picked yet), when
        that move would land it. Never under the board's lock: a push between this and the move is not in the head, so
        it does not land."""
        if self._landing_head is None or not task.lands or task.landed:
            return None
        workflow = await self.workflow_of(task)
        landing = workflow.landing
        if landing is None or task.stage == landing or stage not in (None, landing):
            return None
        if stage is None and not any(
            edge.target == landing for edge in workflow.edges_from(task.stage)
        ):
            return None
        return await self._landing_head(task.id)

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def on_create(self, listener: Callable[[Task], None]) -> None:
        self._create_listeners.append(listener)

    def on_owner_change(self, listener: Callable[[Task, str | None], None]) -> None:
        """Hears each task handed over to another owner (`hand_over`): as it is now, and its owner before. Its old
        owner's coordinators and threads let it go, and its new owner's take it."""
        self._owner_listeners.append(listener)

    def on_move(self, listener: Callable[[Task, Task], None]) -> None:
        """Hears each task that changed stage: as it is now, and as it was."""
        self._move_listeners.append(listener)

    def on_note(self, listener: Callable[[Task, TaskNote], None]) -> None:
        """Hears each note written on a task, with the task as it is once the note is written: an approval that moved
        it is heard with it in its new column, before the move is."""
        self._note_listeners.append(listener)

    def on_link(self, listener: Callable[[Task, AgentLink], None]) -> None:
        """Hears each agent newly linked to a task."""
        self._link_listeners.append(listener)

    def on_unlink(self, listener: Callable[[Task, AgentLink], None]) -> None:
        """Hears each agent unlinked from a task."""
        self._unlink_listeners.append(listener)

    def on_delete(self, listener: Callable[[Task], None]) -> None:
        """Hears each deleted task, as it was."""
        self._delete_listeners.append(listener)

    def on_archive(self, listener: Callable[[Task], None]) -> None:
        """Hears each archived task, as it is now: off the board, with no agents."""
        self._archive_listeners.append(listener)

    def on_unarchive(self, listener: Callable[[Task], None]) -> None:
        """Hears each task put back on the board, as it is now, the subtasks that came back with it included."""
        self._unarchive_listeners.append(listener)

    def on_landing_choice(self, listener: Callable[[Task], None]) -> None:
        """Hears each task whose landing you turned off or back on."""
        self._landing_listeners.append(listener)

    def on_target(self, listener: Callable[[Task], None]) -> None:
        """Hears each task whose branch to land on you chose or changed (`choose_target`), as it is now."""
        self._target_listeners.append(listener)

    def on_base(self, listener: Callable[[Task], None]) -> None:
        """Hears each task whose base a build recorded (`record_base`), as it is now: the parent too, when a subtask's
        build recorded where the whole job lands."""
        self._base_listeners.append(listener)

    def on_workflow(self, listener: Callable[[Task, Task], None]) -> None:
        """Hears each task put on another workflow: as it is now, and as it was. One that entered the first column
        of the new workflow is heard through `on_move` as well, as any move; one that kept its column is heard here only."""
        self._workflow_listeners.append(listener)

    def on_family(self, listener: Callable[[int], None]) -> None:
        """Hears the parent of each family whose subtasks, links or cap changed: a split, a subtask added or deleted,
        links edited, the cap set. Moves are heard through `on_move`."""
        self._family_listeners.append(listener)

    def on_stage_ops_leaving(
        self, listener: Callable[[int, Sequence[str]], Awaitable[None]]
    ) -> None:
        """Is awaited with a task's id and the `stage_ops` entries that are about to leave its card, before the card is
        written: what was written with those stage changes (their runs) is marked real then, as their events are. A
        failure stops the save."""
        self._leaving_listeners.append(listener)

    def on_halt(self, listener: Callable[[Task], None]) -> None:
        """Hears each task whose live sessions must stop though it stays in its column: a subtask was added
        to it in its go column. One that moves back is heard through `on_move` and `on_unlink`."""
        self._halt_listeners.append(listener)

    async def tasks(self, project_id: int | None = None) -> list[Task]:
        """The tasks on the board, in column then in-column order: columns as the workflows list them, the oldest
        workflow first, so a column id shared by several workflows (Ready, on Standard and Standard subtasks) is one.
        Archived tasks aren't on it. With `project_id`, only that project's: the others are not read."""
        workflows = await self._all_workflows()
        order: dict[str, int] = {}
        for workflow_id in sorted(workflows):
            for column in workflows[workflow_id].columns:
                order.setdefault(column.id, len(order))
        on_board = [
            t for t in await self._views(project_id=project_id) if not t.archived
        ]
        flows = {t.id: await self._resolve(t, workflows) for t in on_board}
        return sorted(
            on_board,
            key=lambda t: (order.get(t.stage, len(order)), *_place(t, flows[t.id])),
        )

    # Workflows

    @asynccontextmanager
    async def still(self) -> AsyncIterator[None]:
        """Holds every change to tasks while entered: saving a workflow checks where its tasks sit, then saves, with no
        task entering a column it removes in between."""
        async with self._lock:
            yield

    async def workflow_of(self, task: Task) -> Workflow:
        """The workflow the task follows."""
        return await self._resolve(task, await self._all_workflows())

    async def held(self, task: Task) -> str | None:
        """Why the work service no longer starts agents on the task by itself, or None: see `hold_reason`. Read with its
        workflow as saved now: changing a limit changes which tasks are held."""
        return hold_reason(task, await self.workflow_of(task))

    async def holds(self, tasks: Iterable[Task]) -> dict[int, str | None]:
        """`held` for each task, by id, with the workflows read once."""
        workflows = await self._all_workflows()
        return {
            task.id: hold_reason(task, await self._resolve(task, workflows))
            for task in tasks
        }

    async def workflows_of(self, tasks: Iterable[Task]) -> dict[int, Workflow]:
        """`workflow_of` for each task, by id, with the workflows read once."""
        workflows = await self._all_workflows()
        return {task.id: await self._resolve(task, workflows) for task in tasks}

    async def _all_workflows(self) -> dict[int, Workflow]:
        return {workflow.id: workflow for workflow in await self._workflows.workflows()}

    async def _resolve(self, task: Task, workflows: dict[int, Workflow]) -> Workflow:
        """The task's workflow; for a task made with none, its project's. A task whose workflow is gone (one created or
        split while its workflow was deleted) follows the default, so one task never breaks the board, runs or the
        checks that would let you fix it. Raises InvalidTask only while there is no workflow at all."""
        if task.workflow_id is not None and task.workflow_id in workflows:
            return workflows[task.workflow_id]
        workflow_id = task.workflow_id
        if workflow_id is None:
            workflow_id = await self._workflows.project_workflow(task.project_id)
        if workflow_id is not None and workflow_id in workflows:
            return workflows[workflow_id]
        if (
            default := next((w for w in workflows.values() if w.default), None)
        ) is None:
            raise InvalidTask(
                "There is no workflow yet: the work service seeds Standard first."
            )
        if task.id not in self._orphans:
            self._orphans.add(task.id)
            log.warning(
                "#%s follows workflow %s, which is gone: it follows %s instead",
                task.id,
                task.workflow_id,
                default.name,
            )
        return default

    async def workflow_ids(self, tasks: Iterable[Task]) -> dict[int, int]:
        """The workflow each task is pinned to, by task id, with the workflows read once: for a task made with none, the
        one it follows; for one whose workflow is gone, that workflow's id still."""
        workflows = await self._all_workflows()
        return {
            task.id: task.workflow_id
            if task.workflow_id is not None
            else (await self._resolve(task, workflows)).id
            for task in tasks
        }

    async def workflows(self) -> list[Workflow]:
        """Every saved workflow, oldest first: the ones a task can follow."""
        return list((await self._all_workflows()).values())

    async def fixed(self, task: Task) -> str | None:
        """Why the task's workflow can't change any more, or None while it can: see `workflow_fixed`."""
        return (await self.fixes([task]))[task.id]

    async def fixes(self, tasks: Iterable[Task]) -> dict[int, str | None]:
        """`fixed` for each task, by id, with the workflows and the subtasks read once: for a few tasks, each one's
        family (`of_family`); for more, their projects."""
        workflows = await self._all_workflows()
        tasks = list(tasks)
        if len(tasks) <= FIND_ONE_BY_ONE:
            parents = {
                task.id
                for task in tasks
                if any(
                    t.parent_id == task.id for t in await self._tasks.of_family(task.id)
                )
            }
        else:
            parents = {
                t.parent_id
                for project_id in {task.project_id for task in tasks}
                for t in await self._tasks.of_project(project_id)
                if t.parent_id is not None
            }
        reasons: dict[int, str | None] = {}
        for task in tasks:
            workflow = await self._resolve(task, workflows)
            reasons[task.id] = workflow_fixed(
                task,
                workflow,
                workflows.get(workflow.subtasks or -1),
                task.id in parents,
            )
        return reasons

    async def change_workflow(
        self, task_id: int, workflow_id: int, by: Actor | None = None
    ) -> Task:
        """You put a task on another workflow, until its build starts: see `_put_on`."""
        async with self._lock:
            task = await self._on_board(task_id)
            changed = await self._put_on(task, workflow_id, True, by_hand(by))
        return self._announce_workflow(changed, task)

    async def agent_workflow(self, agent: AgentLink, workflow_id: int) -> Task:
        """The agent puts its own task on another workflow, as you do, during the stay it was linked for: Scoping
        picks it while scoping. The agent's session goes on when the column it works in has its agent in the new
        workflow too. Never one that takes your approval away: where agents land a task alone, when its own workflow
        waits for you between the build and the landing. Only you choose that, for a task you make."""
        async with self._lock:
            task = await self.task_of_agent(agent)
            if task.archived:
                raise TaskArchived(f"#{task.id} is archived: unarchive it first.")
            workflow = await self.workflow_of(task)
            check_agent_writes(task, agent, workflow)
            changed = await self._put_on(
                task, workflow_id, False, Doer(agent_of(task, agent, workflow))
            )
        return self._announce_workflow(changed, task)

    async def _put_on(
        self, task: Task, workflow_id: int, by_hand: bool, actor: Doer
    ) -> Task:
        """Puts the task on the workflow, under the lock; the task as it is now. It stays in its column when the
        workflow has one of that id, its stay going on (notes written in it still count for edges that need one), and
        enters the workflow's first column otherwise, as a move does. Its edge counts, votes and dispute belong to the
        old workflow's edges and agents, and are cleared; its choices stay for the agents the new workflow has. A change
        that would leave it in a column that lands is refused, and so is one after its build started (see
        `workflow_fixed`), and an agent's (`by_hand` False) that takes your approval away (`agent_may_choose`). Changing
        to the workflow it follows changes nothing."""
        workflows = await self._all_workflows()
        if (new := workflows.get(workflow_id)) is None:
            raise InvalidTask(_unknown_workflow(workflow_id))
        old = await self._resolve(task, workflows)
        if task.workflow_id == new.id:
            return task
        children = await self._children(task.id, task.project_id)
        if reason := workflow_fixed(
            task, old, workflows.get(old.subtasks or -1), bool(children)
        ):
            raise InvalidTask(reason)
        if not by_hand and not agent_may_choose(old, new):
            raise InvalidTask(
                f"On {new.name}, agents land a task with no approval of a person after the build, and {old.name} waits "
                "for one: only a person chooses it, for a task they make."
            )
        keeps = new.column(task.stage) is not None
        stage = task.stage if keeps else new.first
        column = new.column(stage)
        assert column is not None  # its own column, or the first one
        if column.lands and keeps:
            raise InvalidTask(
                f"#{task.id} is in {column.label}, which lands tasks on {new.name}: move it to another column first."
            )
        if column.lands:
            raise InvalidTask(
                f"{new.name} starts with {column.label}, which lands tasks: #{task.id} can't change to it."
            )
        counts: dict[str, Any] = {
            "send_backs": 0,
            "edge_counts": {},
            "votes": {},
            "disputed": False,
        }
        pinned = dataclasses.replace(
            task,
            workflow_id=new.id,
            choices={a: c for a, c in task.choices.items() if has_agent(new, a)},
        )
        if not keeps:
            return await self._enter(pinned, new, stage, None, counts, by_hand, actor)
        now = self._clock()
        building = column.builds
        return await self._save(
            dataclasses.replace(
                pinned,
                **counts,
                in_progress_since=now if building else task.in_progress_since,
                started_at=task.started_at or (now if building else None),
            )
        )

    def _announce_workflow(self, changed: Task, before: Task) -> Task:
        """Tells the listeners about a task put on another workflow; nothing when it was on it already."""
        if changed.workflow_id == before.workflow_id:
            return changed
        for hear_workflow in self._workflow_listeners:
            hear_workflow(changed, before)
        if changed.stage != before.stage:
            for hear_move in self._move_listeners:
                hear_move(changed, before)
        return changed

    async def new_workflow(
        self, project_id: int, workflow_id: int | None = None
    ) -> Workflow:
        """The workflow a new task of the project follows: the one `workflow_id` names, or the project's when nothing
        chooses another. Raises InvalidTask for an unknown workflow, or before there is one."""
        return await self._new_workflow(project_id, workflow_id)

    async def _new_workflow(
        self, project_id: int, workflow_id: int | None = None
    ) -> Workflow:
        """The workflow a new task of the project follows: the one chosen, or the project's, or the default for a
        project without one."""
        workflows = await self._all_workflows()
        if workflow_id is not None:
            if (chosen := workflows.get(workflow_id)) is None:
                raise InvalidTask(_unknown_workflow(workflow_id))
            return chosen
        project_workflow = await self._workflows.project_workflow(project_id)
        workflow = workflows.get(project_workflow or -1) or next(
            (w for w in workflows.values() if w.default), None
        )
        if workflow is None:
            raise InvalidTask(
                "There is no workflow yet: the work service seeds Standard first."
            )
        return workflow

    async def _subtask_workflow(self, parent: Task) -> Workflow:
        """The workflow the parent's subtasks follow: the one its workflow names. A workflow without one can't split."""
        workflow = await self.workflow_of(parent)
        subtasks = (await self._all_workflows()).get(workflow.subtasks or -1)
        if subtasks is None:
            raise InvalidTask(
                f"Tasks on {workflow.name} can't be split: it names no workflow for subtasks. Choose one in Settings → Workflows."
            )
        return subtasks

    async def projects_of(self, task_ids: Iterable[int]) -> dict[int, int]:
        """The project of each of these tasks that exists, archived or not: who may act on several tasks at once is
        decided by their projects."""
        return {
            task_id: task.project_id
            for task_id, task in (await self.find(task_ids)).items()
        }

    async def archived(self, project_id: int | None = None) -> list[Task]:
        """Archived tasks, newest first; with `project_id`, only that project's."""
        archived = [t for t in await self._views(project_id=project_id) if t.archived]
        return sorted(archived, key=lambda t: (t.archived_at, t.id), reverse=True)

    async def task(self, task_id: int) -> Task:
        """Any task, archived or not."""
        if (task := await self._tasks.get(task_id)) is None:
            raise TaskNotFound(task_id)
        return task

    async def find(self, task_ids: Iterable[int]) -> dict[int, Task]:
        """The tasks among `task_ids` that exist, archived or not, by id: a few read one by one, more in one read of the
        board's projects, then one by one those of other workspaces."""
        wanted = set(task_ids)
        found = {}
        if len(wanted) > FIND_ONE_BY_ONE:
            found = {task.id: task for task in await self._all() if task.id in wanted}
        for task_id in sorted(wanted - set(found)):
            if (task := await self._tasks.get(task_id)) is not None:
                found[task_id] = task
        return found

    async def view(self, task_id: int) -> Task:
        """A task with its effective family branch, read in turn with branch changes."""
        async with self._lock:
            return next(t for t in await self._views(task_id) if t.id == task_id)

    async def views(self, task_ids: Iterable[int]) -> list[Task]:
        """The tasks among `task_ids` that exist, archived or not, by id, as the board shows them: each family read once,
        never the rest of its project (a board card read again after a change). As `tasks`, it does not wait for the
        changes in progress (`view` does): a card read while a move settles gives what is stored. Only the tasks of the
        board's projects (its workspace's), as `tasks`: a task of another workspace is left out, whoever reads."""
        wanted = set(task_ids)
        projects = set(await self._projects.ids())
        found: dict[int, Task] = {}
        for task_id in sorted(wanted):
            if task_id in found:
                continue
            stored = await self._tasks.get(task_id)
            if stored is None or stored.project_id not in projects:
                continue
            try:
                family = await self._views(task_id)
            except TaskNotFound:
                continue
            found.update({t.id: t for t in family})
        return [found[task_id] for task_id in sorted(wanted) if task_id in found]

    async def _views(
        self, task_id: int | None = None, project_id: int | None = None
    ) -> list[Task]:
        """The family of `task_id`, else every task of the board, or of its project `project_id`."""
        if task_id is None:
            tasks = await self._all(project_id)
        else:
            # Its family only: its owner (its parent, or itself) and the owner's subtasks.
            task = await self.task(task_id)
            tasks = await self._tasks.of_family(task.parent_id or task_id)
        by_id = {t.id: t for t in tasks}
        if task_id is not None:
            if task_id not in by_id:
                raise TaskNotFound(task_id)
            owner_id = by_id[task_id].parent_id or task_id
            tasks = [t for t in tasks if t.id == owner_id or t.parent_id == owner_id]
        children: dict[int, list[int]] = {}
        refused = await self._refused(tasks, whole=task_id is None)
        cutting = {task.parent_id or task.id for task in tasks if task.id in refused}
        for task in tasks:
            if task.parent_id is not None:
                children.setdefault(task.parent_id, []).append(task.id)
        views = []
        for task in tasks:
            owner = (
                by_id.get(task.parent_id, task) if task.parent_id is not None else task
            )
            # A subtask builds on its family branch, and lands there; the parent's base is where the job lands.
            family = owner.family_branch if task.parent_id is not None else None
            views.append(
                dataclasses.replace(
                    task,
                    effective_target=owner.target,
                    effective_base=family or owner.base or task.base,
                    effective_base_remote=None
                    if family
                    else (owner.base_remote if owner.base else task.base_remote),
                    effective_family_branch=owner.family_branch,
                    effective_new_branch=owner.new_branch,
                    effective_new_from=owner.new_from,
                    effective_made_from=owner.made_from,
                    target_locked=owner.base is not None
                    or task.base is not None
                    or owner.id in cutting
                    or task.parent_id is not None,
                    target_cutting=owner.id in cutting,
                    subtask_ids=tuple(sorted(children.get(task.id, ()))),
                )
            )
        return views

    async def _refused(self, tasks: list[Task], whole: bool) -> set[int]:
        """The tasks whose branch a build is cutting a checkout from: for the `whole` board in one read of each project,
        for a family a few small ones."""
        if self._target_rules is None:
            return set()
        if whole:
            return set(
                await self._target_rules.refusals(
                    [task.id for task in tasks], {task.project_id for task in tasks}
                )
            )
        return {task.id for task in tasks if await self._target_rules.refusal(task.id)}

    async def _on_board(self, task_id: int) -> Task:
        """The task, if it may change: an archived one is refused."""
        task = await self.task(task_id)
        if task.archived:
            raise TaskArchived(f"#{task.id} is archived: unarchive it first.")
        return task

    async def create(
        self,
        project_id: int,
        title: str,
        description: str = "",
        links: Iterable[str] = (),
        stage: str | None = None,
        agent: AgentLink | None = None,
        choice: AgentChoice | None = None,
        *,
        target: str | None = None,
        lands: bool = True,
        files: Sequence[FileUpload] = (),
        new_branch: bool = False,
        new_from: str | None = None,
        workflow_id: int | None = None,
        schedule_id: int | None = None,
        scheduled_for: datetime | None = None,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Task:
        """It follows the workflow `workflow_id` names, or its project's, in `stage`, or that workflow's first
        column. A schedule's run names the schedule and the due time it makes the task for. It belongs to
        `owner_id`: whoever created it, or the schedule's owner. `idempotency_key` names the work that makes it: a
        repeat of that work gets the task it made, unchanged. `target` is the branch its work lands on (None: the
        project's default branch); with `lands` off, it never lands. With `new_branch`, `target` names a branch its build
        makes from `new_from` (None: the project's default branch), named after the task when you give no name:
        `<id>-<slug>`, fixed now. Its `files` are saved with it, before anyone hears of it (its scoping agent lists
        them): a refused file creates nothing."""
        title, description, links = (
            _title(title),
            _description(description),
            _links(links),
        )
        target, new_from = _branch_choice(target, new_branch, new_from)
        uploads = self._uploads(None, [], files) if files else []
        if not await self._projects.exists(project_id):
            raise UnknownProject(project_id)
        async with self._lock:
            workflow = await self._new_workflow(project_id, workflow_id)
            stage = (
                workflow.first if stage is None else check_column(workflow, stage).id
            )
            task = await self._create(
                project_id,
                title,
                description,
                links,
                workflow,
                stage,
                agent,
                choice,
                target=target,
                lands=lands,
                uploads=uploads,
                new_branch=new_branch,
                new_from=new_from,
                schedule_id=schedule_id,
                scheduled_for=scheduled_for,
                owner_id=owner_id,
                idempotency_key=idempotency_key,
            )
        self._changed()
        if agent is not None:
            for hear_link in self._link_listeners:
                hear_link(task, agent)
        for hear_create in self._create_listeners:
            hear_create(task)
        return task

    async def _create(
        self,
        project_id: int,
        title: str,
        description: str,
        links: tuple[str, ...],
        workflow: Workflow,
        stage: str,
        agent: AgentLink | None = None,
        choice: AgentChoice | None = None,
        *,
        target: str | None = None,
        lands: bool = True,
        uploads: Sequence[FileUpload] = (),
        new_branch: bool = False,
        new_from: str | None = None,
        schedule_id: int | None = None,
        scheduled_for: datetime | None = None,
        from_task_id: int | None = None,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
        repeat: bool = True,
    ) -> Task:
        """Adds the task, checked already, on `workflow` in `stage`, at the end of that column, with the board locked by
        the caller, who tells the listeners once it is unlocked: what `create` and `agent_create_task` share. A task
        made already with `idempotency_key` (or for the same schedule and due time) is returned as it is, or, with
        `repeat` False, raised as TaskExists, so that the caller knows it made no task."""
        if agent is not None:
            await self._check_agent_is_free(agent)
        rank = (await self._tasks.last_rank(project_id, stage) or 0.0) + GAP
        now = self._clock()
        choices = {}
        if (
            choice is not None
            and (standing := workflow.standing_for(stage)) is not None
        ):
            choice_agent = standing.id
            # Validate before insertion: a refused choice must not leave a task or start an agent.
            draft = Task(
                0,
                project_id,
                title,
                description,
                links,
                stage,
                rank,
                (agent,) if agent else (),
                now,
                now,
                workflow_id=workflow.id,
            )
            choices[choice_agent] = await self._validate_choice(
                draft, choice_agent, choice
            )
        try:
            task = await self._tasks.add(
                project_id,
                title,
                description,
                links,
                stage,
                rank,
                now,
                agent,
                choices,
                target=target,
                lands=lands,
                workflow_id=workflow.id,
                new_branch=new_branch,
                new_from=new_from,
                schedule_id=schedule_id,
                scheduled_for=scheduled_for,
                from_task_id=from_task_id,
                owner_id=owner_id,
                idempotency_key=idempotency_key,
            )
        except TaskExists as made:
            if not repeat:
                raise
            return made.task  # made by an earlier run of the same work
        changes: dict = {}
        if new_branch and target is None:
            # Named once its id is known; the name stays whatever the task is called later.
            changes["target"] = new_branch_name(task.id, title)
        if starts(workflow, stage):
            # Created in a column that builds or lands: its workflow is fixed from the start.
            changes["started_at"] = now
            if (entered := workflow.column(stage)) is not None and entered.builds:
                changes["in_progress_since"] = now
        if changes:
            [task] = await self._tasks.save_many([dataclasses.replace(task, **changes)])
        if uploads:
            try:
                await self._store().add(task.project_id, task.id, uploads, now, "you")
            except BaseException:
                # A cancelled write may still finish in its worker thread: nothing is left for a task that doesn't
                # exist, its files deleted after it.
                await self._store().delete_task(task.id)
                await self._tasks.delete(task.id)
                raise
        return task

    async def check_new(
        self,
        project_id: int,
        title: str,
        description: str = "",
        links: Iterable[str] = (),
        stage: str | None = None,
        choice: AgentChoice | None = None,
        *,
        target: str | None = None,
        new_branch: bool = False,
        new_from: str | None = None,
        workflow_id: int | None = None,
    ) -> NewTaskPlan:
        """What `create` would make of these fields, checked as it checks them but making nothing: a schedule's template
        is saved only when a run could create it. Raises what `create` raises."""
        title, description, links = (
            _title(title),
            _description(description),
            _links(links),
        )
        target, new_from = _branch_choice(target, new_branch, new_from)
        if not await self._projects.exists(project_id):
            raise UnknownProject(project_id)
        workflow = await self._new_workflow(project_id, workflow_id)
        stage = workflow.first if stage is None else check_column(workflow, stage).id
        if (
            choice is not None
            and (standing := workflow.standing_for(stage)) is not None
        ):
            draft = Task(
                0,
                project_id,
                title,
                description,
                links,
                stage,
                0.0,
                (),
                self._clock(),
                self._clock(),
                workflow_id=workflow.id,
            )
            choice = await self._validate_choice(draft, standing.id, choice)
        return NewTaskPlan(
            title, description, links, target, new_from, workflow.id, stage, choice
        )

    async def agent_create_task(
        self, agent: AgentLink, title: str, description: str = ""
    ) -> AddedTask:
        """The agent adds a task for work outside its own: to the Incoming column, found by its flag, of the
        workflow its project's new tasks follow, where it waits for you and nothing starts on it. It names its origin, the
        agent's own task, which gets a note signed work that counts toward no gate. Refused when the agent may no
        longer write to its task, when that workflow has no Incoming column (never another column instead), and once
        `MAX_AGENT_TASKS` tasks came from its task, archived ones included: deleting one frees its slot. Counted and
        created with the board locked, so two at once can't pass the cap.

        In a project whose coordinator is on (with `proposals`), it becomes a proposal for the coordinator instead,
        and the origin's note says so: the cap counts proposals too, but for those filed, which count as their tasks. The
        coordinator is woken with it once the board is unlocked; one that can't start has it filed at once."""
        title, description = _title(title), _description(description)
        proposal_id: int | None = None
        async with self._lock:
            origin = await self.task_of_agent(agent)
            if origin.archived:
                raise TaskArchived(f"#{origin.id} is archived: it takes no changes.")
            origin_workflow = await self.workflow_of(origin)
            check_agent_writes(origin, agent, origin_workflow)
            workflow = await self._new_workflow(origin.project_id)
            incoming = workflow.incoming
            if incoming is None:
                raise InvalidTask(
                    f"{workflow.name} has no Incoming column: put the work in a note on your task instead."
                )
            made = sum(
                1
                for t in await self._tasks.of_project(origin.project_id)
                if t.from_task_id == origin.id
            )
            if self._proposals is not None:
                made += await self._proposals.made_from(origin.id)
            if made >= MAX_AGENT_TASKS:
                what = "tasks or proposals" if self._proposals is not None else "tasks"
                raise InvalidTask(
                    f"#{origin.id} has made {made} {what} already, the most one task makes: put the work in a note on "
                    "your task instead (`task_note`)."
                )
            who = f"#{origin.id}'s {_actor(origin_workflow, origin, agent)}"
            if self._proposals is not None:
                proposal_id = await self._proposals.propose(
                    ProposedTask(
                        origin.project_id,
                        origin.id,
                        who,
                        title,
                        description,
                        agent.session_id,
                        origin.owner_id,
                    )
                )
            if proposal_id is not None:
                body = f'{who} proposed "{title}" to the project coordinator (proposal {proposal_id}).'
                note = await self._notes.add(
                    origin.project_id,
                    origin.id,
                    WORK,
                    NoteKind.NOTE,
                    body,
                    self._clock(),
                )
                task = None
            else:
                # The origin task's owner's: the agent works for them, in the project its task is in.
                task = await self._create(
                    origin.project_id,
                    title,
                    description,
                    (),
                    workflow,
                    incoming.id,
                    from_task_id=origin.id,
                    owner_id=origin.owner_id,
                )
                body = f'{who} added #{task.id} "{task.title}" to {incoming.label}.'
                try:
                    note = await self._notes.add(
                        origin.project_id,
                        origin.id,
                        WORK,
                        NoteKind.NOTE,
                        body,
                        task.created_at,
                    )
                except BaseException:
                    # No task without its note: a retry would make a second one, taking another slot of the cap.
                    await self._tasks.delete(task.id)
                    raise
        # One change for both, as one build of the board.
        self._changed()
        if task is not None:
            for hear_create in self._create_listeners:
                hear_create(task)
        for hear_note in self._note_listeners:
            hear_note(origin, note)
        if proposal_id is None or self._proposals is None:
            return AddedTask(task, origin, incoming.label)
        try:
            filed = await self._proposals.hand_over(proposal_id)
        except Exception:
            # The proposal and its note are kept: failing the command now would only make the agent file it again. Its
            # coordinator's fallbacks settle it.
            log.exception("handing proposal %s over failed", proposal_id)
            filed = None
        if filed is None:
            return AddedTask(None, origin, incoming.label, proposal=proposal_id)
        task = await self.task(filed.task_id) if filed.task_id is not None else None
        return AddedTask(
            task, origin, incoming.label, proposal=proposal_id, why=filed.why
        )

    def propose_through(self, proposals: TaskProposals) -> None:
        """Agents' new tasks go through `proposals` from now on: set once, after the coordinators are built."""
        self._proposals = proposals

    async def file_proposal(
        self,
        project_id: int,
        origin_id: int,
        title: str,
        description: str,
        note: str,
        author: str,
        fallback_owner: Callable[[], Awaitable[str | None]] | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Task, str]:
        """A proposal filed by its coordinator, or by the work service once its coordinator can't take it: a task in the
        project's Incoming as an agent's `work task new` makes it, from `origin_id` (which may be gone by now), with
        `note` on it signed `author`. The new task and its column's label. Refused when the project's workflow for new
        tasks has no Incoming column. It counts toward no cap: its proposal was counted already. It is its origin task's
        owner's, as an agent's task is, or, once that task is gone or no one's, the one `fallback_owner` reads then.
        `idempotency_key` names the proposal (`proposal:<organisation>:<id>`): a repeat gets the task the first filing
        made, in the column it is in now, with its note added only when it lacks it."""
        title, description = _title(title), _description(description)
        body = _note(note)
        async with self._lock:
            repeated = await self._repeat_of(idempotency_key, project_id, author, body)
            if repeated is None:
                workflow = await self._new_workflow(project_id)
                incoming = workflow.incoming
                if incoming is None:
                    raise InvalidTask(f"{workflow.name} has no Incoming column.")
                label = incoming.label
                origin = await self._tasks.get(origin_id)
                owner_id = origin.owner_id if origin is not None else None
                if owner_id is None and fallback_owner is not None:
                    owner_id = await fallback_owner()
                try:
                    task = await self._create(
                        project_id,
                        title,
                        description,
                        (),
                        workflow,
                        incoming.id,
                        from_task_id=origin_id,
                        owner_id=owner_id,
                        idempotency_key=idempotency_key,
                        repeat=False,
                    )
                except TaskExists as exists:  # another process made it meanwhile
                    repeated = await self._repeated(
                        exists.task, project_id, author, body
                    )
                else:
                    added = await self._first_note(task, author, body)
        if repeated is not None:
            return self._heard_repeat(repeated)
        self._changed()
        for hear_create in self._create_listeners:
            hear_create(task)
        for hear_note in self._note_listeners:
            hear_note(task, added)
        return task, label

    async def coordinator_create_task(
        self,
        project_id: int,
        title: str,
        description: str,
        column: str | None,
        who: str,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Task, str]:
        """A coordinator creates a task at once, never as a proposal: the owner asked for it, or the coordinator
        found the problem itself. It goes to the project's workflow for new tasks, in its Incoming column, or in `column`
        when that names one left of the first column whose agent builds (`coordinator_column`), where it starts as yours
        would: in Scoping, its agent starts. It comes from no task, and gets a note signed `coordinator` naming `who`
        ("The organisation coordinator" makes "Added by the organisation coordinator."). The new task and its column's label. Refused when
        that workflow has no Incoming column and none is named, or the column named is another. It is `owner_id`'s: the
        project's first owner's, since no one made it by hand. `idempotency_key` names the coordinator's create: a
        repeat gets the task the first one made, in the column it is in now, with its note added only when it lacks it;
        a key that made a task of another project is refused."""
        title, description = _title(title), _description(description)
        if not await self._projects.exists(project_id):
            raise UnknownProject(project_id)
        body = f"Added by {who[:1].lower()}{who[1:]}."
        async with self._lock:
            repeated = await self._repeat_of(
                idempotency_key, project_id, "coordinator", body
            )
            if repeated is None:
                workflow = await self._new_workflow(project_id)
                target = coordinator_column(workflow, column)
                try:
                    task = await self._create(
                        project_id,
                        title,
                        description,
                        (),
                        workflow,
                        target.id,
                        owner_id=owner_id,
                        idempotency_key=idempotency_key,
                        repeat=False,
                    )
                except TaskExists as exists:  # another process made it meanwhile
                    repeated = await self._repeated(
                        exists.task, project_id, "coordinator", body
                    )
                else:
                    # No task without its note: it says who made it, which nothing else on the task does.
                    added = await self._first_note(task, "coordinator", body)
        if repeated is not None:
            return self._heard_repeat(repeated)
        self._changed()
        for hear_create in self._create_listeners:
            hear_create(task)
        for hear_note in self._note_listeners:
            hear_note(task, added)
        return task, target.label

    async def _first_note(self, task: Task, author: str, body: str) -> TaskNote:
        """The note of a task this call just made; when it fails, the task goes too, and the error is raised."""
        try:
            return await self._notes.add(
                task.project_id, task.id, author, NoteKind.NOTE, body, task.created_at
            )
        except BaseException:
            await self._tasks.delete(task.id)
            raise

    async def _repeat_of(
        self, idempotency_key: str | None, project_id: int, author: str, body: str
    ) -> tuple[Task, str, TaskNote | None] | None:
        """The repeat of a create whose key made a task already (`_repeated`), else None."""
        if idempotency_key is None:
            return None
        made = await self._tasks.with_key(idempotency_key)
        return (
            None
            if made is None
            else await self._repeated(made, project_id, author, body)
        )

    async def _repeated(
        self, made: Task, project_id: int, author: str, body: str
    ) -> tuple[Task, str, TaskNote | None]:
        """A create repeated with the key of `made`: `made`, the label of the column it is in now, and its note when
        it lacked it (a stop came between the task and its note) and got it now. Nothing is rolled back: this call
        made no task. Refused when `made` is of another project. Called under the board's lock."""
        if made.project_id != project_id:
            raise InvalidTask(f"That key made #{made.id}, a task of another project.")
        added = None
        if not any(
            n.author == author and n.body == body
            for n in await self._notes.of_task(made.id)
        ):
            added = await self._notes.add(
                made.project_id, made.id, author, NoteKind.NOTE, body, made.created_at
            )
        column = (await self.workflow_of(made)).column(made.stage)
        return made, column.label if column is not None else made.stage, added

    def _heard_repeat(
        self, repeated: tuple[Task, str, TaskNote | None]
    ) -> tuple[Task, str]:
        """A repeat's answer, once the board is unlocked: its listeners hear only the note it added, if any."""
        made, label, added = repeated
        if added is not None:
            self._changed()
            for hear_note in self._note_listeners:
                hear_note(made, added)
        return made, label

    async def origins(self, tasks: Iterable[Task]) -> dict[int, str | None]:
        """The title of the task each task an agent made came from, by the made task's id, archived or not; None
        once it was deleted. Tasks made otherwise aren't in it. An origin among `tasks` (a board snapshot's) costs
        nothing; each other one, archived or deleted, one read."""
        tasks = list(tasks)
        made = {t.id: t.from_task_id for t in tasks if t.from_task_id is not None}
        titles: dict[int, str | None] = {t.id: t.title for t in tasks}
        for origin_id in set(made.values()) - set(titles):
            titles[origin_id] = (
                found.title if (found := await self._tasks.get(origin_id)) else None
            )
        return {task_id: titles[origin_id] for task_id, origin_id in made.items()}

    async def with_key(self, idempotency_key: str) -> Task | None:
        """The task made with that idempotency key (a proposal's, a coordinator's create), archived or not, or None."""
        return await self._tasks.with_key(idempotency_key)

    async def made_by(self, schedule_id: int, scheduled_for: datetime) -> Task | None:
        """The task schedule `schedule_id` made for the due time `scheduled_for`, archived or not, or None: a
        run that finds it has made its task already, whatever kept it from saying so."""
        return await self._tasks.made_by(schedule_id, scheduled_for)

    async def with_link(self, project_id: int, link: str) -> Task | None:
        """The oldest task of the project on the board (not archived) holding the link, or None (the task an
        issue made, when its check stopped before recording it)."""
        return next(
            (
                t
                for t in await self._tasks.of_project(project_id)
                if not t.archived and link in t.links
            ),
            None,
        )

    async def edit(
        self,
        task_id: int,
        *,
        title: str | None = None,
        description: str | None = None,
        links: Iterable[str] | None = None,
        summary: str | None = None,
        by: Actor | None = None,
        versions: Mapping[str, int] | None = None,
    ) -> Task:
        """You change a task on the board. A `summary` you write is signed `you`; an empty one clears it. One
        that says what the task's summary says already keeps its signer and time: opening the editor to read the
        source and saving it unchanged doesn't make the builder's claim yours.

        A title or description that changes is recorded in the task's history, as `by`'s edit. `versions` holds
        the version of each field the edit started from (`Task.edits`, 0 for none): when someone else changed that field
        since, the edit is refused (StaleEdit), and nothing is saved. Your own newer save never refuses it, and neither
        does text that says what the task says already. A field without a version is never refused."""
        changes: dict = {}
        if title is not None:
            changes["title"] = _title(title)
        if description is not None:
            changes["description"] = _description(description)
        if links is not None:
            changes["links"] = _links(links)
        text = _summary(summary) if summary is not None else None
        actor = by_hand(by)
        async with self._lock:
            task = await self._on_board(task_id)
            edited = [
                name
                for name in TEXT_FIELDS
                if name in changes and changes[name] != getattr(task, name)
            ]
            await self._check_fresh(task, edited, versions or {}, actor)
            if text is not None and text != task.summary:
                changes.update(
                    summary=text,
                    summary_by="you" if text else None,
                    summary_at=self._clock() if text else None,
                )
            # Its history goes with it, as for a move: no reader sees the new text without the edit that made it.
            edits = {
                **task.edits,
                **{name: task.edits.get(name, 0) + 1 for name in edited},
            }
            events = [
                self._event(task, EventKind.EDITED, actor, field=name, edit=edits[name])
                for name in edited
            ]
            return await self._save_with(
                dataclasses.replace(task, **changes, edits=edits), events
            )

    async def _check_fresh(
        self,
        task: Task,
        edited: Sequence[str],
        versions: Mapping[str, int],
        actor: Doer,
    ) -> None:
        stale = [
            name
            for name in edited
            if name in versions and versions[name] < task.edits.get(name, 0)
        ]
        if self._events is None or not stale:
            return
        history = await self.history(task.id)
        for name in stale:
            newer = [
                e
                for e in history
                if e.kind is EventKind.EDITED
                and e.field == name
                and (e.edit or 0) > versions[name]
                and not e.actor.same(actor)
            ]
            if newer:
                change = newer[-1]
                who = await self._who(task, change.actor)
                raise StaleEdit(
                    f"{who} changed its {name} at {change.at:%Y-%m-%d %H:%M} UTC, after you started editing: reload it, or "
                    "keep your text and save again.",
                    change,
                )

    async def _who(self, task: Task, actor: Doer) -> str:
        """An actor as a sentence names them: the person, the agent by its column, or the work service."""
        if actor.by is not None:
            return actor.by.name
        if actor.author == WORK:
            return "The work service"
        if actor.author == YOU:
            return "Someone"
        return f"The {_agent_label(await self.workflow_of(task), actor.author)}"

    # History

    async def history(self, task_id: int) -> list[TaskEvent]:
        """Oldest first: the real events only (see `TaskEvent`)."""
        if self._events is None:
            return []
        events = await self._events.of_task(task_id)
        if all(event.real for event in events):
            return events
        task = await self._tasks.get(task_id)
        return [event for event in events if _real(event, task)]

    async def rounds(self, task_id: int) -> list[Round]:
        """The task's review rounds, oldest first, numbered from 1: each real move that sent it back into a column that
        builds (`TaskEvent.sent_back`). A move written before rounds were recorded is not one."""
        sent = [
            event
            for event in await self.history(task_id)
            if event.kind is EventKind.MOVED and event.sent_back
        ]
        return [
            Round(
                number,
                event.task_id,
                event.author,
                event.at,
                event.source or "",
                event.target or "",
                event.by,
                event.head,
                event.note_id,
                event.id,
            )
            for number, event in enumerate(sent, 1)
        ]

    async def record_round_head(
        self, task_id: int, source: str, target: str, at: datetime, head: str
    ) -> Round | None:
        """Records `head`, the head commit of the task's branch, on the round whose move from `source` to `target` the
        task made at `at` (its `stage_since` in `target`): what the stage engine read on the forge once it heard that
        move, never another round's. The round as it is then; None when there is no such round, or it has a head."""
        if self._events is None:
            return None
        for found in reversed(await self.rounds(task_id)):
            if (found.source, found.target, found.at) != (source, target, at):
                continue
            if found.head is not None:
                return None
            if not await self._events.set_head(task_id, found.event_id, head):
                return None
            self._changed()
            return dataclasses.replace(found, head=head)
        return None

    async def _round_note(self, task: Task, actor: Doer) -> int | None:
        """The newest note `actor` wrote on the task during its stay in its column now: the findings of the round its
        move opens."""
        since = task.stage_since
        for note in reversed(await self._notes.of_task(task.id)):
            if since is not None and note.created_at < since:
                break
            if note.kind is NoteKind.NOTE and Doer(note.author, note.by).same(actor):
                return note.id
        return None

    async def history_of(self, task_ids: Collection[int]) -> dict[int, list[TaskEvent]]:
        """The history of each of those tasks that has one, by id, oldest first: the board's tasks, read at once."""
        events = (
            await self._events.of_tasks(task_ids) if self._events is not None else []
        )
        unsettled = {event.task_id for event in events if not event.real}
        tasks = await self.find(unsettled) if unsettled else {}
        grouped: dict[int, list[TaskEvent]] = {}
        for event in events:
            if _real(event, tasks.get(event.task_id)):
                grouped.setdefault(event.task_id, []).append(event)
        return grouped

    async def sweep_history(self, project_id: int, now: datetime) -> int:
        """The sweep rule for the events of the project's changes: an event its task's `stage_ops` names is marked real;
        an orphan (its task moved past its version without it, or is gone) is deleted, and so is one in flight for longer
        than `EVENT_LEASE` (its writer stopped before it saved the task). How many it settled."""
        if self._events is None:
            return 0
        settled = 0
        by_task: dict[int, list[TaskEvent]] = {}
        for event in await self._events.unsettled(project_id):
            by_task.setdefault(event.task_id, []).append(event)
        for task_id, events in by_task.items():
            task = await self._tasks.get(task_id)
            real = sorted(
                {
                    _entry(e)
                    for e in events
                    if task is not None and _entry(e) in task.stage_ops
                }
            )
            gone = [
                e.id
                for e in events
                if _entry(e) not in real
                and (
                    task is None
                    or e.task_version < task.version
                    or now - e.at > EVENT_LEASE
                )
            ]
            if real:
                await self._events.mark_real(task_id, real)
            if gone:
                await self._events.delete(task_id, gone)
            settled += len(real) + len(gone)
        return settled

    async def record(self, task_id: int, kind: EventKind, actor: Doer) -> None:
        """Something done to the task elsewhere, for its history: a landing or a discard by hand, from the runs domain."""
        task = await self.task(task_id)
        if self._events is not None:
            await self._events.add(
                task.project_id, task.id, kind, actor.author, self._clock(), actor.by
            )
        self._changed()

    def _event(
        self,
        task: Task,
        kind: EventKind,
        actor: Doer,
        at: datetime | None = None,
        **details: Any,
    ) -> TaskEvent:
        return TaskEvent(
            "",
            task.id,
            kind,
            actor.author,
            at if at is not None else self._clock(),
            actor.by,
            project_id=task.project_id,
            **details,
        )

    async def _save_with(
        self,
        task: Task,
        events: Sequence[TaskEvent],
        op: str | None = None,
        in_flight: InFlight | None = None,
    ) -> Task:
        """`_save_all` of one task."""
        return (await self._save_all([task], events, op, in_flight))[0]

    async def _save_all(
        self,
        tasks: Sequence[Task],
        events: Sequence[TaskEvent],
        op: str | None = None,
        in_flight: InFlight | None = None,
    ) -> list[Task]:
        """Saves the tasks with the history events of the change, by the stage-change protocol (`store.ops`): the events
        first, in flight, then what `in_flight` writes for each task (the run that starts with the move: it gets the
        card version read and the op), then the events and the runs (`on_stage_ops_leaving`) of the entries that leave
        the tasks' `stage_ops` marked real, then the tasks with `<op>@<version read>` in their `stage_ops`, then the events
        marked real. A stop in between leaves events and runs that no reader takes as real, which a sweep removes.
        Raises TaskChanged when a task was saved since it was read."""
        now = self._clock()
        saved = [dataclasses.replace(task, updated_at=now) for task in tasks]
        if (self._events is None or not events) and in_flight is None:
            done = await self._tasks.save_many(saved)
            self._changed()
            return done
        op = op or new_op_id()
        read = {task.id: task for task in tasks}
        if self._events is not None and events:
            await self._events.add_many(
                [
                    dataclasses.replace(
                        e, op=op, task_version=read[e.task_id].version, real=False
                    )
                    for e in events
                ]
            )
        if in_flight is not None:
            for task in tasks:
                await in_flight(task.version, op)
        for task in tasks:
            _, leaving = kept_stage_ops(task.stage_ops, stage_op(op, task.version))
            if not leaving:
                continue
            if self._events is not None:
                await self._events.mark_real(task.id, leaving)
            for hear_leaving in self._leaving_listeners:
                await hear_leaving(task.id, leaving)
        done = await self._tasks.save_many(saved, op)
        if self._events is not None:
            for task in tasks:
                await self._events.mark_real(task.id, [stage_op(op, task.version)])
        self._changed()
        return done

    async def move(
        self,
        task_id: int,
        stage: str,
        before: int | None = None,
        by: Actor | None = None,
        expect: str | None = None,
        unchanged_since: datetime | None = None,
        op: str | None = None,
    ) -> Task:
        """You move a task into `stage`, any column of its workflow, just before the task `before` (in that column), or
        last. A final column ignores `before`: it lists the newest arrival first, so a move within it changes nothing.
        Changing its column resets the counts that hold it: you're back in the loop. Any change of column resets the
        landings git refused, which count from when it last entered the column that lands. The agents you linked by hand
        follow it into its new stay. With `expect` (and `unchanged_since`), a move you approved from a coordinator's
        request only happens while the task is still in that column (and last saved then): TaskChanged otherwise.

        `op` names this change for a repeat (a request sent again after no answer): a move whose op was saved already
        changes nothing, and a repeat goes to the column its first attempt chose, whatever `stage` says now."""

        async def still(task: Task, workflow: Workflow) -> None:
            _unchanged(task, workflow, expect, unchanged_since)

        check = still if expect is not None or unchanged_since is not None else None
        return await self._moved(
            task_id,
            stage,
            before,
            _reset,
            check,
            by_hand=True,
            actor=by_hand(by),
            op=op,
        )

    async def system_move(
        self,
        task_id: int,
        stage: str,
        expect: str | None = None,
        entered: datetime | None = None,
        note: str | None = None,
    ) -> Task:
        """the work service's own moves, like sending a task whose landing conflicted back to In progress. With `expect`, only a
        task still in that column moves, and with `entered` too, only if it hasn't left it since it entered it then:
        InvalidTask otherwise, and nothing changes. `note`, signed by the work service, is written just before the task moves, and
        only if it does."""
        written: list[tuple[Task, TaskNote]] = []

        async def still(task: Task, workflow: Workflow) -> None:
            _still_in(task, workflow, expect, entered)
            if note is not None and not written:  # once, whatever attempt moves it
                added = await self._notes.add(
                    task.project_id,
                    task.id,
                    WORK,
                    NoteKind.NOTE,
                    _note(note),
                    self._clock(),
                )
                written.append((task, added))

        moved = await self._moved(
            task_id, stage, None, lambda task, workflow: {}, still, actor=BY_WORK
        )
        for before, added in written:
            self._noted(before, added)
        return moved

    async def steer(self, task_id: int, stage: str, expect: str, who: str) -> Task:
        """Someone in your place (a coordinator) moves a task still in `expect` to `stage`, along an edge agents
        take from there, as an agent's move counts: toward the edge's limit, and a backward one toward the send-back
        limit. It casts no vote and needs no note, and a note signed work says who moved it. Never into a column that
        lands, is final or opens a pull request: those moves are yours. Never a held task either: only you lift a hold,
        by moving it yourself. InvalidTask, and nothing changes, otherwise."""
        written: list[tuple[Task, TaskNote]] = []

        async def check(task: Task, workflow: Workflow) -> None:
            _still_in(task, workflow, expect, None)
            if (held := hold_reason(task, workflow)) is not None:
                raise InvalidTask(f"#{task.id} is held, a hold only you lift: {held}")
            agent_edge(workflow, task.stage, stage)
            column = workflow.column(stage)
            if column is not None and (
                column.lands or column.final or column.pull_request
            ):
                raise InvalidTask(f"Only you move a task into {column.label}.")
            body = f"{who} moved #{task.id} from {workflow.label(task.stage)} to {workflow.label(stage)}."
            if written:  # once, whatever attempt moves it
                return
            written.append(
                (
                    task,
                    await self._notes.add(
                        task.project_id,
                        task.id,
                        WORK,
                        NoteKind.NOTE,
                        body,
                        self._clock(),
                    ),
                )
            )

        moved = await self._moved(
            task_id,
            stage,
            None,
            lambda task, workflow: taken(
                task, workflow, agent_edge(workflow, task.stage, stage)
            ),
            check,
            actor=BY_WORK,
        )
        for before, added in written:
            self._noted(before, added)
        return moved

    async def pull_merged(
        self,
        task_id: int,
        number: int,
        note: str,
        expect: str,
        entered: datetime | None,
    ) -> Task:
        """The work service saw the task's pull request `number` merged on the forge while the task was in `expect`, entered at
        `entered`, a column it doesn't land from: its note, signed by the work service, and a hold where it is (see
        `hold_reason`). InvalidTask, and nothing written, once the task left that column or left and came back."""
        async with self._lock:
            task = await self._on_board(task_id)
            _still_in(task, await self.workflow_of(task), expect, entered)
            added = await self._notes.add(
                task.project_id,
                task.id,
                WORK,
                NoteKind.NOTE,
                _note(note),
                self._clock(),
            )
            held = await self._save(
                dataclasses.replace(task, merged_pull=number, merged_pull_in=task.stage)
            )
        self._noted(held, added)
        return held

    async def begin(
        self,
        task_id: int,
        waiting: str,
        column: str,
        by: Actor | None = None,
        in_flight: InFlight | None = None,
    ) -> Task:
        """Accepts a manual start of one of `column`'s agents while the task waits for you in `waiting` (Ready): the
        task moves there, the column checked under the move lock. Starting it is yours: it resets the counts that hold
        the task. `in_flight` writes the run that starts with the move, between its events and its card (`_save_all`):
        each attempt of the move calls it again, with the card version it read."""

        async def still(task: Task, workflow: Workflow) -> None:
            if task.stage != waiting:
                raise InvalidTask(
                    f"The task left {workflow.label(waiting)} while starting. Start it again from its current column."
                )

        return await self._moved(
            task_id,
            column,
            None,
            _reset,
            check=still,
            actor=by_hand(by),
            in_flight=in_flight,
        )

    async def _moved(
        self,
        task_id: int,
        stage: str,
        before: int | None,
        counts: Callable[[Task, Workflow], dict],
        check: Callable[[Task, Workflow], Awaitable[None]] | None = None,
        by_hand: bool = False,
        actor: Doer = BY_WORK,
        op: str | None = None,
        in_flight: InFlight | None = None,
    ) -> Task:
        """`check` refuses the move from the task as it is when it would move, before anything changes; `counts` are the
        changes to the counts that hold it. A move `by_hand` (yours) carries the agents you linked by hand into the new
        stay: the others stay with the one they were linked for, and change the task no more.

        The stage-change protocol (`store.ops`): the change keeps one op and one target column through its attempts. A
        task saved by another change in between (a rank, a title, an agent) is read again, at most `MAX_STAGE_ATTEMPTS`
        times; a change with history saved in between (another move, an edit) wins, and this one is refused. With an `op`
        given, a change whose op is saved already, or whose event is real, is done: the task is returned as it is."""
        repeat = op is not None
        op = op or new_op_id()
        head = await self._approved_head(await self._on_board(task_id), stage)
        for attempt in range(1, MAX_STAGE_ATTEMPTS + 1):
            async with self._lock:
                task = await self._on_board(task_id)
                if repeat:
                    chosen = await self._chosen(task, op)
                    if chosen is True:
                        return task
                    stage = chosen or stage
                workflow = await self.workflow_of(task)
                check_column(workflow, stage)
                if check is not None:
                    await check(task, workflow)
                try:
                    if stage == task.stage:
                        return (
                            task
                            if _final(workflow, stage)
                            else await self._move(task, workflow, stage, before)
                        )
                    moved = await self._enter(
                        task,
                        workflow,
                        stage,
                        before,
                        counts(task, workflow),
                        by_hand,
                        actor,
                        op,
                        in_flight,
                        head=head,
                    )
                except TaskChanged as changed:
                    if changed.won is not None or attempt == MAX_STAGE_ATTEMPTS:
                        raise
                    repeat = True  # the event of this attempt stays, an orphan: the next one reads its target
                    continue
            for hear_move in self._move_listeners:
                hear_move(moved, task)
            return moved
        raise AssertionError("unreachable")

    async def _chosen(self, task: Task, op: str) -> str | bool | None:
        """What an earlier attempt of the change `op` did: True when it is done (its op is in the task's `stage_ops`, or
        one of its events is real), else the column it chose, else None for a change never tried."""
        if any(stage_op_parts(entry)[0] == op for entry in task.stage_ops):
            return True
        if self._events is None:
            return None
        events = await self._events.of_op(task.id, op)
        if any(_real(event, task) for event in events):
            return True
        return next(
            (event.target for event in events if event.kind is EventKind.MOVED), None
        )

    async def _enter(
        self,
        task: Task,
        workflow: Workflow,
        stage: str,
        before: int | None,
        counts: dict,
        by_hand: bool,
        actor: Doer,
        op: str | None = None,
        in_flight: InFlight | None = None,
        note_id: int | None = None,
        head: str | None = None,
    ) -> Task:
        """Moves the task into another column, under the lock: its stay there starts now. `actor` made the move, for its
        history, written with it under `op` (a new one without it). A move back into a column that builds opens a
        review round (`sent_back` on its event): its note is `note_id`, or else the newest note `actor` wrote during the
        stay the move ends. The head of the task's branch is recorded on it later (`record_round_head`): no forge is
        read under the board's lock. `head`: the one read before a move into the column that lands (`_approved_head`),
        kept on that move only."""
        now = self._clock()
        stays = {
            agent: AgentStay(stage, now, by_hand=True)
            if by_hand and stay.by_hand
            else stay
            for agent, stay in task.stays.items()
        }
        column = workflow.column(stage)
        entered = dataclasses.replace(
            task,
            stage_since=now,
            in_progress_since=now
            if column is not None and column.builds
            else task.in_progress_since,
            started_at=task.started_at or (now if starts(workflow, stage) else None),
            landing_refusals=0,
            stays=stays,
            **{
                "votes": {},
                "disputed": False,
                **counts,
            },  # a new stay: its agents vote afresh
        )
        round_note: int | None = None
        sent_back = _opens_a_round(workflow, task.stage, stage)
        if sent_back:
            round_note = (
                note_id if note_id is not None else await self._round_note(task, actor)
            )
        # The move's time is the task's `stage_since` in its new column: it names the round to its listeners.
        event = self._event(
            task,
            EventKind.MOVED,
            actor,
            now,
            source=task.stage,
            target=stage,
            sent_back=sent_back,
            head=head if stage == workflow.landing else None,
            note_id=round_note,
        )
        return await self._move(
            entered,
            workflow,
            stage,
            None if _final(workflow, stage) else before,
            event,
            op,
            in_flight,
        )

    async def _move(
        self,
        task: Task,
        workflow: Workflow,
        stage: str,
        before: int | None,
        event: TaskEvent | None = None,
        op: str | None = None,
        in_flight: InFlight | None = None,
    ) -> Task:
        """`event` is the move's history, saved with the task once the move can't be refused: nothing waits between the
        save and the move's listeners, which start and stop its sessions."""
        events = [event] if event is not None else []
        if before is None:
            last = await self._tasks.last_rank(task.project_id, stage, but=(task.id,))
            return await self._save_with(
                dataclasses.replace(task, stage=stage, rank=(last or 0.0) + GAP),
                events,
                op,
                in_flight,
            )
        column = [
            t for t in await self._column(task.project_id, stage) if t.id != task.id
        ]
        index = next((i for i, t in enumerate(column) if t.id == before), None)
        if index is None:
            raise InvalidTask(f"Task #{before} is not in {stage}.")
        low = column[index - 1].rank if index > 0 else column[index].rank - 2 * GAP
        high = column[index].rank
        if high - low < MIN_GAP:
            # Ranks got too close after many moves: space the column out again, a task at a time (a stop in between
            # leaves ranks that still sort, and the next move spaces it again).
            column = [
                dataclasses.replace(t, rank=GAP * (i + 1)) for i, t in enumerate(column)
            ]
            for spaced in column:
                await self._tasks.save_many([spaced])
            low = column[index - 1].rank if index > 0 else 0.0
            high = column[index].rank
        return await self._save_with(
            dataclasses.replace(task, stage=stage, rank=(low + high) / 2),
            events,
            op,
            in_flight,
        )

    async def _check_agent_is_free(self, agent: AgentLink) -> None:
        """The store keeps one task per agent too, across processes: this says it early, with the other task."""
        if (other := await self._tasks.of_agent(agent)) is not None:
            raise InvalidTask(f"That agent already works on task #{other.id}.")

    async def landing_refused(self, task_id: int) -> Task:
        """git refused to land the task: counted until it lands or changes column. Enough of them hold it (see
        `hold_reason`)."""
        async with self._lock:
            task = await self.task(task_id)
            return await self._save(
                dataclasses.replace(task, landing_refusals=task.landing_refusals + 1)
            )

    async def landed(self, task_id: int) -> Task:
        """The task's branch landed: the refusals before no longer hold it, and whether it lands can't change."""
        async with self._lock:
            task = await self.task(task_id)
            if task.landed and task.landing_refusals == 0:
                return task
            return await self._save(
                dataclasses.replace(task, landing_refusals=0, landed=True)
            )

    async def take_over(
        self,
        task_id: int,
        expect: str | None = None,
        unchanged_since: datetime | None = None,
        lifts_hold: bool = False,
        by: Actor | None = None,
    ) -> Task:
        """You started or resumed one of the task's agents yourself: you're back in the loop, as when you move it.
        Its send-backs, the edges agents took, the landings git refused and a pull request merged on the forge no
        longer hold it, and it stays where it is. `expect` and `unchanged_since` as for `move`. With `lifts_hold`,
        a hold this wouldn't lift (a workflow whose limit is 0) is refused before anything is saved. With `by`,
        the task's history says they lifted its hold, when anything held it."""
        async with self._lock:
            task = await self.task(task_id)
            if expect is not None or unchanged_since is not None or lifts_hold:
                workflow = await self.workflow_of(task)
                _unchanged(task, workflow, expect, unchanged_since)
                after = dataclasses.replace(
                    task, landing_refusals=0, **_reset(task, None)
                )
                if lifts_hold and (still := hold_reason(after, workflow)) is not None:
                    raise InvalidTask(f"#{task.id} would stay held: {still}")
            if (
                task.send_backs == 0
                and task.landing_refusals == 0
                and not task.edge_counts
                and not task.disputed
                and task.merged_pull is None
            ):
                return task
            events = (
                [self._event(task, EventKind.HOLD_LIFTED, by_hand(by))]
                if by is not None
                else []
            )
            return await self._save_with(
                dataclasses.replace(task, landing_refusals=0, **_reset(task, None)),
                events,
            )

    async def link_agent(
        self,
        task_id: int,
        agent: AgentLink,
        stage: str | None = None,
        since: datetime | None = None,
        as_agent: str | None = None,
    ) -> Task:
        """Adds a live agent to the task (newest first). An agent works on one task at a time. The work service links the agents
        it starts for `stage`, asked for at `since` (now without it), each as the agent of the workflow it started,
        `as_agent`: it signs its notes and votes as that one. Without a stage, the agent is yours, linked for the stage
        the task is in. Either way, it changes the task only during that stay: a session asked for before the task last
        entered its stage belongs to an earlier one."""
        async with self._lock:
            task = await self._on_board(task_id)
            if agent in task.agents:
                return task
            await self._check_agent_is_free(agent)
            stay = AgentStay(
                stage or task.stage,
                since or self._clock(),
                by_hand=stage is None,
                agent=as_agent,
            )
            linked = await self._save(
                dataclasses.replace(
                    task,
                    agents=(agent, *task.agents),
                    stays={**task.stays, agent: stay},
                )
            )
        for hear_link in self._link_listeners:
            hear_link(linked, agent)
        return linked

    async def unlink_agent(self, task_id: int, agent: AgentLink) -> Task:
        async with self._lock:
            task = await self.task(task_id)
            if agent not in task.agents:
                return task
            stays = {a: stay for a, stay in task.stays.items() if a != agent}
            unlinked = await self._save(
                dataclasses.replace(
                    task,
                    agents=tuple(a for a in task.agents if a != agent),
                    stays=stays,
                )
            )
        for hear_unlink in self._unlink_listeners:
            hear_unlink(unlinked, agent)
        return unlinked

    async def choose_target(
        self,
        task_id: int,
        target: str | None,
        new_branch: bool = False,
        new_from: str | None = None,
        *,
        create: bool = False,
    ) -> Task:
        """`_choose_target`, then the listeners of `on_target` hear the task."""
        chosen = await self._choose_target(
            task_id, target, new_branch, new_from, create=create
        )
        for hear_target in self._target_listeners:
            hear_target(chosen)
        return chosen

    async def _choose_target(
        self,
        task_id: int,
        target: str | None,
        new_branch: bool,
        new_from: str | None,
        *,
        create: bool,
    ) -> Task:
        """The branch the task's work lands on; None, the project's default branch: the one set on the project,
        else the remote's default when the build starts, else the branch the project checkout has checked out then.
        With `new_branch`, a branch its build makes from `new_from`, named `target` or after the task: the
        three change together. A split task's whole job lands on its parent's branch, through the family branch its
        subtasks land on.

        Until its build starts cutting the checkout (any of its subtasks' builds, for a split task), it is only a choice.
        After that, its sandbox must agree: the branch must hold where its work started, and what its
        subtasks landed, so the next landing replays only the task's own commits. Nothing in a checkout is rewritten. A
        branch that doesn't exist yet can be made then (`create`), at the old base's commit, tracking nothing: it isn't
        a new branch in `new_branch`'s sense, which its build makes and its landing pushes. It can't change while a build in
        the family cuts a checkout, while its work or a subtask's lands or is discarded, nor once it landed."""
        async with self._lock:
            task = await self._on_board(task_id)
            if task.parent_id is not None:
                raise InvalidTask(
                    f"#{task.id} is a subtask of #{task.parent_id}: it lands where its parent does. Choose the branch on "
                    f"#{task.parent_id}."
                )
            if task.base is None:
                if create:
                    raise InvalidTask(
                        "A new branch can be made once its build has started: until then, choose one of the sandbox's branches."
                    )
                target, new_from = _branch_choice(target, new_branch, new_from)
                await self._check_not_cutting(task)
                if new_branch and target is None:
                    # Named once, when it becomes a new branch: renaming the task since changes nothing.
                    target = (
                        task.target
                        if task.new_branch and task.target
                        else new_branch_name(task.id, task.title)
                    )
                return await self._save(
                    dataclasses.replace(
                        task, target=target, new_branch=new_branch, new_from=new_from
                    )
                )
            if self._retargets is None:
                raise InvalidTask(await self._fixed(task))
            if new_branch:
                raise InvalidTask(
                    f"Its build has started from {task.base}: choose one of the sandbox's branches, or a new one made from "
                    f"{task.base}."
                )
            target = _target(target)
            change = await self._retarget(task, target, create)
            if change is None or target is None:
                return task
            self._retargeting.add(task.id)
        try:
            return await self._move_onto(change, target)
        finally:
            self._retargeting.discard(task.id)

    async def _move_onto(self, change: Retarget, target: str) -> Task:
        """Asks the task's sandbox, without holding the lock, then saves the change under it if nothing moved
        meanwhile: its base, its family, its builds and landings. Otherwise the sandbox puts back what it wrote, as it
        does when the branch is the one it lands on already (`origin/main` for `main`). Its landing follows once the
        lock is free: the landing service holds a task's own lock while it reads the board."""
        retargets = self._retargets
        assert retargets is not None  # only a board with them moves a started task
        done = await retargets.check(change)
        if done.base == change.old:
            await retargets.undo(change, done)
            return await self.task(change.task_id)
        try:
            async with self._lock:
                task = await self._on_board(change.task_id)
                current = await self._retarget(
                    task, target, change.create, checking=True
                )
                if current is None or current != change:
                    raise InvalidTask(
                        refused_meanwhile(change, current or change, task)
                    )
                moved = await self._save_move(task, change, target, done)
        except (InvalidTask, TaskNotFound):
            await retargets.undo(change, done)
            raise
        await retargets.follow(change, done)
        for note_task, note in moved[1]:
            self._noted(note_task, note)
        return moved[0]

    async def _save_move(
        self, task: Task, change: Retarget, target: str, done: Retargeted
    ) -> tuple[Task, list[tuple[Task, TaskNote]]]:
        """Under the lock: the task and its subtasks land on `done.base`, their sessions follow, and each gets a note.
        Recording the sessions takes no lock that is held while waiting for the board."""
        now = self._clock()
        # A new branch its build made is left behind: the task lands on another branch, pushed as any is.
        # Its work is compared with the new branch from now on, as it is here.
        moved = dataclasses.replace(
            task,
            target=target,
            base=done.base,
            base_remote=None,
            new_branch=False,
            new_from=None,
            made_from=None,
            updated_at=now,
        )
        subtasks = await self._children(task.id, task.project_id)
        followers = (
            []
            if task.family_branch is not None
            else [
                dataclasses.replace(
                    sub, base=done.base, base_remote=None, updated_at=now
                )
                for sub in subtasks
                if sub.base == change.old
            ]
        )
        moved, *followers = await self._tasks.save_many([moved, *followers])
        assert (
            self._retargets is not None
        )  # only a board with them moves a started task
        await self._retargets.record(change, done)
        notes = []
        for told in [moved, *(sub for sub in followers if not sub.landed)]:
            body = moved_note(change, done, told, task)
            notes.append(
                (
                    told,
                    await self._notes.add(
                        told.project_id, told.id, WORK, NoteKind.NOTE, body, now
                    ),
                )
            )
        self._changed()
        return moved, notes

    async def _retarget(
        self, task: Task, target: str | None, create: bool, checking: bool = False
    ) -> Retarget | None:
        """The change of a started task's branch to `target`, once nothing holds it; None when it changes nothing.
        `checking`: its sandbox is checking it now, so its own check doesn't hold it."""
        if target is None:
            raise InvalidTask(
                f"Its build has started from {task.base}: choose the branch its work lands on now."
            )
        if task.landed:
            raise InvalidTask(
                "It has landed already: the branch it landed on can't change."
            )
        if target in (task.base, task.target) and not checking:
            return None
        if task.id in self._retargeting and not checking:
            raise InvalidTask(
                "Its branch is changing already: try again once that's done."
            )
        subtasks = await self._children(task.id, task.project_id)
        await self._check_not_cutting(task, subtasks)
        if self._target_rules is not None:
            if refusal := await self._target_rules.landing(task.id):
                raise InvalidTask(refusal)
            for subtask in subtasks:
                if await self._target_rules.landing(subtask.id):
                    raise InvalidTask(
                        f"#{subtask.id}'s work is landing or being discarded right now: the branch its family lands on "
                        "can change once that's done."
                    )
        states = tuple(
            [(sub.id, sub.base, await self._landed(sub)) for sub in subtasks]
            if task.family_branch is None
            else []
        )
        assert task.base is not None  # a started task's: its base never goes
        return Retarget(
            task.id,
            task.project_id,
            task.base,
            target,
            create,
            task.family_branch,
            tuple(sub.id for sub in subtasks),
            subtask_states=states,
            old_remote=task.base_remote,
        )

    async def _landed(self, task: Task) -> bool:
        """Whether its work landed: the board knows once its landing is recorded, its landing a moment before."""
        return task.landed or (
            self._target_rules is not None and await self._target_rules.landed(task.id)
        )

    async def _check_not_cutting(
        self, task: Task, subtasks: Sequence[Task] | None = None
    ) -> None:
        """No build of the task, nor of its subtasks, is cutting a checkout now."""
        if self._target_rules is None:
            return
        if refusal := await self._target_rules.refusal(task.id):
            raise InvalidTask(refusal)
        for subtask in (
            await self._children(task.id, task.project_id)
            if subtasks is None
            else subtasks
        ):
            if await self._target_rules.refusal(subtask.id):
                raise InvalidTask(
                    f"#{subtask.id}'s build is cutting its checkout right now: the branch its family lands on "
                    "can't change any more."
                )

    async def _fixed(self, task: Task) -> str:
        """Why a started task's branch can't change, on a board that can't ask its sandbox."""
        if task.family_branch is not None:
            return (
                f"A subtask's build cut the family branch {task.family_branch} from {task.base}: the branch the "
                "whole job lands on can't change any more."
            )
        if await self._children(task.id, task.project_id):
            return f"A build in this family cut its checkout from {task.base}: the branch it lands on can't change any more."
        return f"Its build cut its checkout from {task.base}: the branch it lands on can't change any more."

    async def cut_from(self, task_id: int) -> str | None:
        """The branch a build of the task cuts its checkout from: the one its builds were cut from, else the one it
        chose; None for the project's default branch. A subtask's is its family branch, or before family
        branches, its parent's. Read under the lock a change of target holds from its check to its save, once
        the build holds the branch: a change is either in, or sees the build and is refused."""
        task = await self.view(task_id)
        return task.effective_base or task.effective_target

    async def fix_family_branch(self, task_id: int) -> str | None:
        """The family branch a subtask's build cuts its checkout from, fixed on its parent the first time a
        subtask's build asks, named like the parent's own task branch: renaming the parent later doesn't change it. None
        for a family whose base was fixed before it had one: by a subtask that cut its checkout before family branches,
        or by the parent's own build before it was split. Its subtasks keep landing on that base, as they did."""
        async with self._lock:
            task = await self.task(task_id)
            if task.parent_id is None:
                raise InvalidTask(
                    f"#{task.id} isn't a subtask: only subtasks build on a family branch."
                )
            parent = await self.task(task.parent_id)
            if parent.family_branch is not None:
                return parent.family_branch
            if parent.base is not None:
                return None
            name = branch_name(parent.id, parent.title)
            await self._save(dataclasses.replace(parent, family_branch=name))
            return name

    async def record_base(
        self,
        task_id: int,
        base: str | None,
        family_base: str | None = None,
        made_from: str | None = None,
        base_remote: str | None = None,
        family_base_remote: str | None = None,
    ) -> Task:
        """`_record_base`, then the listeners of `on_base` hear each task that recorded one."""
        recorded: list[Task] = []
        task = await self._record_base(
            task_id,
            base,
            family_base,
            made_from,
            base_remote,
            family_base_remote,
            recorded,
        )
        for made in recorded:
            for hear_base in self._base_listeners:
                hear_base(made)
        return task

    async def _record_base(
        self,
        task_id: int,
        base: str | None,
        family_base: str | None,
        made_from: str | None,
        base_remote: str | None,
        family_base_remote: str | None,
        recorded: list[Task],
    ) -> Task:
        """Its build cut the checkout from `base`: the task lands there, whatever its target said. The first base stands:
         a later build of the task reuses its checkout. A subtask's `base` is its family branch, cut from `family_base`
        : that is where the whole job lands, through the parent, which records it the first time. Before
         family branches, the first subtask to cut its checkout fixed its parent's base, so the whole family landed on
         one branch. Either one may come alone: a build can fail once the family branch is cut, before its own checkout
         is. `made_from` is the branch the build made the task's new branch from, recorded with the base it
         is: on the parent, for a subtask's build. `base_remote` and `family_base_remote` name the remote branches the
         checkout and the family branch were cut from instead, recorded with the base they go with. `recorded` gets each
         task that had no base before."""
        async with self._lock:
            task = await self.task(task_id)
            if task.parent_id is not None:
                parent = await self.task(task.parent_id)
                if parent.family_branch is not None:
                    if base is not None and base != parent.family_branch:
                        raise InvalidTask(
                            f"#{task.id}'s checkout was cut from {base}, but its family builds on {parent.family_branch}. "
                            "The build cannot continue or land; its checkout is kept for you."
                        )
                    if (
                        family_base is not None
                        and parent.base is not None
                        and parent.base != family_base
                    ):
                        raise InvalidTask(
                            f"{parent.family_branch} was cut from {family_base}, but #{parent.id} lands on {parent.base}. "
                            "The build cannot continue or land; its checkout is kept for you."
                        )
                    if family_base is not None and parent.base is None:
                        cut = dataclasses.replace(
                            parent, base=family_base, base_remote=family_base_remote
                        )
                        recorded.append(await self._save(_made(cut, made_from)))
                    elif family_base is not None:
                        await self._remote_later(
                            parent, family_base, family_base_remote
                        )
                elif base is not None:
                    if parent.base is not None and parent.base != base:
                        raise InvalidTask(
                            f"#{task.id}'s checkout was cut from {base}, but its family lands on {parent.base}. "
                            "The build cannot continue or land; its checkout is kept for you."
                        )
                    if parent.base is None:
                        recorded.append(
                            await self._save(
                                _made(
                                    dataclasses.replace(
                                        parent, base=base, base_remote=base_remote
                                    ),
                                    made_from,
                                )
                            )
                        )
                    else:
                        await self._remote_later(parent, base, base_remote)
            if base is None:
                return task
            if task.base is not None:
                return await self._remote_later(task, base, base_remote)
            recorded.append(
                await self._save(
                    _made(
                        dataclasses.replace(task, base=base, base_remote=base_remote),
                        made_from,
                    )
                )
            )
            return recorded[-1]

    async def _remote_later(self, task: Task, base: str, remote: str | None) -> Task:
        """The remote branch of the base the task recorded already, when its first record came without one (a start
        that failed before saying it). One recorded stays: the first base stands."""
        if remote is None or task.base != base or task.base_remote is not None:
            return task
        return await self._save(dataclasses.replace(task, base_remote=remote))

    async def choose_landing(
        self,
        task_id: int,
        lands: bool,
        expect: str | None = None,
        unchanged_since: datetime | None = None,
        by: Actor | None = None,
    ) -> Task:
        """Whether its work lands once done, until it has. Turned off, Done keeps its checkout for you to take what you
         need, then discard; turned back on, it lands when you say so. `expect` and `unchanged_since` as for `move`
        . With `by`, the task's history says who turned it on or off."""
        async with self._lock:
            task = await self._on_board(task_id)
            if expect is not None or unchanged_since is not None:
                _unchanged(task, await self.workflow_of(task), expect, unchanged_since)
            if task.landed:
                raise InvalidTask("It has landed already.")
            if task.lands is lands:
                return task
            if task.parent_id is not None:
                raise InvalidTask(
                    f"#{task.id} is a subtask of #{task.parent_id}: it always lands, since the subtasks after it build on "
                    "its work."
                )
            kind = EventKind.LANDING_ON if lands else EventKind.LANDING_OFF
            events = [self._event(task, kind, by_hand(by))] if by is not None else []
            chosen = await self._save_with(
                dataclasses.replace(task, lands=lands), events
            )
        for hear_landing in self._landing_listeners:
            hear_landing(chosen)
        return chosen

    async def choose_agent(
        self, task_id: int, agent: str, choice: AgentChoice | None
    ) -> Task:
        """What one agent of the task's workflow runs on it, named by its id or its column; None: what the agent runs
        for its project. Kept by agent id."""
        async with self._lock:
            task = await self._on_board(task_id)
            agent = _agent_named(await self.workflow_of(task), agent)
            choice = (
                None
                if choice is None
                else await self._validate_choice(task, agent, choice)
            )
            choices = dict(task.choices)
            if choice is None:
                choices.pop(agent, None)
            else:
                choices[agent] = choice
            return await self._save(dataclasses.replace(task, choices=choices))

    # What an agent may do to the task it is linked to (through `work task`).

    async def linked_agents(self) -> dict[AgentLink, Task]:
        """Every agent linked to a task, with its task (who may open its terminal). Archiving unlinks them."""
        return {agent: task for task in await self._all() for agent in task.agents}

    async def linked_task(self, agent: AgentLink) -> Task | None:
        """The task an agent is linked to, or None, read alone (who may open its terminal)."""
        return await self._tasks.of_agent(agent)

    async def task_of_agent(self, agent: AgentLink) -> Task:
        """The task an agent is linked to, to read it: whatever stay it was linked for."""
        if (task := await self._tasks.of_agent(agent)) is None:
            raise TaskNotFound("No task is linked to this agent.")
        return task

    async def task_for_agent(self, agent: AgentLink) -> Task:
        """The task an agent is linked to, if it may still change it: see `check_agent_writes`."""
        task = await self.task_of_agent(agent)
        check_agent_writes(task, agent, await self.workflow_of(task))
        return task

    async def agent_describe(self, agent: AgentLink, description: str) -> Task:
        description = _description(description)
        async with self._lock:
            task = await self.task_of_agent(agent)
            workflow = await self.workflow_of(task)
            check_agent_writes(task, agent, workflow)
            if description == task.description:
                return await self._save(task)
            edits = {**task.edits, "description": task.edits.get("description", 0) + 1}
            event = self._event(
                task,
                EventKind.EDITED,
                Doer(agent_of(task, agent, workflow)),
                field="description",
                edit=edits["description"],
            )
            return await self._save_with(
                dataclasses.replace(task, description=description, edits=edits), [event]
            )

    async def agent_summarize(self, agent: AgentLink, text: str) -> Task:
        """The agent writes its task's summary: what it did, how to check it, what's left. It replaces the last
        one, whoever wrote it, and is signed by the agent of the workflow it acts as, as its notes are (see `agent_of`).
        Checked and written with the board locked: the task can't leave the agent's stay in between."""
        text = _agent_summary(text)
        async with self._lock:
            task = await self.task_of_agent(agent)
            if task.archived:
                raise TaskArchived(f"#{task.id} is archived: its summary can't change.")
            workflow = await self.workflow_of(task)
            check_agent_writes(task, agent, workflow)
            by = _signer(task, agent, workflow, "write its summary")
            return await self._save(
                dataclasses.replace(
                    task, summary=text, summary_by=by, summary_at=self._clock()
                )
            )

    async def agent_move(self, agent: AgentLink, stage: str) -> Task:
        """See `agent_take`."""
        return (await self.agent_take(agent, stage)).task

    async def agent_approve(self, agent: AgentLink) -> TaskNote | None:
        """The agent approves its task: see `agent_take`. None while its approval is only a vote, waiting for the other
        agents of its column."""
        return (await self.agent_take(agent)).approval

    async def agent_take(
        self,
        agent: AgentLink,
        stage: str | None = None,
        entering: Entering | None = None,
    ) -> Taken:
        """The agent moves its task to `stage`, along an edge of its workflow that agents take, from the column it is
        in; without `stage`, it approves it, along its column's approving edge (Security → QA on Standard). A column of
        Standard that a copy of Standard dropped means the next one it keeps (see `onward`). An edge with `note` takes a note from
        the agent since the task entered its column; one that `approves` records the approval. Each move counts toward
        the edge's limit, and a backward one toward the workflow's send-back limit. A held task keeps an approval, and
        neither it nor a move into the column that lands takes it anywhere (see `stays_held`).

        In a column with several agents, a backward move goes at once, and a forward one is the agent's vote: the
        task moves once every agent started during its stay voted for the same column (see `tally`), each approval then
        recorded signed by its voter. Voting for different columns holds the task until you step in. The agent that
        lands never votes, nor does one in a column without voting agents (one you linked there, or one whose agent
        was removed since it started): their moves go at once.

        `entering` is asked under the board's lock, once the votes are counted, and only when the task leaves its
        column: what it raises refuses the move, with nothing saved (no vote, no approval)."""
        return await self._take(agent, await self._agent_pick(stage), entering)

    async def _agent_pick(self, stage: str | None) -> Callable[[Workflow, str], Edge]:
        """What chooses the edge of an agent's move to `stage`, or of its approval without one."""
        if stage is None:
            return approving_edge
        standard, family = (
            await self._workflows.standard(),
            await self._workflows.standard_family(),
        )
        return lambda workflow, column: agent_edge(
            workflow,
            column,
            onward(workflow, stage, standard if workflow.id in family else None),
        )

    async def _take(
        self,
        agent: AgentLink,
        pick: Callable[[Workflow, str], Edge],
        entering: Entering | None = None,
    ) -> Taken:
        """The agent takes the edge `pick` chooses from the task's column: checked, voted, noted and moved with the board
        locked, so the task can't leave the agent's stay in between."""
        head = await self._approved_head(await self.task_of_agent(agent), None)
        async with self._lock:
            task = before = await self.task_of_agent(agent)
            if task.archived:
                raise TaskArchived(f"#{task.id} is archived: unarchive it first.")
            workflow = await self.workflow_of(task)
            check_agent_writes(task, agent, workflow)
            who = agent_of(task, agent, workflow)
            edge = pick(workflow, task.stage)
            check_note(task, workflow, edge, await self._notes.of_task(task.id), who)
            signers: tuple[str, ...] = (who,)
            ballot = None
            order = voters(workflow, task.stage)
            if (
                order
                and not workflow.backward(edge)
                and not lands_agent(workflow, task.stage, who)
            ):
                if who not in order:
                    # Saving a workflow leaves live sessions running: one whose agent was removed has no say.
                    raise InvalidTask(
                        f"The workflow no longer has {who} in {workflow.label(task.stage)}: your vote doesn't count. "
                        "Stop here; you can still send the task back."
                    )
                # A vote replaces the agent's earlier one.
                ballot = await self._tally(
                    task, workflow, {**task.votes, who: edge.target}
                )
                task = dataclasses.replace(
                    task, votes=ballot.votes, disputed=ballot.split
                )
                if ballot.carried is None:
                    return Taken(before, await self._save(task), None, ballot, who)
                signers = ballot.voters
                if len(order) < 2:
                    task = before  # one agent: nothing to keep, as before several agents per column
            held = stays_held(task, workflow, edge)
            if entering is not None and not held:
                await entering(task, workflow, edge.target)
            notes = []
            if edge.approves:
                body = f"Approved by {workflow.label(task.stage)}"
                for voter in signers:
                    notes.append(
                        await self._notes.add(
                            task.project_id,
                            task.id,
                            voter,
                            NoteKind.APPROVAL,
                            body,
                            self._clock(),
                        )
                    )
            if held:
                moved = await self._save(task) if task is not before else before
            else:
                moved = await self._enter(
                    task,
                    workflow,
                    edge.target,
                    None,
                    taken(task, workflow, edge),
                    False,
                    Doer(who),
                    head=head,
                )
        for note in notes:
            self._noted(moved, note)  # as it is now: moved on, or held where it was
        if moved.stage != before.stage:
            for hear_move in self._move_listeners:
                hear_move(moved, before)
        return Taken(
            before,
            moved,
            next((n for n in notes if n.author == who), None),
            ballot,
            who if ballot else None,
        )

    async def _tally(
        self, task: Task, workflow: Workflow, votes: Mapping[str, str]
    ) -> Ballot:
        """Where `votes` stand in the task's stay: a column with one voting agent asks nobody else."""
        several = len(voters(workflow, task.stage)) > 1
        started = (
            await self._sessions.started(task)
            if several and self._sessions is not None
            else {}
        )
        return tally(workflow, task.stage, votes, started)

    async def ballot(
        self, task: Task, workflow: Workflow | None = None
    ) -> Ballot | None:
        """Where the votes of the agents of the task's column stand during its stay, read with its `workflow` when
        given; None until one of them voted."""
        if not task.votes:
            return None
        ballot = await self._tally(
            task, workflow or await self.workflow_of(task), task.votes
        )
        return ballot if ballot.votes else None

    async def ballots(
        self, tasks: Iterable[Task], workflows: Mapping[int, Workflow]
    ) -> dict[int, Ballot | None]:
        """`ballot` for each task, by id, with `workflows` holding each one's workflow by task id. The sessions of the
        columns with several agents are read once for all of them."""
        tasks = list(tasks)
        asking = [
            t for t in tasks if t.votes and len(voters(workflows[t.id], t.stage)) > 1
        ]
        started = (
            await self._sessions.started_of(asking)
            if asking and self._sessions is not None
            else {}
        )
        ballots: dict[int, Ballot | None] = {}
        for task in tasks:
            ballot = (
                tally(
                    workflows[task.id], task.stage, task.votes, started.get(task.id, {})
                )
                if task.votes
                else None
            )
            ballots[task.id] = ballot if ballot and ballot.votes else None
        return ballots

    async def agent_note(
        self, agent: AgentLink, body: str, comments: Sequence[LineComment] = ()
    ) -> TaskNote:
        """Signed by the agent of the workflow it acts as (see `agent_of`). Checked and written with the board locked:
        the task can't leave the agent's stay in between. With `comments` pinned to code lines, the body may be
        empty."""
        body = _note(body, comments)
        async with self._lock:
            task = await self.task_of_agent(agent)
            workflow = await self.workflow_of(task)
            check_agent_writes(task, agent, workflow)
            note = await self._notes.add(
                task.project_id,
                task.id,
                agent_of(task, agent, workflow),
                NoteKind.NOTE,
                body,
                self._clock(),
                comments=comments,
            )
        self._noted(task, note)
        return note

    async def agent_note_to(
        self, agent: AgentLink, task_id: int, body: str
    ) -> TaskNote:
        """A subtask's session adds a note to a sibling or to its parent: a handover goes straight to the task that
        needs it. The note is marked as coming from the session's task, so it never counts toward the target's gates,
        and signed by the agent the session acts as on its own task (see `family_signer`). Its stay doesn't matter: a
        reviewer's handover usually comes right after it approves. Neither a target in a final column of its workflow
        nor an archived one takes it: nobody would read it there. To the session's own task, it is `agent_note`."""
        body = _note(body)
        async with self._lock:
            own = await self.task_of_agent(agent)
            if task_id == own.id:
                target, workflow = own, await self.workflow_of(own)
                check_agent_writes(own, agent, workflow)
                note = await self._notes.add(
                    own.project_id,
                    own.id,
                    agent_of(own, agent, workflow),
                    NoteKind.NOTE,
                    body,
                    self._clock(),
                )
            else:
                target = await self._family_target(own, task_id)
                author = family_signer(own, agent, await self.workflow_of(own))
                note = await self._notes.add(
                    target.project_id,
                    target.id,
                    author,
                    NoteKind.NOTE,
                    body,
                    self._clock(),
                    from_task_id=own.id,
                )
        self._noted(target, note)
        return note

    async def _family_target(self, own: Task, task_id: int) -> Task:
        """The sibling or parent of `own` a note goes to, or why it can't: see `agent_note_to`."""
        if own.parent_id is None:
            raise InvalidTask(
                f"#{own.id} isn't a subtask: only a subtask's sessions add notes to another task, to its siblings and its "
                "parent. `task_note` without `task` adds one to your own task."
            )
        try:
            target = await self.task(task_id)
        except TaskNotFound:
            target = None
        if target is None or target.project_id != own.project_id:
            raise InvalidTask(
                f"#{task_id} isn't a task of this project: agents add notes to their own task, and a subtask's sessions "
                "also to its siblings and its parent."
            )
        if target.id != own.parent_id and target.parent_id != own.parent_id:
            raise InvalidTask(
                f"#{target.id} isn't in #{own.id}'s family: a subtask's sessions add notes only to its siblings and its "
                f"parent, #{own.parent_id}. `task_family` lists them."
            )
        if target.archived:
            raise InvalidTask(
                f"#{target.id} is archived, where nobody would read it: nothing was written."
            )
        workflow = await self.workflow_of(target)
        if (column := workflow.column(target.stage)) is not None and column.final:
            raise InvalidTask(
                f"#{target.id} is in {column.label}, where nobody would read it: nothing was written."
            )
        return target

    # Notes

    async def notes(self, task_id: int) -> list[TaskNote]:
        """Oldest first."""
        return await self._notes.of_task(task_id)

    async def all_notes(self) -> dict[int, list[TaskNote]]:
        """The notes of the board's tasks, by task id, oldest first."""
        grouped: dict[int, list[TaskNote]] = {}
        for note in [
            n
            for project_id in await self._projects.ids()
            for n in await self._notes.of_project(project_id)
        ]:
            grouped.setdefault(note.task_id, []).append(note)
        return grouped

    async def add_note(
        self, task_id: int, body: str, author: str = "you", by: Actor | None = None
    ) -> TaskNote:
        """`by`: the person who wrote a note signed "you"."""
        return await self._add_note(
            await self._on_board(task_id), author, NoteKind.NOTE, body, by
        )

    async def review(
        self,
        task_id: int,
        summary: str | None,
        comments: Sequence[LineComment],
        send_back: bool = False,
        by: Actor | None = None,
        key: str | None = None,
    ) -> Reviewed:
        """You review a task's changes: one note signed "you", holding the summary (Markdown, which may be empty
        with comments) and every comment. With `send_back`, the task then moves to the column whose agent builds, as when
        you move it by hand: no gate applies, the counts that hold it reset, and the move is announced like any other.
        The move opens a review round whose note is this one. Everything is checked first: a refusal writes nothing and
        moves nothing.

        `key` makes it idempotent: a repeat finds the note written with that key, and moves the task only if the first
        call's move was not saved (the move's op comes from the key, see `_chosen`) and the task did not change since
        that call read it: a later change (another move) is newer than the lost move, which stays lost. A repeat that
        moves nothing gives its note and the task as it is now, `repeated`, and announces nothing."""
        body = _note(summary or "", comments)
        op = _review_op(task_id, key) if key is not None and send_back else None
        async with self._lock:
            task = await self._on_board(task_id)
            workflow = await self.workflow_of(task)
            written = (
                await self._notes.of_key(task.id, key) if key is not None else None
            )
            chosen = await self._chosen(task, op) if op is not None else None
            if written is not None and (
                op is None or chosen is True or await self._overtaken(task, written, op)
            ):
                return Reviewed(written, task, True)  # done already, or overtaken
            target = (
                (workflow.column(chosen) if isinstance(chosen, str) else None)
                or build_column(workflow, task.stage)
                if send_back
                else None
            )
            # Every refusal was raised above, so writing the note first leaves nothing behind when the review is refused.
            note = written or await self._notes.add(
                task.project_id,
                task.id,
                YOU,
                NoteKind.NOTE,
                body,
                self._clock(),
                comments=comments,
                by=by,
                key=key,
            )
            moved = (
                await self._enter(
                    task,
                    workflow,
                    target.id,
                    None,
                    _reset(task, workflow),
                    True,
                    by_hand(by),
                    op,
                    note_id=note.id,
                )
                if target and target.id != task.stage
                else task
            )
        if written is None:
            self._noted(moved, note)
        if moved.stage != task.stage:
            for hear_move in self._move_listeners:
                hear_move(moved, task)
        return Reviewed(note, moved, written is not None and moved is task)

    async def _overtaken(self, task: Task, written: TaskNote, op: str) -> bool:
        """Whether the task changed since the attempt of the change `op` that wrote `written`, whose move was not saved:
        it entered its column after the note was written, or was saved since the attempt's events read it."""
        if task.stage_since is not None and task.stage_since > written.created_at:
            return True
        if self._events is None:
            return False
        return any(
            event.task_version < task.version
            for event in await self._events.of_op(task.id, op)
        )

    async def approved(self, task: Task) -> bool:
        return approved(task, await self._notes.of_task(task.id))

    async def _add_note(
        self,
        task: Task,
        author: str,
        kind: NoteKind,
        body: str,
        by: Actor | None = None,
    ) -> TaskNote:
        note = await self._notes.add(
            task.project_id, task.id, author, kind, _note(body), self._clock(), by=by
        )
        self._noted(task, note)
        return note

    def _noted(self, task: Task, note: TaskNote) -> None:
        self._changed()
        for hear_note in self._note_listeners:
            hear_note(task, note)

    # Files: you attach them, and agents attach what they made.

    async def files(self, task_id: int) -> list[TaskFile]:
        """Any task's, archived or not, in the order they were added."""
        await self.task(task_id)
        return await self._files.of_task(task_id) if self._files else []

    async def all_files(self) -> dict[int, list[TaskFile]]:
        """The files of the board's tasks, by task id, in the order they were added."""
        files = self._files
        grouped: dict[int, list[TaskFile]] = {}
        for file in (
            [
                f
                for project_id in await self._projects.ids()
                for f in await files.of_project(project_id)
            ]
            if files
            else []
        ):
            grouped.setdefault(file.task_id, []).append(file)
        return grouped

    async def add_files(
        self, task_id: int, files: Sequence[FileUpload], by: str = "you"
    ) -> list[TaskFile]:
        """Adds them all, or none: each up to 25 MB, the task's up to 100 MB. A name the task has already gets a number.
        Nothing reaches its running agents: they see them in `work task show`, and at their next start or resume."""
        if not files:
            raise InvalidTask("Choose at least one file to attach.")
        async with self._lock:
            task = await self._on_board(task_id)
            stored = await self._store().of_task(task.id)
            added = await self._store().add(
                task.project_id,
                task.id,
                self._uploads(task.id, stored, files),
                self._clock(),
                by,
            )
        self._changed()
        return added

    async def read_file(
        self, task_id: int, file_id: int, offset: int = 0, size: int | None = None
    ) -> tuple[TaskFile, bytes]:
        """A file of the task, archived or not, and its contents from `offset`: `size` bytes at most, all without it."""
        file = await self._file_of(task_id, file_id)
        data = await self._store().read(file.id, offset, size)
        if data is None:
            raise TaskFileNotFound("No such file.")
        return file, data

    async def remove_file(self, task_id: int, file_id: int) -> TaskFile:
        async with self._lock:
            await self._on_board(task_id)
            file = await self._file_of(task_id, file_id)
            await self._store().delete(file.id)
        self._changed()
        return file

    async def agent_files(self, agent: AgentLink) -> tuple[Task, list[TaskFile]]:
        """The files of the task the agent is linked to, whatever stay it was linked for: never another task's."""
        task = await self.task_of_agent(agent)
        return task, await self.files(task.id)

    async def agent_read_file(
        self, agent: AgentLink, file_id: int, offset: int, size: int
    ) -> tuple[TaskFile, bytes]:
        task = await self.task_of_agent(agent)
        return await self.read_file(task.id, file_id, offset, size)

    async def agent_may_attach(
        self, agent: AgentLink, files: Sequence[StagedFile]
    ) -> Task:
        """The agent's task, if the agent may attach these files to it now, before any of their bytes come: during
        its stay (`check_agent_writes`), within the task's room, the files of its own they'd replace not counted."""
        task, by, stored = await self._attaching(agent)
        place(task.id, files, stored, by)
        return task

    async def agent_attach(
        self, agent: AgentLink, upload: Upload
    ) -> list[Attached] | None:
        """Adds the files of the agent's upload to its task, all at once, signed by the agent of the workflow it acts as,
        as its notes are. Each goes where `place` says: a name the same signer attached before replaces its file
        in the same transaction. Checked again and committed with the board locked: the task can't leave the agent's
        stay, nor take other files, in between. None, with nothing attached, for an upload that is gone."""
        async with self._lock:
            task, by, stored = await self._attaching(agent)
            if task.id != upload.task_id:
                raise InvalidTask(
                    f"These files were for #{upload.task_id}, and you are linked to #{task.id} now: nothing was attached."
                )
            placed: list[Placement] = place(task.id, upload.files, stored, by)
            replacing = [p.replaces.id for p in placed if p.replaces is not None]
            added = await self._store().commit(
                upload.id,
                task.id,
                [p.name for p in placed],
                replacing,
                self._clock(),
                by,
            )
        if added is None:
            return None
        self._changed()
        # A repeat of a commit that stopped half way finds the files it attached: none replaces itself.
        return [
            Attached(
                file,
                p.replaces if p.replaces is None or p.replaces.id != file.id else None,
            )
            for file, p in zip(added, placed, strict=True)
        ]

    async def _attaching(self, agent: AgentLink) -> tuple[Task, str, list[TaskFile]]:
        """The task the agent attaches files to, who signs them, and the files it holds."""
        self._store()
        task = await self.task_of_agent(agent)
        if task.archived:
            raise TaskArchived(f"#{task.id} is archived: it takes no more files.")
        workflow = await self.workflow_of(task)
        check_agent_writes(task, agent, workflow)
        by = _signer(task, agent, workflow, "attach files")
        return task, by, await self._store().of_task(task.id)

    def _uploads(
        self,
        task_id: int | None,
        stored: Sequence[TaskFile],
        files: Sequence[FileUpload],
    ) -> list[FileUpload]:
        """The files as they are stored: within the limits, with clean names, unique in the task."""
        self._store()
        check_room(task_id, stored, files)
        taken = [f.name for f in stored]
        uploads = []
        for file in files:
            name = unique_name(clean_name(file.name), taken)
            taken.append(name)
            uploads.append(
                FileUpload(name, clean_content_type(file.content_type), file.data)
            )
        return uploads

    async def _file_of(self, task_id: int, file_id: int) -> TaskFile:
        """The file, if it belongs to the task: one lookup, for every chunk an agent fetches."""
        file = await self._files.get(file_id) if self._files else None
        if file is None or file.task_id != task_id:
            await self.task(task_id)  # an unknown task says so
            raise TaskFileNotFound("No such file.")
        return file

    def _store(self) -> TaskFileRepository:
        if self._files is None:
            raise InvalidTask("This board keeps no files.")
        return self._files

    async def _forget(self, task_id: int) -> None:
        """What goes with a deleted task: its notes, files and history."""
        await self._notes.delete_task(task_id)
        if self._files is not None:
            await self._files.delete_task(task_id)
        if self._events is not None:
            await self._events.delete_task(task_id)

    async def delete(self, task_id: int) -> None:
        """Deleting a parent deletes its subtasks first. Deleting a subtask releases the tasks that came after it."""
        async with self._lock:
            task = await self.task(task_id)
            gone = [*(await self._children(task_id, task.project_id)), task]
            await self._tasks.delete_many([t.id for t in gone])
            for t in gone:
                await self._forget(t.id)
        self._changed()
        for t in gone:
            for hear_delete in self._delete_listeners:
                hear_delete(t)
        if task.parent_id is not None:
            self._family_changed(task.parent_id)

    # Subtasks

    async def subtasks(self, parent_id: int) -> list[Task]:
        """The parent's subtasks, in the order they were added."""
        return await self._children(parent_id)

    async def family(self, task_id: int) -> tuple[Task, list[Task]] | None:
        """The parent and its subtasks, from the parent or any subtask; None for a task with neither."""
        task = await self.task(task_id)
        parent = await self.task(task.parent_id) if task.parent_id is not None else task
        subtasks = await self._children(parent.id, parent.project_id)
        return (parent, subtasks) if subtasks else None

    async def split(
        self,
        parent_id: int,
        plan: Sequence[SubtaskDraft],
        started: Collection[int] = (),
        by: AgentLink | None = None,
    ) -> list[Task]:
        """Adds the plan's subtasks to a task in a column that splits (Scoping), all of them or none, on the subtask
        workflow its workflow names, in that workflow's first column (Ready). Splitting again replaces the plan:
        the subtasks that haven't started go, and every other one stays as it is, started meaning it left that
        column, had an agent, or had a session (`started`). A new subtask waits for a kept one only when its draft's
        `after` names it. A kept subtask that came after a removed one loses that link; a note signed work says who
        replaced the plan and what became of its subtasks. An agent splitting its task (`by`) must still be in the stay
        it was linked for."""
        drafts = self._plan(plan)
        # Asking the project's sandbox takes a round-trip: never with the board locked.
        await self._check_can_split(await self._on_board(parent_id))
        async with self._lock:
            parent = await self._on_board(parent_id)
            workflow = await self.workflow_of(parent)
            if by is not None:
                check_agent_writes(parent, by, workflow)
            if not (column := workflow.column(parent.stage)) or not column.split:
                raise InvalidTask(
                    f"#{parent.id} is in {workflow.label(parent.stage)}: a task splits only from {columns}."
                    if (columns := split_columns(workflow))
                    else f"#{parent.id} can't be split: its workflow has no column where a task splits."
                )
            _check_one_level(parent)
            subtasks = await self._subtask_workflow(parent)
            old = await self._children(parent.id, parent.project_id)
            removed = [
                t for t in old if _untouched(t, subtasks) and t.id not in started
            ]
            kept = [t for t in old if t not in removed]
            self._check_kept_links(parent, drafts, kept, removed)
            gone = {t.id for t in removed}
            first = [
                t
                for t in await self._column(parent.project_id, subtasks.first)
                if t.id not in gone
            ]
            ranks = [
                (first[-1].rank if first else 0.0) + GAP * (i + 1)
                for i in range(len(drafts))
            ]
            now = self._clock()
            # A split's subtasks are the parent's owner's: an agent splits, for whoever the task belongs to.
            added = await self._tasks.add_subtasks(
                parent,
                drafts,
                subtasks.first,
                ranks,
                now,
                [t.id for t in removed],
                workflow_id=subtasks.id,
                owner_id=parent.owner_id,
            )
            for subtask in removed:
                await self._forget(subtask.id)
            note = None
            if old:
                stages = [(t, await self._kept_stage(t)) for t in kept]
                cut = {
                    t.id: sorted(gone & set(t.after))
                    for t in kept
                    if gone & set(t.after)
                }
                body = _replaced_note(
                    _actor(workflow, parent, by), stages, removed, added, cut
                )
                note = await self._notes.add(
                    parent.project_id, parent.id, WORK, NoteKind.NOTE, body, now
                )
        self._changed()
        for subtask in removed:
            for hear_delete in self._delete_listeners:
                hear_delete(subtask)
        for subtask in added:
            for hear_create in self._create_listeners:
                hear_create(subtask)
        if note is not None:
            self._noted(parent, note)
        self._family_changed(parent.id)
        return added

    def _check_kept_links(
        self,
        parent: Task,
        drafts: Sequence[SubtaskDraft],
        kept: Sequence[Task],
        removed: Sequence[Task],
    ) -> None:
        """A plan's `after` ids name kept subtasks only, and the kept and the new subtasks together are at most
        MAX_SUBTASKS."""
        staying, going = {t.id for t in kept}, {t.id for t in removed}
        for draft in drafts:
            for other in draft.after:
                if other in going:
                    raise InvalidTask(
                        f"#{other} hasn't started, so this plan replaces it: name its position in the plan instead."
                    )
                if other not in staying:
                    raise InvalidTask(
                        f"#{other} isn't a subtask of #{parent.id}: a subtask comes after its siblings only."
                    )
        if len(kept) + len(drafts) > MAX_SUBTASKS:
            raise InvalidTask(
                f"A task splits into at most {MAX_SUBTASKS} subtasks; #{parent.id} keeps {len(kept)} and this plan has {len(drafts)}."
            )

    async def _kept_stage(self, subtask: Task) -> str:
        """Where a kept subtask stands, for the note: its column, and ', landed' once its work has."""
        label = (await self.workflow_of(subtask)).label(subtask.stage)
        return f"{label}, landed" if await self._landed(subtask) else label

    async def add_subtask(
        self,
        parent_id: int,
        title: str,
        description: str = "",
        after: Iterable[int] = (),
        who: str | None = None,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Task:
        """You add a subtask, in the first column of its subtask workflow (Ready), after siblings of yours, to a top-level
        task at any stage until it has landed: see `adding` for what it does to the task, and `_add_subtask`.
        `who` adds it in your place, as the parent's note names it ("The project coordinator"): its add resets none
        of the parent's counts and counts as no send-back, and a parent in a column that splits (Scoping) refuses it, as
        it does an agent's. It is yours, `owner_id`, else its parent owner's: one an agent or a coordinator adds is.
        `idempotency_key` names the work that adds it (`proposal:<organisation>:<id>`): a repeat gets the subtask the first
        add made, and changes nothing, also once the parent is archived."""
        return (
            await self._add_subtask(
                parent_id,
                title,
                description,
                after,
                None,
                who,
                owner_id,
                idempotency_key,
            )
        ).subtask

    async def agent_add_subtask(
        self,
        agent: AgentLink,
        title: str,
        description: str = "",
        after: Iterable[int] = (),
    ) -> AddedSubtask:
        """An agent of a top-level task adds a subtask to it, during the stay it was linked for, as you do
        from the task's panel: the task goes back to its go column when it is past it, and the agent's session, like the
        task's others, ends. One that moves the task back counts as a send-back. A column that splits (Scoping) takes
        its whole plan with `split`. A subtask's agent adds a sibling to its parent's family instead: the
        parent is treated as for its own agents' add, except that no send-back is counted, and the subtask and its
        session carry on."""
        return await self._add_subtask(None, title, description, after, agent)

    async def _add_subtask(
        self,
        parent_id: int | None,
        title: str,
        description: str,
        after: Iterable[int],
        by: AgentLink | None,
        named: str | None = None,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> AddedSubtask:
        """Adds the subtask to the top-level task, under the board's lock, with everything it does to the task: from its
        go column on, the task waits for the subtask to land in its go column and gets its final review again, its live
        sessions stop and are unlinked, and a note signed work says who added it. Left of its go column, nothing moves. The
        first subtask of a task that built on a branch of its own makes that branch its family branch. Listeners hear it
        once the board is unlocked, so the conductor releases the subtask. `by`: the agent adding it."""
        title, description = _title(title), _description(description)
        own: Task | None = None
        if by is not None:
            found = await self.task_of_agent(by)
            if found.parent_id is not None:
                own = found
            parent_id = found.parent_id if own is not None else found.id
        assert parent_id is not None
        if (
            idempotency_key is not None
            and (made := await self._tasks.with_key(idempotency_key)) is not None
        ):
            # Added already: whatever became of the parent since (a column that refuses adds, or archived), nothing
            # changes.
            if made.parent_id != parent_id:
                raise InvalidTask(
                    f"That key added #{made.id}, a subtask of another task."
                )
            parent = await self.task(parent_id)
            return AddedSubtask(made, parent, parent)
        # Asking the project's sandbox takes a round-trip: never with the board locked.
        await self._check_can_split(await self._on_board(parent_id))
        async with self._lock:
            parent = await self._on_board(parent_id)
            workflow = await self.workflow_of(parent)
            who = (
                named
                if named is not None and by is None
                else _actor(workflow, parent, by)
            )
            if own is not None:
                # The stay is the subtask's; the session acts as the agent it was started as, on the subtask's workflow.
                own = await self._on_board(own.id)
                own_workflow = await self.workflow_of(own)
                assert by is not None  # a subtask's own agent adds the sibling
                check_agent_writes(own, by, own_workflow)
                who = f"#{own.id}'s {_agent_label(own_workflow, family_signer(own, by, own_workflow))}"
            elif by is not None:
                check_agent_writes(parent, by, workflow)
                if (column := workflow.column(parent.stage)) and column.split:
                    raise InvalidTask(
                        f"In {column.label}, give the whole plan to `task_split`: it keeps the subtasks that have started and replaces the others."
                    )
            elif (
                named is not None
                and (column := workflow.column(parent.stage))
                and column.split
            ):
                # Someone in your place (a coordinator) never adds one there: the next split would replace it.
                raise InvalidTask(
                    f"#{parent.id} is in {column.label}, where its subtasks come from its plan as a whole: a subtask added "
                    "now would be replaced by its next split."
                )
            siblings = await self._children(parent.id, parent.project_id)
            if idempotency_key is not None:
                made = next(
                    (t for t in siblings if t.idempotency_key == idempotency_key), None
                )
                if made is not None:
                    return AddedSubtask(
                        made, parent, parent
                    )  # added already: nothing changes
            built = None
            if (
                parent.family_branch is None
                and not siblings
                and self._target_rules is not None
            ):
                built = await self._target_rules.built(parent.id)
            plan = adding(parent, workflow, len(siblings), built)
            if plan.error is not None:
                raise InvalidTask(plan.error)
            await self._check_not_busy(parent)
            subtasks = await self._subtask_workflow(parent)
            links = check_after(parent.id, 0, after, {t.id: t.after for t in siblings})
            waiting = tuple(
                [t.id for t in siblings if t.id in links and not await self._landed(t)]
            )
            last = await self._tasks.last_rank(parent.project_id, subtasks.first)
            rank = (last or 0.0) + GAP
            now = self._clock()
            changes: dict = {}
            if plan.fixes_family:
                assert built is not None  # what fixes its family
                changes["family_branch"] = built.branch
            if plan.stops:
                changes.update(agents=(), stays={})
            # The parent is saved first: a family branch fixed with no subtask is harmless, a subtask with none is not.
            counts: dict[str, Any] = {}
            if plan.back:
                if by is None:
                    counts = _reset(parent, workflow) if named is None else {}
                elif own is None:
                    counts = {"send_backs": parent.send_backs + bool(plan.moves_to)}
            changed = dataclasses.replace(parent, **changes)
            if plan.moves_to is not None:
                now_parent = await self._enter(
                    changed, workflow, plan.moves_to, None, counts, False, BY_WORK
                )
            elif plan.stops or changes or counts:
                now_parent = await self._save(dataclasses.replace(changed, **counts))
            else:
                now_parent = parent
            # Yours when you add it; an agent's, or one added with no one named, is the parent's owner's.
            [added] = await self._tasks.add_subtasks(
                parent,
                [
                    SubtaskDraft(
                        title, description, links, idempotency_key=idempotency_key
                    )
                ],
                subtasks.first,
                [rank],
                now,
                workflow_id=subtasks.id,
                owner_id=(owner_id if by is None else None) or parent.owner_id,
            )
            note = None
            if plan.back:
                body = _added_note(
                    who,
                    added,
                    now_parent,
                    workflow,
                    built.branch if plan.fixes_family and built is not None else None,
                )
                note = await self._notes.add(
                    parent.project_id, parent.id, WORK, NoteKind.NOTE, body, now
                )
        self._changed()
        result = AddedSubtask(
            added, parent, now_parent, plan.back, own is not None, waiting
        )
        if result.moved:
            for hear_move in self._move_listeners:
                hear_move(now_parent, parent)
        if plan.stops:
            for agent in parent.agents:
                for hear_unlink in self._unlink_listeners:
                    hear_unlink(now_parent, agent)
            if not result.moved:
                for hear_halt in self._halt_listeners:
                    hear_halt(now_parent)
        if note is not None:
            self._noted(now_parent, note)
        for hear_create in self._create_listeners:
            hear_create(added)
        self._family_changed(parent.id)
        return result

    # Owners

    async def hand_over(self, task_id: int, owner_id: str) -> Task:
        """The task belongs to `owner_id` from now on, archived or not: the owner change listeners hear it once it is
        saved, when the owner changed. Raises TaskNotFound."""
        async with self._lock:
            task = await self._tasks.get(task_id)
            if task is None:
                raise TaskNotFound(task_id)
            saved = await self._save(dataclasses.replace(task, owner_id=owner_id))
        if task.owner_id != owner_id:
            for hear in self._owner_listeners:
                try:
                    hear(saved, task.owner_id)
                except Exception:
                    log.exception("an owner change listener failed on #%s", task_id)
        return saved

    async def owned_by(self, owner_id: str) -> list[Task]:
        """Every task of `owner_id`, archived or not."""
        return [t for t in await self._all() if t.owner_id == owner_id]

    async def owners(self) -> set[str]:
        """Everyone who owns a task, archived or not."""
        return {t.owner_id for t in await self._all() if t.owner_id is not None}

    async def set_after(self, task_id: int, after: Iterable[int]) -> Task:
        """The siblings a subtask comes after. A link that would close a loop is refused with the way round."""
        async with self._lock:
            task = await self._on_board(task_id)
            if task.parent_id is None:
                raise InvalidTask(
                    f"#{task.id} isn't a subtask: only subtasks come after others."
                )
            siblings = await self._children(task.parent_id, task.project_id)
            links = check_after(
                task.parent_id, task.id, after, {t.id: t.after for t in siblings}
            )
            saved = await self._save(dataclasses.replace(task, after=links))
        self._family_changed(task.parent_id)
        return saved

    async def set_parallel(self, task_id: int, parallel: int) -> Task:
        """How many of the task's subtasks may be in flight at once, from 1 to 10."""
        parallel = check_parallel(parallel)
        async with self._lock:
            task = await self._on_board(task_id)
            if task.parent_id is not None:
                raise InvalidTask(
                    f"#{task.id} is a subtask: set the cap on #{task.parent_id}, its parent."
                )
            saved = await self._save(dataclasses.replace(task, parallel=parallel))
        self._family_changed(task.id)
        return saved

    def _plan(self, plan: Sequence[SubtaskDraft]) -> list[SubtaskDraft]:
        if not plan:
            raise InvalidTask("A plan needs at least one subtask.")
        if len(plan) > MAX_SUBTASKS:
            raise InvalidTask(
                f"A task splits into at most {MAX_SUBTASKS} subtasks; this plan has {len(plan)}."
            )
        drafts = []
        for number, draft in enumerate(plan, start=1):
            for position in draft.after_drafts:
                if position == number - 1:
                    raise InvalidTask(f"Subtask {number} can't come after itself.")
                if not 0 <= position < len(plan):
                    count = len(plan)
                    raise InvalidTask(
                        f"Subtask {number} comes after {position + 1}, but the plan has {count} subtask{'s' * (count != 1)}."
                    )
            drafts.append(
                SubtaskDraft(
                    _title(draft.title),
                    _description(draft.description),
                    tuple(sorted(set(draft.after))),
                    tuple(sorted(set(draft.after_drafts))),
                )
            )
        if way := loop(
            {i + 1: [p + 1 for p in d.after_drafts] for i, d in enumerate(drafts)}
        ):
            first, *rest = way
            round_ = f"subtask {first} comes after " + ", which comes after ".join(
                str(p) for p in rest
            )
            raise InvalidTask(
                f"The plan's `after:` lines go round in a loop: {round_}. Drop one of these links."
            )
        return drafts

    async def _check_can_split(self, task: Task) -> None:
        """One level only, and subtasks build on branches of their own: the project must be a git repository, as what
        holds it says. Called without the lock: the answer takes a round-trip."""
        _check_one_level(task)
        try:
            is_git = await self._projects.is_git(task.project_id)
        except ConnectionError as error:
            raise InvalidTask(
                f"Couldn't check that the project's repository is a git repository: {error}"
            ) from error
        if not is_git:
            raise InvalidTask(
                "The project's repository isn't a git repository: subtasks build on branches of their own, so its tasks "
                "can't be split."
            )

    async def _check_not_busy(self, parent: Task) -> None:
        """What only the runs know of a task that takes a subtask: its landing or discard isn't running, and
        no build is cutting the checkout its branch is made in (the subtask's family branch would be named like it)."""
        if self._target_rules is None:
            return
        if await self._landed(parent):
            raise InvalidTask(f"#{parent.id} has landed: it takes no new subtasks.")
        if reason := await self._target_rules.landing(parent.id):
            what = (
                "its work is being discarded"
                if reason == DISCARDING
                else "it is landing"
            )
            raise InvalidTask(f"#{parent.id} takes no new subtasks while {what}.")
        if parent.family_branch is None and await self._target_rules.refusal(parent.id):
            raise InvalidTask(
                f"#{parent.id}'s build is cutting its checkout right now: add the subtask once it has, or stop the build."
            )

    async def _children(
        self, parent_id: int, project_id: int | None = None
    ) -> list[Task]:
        """The parent's subtasks, from its project's tasks (`project_id`, else the parent's)."""
        if project_id is None:
            if (parent := await self._tasks.get(parent_id)) is None:
                return []
            project_id = parent.project_id
        return sorted(
            (
                t
                for t in await self._tasks.of_project(project_id)
                if t.parent_id == parent_id
            ),
            key=lambda t: t.id,
        )

    async def project_ids(self) -> list[int]:
        """The board's projects: the projects of its workspace."""
        return await self._projects.ids()

    async def _all(self, project_id: int | None = None) -> list[Task]:
        """Every task of the board's projects, archived ones included, the projects read side by side; only those of
        `project_id` when given (none when it is not a project of the board)."""
        read = await asyncio.gather(
            *(
                self._tasks.of_project(project)
                for project in await self._projects.ids()
                if project_id is None or project == project_id
            )
        )
        return [task for tasks in read for task in tasks]

    def _family_changed(self, parent_id: int) -> None:
        for hear_family in self._family_listeners:
            hear_family(parent_id)

    # Archiving

    async def archive(self, task_id: int, by: Actor | None = None) -> Task:
        """You take a finished task off the board: only from a final column of its workflow (Done), and not while its
        landing runs. Its agents are unlinked, and listeners end its sessions. See `archive_with_subtasks`."""
        return (await self.archive_with_subtasks(task_id, by)).task

    async def archive_with_subtasks(
        self, task_id: int, by: Actor | None = None
    ) -> Archived:
        """`archive`, and what became of the task's subtasks: those in a final column that landed or had
        nothing to land leave with it, the others stay on the board. A subtask is refused while its parent isn't done:
        it is archived with it."""
        return await self._archive(task_id, by_hand(by), self._clock())

    async def archive_all(
        self, task_ids: Iterable[int], by: Actor | None = None
    ) -> tuple[list[Archived], dict[int, str]]:
        """You archive several tasks at once: the ones archived, each with the subtasks that went with it and the ones
        that stayed, and why each of the others was skipped. Parents go first, so a subtask asked for along with its
        parent leaves with it, as in the board, instead of being archived on its own."""
        archived: list[Archived] = []
        skipped: dict[int, str] = {}
        task_ids = list(task_ids)
        parents = {
            task_id: t.parent_id for task_id, t in (await self.find(task_ids)).items()
        }
        left: set[int] = set()  # subtasks that left with a parent
        stayed: set[int] = set()  # subtasks a parent left on the board, with the reason
        ordered = sorted(
            dict.fromkeys(task_ids),
            key=lambda task_id: parents.get(task_id) is not None,
        )
        for task_id in ordered:
            if task_id in left:
                continue
            try:
                done = await self.archive_with_subtasks(task_id, by)
            except TaskNotFound:
                skipped[task_id] = "No such task."
            except InvalidTask as refusal:
                if task_id not in stayed:
                    skipped[task_id] = str(refusal)
            else:
                archived.append(done)
                left.update(t.id for t in done.with_it)
                stayed.update(done.stayed)
        return archived, skipped

    async def archive_stale(self, now: datetime) -> list[Task]:
        """The work service archives each task in a final column (Done) for longer than the delay you set that landed or had
        nothing to land, with the subtasks that go with it. A subtask whose parent is on the board waits
        for it. Never one whose sandbox and files hold the only copy of its work (`ArchiveRules.auto_archivable`), nor
        such a subtask with its parent. Nothing while the delay is off. Every task archived."""
        days = (await self.settings()).archive_after_days
        if days is None:
            return []
        due = now - timedelta(days=days)
        archived: list[Task] = []
        workflows = await self._all_workflows()
        for task in await self.tasks():
            if (
                not _final(await self._resolve(task, workflows), task.stage)
                or _entered(task) > due
            ):
                continue
            if (
                task.parent_id is not None
                and not (await self._archiving(task, workflows)).sweep
            ):
                continue
            if not await self._rules.auto_archivable(task.id):
                continue
            # Unless it left its column meanwhile, and maybe came back.
            unmoved = lambda t, seen=_entered(task): _entered(t) == seen
            try:
                done = await self._archive(task.id, BY_WORK, now, still=unmoved)
            except (InvalidTask, TaskNotFound):
                continue  # including a subtask that left with its parent earlier in this sweep
            archived += [done.task, *done.with_it]
        return archived

    async def unarchive(self, task_id: int, by: Actor | None = None) -> Task:
        """Puts an archived task back on the board, in its final column (Done) as its newest arrival: its time there
        starts again, so the column lists it first and the work service leaves it there for another delay. The subtasks that
        left with it come back too, after it, in their own final columns."""
        async with self._lock:
            task = await self.task(task_id)
            if not task.archived:
                raise InvalidTask(f"#{task.id} isn't archived.")
            now = self._clock()
            leaving = [
                t
                for t in await self._children(task.id, task.project_id)
                if t.archived
                and (t.archived_at, t.archived_by)
                == (task.archived_at, task.archived_by)
            ]
            tails: dict[str, float] = {}
            back: list[Task] = []
            for coming in [task, *leaving]:
                if coming.stage not in tails:
                    tails[coming.stage] = (
                        await self._tasks.last_rank(coming.project_id, coming.stage)
                        or 0.0
                    )
                tails[coming.stage] += GAP
                back.append(
                    dataclasses.replace(
                        coming,
                        archived_at=None,
                        archived_by=None,
                        rank=tails[coming.stage],
                        stage_since=now,
                        updated_at=now,
                    )
                )
            # Its family comes back at once, for every reader, with its history.
            back = await self._save_all(
                back,
                [
                    self._event(coming, EventKind.UNARCHIVED, by_hand(by))
                    for coming in back
                ],
            )
        for returned in back:
            for hear_unarchive in self._unarchive_listeners:
                hear_unarchive(returned)
        return back[0]

    async def _archiving(self, task: Task, workflows: dict[int, Workflow]) -> Archiving:
        """What the rules of subtasks say of archiving `task`, given its parent as it is now."""
        parent = (
            await self._tasks.get(task.parent_id)
            if task.parent_id is not None
            else None
        )
        return archiving(
            task,
            parent,
            await self._resolve(parent, workflows) if parent is not None else None,
        )

    async def _archive(
        self,
        task_id: int,
        actor: Doer,
        at: datetime,
        still: Callable[[Task], bool] = lambda task: True,
    ) -> Archived:
        by = actor.author  # `Task.archived_by`: "you" or "work"
        # What the landings say of the subtasks is asked before the lock is taken: they read the board.
        verdicts = await self._verdicts(
            task_id, await self._all_workflows(), by_work=by == WORK
        )
        async with self._lock:
            task = await self.task(task_id)
            if task.archived:
                raise InvalidTask(f"#{task.id} is archived already.")
            workflows = await self._all_workflows()
            workflow = await self._resolve(task, workflows)
            if not _final(workflow, task.stage):
                finals = " or ".join(
                    column.label for column in workflow.columns if column.final
                )
                raise InvalidTask(
                    f"Only tasks in {finals} can be archived; #{task.id} is in {workflow.label(task.stage)}."
                )
            rule = await self._archiving(task, workflows)
            if rule.error is not None:
                raise InvalidTask(rule.error)
            if by == WORK and not rule.sweep:
                raise InvalidTask(f"#{task.id} is archived with its parent.")
            if not still(task):
                raise InvalidTask(f"#{task.id} changed meanwhile.")
            if reason := await self._rules.refusal(task.id):
                raise InvalidTask(reason)
            going, stayed = await self._leaving_with(task, workflows, verdicts)
            now = self._clock()
            gone = [
                dataclasses.replace(
                    t,
                    archived_at=at,
                    archived_by=by,
                    agents=(),
                    stays={},
                    updated_at=now,
                )
                for t in [task, *going]
            ]
            # Its family leaves at once, for every reader, with its history.
            gone = await self._save_all(
                gone,
                [self._event(archived, EventKind.ARCHIVED, actor) for archived in gone],
            )
        for archived in gone:
            for hear_archive in self._archive_listeners:
                hear_archive(archived)
        return Archived(gone[0], tuple(gone[1:]), stayed)

    async def _verdicts(
        self, parent_id: int, workflows: dict[int, Workflow], by_work: bool
    ) -> dict[int, tuple[str, str | None]]:
        """For each subtask on the board of a task about to be archived: the stage it is in and why it stays on the
        board, or None when it goes with the task, in a final column having landed or had nothing to land. `by_work`:
        the work service archives the task by itself, with only the subtasks that it may archive by itself."""
        verdicts: dict[int, tuple[str, str | None]] = {}
        for subtask in await self._children(parent_id):
            if subtask.archived:
                continue
            workflow = await self._resolve(subtask, workflows)
            if not _final(workflow, subtask.stage):
                why = f"It is in {workflow.label(subtask.stage)}."
            elif reason := await self._rules.refusal(subtask.id):
                why = reason
            elif not await self._rules.finished(subtask.id):
                why = NOT_LANDED
            elif by_work and not await self._rules.auto_archivable(subtask.id):
                why = ONLY_COPY
            else:
                why = None
            verdicts[subtask.id] = (subtask.stage, why)
        return verdicts

    async def _leaving_with(
        self,
        task: Task,
        workflows: dict[int, Workflow],
        verdicts: Mapping[int, tuple[str, str | None]],
    ) -> tuple[list[Task], dict[int, str]]:
        """The subtasks of a task being archived that go with it, and why each of the others stays on the board. A subtask
        that changed column, or was added, since the landings were asked stays."""
        going: list[Task] = []
        stayed: dict[int, str] = {}
        for subtask in await self._children(task.id, task.project_id):
            if subtask.archived:
                continue
            stage, why = verdicts.get(subtask.id, (None, "It changed meanwhile."))
            if stage != subtask.stage:
                why = "It changed meanwhile."
            if why is None:
                going.append(subtask)
            else:
                stayed[subtask.id] = why
        return going, stayed

    # Settings

    async def settings(self) -> WorkflowSettings:
        """The saved settings, with Standard's send-back limit: each workflow holds its own now."""
        settings = await self._settings.load()
        standard = await self._workflows.standard()
        return (
            settings
            if standard is None
            else dataclasses.replace(settings, send_back_limit=standard.send_back_limit)
        )

    async def save_settings(self, settings: WorkflowSettings) -> WorkflowSettings:
        """Saves the usage threshold and the archive delay. The send-back limit is each workflow's own, set with the
        workflow: the one given here is stored as it is and changes no workflow. Raises SettingsChanged when someone saved
        them since `settings` was read."""
        if (
            type(settings.usage_threshold) is not int
            or not 1 <= settings.usage_threshold <= 100
        ):
            raise InvalidTask("Usage threshold must be between 1 and 100 percent.")
        days = settings.archive_after_days
        if days is not None and not 1 <= days <= MAX_ARCHIVE_DAYS:
            raise InvalidTask(
                f"Archive Done tasks after 1 to {MAX_ARCHIVE_DAYS} days, or turn it off."
            )
        saved = await self._settings.save(settings)
        self._changed()
        return saved

    async def _column(self, project_id: int, stage: str) -> list[Task]:
        """The project's tasks on the board in that column, whatever their workflow, in order: ranks are per project and
        column."""
        column = (
            t
            for t in await self._tasks.of_project(project_id)
            if t.stage == stage and not t.archived
        )
        return sorted(column, key=lambda t: (t.rank, t.id))

    async def _save(self, task: Task) -> Task:
        [saved] = await self._tasks.save_many(
            [dataclasses.replace(task, updated_at=self._clock())]
        )
        self._changed()
        return saved

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()


def _made(task: Task, made_from: str | None) -> Task:
    """The task, its new branch made from `made_from` when its build made one."""
    return (
        dataclasses.replace(task, made_from=made_from)
        if task.new_branch and made_from
        else task
    )


def _still_in(
    task: Task, workflow: Workflow, expect: str | None, entered: datetime | None
) -> None:
    """Refuses a change the work service decided on when the task was in `expect` since `entered`, once it no longer is."""
    if expect is not None and task.stage != expect:
        raise InvalidTask(f"#{task.id} is no longer in {workflow.label(expect)}.")
    if entered is not None and task.stage_since != entered:
        raise InvalidTask(
            f"#{task.id} left {workflow.label(task.stage)} and came back meanwhile."
        )


def _unchanged(
    task: Task, workflow: Workflow, expect: str | None, unchanged_since: datetime | None
) -> None:
    """Refuses a change you approved when the task was in `expect`, last saved at `unchanged_since`, once it
    moved or was saved again: TaskChanged, and nothing changes."""
    if expect is not None and task.stage != expect:
        raise TaskChanged(
            f"#{task.id} moved from {workflow.label(expect)} to {workflow.label(task.stage)} meanwhile."
        )
    if unchanged_since is not None and task.updated_at != unchanged_since:
        raise TaskChanged(f"#{task.id} changed meanwhile.")


def _reset(task: Task, workflow: Workflow | None) -> dict:
    """The counts that hold a task, as you leave them by stepping in: none, and neither its agents' disagreement nor a
    pull request merged on the forge holds it any more. Their votes stay until it changes column: an agent
    you resume may change its own."""
    return {
        "send_backs": 0,
        "edge_counts": {},
        "disputed": False,
        "merged_pull": None,
        "merged_pull_in": None,
    }


def _entered(task: Task) -> datetime:
    """When the task entered its stage; tasks from before stage history entered it when last updated."""
    return task.stage_since or task.updated_at


def _entry(event: TaskEvent) -> str:
    """The `stage_ops` entry of an event written with a change of its task."""
    return stage_op(event.op, event.task_version) if event.op is not None else ""


def _opens_a_round(workflow: Workflow, source: str, target: str) -> bool:
    """A move from `source` back into `target`, a column that builds: it sends the task back for another round."""
    into = workflow.column(target)
    return (
        into is not None
        and into.builds
        and workflow.column(source) is not None
        and workflow.index(source) > workflow.index(target)
    )


def _review_op(task_id: int, key: str) -> str:
    """The op of a review's move with this idempotency key: the same for each repeat of the call."""
    return hashlib.sha256(f"review:{task_id}:{key}".encode()).hexdigest()[:32]


def _real(event: TaskEvent, task: Task | None) -> bool:
    """The rule for readers: an event of a change is real once marked real, or once its task's `stage_ops` names its
    change; an event recorded on its own is real at once."""
    if event.op is None:
        return True
    return is_real(
        _entry(event), task.stage_ops if task is not None else (), event.real
    )
