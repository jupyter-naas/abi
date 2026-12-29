"""What the wait rules read (`Facts`), what they give (`Wait`), and the history the waiting KPI is counted from. None of
it knows the board's, the agent sessions' or the runs' own models: an adapter turns those into facts."""

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

# How long an agent may sit idle behind background work before that stops reading as working: a shell can hang.
BACKGROUND_PATIENCE = timedelta(minutes=30)


class WaitKind(StrEnum):
    """What waits, as the inbox has it."""

    BLOCKED = "blocked"  # an agent session at an open request, as the agent session service reports it
    READY = "ready"  # an agent that finished while its task waits for a move
    HELD = "held"  # the task is held, for the work service's reason
    LANDING = "landing"  # its landing failed while it sits in the column that lands
    START = "start"  # its agent failed to start
    ENDED = "ended"  # its agent session ended (closed, failed, the service restarted) and nothing on it is live
    VOTE = "vote"  # agents of its column ended without voting (`ballot.blocked`)
    BACKGROUND = "background"  # an agent whose turn ended behind background work that outlived the patience


class On(StrEnum):
    """Whom a wait is on."""

    YOU = "you"
    COORDINATOR = "coordinator"


# Facts: what the rules read, as the board and the agent sessions have them.


@dataclass(frozen=True)
class AgentFact:
    """A live agent session, as the agent session service reports it."""

    session_id: str
    status: str  # "idle" (its turn ended), "working", "blocked" (an open request) or "unknown" (starting, resuming)
    since: datetime  # when its status last changed
    project_id: int | None = None  # the project it was started for, if any
    master: bool = False  # a Master's session: never a wait
    coordinator: bool = False  # a live coordinator's session: no task's; blocked, it is the owner's own wait
    background: str | None = (
        None  # what it still runs in the background once its turn ended: "1 shell"
    )
    # Whose coordinator's session it is: ("project", id), ("workspace", id) or ("organisation", id). Its own wait is
    # its coordinator's place's.
    coordinator_of: tuple[str, int | str] | None = None
    owner: str | None = (
        None  # the person the session belongs to: its wait is on them (None: not known)
    )
    # Blocked: the work service took the wait of each of its open requests as it opened (`Runs.taken`), so the agent
    # session service opened no "Needs you" item for them.
    taken: bool = False

    @property
    def key(self) -> str:
        return self.session_id


@dataclass(frozen=True)
class ColumnFact:
    id: str
    agents: tuple[str, ...] = ()  # its agents' ids: none, the column waits for you
    on_entry: bool = False  # one of its agents starts when a task enters it
    final: bool = False
    lands: bool = False
    split: bool = False  # tasks split here (Scoping): its waits stay on you


@dataclass(frozen=True)
class WorkflowFact:
    columns: tuple[ColumnFact, ...]

    def column(self, column_id: str) -> ColumnFact | None:
        return next((column for column in self.columns if column.id == column_id), None)

    def is_final(self, stage: str) -> bool:
        column = self.column(stage)
        return column is not None and column.final

    def lands_in(self, stage: str) -> bool:
        column = self.column(stage)
        return column is not None and column.lands

    def has_agents(self, stage: str) -> bool:
        column = self.column(stage)
        return column is not None and bool(column.agents)

    def starts_on_entry(self, stage: str) -> bool:
        column = self.column(stage)
        return column is not None and column.on_entry

    def splits_in(self, stage: str) -> bool:
        column = self.column(stage)
        return column is not None and column.split


@dataclass(frozen=True)
class BallotFact:
    votes: Mapping[str, str] = field(
        default_factory=dict, hash=False
    )  # by agent id: the column it voted for
    waiting: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()  # ended without voting: the move waits for you

    def __post_init__(self) -> None:
        object.__setattr__(self, "votes", MappingProxyType(dict(self.votes)))


@dataclass(frozen=True)
class TaskFact:
    id: int
    project_id: int
    stage: str
    stage_since: datetime
    workflow: WorkflowFact
    held: str | None = None  # why it is held, as the board's `held` says it
    agents: tuple[str, ...] = ()  # the agent sessions linked to it
    ballot: BallotFact | None = None
    # What its links to other tasks hold back where it is: "starts" (its build) or "lands" (its landing), as the
    # board's `after_hold` says it. Waiting on a link is a wait on no one.
    after_hold: str | None = None
    owner_id: str | None = (
        None  # the person it belongs to: its own waits are on them (None: no one's)
    )


