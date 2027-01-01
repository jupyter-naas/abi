import dataclasses
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import cached_property
from types import MappingProxyType
from typing import NamedTuple

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.store.ops import STAGE_OPS_KEPT


class By(StrEnum):
    """Who takes an edge. You can always move a task to any column of its workflow."""

    AGENTS = "agents"
    YOU = "you"  # a wait-for-me gate: agents can't take it


@dataclass(frozen=True)
class ColumnAgent:
    """An agent of a column, as the board needs it: the id it signs its notes with, whether it builds, and whether it
    lands, which it does on its own: it never votes."""

    id: str
    builds: bool = False
    lands: bool = False


@dataclass(frozen=True)
class Column:
    id: str  # what agents run `work task move <id>` with, and what `Task.stage` holds
    label: str
    agents: tuple[ColumnAgent, ...] = ()  # none: the column waits for you
    lands: bool = (
        False  # entering it lands the task's branch: `work task land` works here
    )
    final: bool = False  # tasks here can be archived
    split: bool = False  # `work task split` works here
    landing_refusal_limit: int = 3  # in the column that lands: landings git refuses before the work service holds the task
    incoming: bool = (
        False  # tasks from sources land here and wait for you; defaults skip it
    )
    pull_request: bool = False  # entering it opens or updates the task's pull request: no coordinator moves a task here

    @property
    def builds(self) -> bool:
        return any(agent.builds for agent in self.agents)

    @property
    def voters(self) -> tuple[str, ...]:
        """The agents whose forward moves are votes: all but the one that lands, by id."""
        return tuple(agent.id for agent in self.agents if not agent.lands)


@dataclass(frozen=True)
class Edge:
    """A move a workflow allows, from `source` to `target`."""

    source: str
    target: str
    by: By = By.AGENTS
    note: bool = False  # the moving agent must have written a note since the task entered `source`
    approves: bool = False  # taking it records an approval
    limit: int | None = (
        None  # the work service holds the task once it was taken this many times
    )


@dataclass(frozen=True)
class Workflow:
    """A workflow as the board runs it: the columns tasks go through, and the moves between them. Each task keeps
    the one it was created on (`Task.workflow_id`). The workflows domain owns them; the board reads them through
    `WorkflowSource`."""

    id: int
    name: str
    columns: tuple[Column, ...]
    edges: tuple[Edge, ...] = ()
    send_back_limit: int = (
        5  # backward moves by agents in total before the work service holds the task
    )
    subtasks: int | None = (
        None  # the workflow its subtasks follow; without one, its tasks can't be split
    )
    go: str | None = None  # entering this column releases a parent's subtasks
    final_review: str | None = None  # where a parent goes once every subtask has landed
    start: str | None = (
        None  # as a subtask workflow: released subtasks move into this column
    )
    default: bool = False  # the one new projects get

    def column(self, column_id: str) -> Column | None:
        return next((column for column in self.columns if column.id == column_id), None)

    def label(self, column_id: str) -> str:
        """The column's label; its id for a column the workflow doesn't have."""
        column = self.column(column_id)
        return column.label if column else column_id

    def index(self, column_id: str) -> int:
        """Where the column sits from the left; past the last column for one the workflow doesn't have."""
        return next(
            (
                index
                for index, column in enumerate(self.columns)
                if column.id == column_id
            ),
            len(self.columns),
        )

    def named(self, name: str) -> ColumnAgent | None:
        """The agent `name` means: the agent with that id, or the first agent of the column with that id, as clients from
        before workflows name agents."""
        agents = [agent for column in self.columns for agent in column.agents]
        if (agent := next((a for a in agents if a.id == name), None)) is not None:
            return agent
        column = self.column(name)
        return column.agents[0] if column is not None and column.agents else None

    def standing_for(self, column_id: str) -> ColumnAgent | None:
        """The agent work in `column_id` stands for: its own, or in a column without one (Ready), the next column's that
        has one. A task's choice made there is for it."""
        later = self.columns[self.index(column_id) :]
        return next((column.agents[0] for column in later if column.agents), None)

    def edge(self, source: str, target: str) -> Edge | None:
        return next(
            (
                edge
                for edge in self.edges
                if (edge.source, edge.target) == (source, target)
            ),
            None,
        )

    def edges_from(self, source: str) -> tuple[Edge, ...]:
        return tuple(edge for edge in self.edges if edge.source == source)

    def backward(self, edge: Edge) -> bool:
        return self.index(edge.target) < self.index(edge.source)

    @property
    def first(self) -> str:
        """Where a task starts when nothing says otherwise: the first column that isn't Incoming, which only
        tasks from sources, or a stage you name, go to."""
        return next(
            (column.id for column in self.columns if not column.incoming),
            self.columns[0].id,
        )

    @property
    def incoming(self) -> "Column | None":
        """Its Incoming column, found by its flag: a migrated workflow can call it `incoming_2`. None without one."""
        return next((column for column in self.columns if column.incoming), None)

    @property
    def landing(self) -> str | None:
        """The column that lands tasks' branches; None for a workflow whose tasks never land."""
        return next((column.id for column in self.columns if column.lands), None)


