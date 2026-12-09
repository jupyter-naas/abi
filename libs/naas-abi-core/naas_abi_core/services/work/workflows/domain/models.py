"""Workflows: the columns tasks go through, the agents in each, where tasks may move, and when the work service stops
and waits for you. Workflows belong to a workspace. Each project of the workspace follows one; tasks it splits off
follow the subtask workflow its workflow names."""

from dataclasses import dataclass, field
from enum import StrEnum

MAX_COLUMNS = 15
MAX_AGENTS_PER_COLUMN = (
    4  # they run side by side: a forward move takes every started one's vote
)
DEFAULT_SEND_BACK_LIMIT = 5
DEFAULT_LANDING_REFUSAL_LIMIT = 3


class Role(StrEnum):
    """What the node lets an agent do."""

    PLANS = "plans"  # works in the project folder
    BUILDS = "builds"  # works on the task's branch; the first column with one cuts the task's worktree
    REVIEWS = "reviews"  # reads the task's branch and never commits
    HELPS = "helps"  # works with you: runs the result where it is, changes no code, gets a preview, and waits for you
    LANDS = "lands"  # clears the way and lands again; only in the column that lands


class Start(StrEnum):
    """When an agent starts."""

    ON_ENTRY = "on_entry"  # when a task enters its column, unless the task is held or was created with an agent linked
    BY_HAND = "by_hand"  # only when you start it
    ON_LANDING_REFUSAL = (
        "on_landing_refusal"  # when git refuses the landing; lands agents only
    )


class By(StrEnum):
    """Who takes an edge. You can always move a task to any column of its workflow."""

    AGENTS = "agents"
    YOU = "you"  # a wait-for-me gate: agents can't take it


@dataclass(frozen=True)
class Recipe:
    """What an agent runs. `provider`: the `agent_session` profile its agent sessions start, by id; an agent
    provider's id (`claude`) names the profile the engine maps it to (`ProfileNames`). `model`: the profile's model
    when chosen (the profile's own otherwise); `effort`: when the profile's program takes one."""

    provider: str
    model: str | None = None
    effort: str | None = None
    prompt: str = ""


@dataclass(frozen=True)
class Agent:
    id: str  # a slug unique in its workflow: the agent signs its notes with it
    label: str
    role: Role
    start: Start = Start.ON_ENTRY
    recipe: Recipe = Recipe("claude")


@dataclass(frozen=True)
class Column:
    id: str  # a slug unique in its workflow, fixed once saved: agents move a task to a column by its id
    label: str
    agents: tuple[Agent, ...] = ()  # none: the column waits for you
    lands: bool = False  # entering it lands the task's branch
    final: bool = False  # tasks here can be archived
    split: bool = False  # a task here can be split into subtasks
    landing_refusal_limit: int = DEFAULT_LANDING_REFUSAL_LIMIT  # in the column that lands: refusals before a hold
    pull_request: bool = False  # entering it opens or updates the task's pull request before the column that lands
    incoming: bool = False  # the first column, where tasks from sources land and wait for you: no agent starts there


@dataclass(frozen=True)
class Edge:
    """Where a task may move from a column. It goes backward when `target` sits left of `source`."""

    source: str
    target: str
    by: By = By.AGENTS
    note: bool = (
        False  # the agent must have written a note since the task entered the column
    )
    approves: bool = False  # forward only: taking it records an approval
    limit: int | None = (
        None  # the work service holds the task after the edge was taken this many times
    )