@dataclass(frozen=True)
class RunFact:
    """A run of a task."""

    id: str
    task_id: int
    agent: str  # its agent's id in the task's workflow
    column: str
    role: str  # "plans", "builds", "reviews", "helps" or "lands"
    # "waiting" (for a free place), "starting", "running", "needs_you", "failed", "stopped" or "exited"
    status: str
    started_at: datetime
    session_id: str | None = None
    ended_at: datetime | None = None
    error: str | None = None
    origin: str = "started"  # "started" by the work service, or "linked": an agent session you linked by hand

    @property
    def live(self) -> bool:
        return self.status in ("waiting", "starting", "running", "needs_you")


@dataclass(frozen=True)
class LandingFact:
    status: str  # "landing", "landed", "failed", ...
    started_at: datetime
    ended_at: datetime | None = None
    error: str | None = None


@dataclass(frozen=True)
class ProjectFact:
    id: int
    workspace_id: str


@dataclass(frozen=True)
class Facts:
    """The board and the agent sessions now: tasks on the board (archived ones aren't), each task's runs newest first,
    its latest landing, the projects, and the live agent sessions."""

    agents: tuple[AgentFact, ...] = ()
    tasks: tuple[TaskFact, ...] = ()
    sessions: Mapping[int, tuple[RunFact, ...]] = field(
        default_factory=dict, hash=False
    )
    landings: Mapping[int, LandingFact] = field(default_factory=dict, hash=False)
    projects: tuple[ProjectFact, ...] = ()


# Waits.


@dataclass(frozen=True)
class Holder:
    """The coordinator a wait is or was with: `kind` is "project", "workspace" or "organisation" (a wait escalated to
    the organisation coordinator), `id` its project's number or its workspace's or organisation's id, `label` how the
    web names it, `person` whose coordinator it is (the person the wait is on). `thread` and `thread_title`: one of its
    threads holds it, or held it before it reached its person; whom it is on stays the coordinator, for the KPI and the
    inbox."""

    kind: str
    id: int | str
    label: str
    thread: int | None = None
    thread_title: str | None = None
    person: str | None = None


@dataclass(frozen=True)
class Route:
    """Whom a wait is on, and why. `holder`: the coordinator it is with, or was with before it reached you;
    `timed_out`: it reached you for being open too long; `escalated_by` and `why`: the coordinator that handed it up and
    its reason, or `why` alone when it reached you because its coordinator is off or can't start."""

    on: On = On.YOU
    holder: Holder | None = None
    timed_out: bool = False
    escalated_by: str | None = None
    why: str | None = None


@dataclass(frozen=True)
class Wait:
    """Something that waits on someone now. `id` is the inbox's: `agent:<session>` for an agent's, `task:<id>:<kind>`
    for a task's. An agent on no task has none, and the project it was started for. `person`: whom it is on, the
    person whose chain of coordinators takes it first: an agent's wait is its session's owner's, a task's own wait its
    task's owner's (None: no one's, no coordinator's). `task_owner`: the owner of its task, when it has one."""

    id: str
    kind: WaitKind
    task_id: int | None
    project_id: int | None
    workspace_id: str | None
    since: datetime
    session_id: str | None = None  # an agent's wait: its agent session
    on: On = On.YOU
    coordinator: bool = (
        False  # a coordinator's own session waits: never a coordinator's to take
    )
    split: bool = False  # its task is in a column where tasks split (Scoping): never a coordinator's to take
    # Where routing put it: see `Route`.
    holder: Holder | None = None
    timed_out: bool = False
    escalated_by: str | None = None
    why: str | None = None
    # When the history's span of this wait opened: one wait across status flips and restarts (the agent sessions'
    # times start again with the service). None: not recorded.
    opened: datetime | None = None
    person: str | None = None
    task_owner: str | None = None
    # An agent's wait at open requests, each taken by the work service as it opened (`AgentFact.taken`): its "Needs
    # you" item is the work service's. Else it is the agent session service's own.
    taken: bool = False

    @property
    def began(self) -> datetime:
        """When it started to wait: when its span opened in the history, else from `since` (an agent behind background
        work waits once its patience ran out)."""
        if self.opened is not None:
            return self.opened
        return (
            self.since + BACKGROUND_PATIENCE
            if self.kind is WaitKind.BACKGROUND
            else self.since
        )

    def routed(self, route: Route) -> "Wait":
        return dataclasses.replace(
            self,
            on=route.on,
            holder=route.holder,
            timed_out=route.timed_out,
            escalated_by=route.escalated_by,
            why=route.why,
        )

    def same_place(self, span: "WaitSpan") -> bool:
        """Whether the history's open span is this wait where it is now: the same kind, on the same task, project and
        workspace. A wait that moved (an agent on no task linked to one) is another span."""
        return (span.kind, span.task_id, span.project_id, span.workspace_id) == (
            self.kind,
            self.task_id,
            self.project_id,
            self.workspace_id,
        )