@dataclass(frozen=True)
class AgentLink:
    """A live agent working on a task: one agent session, by the id the `Runs` port gave it. An agent works on one
    task at a time."""

    session_id: str


@dataclass(frozen=True)
class AgentStay:
    """Which stage an agent was linked to its task for, and when: it changes the task only while the task is still in
    that stay. An agent you linked by hand follows the task when you move it."""

    stage: str
    since: datetime
    by_hand: bool = False
    # The agent of the workflow the work service started it as: it signs its notes and casts its votes as that agent. None
    # for one you linked by hand, or linked before several agents per column: it acts as its column's first agent.
    agent: str | None = None


@dataclass(frozen=True)
class NewTaskPlan:
    """What `TaskBoard.create` would make of a new task's fields: each one checked and cleaned, and the workflow
    and column it would start in."""

    title: str
    description: str
    links: tuple[str, ...]
    target: str | None
    new_from: str | None
    workflow_id: int
    stage: str
    choice: "AgentChoice | None"


@dataclass(frozen=True)
class AgentChoice:
    """Which agent should work on a task. The board stores it; the runs domain knows what is valid."""

    provider: str
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class Task:
    id: int
    project_id: int
    title: str
    description: str
    links: tuple[str, ...]
    stage: str  # the id of a column of its workflow
    rank: float
    agents: tuple[
        AgentLink, ...
    ]  # the live agents on it, newest first; an agent works on one task at a time
    created_at: datetime
    updated_at: datetime
    choices: Mapping[str, AgentChoice] = field(
        default_factory=dict, hash=False
    )  # by agent id of its workflow
    stage_since: datetime | None = None  # when it entered its stage
    # When it last entered a column with a builds agent (In progress, on Standard): approvals before that don't count.
    in_progress_since: datetime | None = None
    # When it first entered a column with a builds agent or a column that lands, or was created in one: its
    # workflow is fixed from then.
    started_at: datetime | None = None
    send_backs: int = 0  # backward moves agents made, since you last moved it
    landing_refusals: int = 0  # landings git refused since it entered the column that lands, until one lands
    archived_at: datetime | None = (
        None  # off the board since then, still in its final column; None while on the board
    )
    archived_by: str | None = None  # "you" or "work"
    parent_id: int | None = (
        None  # the task it is a subtask of; subtasks have none of their own
    )
    after: tuple[int, ...] = ()  # the siblings it starts after, once each has landed
    parallel: int = 3  # on a parent: how many of its subtasks may be in flight at once
    stays: Mapping[AgentLink, AgentStay] = field(
        default_factory=dict, hash=False
    )  # what each agent was linked for
    # The branch you chose for its work to land on: a local one, or one only a remote has (`origin/release-2.3`). None:
    # the project's default branch: the one set on the project, else the remote's default when the build
    # starts.
    target: str | None = None
    # The branch its build cut its checkout from, once it did: where it lands. It fixes the target. On a parent with a
    # family branch, the branch that one was cut from: where the whole job lands.
    base: str | None = None
    # The remote branch of `base` (`origin/main`) its checkout, or its family branch, was cut from instead:
    # what the work is compared with. None when cut from the local branch, or before.
    base_remote: str | None = None
    # On a split task: the branch its subtasks build on and land on, named like its own task branch when the
    # first subtask's build started cutting, so renaming it later changes nothing. The whole job lands from it, through
    # the parent. None before then, and on families whose subtasks landed straight on the parent's base.
    family_branch: str | None = None
    # With `new_branch`, `target` names a branch it makes when its build starts, from `new_from` (None: the project's default
    # branch), and pushes once it lands, for a pull request. `made_from` is the branch its build made
    # it from: None until then, and for a branch of that name that was there already, used as it is. On a parent, its
    # first subtask's build makes it, then the family branch from it.
    new_branch: bool = False
    new_from: str | None = None
    made_from: str | None = None
    lands: bool = (
        True  # False: its work never lands; Done keeps its sandbox until you discard it
    )
    landed: bool = False  # its branch landed: whether it lands can't change any more
    # The workflow it follows, fixed when it is created: its project's, or for a subtask, its parent workflow's
    # subtask workflow. None only for a task made with no workflow: it follows its project's, else the default.
    workflow_id: int | None = None
    # How many times agents took each edge (source, target) since you last moved it: an edge's `limit` holds the task.
    edge_counts: Mapping[tuple[str, str], int] = field(default_factory=dict, hash=False)
    # The forward moves the agents of its column voted for during this stay, by agent id: it moves once every
    # agent started during the stay voted for the same column. Entering a column clears them.
    votes: Mapping[str, str] = field(default_factory=dict, hash=False)
    disputed: bool = False  # its column's agents voted for different columns: it is held until you step in
    # Its pull request was merged on the forge while it was in a column it doesn't land from: the number, and
    # that column. It is held until you step in; its agents' moves and the work service's keep it.
    merged_pull: int | None = None
    merged_pull_in: str | None = None
    # What was done, how to check it and what's left, like a pull request's description: Markdown, "" while
    # there is none. Its agents write it during their stay, and you may edit or clear it: each write replaces the last.
    summary: str = ""
    summary_by: str | None = (
        None  # the agent of the workflow that signed it, or "you"; None while there is none
    )
    summary_at: datetime | None = None
    # The schedule that made it and the due time it was made for: fixed when it is created. Deleting the schedule
    # keeps both; the board says the schedule is gone.
    schedule_id: int | None = None
    scheduled_for: datetime | None = None
    # The task whose agent made it with `work task new`: fixed when it is created. Deleting that task keeps
    # the number; the board says it is gone.
    from_task_id: int | None = None
    # The principal it belongs to: its creator; a split's or an agent's subtask is its parent's owner's, a schedule's run
    # its schedule's owner's. It can be handed over. None: no one's.
    owner_id: str | None = None
    # The key of the work that made it (a schedule's fire, a proposal, a coordinator's request): a repeat of that work
    # finds the task instead of making a second one. Unique; None for a task made by hand.
    idempotency_key: str | None = None

    # Kept by the store, ignored by equality. `version`: the stored version it was read at; a save of a task changed
    # since is refused (`TaskChanged`), 0 saves over whatever is stored. `stage_ops`: the last `STAGE_OPS_KEPT` changes
    # written with history events, `<op>@<version>` (`store.ops`): an event is real once marked real or named here.
    # `edits`: how many times each text field was edited, the version an edit of it starts from.
    version: int = field(default=0, compare=False)
    stage_ops: tuple[str, ...] = field(default=(), compare=False)
    edits: Mapping[str, int] = field(default_factory=dict, compare=False, hash=False)

    # Read projections resolved by the board; never persisted.
    effective_target: str | None = field(default=None, compare=False)
    effective_base: str | None = field(default=None, compare=False)
    # Its family branch: its own on a parent, its parent's on a subtask.
    effective_family_branch: str | None = field(default=None, compare=False)
    effective_base_remote: str | None = field(
        default=None, compare=False
    )  # the remote branch of `effective_base`
    # Its new branch: its own, or a subtask's parent's.
    effective_new_branch: bool = field(default=False, compare=False)
    effective_new_from: str | None = field(default=None, compare=False)
    effective_made_from: str | None = field(default=None, compare=False)
    target_locked: bool = field(default=False, compare=False)
    # A build in its family is cutting a checkout right now: the branch it lands on can't change until it has.
    target_cutting: bool = field(default=False, compare=False)
    subtask_ids: tuple[int, ...] = field(default=(), compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "choices", MappingProxyType(dict(self.choices)))
        object.__setattr__(self, "stays", MappingProxyType(dict(self.stays)))
        object.__setattr__(
            self, "edge_counts", MappingProxyType(dict(self.edge_counts))
        )
        object.__setattr__(self, "votes", MappingProxyType(dict(self.votes)))
        object.__setattr__(self, "edits", MappingProxyType(dict(self.edits)))
        if len(self.stage_ops) > STAGE_OPS_KEPT:
            raise ValueError(f"A task keeps its last {STAGE_OPS_KEPT} stage ops only.")

    @property
    def archived(self) -> bool:
        return self.archived_at is not None