@dataclass(frozen=True)
class Workflow:
    id: int
    name: str
    columns: tuple[Column, ...]
    edges: tuple[Edge, ...] = ()
    send_back_limit: int = DEFAULT_SEND_BACK_LIMIT  # backward moves in total before the work service holds the task
    subtasks: int | None = (
        None  # the workflow its subtasks follow; without one, its tasks can't be split
    )
    go: str | None = None  # entering this column releases a parent's subtasks
    final_review: str | None = None  # where a parent goes once every subtask has landed
    start: str | None = (
        None  # as a subtask workflow: released subtasks move into this column
    )
    default: bool = False  # the one new projects get
    # The principal id of its creator, who changes it with the admins, or of who got it when they left; None for one the
    # work service seeded (Standard), until an admin gets it.
    owner_id: str | None = None
    # The stored version it was read at: a save of a workflow changed since is refused (`WorkflowChanged`). 0: never
    # stored. Equality ignores it.
    version: int = field(default=0, compare=False)

    def column(self, column_id: str) -> Column | None:
        return next((column for column in self.columns if column.id == column_id), None)

    @property
    def incoming(self) -> Column | None:
        """The column tasks from sources land in, if the workflow has one."""
        return next((column for column in self.columns if column.incoming), None)

    @property
    def agents(self) -> tuple[Agent, ...]:
        return tuple(agent for column in self.columns for agent in column.agents)


@dataclass(frozen=True)
class PlacedTask:
    """A task, archived or not, as removing a column or deleting a workflow needs it: the workflow it follows, fixed
    when it was created, and its column there."""

    id: int
    title: str
    workflow_id: int
    column: str
    project_id: int | None = None
    parent_id: int | None = (
        None  # a subtask's parent: it follows its parent workflow's subtask workflow
    )
    archived: bool = False


@dataclass(frozen=True)
class PlacedSchedule:
    """A schedule, as removing a column or deleting a workflow needs it: the workflow its runs' tasks follow and
    the column they start in."""

    id: int
    title: str
    workflow_id: int
    column: str


@dataclass(frozen=True)
class SeedData:
    """What the Standard workflows are seeded from: the saved global recipes by column, the saved send-back limit, the
    columns each project turned the agent off in, and the agent profile Standard's agents start (`agent`: the
    engine's profile for Claude Code; a column's saved recipe names its own)."""

    recipes: dict[str, Recipe] = field(default_factory=dict)
    send_back_limit: int = DEFAULT_SEND_BACK_LIMIT
    turned_off: dict[int, frozenset[str]] = field(default_factory=dict)
    agent: str = "claude"


@dataclass(frozen=True)
class Limits:
    """What the editor may build: it reads them from the API, so it follows when they change."""

    columns: int = MAX_COLUMNS
    agents_per_column: int = MAX_AGENTS_PER_COLUMN


@dataclass(frozen=True)
class ProfileChoice:
    """An agent profile as a recipe can name it in one workspace: its id and name, its program, the one model it
    runs, whether the caller may use it (start an agent session with it), and whether the workspace offers its model."""

    id: str
    name: str
    model: str
    usable: bool
    model_offered: bool
    program: str = ""


class WorkflowError(Exception):
    pass


class InvalidWorkflow(WorkflowError, ValueError):
    """A refusal that says what to change. `element`: the part of the workflow it names, when it names one: a column
    (`column_element`), an agent (`agent_element`), an edge (`edge_element`) or the workflow's own fields (`WORKFLOW_ELEMENT`).
    An editor marks that part."""

    def __init__(self, message: str = "", *, element: str | None = None) -> None:
        super().__init__(message)
        self.element = element


# What a refusal names (`InvalidWorkflow.element`). Ids are slugs (`[a-z][a-z0-9_]*`): `:` never occurs in one.
WORKFLOW_ELEMENT = "workflow"


def column_element(column_id: str) -> str:
    return f"column:{column_id}"


def agent_element(agent_id: str) -> str:
    return f"agent:{agent_id}"


def edge_element(source: str, target: str) -> str:
    return f"edge:{source}:{target}"


class WorkflowNotFound(WorkflowError, LookupError):
    pass


class ProjectNotFound(WorkflowError, LookupError):
    pass


class DefaultNotYours(WorkflowError):
    """Making a workflow the default is an admin's: every new project of the workspace gets it."""

    def __init__(self) -> None:
        super().__init__(
            "Only admins choose the default workflow: every new project gets it."
        )


class ProfilesUnavailable(WorkflowError):
    """The agent profiles could not be read: nothing can be told of a recipe now. Retry."""


class WorkflowChanged(WorkflowError):
    """The workflow was saved by someone else since it was read: read it again, then change it."""


class WorkflowInUse(WorkflowError):
    """Refused while projects, other workflows or tasks rely on it."""