@dataclass(frozen=True)
class TaskPlace:
    """A task with at least one of its agents working: the start of a working span. `owner_id`: the person it belongs
    to, for whom its project is not quiet."""

    task_id: int
    project_id: int
    workspace_id: str | None
    owner_id: str | None = field(default=None, compare=False)


# History.


@dataclass(frozen=True)
class Hand:
    """Whom a wait was on, from `start` to `end` (None: still)."""

    on: On
    start: datetime
    end: datetime | None = None


@dataclass(frozen=True)
class WaitSpan:
    """A wait as the history keeps it: opened, closed (None while open), and on whom over time, oldest first."""

    id: str
    kind: WaitKind
    task_id: int | None
    project_id: int | None
    workspace_id: str | None
    session_id: str | None
    opened: datetime
    closed: datetime | None
    hands: tuple[Hand, ...]

    @property
    def unit(self) -> str:
        return (
            f"task:{self.task_id}"
            if self.task_id is not None
            else f"agent:{self.session_id}"
        )

    @property
    def on(self) -> On:
        return self.hands[-1].on


@dataclass(frozen=True)
class WorkSpan:
    """A task with at least one agent working, from `start` to `end` (None: still)."""

    task_id: int
    project_id: int
    workspace_id: str | None
    start: datetime
    end: datetime | None = None


@dataclass(frozen=True)
class Uptime:
    """One run of the service: from its start to the last moment it was known alive. Time outside every run counts as
    neither working nor waiting."""

    start: datetime
    alive: datetime


@dataclass(frozen=True)
class History:
    waits: tuple[WaitSpan, ...]
    work: tuple[WorkSpan, ...]
    uptimes: tuple[Uptime, ...]


# Stats.


@dataclass(frozen=True)
class ProjectPlace:
    """A project the viewer sees, named."""

    id: int
    name: str
    workspace_id: str
    workspace_name: str


@dataclass(frozen=True)
class LongWait:
    wait_id: str
    task_id: int | None
    kind: WaitKind
    seconds: float
    open: bool  # still open: counted up to now


@dataclass(frozen=True)
class DayStats:
    """One project's day, in the viewer's timezone."""

    day: date
    project: ProjectPlace
    working: float = 0.0  # seconds
    waiting_on_you: float = 0.0
    waiting_on_coordinator: float = 0.0
    waits: int = 0  # opened that day
    unblocked_by_coordinator: int = (
        0  # of the waits closed that day, those that ended while on a coordinator
    )
    unblock_median: float | None = None  # of the waits closed that day
    unblock_p90: float | None = None
    longest: tuple[
        LongWait, ...
    ] = ()  # of the waits opened that day, the longest first


@dataclass(frozen=True)
class Totals:
    """A project's, a workspace's or every project's whole range: the sums of its days, with time-to-unblock taken over
    every wait that closed in the range (a median of the days' medians would not be one)."""

    working: float = 0.0  # seconds
    waiting_on_you: float = 0.0
    waiting_on_coordinator: float = 0.0
    waits: int = 0  # opened in the range
    unblocked_by_coordinator: int = (
        0  # of the waits closed in the range, those that ended on a coordinator
    )
    unblock_median: float | None = None  # of the waits closed in the range
    unblock_p90: float | None = None


@dataclass(frozen=True)
class WorkspacePlace:
    id: str
    name: str


@dataclass(frozen=True)
class StatsReport:
    """The waiting KPI over a range of days: each project's day, then the range's totals per project (in workspace then
    project order), per workspace (by name) and for everything. Only projects with something in the range are there."""

    days: tuple[DayStats, ...] = ()
    projects: tuple[tuple[ProjectPlace, Totals], ...] = ()
    workspaces: tuple[tuple[WorkspacePlace, Totals], ...] = ()
    total: Totals = Totals()


class WaitsError(Exception):
    pass


class InvalidStatsRange(WaitsError, ValueError):
    """A refusal that says what to change."""