# Done tasks leave the board on their own after a week, and you can turn it off.
DEFAULT_ARCHIVE_DAYS = 7
MAX_ARCHIVE_DAYS = 365
# How long a task's title and description may be.
MAX_TITLE = 200
MAX_DESCRIPTION = 50_000
# The work service holds a task after 5 send-backs to In progress, and you can set 1 to 20. The guard can't be turned off. Each workflow has its own: this one seeded Standard's.
DEFAULT_SEND_BACK_LIMIT = 5
MAX_SEND_BACK_LIMIT = 20


@dataclass(frozen=True)
class WorkflowSettings:
    """How the board of a workspace runs, as its admins set it; the platform's defaults until they do."""

    archive_after_days: int | None = (
        DEFAULT_ARCHIVE_DAYS  # Done tasks are archived after this long; None: never
    )
    usage_threshold: int = 90
    # Standard's send-back limit, as `TaskBoard.settings` reads it: the workflow editor sets each workflow's own.
    send_back_limit: int = DEFAULT_SEND_BACK_LIMIT
    # The stored version they were read at: a save of settings changed since is refused (`SettingsChanged`). 0: saves
    # over whatever is stored. Equality ignores it.
    version: int = field(default=0, compare=False)


@dataclass(frozen=True)
class Ballot:
    """Where the votes of the agents of a task's column stand. Several agents work side by side in a column: an
    agent's forward move is a vote, and the task moves once every agent started during its stay voted for the same
    column. A backward move needs no vote."""

    votes: Mapping[str, str] = field(
        default_factory=dict, hash=False
    )  # by agent id: the column each voted to move it to
    waiting: tuple[
        str, ...
    ] = ()  # agents started during the stay that are live and haven't voted yet
    # Agents started during the stay that failed or exited without voting: the move waits for them until you restart
    # one or move the task.
    blocked: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "votes", MappingProxyType(dict(self.votes)))

    @property
    def split(self) -> bool:
        """The agents voted for different columns."""
        return len(set(self.votes.values())) > 1

    @property
    def carried(self) -> str | None:
        """The column every started agent voted for, once none is left to vote; None until then."""
        if self.split or self.waiting or self.blocked or not self.votes:
            return None
        return next(iter(self.votes.values()))

    @property
    def voters(self) -> tuple[str, ...]:
        """The agents that voted, by id."""
        return tuple(sorted(self.votes))


@dataclass(frozen=True)
class Taken:
    """An agent taking an edge of its task's workflow: the task before and after, and the approval it recorded on an
    approving edge. A held task keeps the approval and stays where it was. A forward move by one of several agents of
    the column is a vote (`ballot`): the task stays where it is until the others vote for the same column."""

    before: "Task"
    task: "Task"
    approval: "TaskNote | None" = None
    ballot: Ballot | None = None
    voter: str | None = None  # the agent of the workflow that voted, for a forward move

    @property
    def moved(self) -> bool:
        return self.task.stage != self.before.stage


@dataclass(frozen=True)
class Retarget:
    """A started task's work moving onto another branch to land on: a top-level task, with its subtasks
    when it is split. What its sandbox checks before the board saves it."""

    task_id: int
    project_id: int
    old: str  # its base: the branch its work was cut from, or its family branch was
    new: str  # the branch you chose: a local one, one only a remote has (`origin/release-2.3`), or one to make
    create: bool = (
        False  # `new` doesn't exist yet: its sandbox makes it at `old`'s commit
    )
    family_branch: str | None = None
    subtask_ids: tuple[int, ...] = ()
    # Each subtask's base, and whether its work landed, on a family from before family branches: a subtask that cut its
    # checkout, or landed, while the sandbox checked had none of that work checked, so the change must be asked again.
    subtask_states: tuple[tuple[int, str | None, bool], ...] = ()
    # The remote branch of `old` its work was cut from: where the work started is read against it.
    old_remote: str | None = None


@dataclass(frozen=True)
class Retargeted:
    """What the sandbox answered to a change it accepted."""

    base: str  # the local branch the work lands on now: `new`, or the local branch tracking a remote's `new`
    made: str | None = (
        None  # the commit of the local branch it made for the change, if it made one
    )
    # The work branches and the remote branch each remembered, which the change removed: an undo writes them back.
    remotes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Built:
    """Where a task's latest build worked, as the runs domain records it: in a checkout of its own, on
    `branch`, or, with none, in the project checkout, on no branch of its own."""

    branch: str | None = None


@dataclass(frozen=True)
class AddedTask:
    """A task an agent added to its project's Incoming: the new task, the agent's own task it came from, and the
    label of the column it waits in. In a project whose coordinator is on, it is a proposal for the coordinator
    instead (`proposal`, its number), and `task` is None, unless the coordinator couldn't take it: then it was filed at
    once, and `why` says why. With `why` and no `task`, it could be filed neither and was dropped."""

    task: "Task | None"
    origin: "Task"
    column: str
    proposal: int | None = None
    why: str | None = None


@dataclass(frozen=True)
class ProposedTask:
    """What an agent's `work task new` hands its project's coordinator: the project, the task it came from, the
    agent that made it as notes name it ("#N's Builder agent"), its title and description, checked already, and the
    agent's session (`session_id`): its owner's coordinator of the project settles it, when that owner owns the task
    it came from too (`origin_owner`)."""

    project_id: int
    origin_id: int
    by: str
    title: str
    description: str
    session_id: str | None = None
    origin_owner: str | None = None


@dataclass(frozen=True)
class FiledAtOnce:
    """A proposal its coordinator couldn't take, filed in Incoming at once: the task, and why. `task_id` is None
    when it couldn't be filed either, and was dropped: `why` says both."""

    task_id: int | None
    why: str


@dataclass(frozen=True)
class AddedSubtask:
    """A subtask added to a top-level task: the subtask, and the task as it was and as it is. A task at or
    past its go column goes back to wait for it to land (`back`); its live sessions stop (`stopped`), and one that was
    right of the go column moves into it (`moved`). `sibling`: a subtask's agent added it, so the agent's
    session goes on; `waiting` holds the siblings it comes after that haven't landed."""

    subtask: "Task"
    before: "Task"
    parent: "Task"
    back: bool = False
    sibling: bool = False
    waiting: tuple[int, ...] = ()

    @property
    def moved(self) -> bool:
        return self.parent.stage != self.before.stage

    @property
    def stopped(self) -> bool:
        return bool(self.before.agents) and not self.parent.agents

    @property
    def fixed_family(self) -> bool:
        """Its built branch became its family branch."""
        return (
            self.before.family_branch is None and self.parent.family_branch is not None
        )


@dataclass(frozen=True)
class SubtaskDraft:
    """A subtask about to be added: `after` holds the ids of existing siblings it comes after, `after_drafts` the
    positions (from 0) of the drafts added with it."""

    title: str
    description: str = ""
    after: tuple[int, ...] = ()
    after_drafts: tuple[int, ...] = ()
    idempotency_key: str | None = (
        None  # the work that adds it: a repeat finds the subtask
    )


@dataclass(frozen=True)
class PullWork:
    """A task's pull request, as the runs domain records it, or why it has none: its number and link, its state
    (open, merged or closed), each check's name and state (pending, passing, failing or skipped), and the reason there is
    none or it couldn't be opened. `failed`: opening it failed, and the task waits for a retry."""

    number: int | None = None
    url: str | None = None
    state: str | None = None
    checks: tuple[tuple[str, str], ...] = ()
    reason: str | None = None
    failed: bool = False


@dataclass(frozen=True)
class AgentAtWork:
    """A live run of a task: its agent, its column, its status, and how many starts are `ahead` of it while it waits for
    a free place."""

    agent: str
    column: str
    status: str
    ahead: int | None = None


@dataclass(frozen=True)
class TaskWork:
    """Where a task's work stands, as the runs domain records it: its build's branch, and its landing."""

    branch: str | None = None  # its latest build's branch, in a checkout of its own
    base: str | None = None  # the branch it lands onto
    landing: str | None = (
        None  # landing, landed, failed or conflict: its latest landing, if any
    )
    onto: str | None = None  # the commit it landed onto
    commit: str | None = None  # the commit its work landed as
    landed: bool = False  # in Done, with its branch landed or nothing to land
    landed_at: datetime | None = None
    sessions: int = 0  # how many sessions it had
    pushed_to: str | None = None  # the remote branch its landing pushed: `origin/main`
    # A new branch the task made: the pull request link its push printed, or what became of the branch when
    # it wasn't pushed or deleted, and why.
    pull_request: str | None = None
    branch_note: str | None = None
    pull: PullWork | None = None  # its pull request at the forge, or why it has none
    # The latest landing went through the pull request `pull_number` ("Waiting for checks on PR #N" in
    # `waiting`, while it waits), and why it failed.
    pull_number: int | None = None
    waiting: str | None = None
    landing_error: str | None = None
    agents: tuple[AgentAtWork, ...] = ()  # its live runs, newest first
    # Why it landed with nothing on a branch: "no_repository", its project names none (`TaskLanding.nothing`).
    nothing: str | None = None


@dataclass(frozen=True)
class SecretMasks:
    """A secret a task's project gives its agents, by name, with the strings that count as its value: an agent's
    description, note or plan holding one is refused. `repr` leaves the strings out, so no log prints them."""

    name: str
    masks: tuple[str, ...] = field(repr=False)


class NoteKind(StrEnum):
    NOTE = "note"
    APPROVAL = "approval"


class CommentSide(StrEnum):
    NEW = "new"  # added or unchanged lines: numbered as in the file now
    OLD = "old"  # removed lines: numbered as in the file the task was cut from


@dataclass(frozen=True)
class LineComment:
    """A comment pinned to a file's lines, part of a note. `text` holds the lines as they were when it was made,
    joined by newlines, so it still reads right after the code moves; `commit` is the branch head it was made on."""

    path: str  # relative to the repository's root, with `/`
    side: CommentSide
    line: int  # the first, from 1
    end_line: int  # the last: `line` for one line
    commit: str
    text: str
    body: str  # Markdown


@dataclass(frozen=True)
class TaskNote:
    """Something written on a task for whoever works on it next: review findings, an approval, a landing conflict."""

    id: int
    task_id: int
    author: str  # the agent that wrote it (scoping, build, review, security, qa, landing, agent), "you" or "work"
    kind: NoteKind
    body: str  # Markdown; empty for a note that holds only comments
    created_at: datetime
    # The task whose session wrote it, for a note a subtask's session added to a sibling or its parent. None for
    # one written by the task's own sessions, by you or by the work service: only those count toward the task's gates.
    from_task_id: int | None = None
    comments: tuple[
        LineComment, ...
    ] = ()  # pinned to code lines, in the order they were written
    # Who wrote one signed "you": None for an agent's or the work service's.
    by: Actor | None = None
    # The idempotency key of the call that wrote it (a send back with comments): a repeat finds this note.
    key: str | None = dataclasses.field(default=None, compare=False)


# Who signs what you do by hand (notes, files, moves); an agent signs with its id in the workflow, the work service as
# `work`, the agent id the workflows domain reserves for it.
YOU = "you"
WORK = "work"


@dataclass(frozen=True)
class Doer:
    """Who does something to a task: an agent of its workflow, by its id (`build`, `review`…), `you` (a person,
    `by`, once the service knows who), or `work`: the work service itself."""

    author: str
    by: Actor | None = None

    def same(self, other: "Doer") -> bool:
        """The same agent, or the same person: two people are both `you`."""
        mine, theirs = (
            self.by.id if self.by else None,
            other.by.id if other.by else None,
        )
        return self.author == other.author and mine == theirs


def by_hand(person: Actor | None = None) -> Doer:
    return Doer(YOU, person)


BY_WORK = Doer(WORK)


class EventKind(StrEnum):
    """What a task's history records."""

    MOVED = "moved"  # into another column: `source` to `target`
    EDITED = "edited"  # its title or description: `field`
    ARCHIVED = "archived"
    UNARCHIVED = "unarchived"
    LANDING = "landing"  # landed again by hand: Land or Retry
    DISCARDED = "discarded"  # its work thrown away, in Done with its landing off
    HOLD_LIFTED = "hold_lifted"  # what held it no longer does, as a start by hand lifts it (an approved request)
    LANDING_ON = "landing_on"  # "Lands when done" turned on, by hand
    LANDING_OFF = "landing_off"  # and off


@dataclass(frozen=True)
class TaskEvent:
    """One line of a task's history: what happened, who did it and when.

    An event written with a change of its task (a move, an edit, an archive) carries the change's `op` and the task
    version the change read (`task_version`). It is real once `real` (marked after the task was saved), or once
    `<op>@<task_version>` is in its task's `stage_ops`: until then it is in flight, and an orphan once the task moved past
    that version without it. An event recorded on its own (a landing by hand) has no op and is real at once."""

    id: str
    task_id: int
    kind: EventKind
    author: str  # as `Doer.author`: an agent's id, `you` or `work`
    at: datetime
    by: Actor | None = None
    source: str | None = None
    target: str | None = None
    field: str | None = None
    # The version of `field` this edit made (`Task.edits`): an edit started from an earlier one is stale.
    edit: int | None = None
    # A move that sent the task back into a column that builds opens a review round (`Round`): `sent_back`, the note
    # of that round (`note_id`: the newest note its mover wrote during the stay it ended, or the one written with the
    # move), and the head commit of the task's branch then (`head`), recorded once the forge was read. A move into the
    # column that lands has the head read before it: what its mover approved, and all that its landing lands.
    sent_back: bool = False
    head: str | None = None
    note_id: int | None = None
    # Its `field` hides `dataclasses.field` from here on.
    project_id: int = dataclasses.field(default=0, compare=False)
    op: str | None = dataclasses.field(default=None, compare=False)
    task_version: int = dataclasses.field(default=0, compare=False)
    real: bool = dataclasses.field(default=True, compare=False)

    @property
    def actor(self) -> Doer:
        return Doer(self.author, self.by)


@dataclass(frozen=True)
class Round:
    """A review round of a task: a move that sent it back into a column that builds. `number` counts from 1, in the
    order of the moves. `head`: the head commit of the task's branch when it was sent back; None when it was not read
    (no branch yet, no repository, the forge did not answer). `note_id`: the round's note, None when its mover wrote
    none."""

    number: int
    task_id: int
    author: str  # as `TaskEvent.author`: an agent's id, `you` or `work`
    at: datetime
    source: str  # the column it was sent back from
    target: str  # the column that builds
    by: Actor | None = None
    head: str | None = None
    note_id: int | None = None
    event_id: str = ""


class Reviewed(NamedTuple):
    """What `TaskBoard.review` did: its note, the task after it, and `repeated`, True when a call with the same key
    did it all before (this one wrote nothing and moved nothing)."""

    note: TaskNote
    task: Task
    repeated: bool = False


@dataclass(frozen=True)
class FileUpload:
    """A file someone attaches to a task, as it arrived: its name is cleaned before it is stored."""

    name: str
    content_type: str
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)

    @cached_property
    def sha256(self) -> str:
        """Worked out once."""
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True)
class AgentSecret:
    """A secret the agents of a task's project may use, as they see it: its name, never its value."""

    name: str
    level: str  # "organisation" (every project), "workspace" or "project": the narrowest of its name wins
    description: str = ""


@dataclass(frozen=True)
class TaskFile:
    """A file attached to a task: a document to review, a spec, a screenshot. Stored as it came; agents
    download it with `work task files` and read it with their own tools."""

    id: int
    task_id: int
    name: str  # cleaned, unique in its task whatever the case
    content_type: str
    size: int  # bytes
    sha256: str
    added_at: datetime
    # "you", or the agent of the workflow that attached it: `build`, `review`, `qa`…, as its notes are signed.
    added_by: str


@dataclass(frozen=True)
class StagedFile:
    """A file of an agent's upload, as `work task attach` declared it: its bytes arrive in chunks, in order,
    and wait next to the task's files until the upload finishes."""

    name: (
        str  # cleaned: it gets a number at the end, when the task has the name already
    )
    content_type: str  # cleaned
    size: int  # bytes, declared
    sha256: str  # declared: checked once every byte is in
    received: int = 0  # bytes staged so far, from the start


@dataclass(frozen=True)
class Upload:
    """Files an agent is attaching to its task, staged until it finishes, all at once. Only the agent that
    started it may send its chunks or finish it."""

    id: str
    task_id: int
    agent: AgentLink
    files: tuple[StagedFile, ...]
    touched_at: datetime  # when it started, or took its last chunk
    project_id: int = 0  # its task's project, where it is kept


@dataclass(frozen=True)
class Attached:
    """A file an agent attached, and the one of its own it replaced, of the same name: None for a new one."""

    file: TaskFile
    replaced: TaskFile | None = None


class TaskError(Exception):
    pass


class InvalidTask(TaskError, ValueError):
    pass


@dataclass(frozen=True)
class Archived:
    """A task taken off the board, and its subtasks: `with_it`, those that left with it, in a final column
    having landed or had nothing to land, with its archive time; `stayed`, why each of the others is still on the board,
    by id. A subtask archived on its own has none."""

    task: Task
    with_it: tuple[Task, ...] = ()
    stayed: Mapping[int, str] = field(default_factory=dict, hash=False)


class StaleEdit(InvalidTask):
    """A title or description edit started from a version that someone else changed since: `change` says who
    and when. Nothing was saved."""

    def __init__(self, message: str, change: TaskEvent) -> None:
        super().__init__(message)
        self.change = change


class TaskArchived(InvalidTask):
    """The task is off the board: unarchive it before changing it."""


class TaskChanged(InvalidTask):
    """The task moved, or was saved again, since a change was decided on (`expect`, `unchanged_since`), or since it was
    read: nothing changed. `won` is the stage op of the change that was saved in between, when one was (`store.ops`)."""

    def __init__(self, message: str, won: str | None = None) -> None:
        super().__init__(message)
        self.won = won


class SettingsChanged(InvalidTask):
    """The board's settings were saved by someone else since they were read: read them again, then change them."""


class TaskNotFound(TaskError, LookupError):
    pass


class TaskExists(TaskError):
    """The work that makes a task made it already (its idempotency key, or its schedule and due time): `task` is the
    one it made."""

    def __init__(self, task: Task) -> None:
        super().__init__(f"Task #{task.id} was made by this work already.")
        self.task = task


class TaskFileNotFound(TaskNotFound):
    """No such file on that task."""


class UnknownProject(TaskError, LookupError):
    pass


class Unreachable(TaskError, ConnectionError):
    """The work service did not answer (agent-side commands)."""


# Tasks that come after other tasks, across projects.


class AfterKind(StrEnum):
    STARTS = "starts"  # its build doesn't start until the other landed (the default, as subtasks' `after`)
    LANDS = "lands"  # it builds and is reviewed as usual; only its landing waits for the other


MAX_TASK_LINKS = 10  # links a task may have to tasks it comes after


@dataclass(frozen=True)
class TaskLink:
    """`task_id` comes after `other_id`: two top-level tasks, of any projects and workspaces. `by` is who linked it ("you",
    or who did on your behalf, like "The organisation coordinator"). `landed_at` is when the work service saw the other land, or reach its
    final column with its landing off: from then on, the link holds nothing."""

    task_id: int
    other_id: int
    kind: AfterKind
    created_at: datetime
    by: str = "you"
    landed_at: datetime | None = None

    @property
    def landed(self) -> bool:
        return self.landed_at is not None


@dataclass(frozen=True)
class LinkView:
    """A link as someone sees it: the other task's number, the link's kind, whether the other landed, and the other's
    title and project ("acme / web"). Title and project are None for a task the reader can't see: `project_id`, the
    other's project, is what says so, and goes with them."""

    other_id: int
    kind: AfterKind
    landed: bool
    title: str | None = None
    project: str | None = None
    project_id: int | None = field(
        default=None, compare=False
    )  # what narrows it, not what it says


@dataclass(frozen=True)
class AfterHold:
    """What holds a task where it is: its build, in a column where it builds (`starts`), or its landing, in the column that
    lands (`lands`); the tasks it waits for, and the card's mark ("Waits for #N (acme / web) to land")."""

    kind: AfterKind
    ids: tuple[int, ...]
    text: str


@dataclass(frozen=True)
class AfterState:
    """A task's links as the board shows them: the tasks it comes after (`links`), the tasks that come after it
    (`before`), what holds it now (`hold`), and `off`, why a lands-after link holds nothing (its landing is off)."""

    links: tuple[LinkView, ...] = ()
    before: tuple[LinkView, ...] = ()
    hold: AfterHold | None = None
    off: str | None = None
