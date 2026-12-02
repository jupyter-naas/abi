"""The models of runs that other domains share: a task's workflow as runs follow it, runs (one agent session of a
stage), landings, pull request records, and what a run knows of its task and project."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from naas_abi_core.services.work.runs.domain.providers import AgentPreset


class Phase(StrEnum):
    """What an agent is started as, from its role: where it works, and the git it may run without asking. Standard's
    agents have the ids of these phases."""

    SCOPING = "scoping"
    BUILD = "build"
    REVIEW = "review"
    SECURITY = "security"  # a reviewer
    QA = "qa"  # a reviewer that works with you where the task's result is
    LANDING = "landing"
    MASTER = "master"  # works on no task, with the work service's tools for its scope
    COORDINATOR = (
        "coordinator"  # works on no task, for a project, a workspace or an organisation
    )


@dataclass(frozen=True)
class StageRecipe:
    """What an agent of a workflow runs, and what its brief adds."""

    provider: str
    model: str | None = None
    effort: str | None = None
    prompt: str = ""

    @property
    def preset(self) -> AgentPreset:
        return AgentPreset(self.provider, self.model, self.effort)


# A task's workflow as runs follow it. The workflows domain owns workflows; runs read them through their sources.


class Role(StrEnum):
    """What an agent may do."""

    PLANS = "plans"  # works in the project's checkout
    BUILDS = "builds"  # works on the task's branch, in the task's sandbox
    REVIEWS = "reviews"  # reads the task's branch and never commits
    HELPS = "helps"  # works with you: runs the result where it is, changes no code, and waits for you
    LANDS = "lands"  # clears the way when git refuses a landing, then lands again


class Start(StrEnum):
    """When an agent starts."""

    ON_ENTRY = "on_entry"  # when a task enters its column, unless the task is held or was created with an agent linked
    BY_HAND = "by_hand"  # only when you start it
    ON_LANDING_REFUSAL = "on_landing_refusal"  # when git refuses the landing


class By(StrEnum):
    AGENTS = "agents"
    YOU = "you"  # a wait-for-me gate: agents can't take it


# What an agent of each role is started as: where it works, with the git it may run without asking.
PHASE_OF_ROLE = {
    Role.PLANS: Phase.SCOPING,
    Role.BUILDS: Phase.BUILD,
    Role.REVIEWS: Phase.REVIEW,
    Role.HELPS: Phase.REVIEW,  # a helper works where a reviewer works, with read-only git
    Role.LANDS: Phase.LANDING,
}


@dataclass(frozen=True)
class StageAgent:
    id: str  # unique in its workflow: runs record it, and the agent signs its notes with it
    label: str  # how refusals and the board name it: "QA helper"
    role: Role
    start: Start = Start.ON_ENTRY
    recipe: StageRecipe = StageRecipe("claude")

    @property
    def helps(self) -> bool:
        """A helper works with you, like Standard's QA helper: it runs and checks the result where it is, changes no code,
        and stops what it started when the task leaves its column. A reviewer reads the changes and decides on its own."""
        return self.role is Role.HELPS

    @property
    def phase(self) -> Phase:
        return PHASE_OF_ROLE[self.role]


@dataclass(frozen=True)
class Column:
    id: str  # what agents move a task to, and what `TaskInfo.stage` holds
    label: str
    agents: tuple[StageAgent, ...] = ()  # none: the column waits for you
    lands: bool = False  # entering it lands the task's branch
    final: bool = False
    split: bool = (
        False  # a task here can be split, on a workflow that names one for subtasks
    )
    pull_request: bool = False  # entering it opens or updates the task's pull request


@dataclass(frozen=True)
class Edge:
    """A move from `source` to `target`. It goes backward when `target` sits left of `source`."""

    source: str
    target: str
    by: By = By.AGENTS
    note: bool = (
        False  # the agent must have written a note since the task entered `source`
    )
    approves: bool = False  # taking it records an approval


@dataclass(frozen=True)
class Workflow:
    id: int
    name: str
    columns: tuple[Column, ...]
    edges: tuple[Edge, ...] = ()
    subtasks: int | None = (
        None  # the workflow its subtasks follow; without one, its tasks can't be split
    )
    go: str | None = (
        None  # entering this column releases a parent's subtasks; a late subtask takes the task back to it
    )
    final_review: str | None = None  # where a parent goes once every subtask has landed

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

    def agents_in(self, column_id: str) -> tuple[StageAgent, ...]:
        column = self.column(column_id)
        return column.agents if column else ()

    def agent(self, agent_id: str) -> StageAgent | None:
        return next(
            (
                agent
                for column in self.columns
                for agent in column.agents
                if agent.id == agent_id
            ),
            None,
        )

    def named(self, name: str) -> StageAgent | None:
        """The agent `name` means: the agent with that id, or the first agent of the column with that id."""
        if (agent := self.agent(name)) is not None:
            return agent
        agents = self.agents_in(name)
        return agents[0] if agents else None

    def standing_for(self, column_id: str) -> StageAgent | None:
        """The agent work in `column_id` stands for: its own, or in a column without one (Ready), the next column's that
        has one. A task's choice made there, and an agent you link there, are for it."""
        later = self.columns[self.index(column_id) :]
        return next((column.agents[0] for column in later if column.agents), None)

    def column_of(self, agent_id: str) -> Column | None:
        """The column the agent works in."""
        return next(
            (
                column
                for column in self.columns
                if any(agent.id == agent_id for agent in column.agents)
            ),
            None,
        )

    def edges_from(self, column_id: str) -> tuple[Edge, ...]:
        return tuple(edge for edge in self.edges if edge.source == column_id)

    def edge(self, source: str, target: str) -> Edge | None:
        return next(
            (
                edge
                for edge in self.edges
                if (edge.source, edge.target) == (source, target)
            ),
            None,
        )

    def backward(self, edge: Edge) -> bool:
        return self.index(edge.target) < self.index(edge.source)

    @property
    def landing(self) -> Column | None:
        """The column whose entry lands the task, if any."""
        return next((column for column in self.columns if column.lands), None)

    def lands_in(self, column_id: str) -> bool:
        column = self.column(column_id)
        return column is not None and column.lands

    def opens_pull_request_in(self, column_id: str) -> bool:
        """Whether entering the column opens or updates the task's pull request."""
        column = self.column(column_id)
        return column is not None and column.pull_request

    def gives_secrets(self, column_id: str, stage: str) -> bool:
        """Whether an agent of `column_id` gets its project's secrets while its task is in `stage`: not the landing
        agent, which only clears git, nor any agent while the task is in the column that lands."""
        return not (self.lands_in(column_id) or self.lands_in(stage))

    @property
    def stages(self) -> str:
        """ "Scoping → Ready → In progress → …": its columns, in order."""
        return " → ".join(column.label for column in self.columns)

    def through(self, source: str, target: str) -> tuple[str, ...]:
        """The columns a task goes through, moved on by agents, from `source` until it comes back to `target`: the
        shortest way, `source` and `target` aside. Empty when agents never bring it back."""
        before: dict[str, tuple[str, ...]] = {
            source: ()
        }  # the columns gone through to reach each one
        queue = [source]
        while queue:
            current = queue.pop(0)
            for edge in self.edges_from(current):
                if (
                    edge.by is not By.AGENTS
                    or self.backward(edge)
                    or edge.target in before
                ):
                    continue
                if edge.target == target:
                    return before[current][1:] + (
                        (current,) if current != source else ()
                    )
                before[edge.target] = (*before[current], current)
                queue.append(edge.target)
        return ()


# A task the board knows no workflow for: no agent starts on it, and nothing lands.
NO_WORKFLOW = Workflow(0, "", ())


class RunStatus(StrEnum):
    STARTING = "starting"  # being started or resumed
    RUNNING = "running"
    NEEDS_YOU = "needs_you"  # stopped at a prompt before getting its brief
    FAILED = "failed"  # never started
    STOPPED = "stopped"  # the work service ended it
    EXITED = "exited"  # its agent session ended on its own

    @property
    def live(self) -> bool:
        return self in (RunStatus.STARTING, RunStatus.RUNNING, RunStatus.NEEDS_YOU)


class Origin(StrEnum):
    STARTED = "started"  # the work service started it
    LINKED = "linked"  # you linked an agent session you started yourself


@dataclass(frozen=True)
class Run:
    """One agent session on a task, by one agent of the task's workflow, for its column. Live, or kept as history once
    ended. It lives in its task's project (`project_id`, never changed).

    A run that starts with a move of its task (you start an agent of the next column from a column waiting for you)
    is written by the stage-change protocol (`store.ops`): with the move's `op` and the task card's version it was
    written on (`task_version`), not `real` until the card is saved. Readers take it as real only when it is marked real
    or its `<op>@<task_version>` is in its task card's `stage_ops` (`is_real_run`). Every other run is real at once."""

    id: str
    task_id: int
    project_id: int
    role: Role  # what its agent was started as: where it works, and what it may run
    preset: AgentPreset
    status: RunStatus
    started_at: datetime
    column: str  # the column of the task's workflow it works for: leaving it stops the session
    agent: str  # the id of its agent in the task's workflow; empty for an agent you linked in a column without one
    branch: str | None = None  # the task's branch it works on, in the task's sandbox
    error: str | None = (
        None  # why it failed, or why the last stop or resume didn't work
    )
    origin: Origin = Origin.STARTED
    session_id: str | None = (
        None  # its agent session: what prompting, stopping and resuming it need
    )
    ended_at: datetime | None = None
    end_reason: str | None = None  # how it ended, in a few words
    base: str | None = (
        None  # the branch its work was cut from: where the task lands once done
    )
    # The remote branch of `base` its work was cut from instead, `origin/main`: what its changes are compared with.
    # None when it was cut from the local branch.
    base_remote: str | None = None
    asked_at: datetime | None = (
        None  # when it was last started or resumed: the stay its agent works on began by then
    )
    reminded_at: datetime | None = (
        None  # when it was last reminded to move or approve its task; cleared on resume
    )
    op: str | None = None  # the stage change it was written with, if any
    task_version: int | None = (
        None  # the task card's version that change was written on
    )
    real: bool = True
    version: int = field(
        default=0, compare=False
    )  # the stored version it was read at; 0: never saved

    @property
    def live(self) -> bool:
        return self.status.live

    @property
    def phase(self) -> Phase:
        """What it was started as."""
        return PHASE_OF_ROLE[self.role]


class SessionState(StrEnum):
    """An agent session's state, as the `agent_session` service reports it."""

    STARTING = "starting"
    READY = "ready"
    RUNNING = "running"  # a turn is in progress
    WAITING = "waiting"  # an open request: a permission, an access or a question waits for an answer
    IDLE = "idle"  # its turn ended: it takes a prompt
    RESUMING = "resuming"
    CLOSED = "closed"
    FAILED = "failed"

    @property
    def ended(self) -> bool:
        return self in (SessionState.CLOSED, SessionState.FAILED)


@dataclass(frozen=True)
class SessionStart:
    """What the stage engine asks the agent session service for: one agent session on a task, in the task's sandbox.
    `run_id` is the idempotency key: a repeat of the same start gives the same session. `branch` is the task's branch
    it works on (None: the project's checkout as it is); a build cuts it from `base` (None: the remote's default
    branch), or makes it from `new_from` when `new_branch`; a subtask's build cuts it from its `family` branch, itself
    cut from `base`. `brief` is its first prompt; `instructions` the instructions of its organisation, workspace and
    project.

    A coordinator or a Master (`Phase.COORDINATOR`, `Phase.MASTER`) works on no task (`task_id` None): its scope is a
    project, a workspace (`project_id` None) or an organisation (`organisation_id`, and no workspace)."""

    run_id: str
    workspace_id: str | None
    project_id: int | None
    task_id: int | None
    agent: str
    phase: Phase
    preset: AgentPreset
    label: str
    brief: str
    instructions: str = ""
    branch: str | None = None
    base: str | None = None
    base_fixed: bool = (
        False  # the task's base is recorded: the sandbox cuts from it or fails
    )
    base_remote: str | None = None
    new_branch: bool = False
    new_from: str | None = None
    family: str | None = None
    parent_id: int | None = None
    setup: str = ""  # the project's setup, run once in a new checkout
    organisation_id: str | None = None  # an organisation coordinator's scope
    on_behalf_of: str | None = None  # the principal id a Master runs for


@dataclass(frozen=True)
class SessionStarted:
    """An agent session started or resumed. `waiting`: it stopped at a request before it took its prompt. For a build,
    the branch its sandbox cut the task's branch from (`base`, and `base_remote` when it was the remote's), the family
    branch's (`family_base`), and the branch a new branch was made from (`made_from`)."""

    session_id: str
    waiting: bool = False
    base: str | None = None
    base_remote: str | None = None
    family_base: str | None = None
    family_base_remote: str | None = None
    made_from: str | None = None


def is_real_run(run: Run, stage_ops: Iterable[str]) -> bool:
    """The rule for readers of the stage-change protocol: a run is real when it is marked real, or when its
    `<op>@<task_version>` is in its task card's `stage_ops`."""
    if run.real:
        return True
    if run.op is None or run.task_version is None:
        return False
    return f"{run.op}@{run.task_version}" in tuple(stage_ops)


class Availability(StrEnum):
    """Whether an agent linked to a task can take a prompt now, as its agent session last reported it."""

    READY = "ready"  # idle: its turn ended
    WORKING = "working"  # a turn is in progress
    BLOCKED = "blocked"  # stopped at a request (a permission, an access, a question)
    UNKNOWN = "unknown"  # starting or resuming: the session can't tell yet
    GONE = "gone"  # its session is closed, failed, or unknown


AVAILABILITY = {
    SessionState.IDLE: Availability.READY,
    SessionState.READY: Availability.READY,
    SessionState.RUNNING: Availability.WORKING,
    SessionState.WAITING: Availability.BLOCKED,
    SessionState.STARTING: Availability.UNKNOWN,
    SessionState.RESUMING: Availability.UNKNOWN,
    SessionState.CLOSED: Availability.GONE,
    SessionState.FAILED: Availability.GONE,
}


def availability(state: SessionState | None) -> Availability:
    """Whether the agent of a session can take a prompt, from its state (None: an unknown session)."""
    return AVAILABILITY[state] if state is not None else Availability.GONE


class BriefStatus(StrEnum):
    WAITING = "waiting"  # the agent was busy: it goes out once the agent's turn ends
    SENDING = "sending"  # the agent session is being prompted: it is never sent again
    SENT = "sent"
    FAILED = "failed"


@dataclass(frozen=True)
class Brief:
    """Telling a running agent about the work service and the task it is linked to: the join brief. Each agent session
    of a task keeps its latest one. It lives in its task's project."""

    task_id: int
    project_id: int
    session_id: str
    status: BriefStatus
    requested_at: datetime
    sent_at: datetime | None = None
    error: str | None = None
    version: int = field(default=0, compare=False)


class OverrideMode(StrEnum):
    """A project turns an agent off by following a workflow without it, not with a mode."""

    INHERIT = "inherit"  # the workflow agent's recipe
    CUSTOM = "custom"  # a recipe of the project's own


@dataclass(frozen=True)
class StageOverride:
    """What a project's tasks run for one agent of its workflow, instead of the agent's own recipe."""

    mode: OverrideMode
    recipe: StageRecipe | None = None  # custom only


@dataclass(frozen=True)
class OfferedModel:
    """A model the workspace's offer gives an agent: its provider (`claude`, `codex`…), its id, and its name."""

    provider: str
    model: str
    label: str = ""


@dataclass(frozen=True)
class SecretInfo:
    """A secret the agents of a task's project may use, as briefs tell them about it: its name, never its value. The
    grant of a secret to one sandbox is the agent session service's."""

    name: str
    level: str  # "organisation" (every project), "workspace" or "project": the narrowest of its name wins
    description: str
    added_at: datetime


@dataclass(frozen=True)
class ChangesPlace:
    """Where a task's changes are: its branch in the task's sandbox, and the branch it was cut from (its remote branch,
    `origin/main`, when it was cut from that)."""

    branch: str
    base: str


class LandingStatus(StrEnum):
    LANDING = "landing"
    LANDED = "landed"
    FAILED = "failed"  # the task stays in Done with the reason, and can be retried
    CONFLICT = (
        "conflict"  # the rebase hit a conflict: the task went back to In progress
    )
    NOT_LANDED = "not_landed"  # its landing is off: Done keeps its worktree and branch until you discard them
    DISCARDING = "discarding"
    DISCARDED = "discarded"  # its worktree and branch are gone, without landing


@dataclass(frozen=True)
class TaskLanding:
    """The latest attempt to land a task's branch onto its base, or what became of its work when its landing is off."""

    task_id: int
    status: LandingStatus
    branch: str
    started_at: datetime
    base: str | None = None
    commit: str | None = None
    pushed_to: str | None = None
    conflicts: tuple[str, ...] = ()
    error: str | None = None
    ended_at: datetime | None = None
    # git refused it: the landing agent can clear the way. Any other failure (no answer, a checkout gone) needs a Retry.
    git_refused: bool = False
    onto: str | None = None  # the commit it landed onto: its work is onto..commit
    worktree: str | None = None  # the task's checkout
    # A new branch the task made: the pull request link its push printed, and what became of the branch when it wasn't
    # pushed (no remote) or wasn't deleted with discarded work (it holds some), and why.
    pull_request: str | None = None
    branch_note: str | None = None
    # A landing through the task's pull request names it (`pull_request` is its link), says what it waits for while
    # checks run ("Waiting for checks on PR 41"), and, once merged, the note of what could not be done.
    pull_number: int | None = None
    waiting: str | None = None


class PullState(StrEnum):
    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"


class CheckState(StrEnum):
    PENDING = "pending"
    PASSING = "passing"
    FAILING = "failing"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class PullCheck:
    name: str
    state: CheckState
    link: str | None = None


# How checks are worded, worst first, and whether a line naming them lists those in the state ("2 failing (test,
# build)"): the card's summary, task listings and the helper's brief all read this.
CHECK_WORDS = (
    (CheckState.FAILING, "failing", True),
    (CheckState.PENDING, "running", True),
    (CheckState.PASSING, "passing", False),
    (CheckState.SKIPPED, "skipped", False),
)


def checks_summary(checks: Iterable[PullCheck]) -> str:
    """The worst state the checks are in and how many are in it ("2 failing", "1 running", "3 passing"); empty without."""
    states = [check.state for check in checks]
    for state, word, _ in CHECK_WORDS:
        if count := states.count(state):
            return f"{count} {word}"
    return ""


def checks_standing(checks: Iterable[PullCheck]) -> str:
    """Every state the checks are in: "2 failing (test, build), 1 running (lint), 1 passing"."""
    checks = list(checks)
    parts = []
    for state, word, named in CHECK_WORDS:
        names = [check.name for check in checks if check.state is state]
        if names:
            parts.append(
                f"{len(names)} {word}" + (f" ({', '.join(names)})" if named else "")
            )
    return ", ".join(parts)


@dataclass(frozen=True)
class PullStatus:
    """A pull request as its forge answered: number, link, state, the branches, its head commit, whether it merges (None:
    the forge hasn't worked it out) and its checks."""

    number: int
    url: str
    state: PullState
    head: str
    base: str
    head_commit: str
    mergeable: bool | None = None
    checks: tuple[PullCheck, ...] = ()


@dataclass(frozen=True)
class ForgeInfo:
    """The repository a project is on. `host` has its port; `scheme` is http only for a self-hosted forge that answered
    over nothing else."""

    kind: str  # github, gitlab or gitea
    host: str
    owner: str
    repo: str
    scheme: str = "https"

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.host}"

    @property
    def web_url(self) -> str:
        return f"{self.origin}/{self.owner}/{self.repo}"


@dataclass(frozen=True)
class PullRequestRecord:
    """A task's pull request, or why it has none: a task has at most one record. `number` is None while there is no pull
    request, with the `reason` (subtasks, landing off, a target the remote lacks, the project's switch) or when opening
    it failed (`failed`: the task stays in the column, and a retry opens it). `pushed` is the commit last pushed for it,
    which the next push leases against, `pushed_head` the branch it went to on the remote; `forge` is where the refresh
    reads it. `read_at` is when the forge last answered. `conflict_head` is the head commit the task was last sent back to
    its builder for, its pull request conflicting with its base: the same head conflicting again isn't sent back again.
    `opened_base` is the branch its pull request was last opened into, or had its base set to: `base` is what the forge
    says now, which a hand on the forge may have changed. `moved_on_forge`: its base was changed on the forge, which the
    reason says; meanwhile `held_reason` and `held_failed` keep the reason and the failure the record had before, which
    come back once its base is back (a failed read in between changes neither)."""

    task_id: int
    number: int | None = None
    url: str | None = None
    state: PullState | None = None
    head: str | None = None
    base: str | None = None
    head_commit: str | None = None
    mergeable: bool | None = None
    checks: tuple[PullCheck, ...] = ()
    reason: str | None = None
    failed: bool = False
    pushed: str | None = None
    pushed_head: str | None = None
    forge: ForgeInfo | None = None
    read_at: datetime | None = None
    updated_at: datetime | None = None
    conflict_head: str | None = None
    opened_base: str | None = None
    moved_on_forge: bool = False
    held_reason: str | None = None
    held_failed: bool = False

    @property
    def summary(self) -> str:
        return checks_summary(self.checks)


@dataclass(frozen=True)
class Summary:
    """A task's summary, as briefs carry it: what its builder says it did, signed by the agent of the workflow that wrote
    it, or "you"."""

    text: str
    by: str | None = None
    at: datetime | None = None


@dataclass(frozen=True)
class LinkInfo:
    """A link between tasks of any projects, as a task's agents are told about it: the other task's number, the link's
    kind ("starts" or "lands"), whether the other landed, and, for a task of the same project, its title and project
    ("acme / web"): an agent reads only its own project's tasks."""

    id: int
    kind: str
    landed: bool
    title: str | None = None
    project: str | None = None


@dataclass(frozen=True)
class TaskInfo:
    """What a run needs to know about its task."""

    id: int
    project_id: int
    title: str
    description: str
    agents: tuple[str, ...]  # the agent sessions linked to it, live
    choices: dict[
        str, AgentPreset
    ]  # what it runs instead of each agent's recipe, by agent id
    stage: str = ""  # the id of a column of its workflow
    held: str | None = (
        None  # why agents no longer start on it by themselves (sent back too often)
    )
    archived: bool = False  # off the board: nothing starts, resumes or lands on it until you unarchive it
    stage_since: datetime | None = None
    parent_id: int | None = None  # the task it is a subtask of
    subtasks: tuple[int, ...] = ()  # its subtasks, in the order they were added
    after: tuple[int, ...] = ()  # the siblings it comes after
    target: str | None = (
        None  # effective target, resolved by the board: the parent's for a subtask
    )
    base: str | None = (
        None  # effective fixed base, resolved by the board for the whole family: a subtask's family branch
    )
    # The remote branch of `base` its work was cut from, `origin/main`; None for a family branch, and for work cut from
    # the local branch.
    base_remote: str | None = None
    # A parent's family branch, or a subtask's family's: where its subtasks build and land. None before the first
    # subtask's build, and for families whose subtasks landed on the parent's base.
    family_branch: str | None = None
    # Resolved by the board for the whole family as `target` is: `target` names a branch the build makes from `new_from`
    # (None: the project's default branch), and `made_from` is where it made it from.
    new_branch: bool = False
    new_from: str | None = None
    made_from: str | None = None
    lands: bool = True  # False: its work never lands
    landed: bool = False  # its branch landed
    workflow: Workflow = NO_WORKFLOW  # the one it follows, fixed when it was created
    summary: Summary | None = (
        None  # what its agents say they did; None while there is none
    )
    # Its workflow can still change: its build hasn't started. Read when a task is read on its own, for briefs.
    workflow_open: bool = False
    # The votes of its column's agents in this stay, by agent id: the column each voted for.
    votes: Mapping[str, str] = field(default_factory=dict, hash=False)
    updated_at: datetime | None = None  # when the board last saved it
    owner_id: str | None = None  # the principal who owns it; None: no one
    # What its links to tasks of any project hold back, wherever it is. `starts_after`: its build, while a starts-after
    # link hasn't landed ("Waits for task 41 to land"); `lands_after`: its landing, while any link hasn't ("Lands after
    # task 41"), its landing on: by number alone, as whoever reads a refusal may not see the other task. `linked`: the
    # tasks it comes after; `linked_before`: those that come after it, for its agents' briefs.
    starts_after: str | None = None
    lands_after: str | None = None
    linked: tuple[LinkInfo, ...] = ()
    linked_before: tuple[LinkInfo, ...] = ()
    # Its card's version and the last stage changes saved on it: what the rule for readers of runs reads.
    version: int = 0
    stage_ops: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommentInfo:
    """A comment pinned to code lines, as agents are told about it: where, the code it quotes, and what it says."""

    path: str
    line: int
    end_line: int
    text: str  # the lines as they were when it was made, joined by newlines
    body: str
    old: bool = False  # on removed lines, numbered as in the file the task was cut from


@dataclass(frozen=True)
class NoteInfo:
    """A note written on a task, as agents are told about it."""

    author: str
    body: str
    created_at: datetime
    from_task_id: int | None = (
        None  # the task whose session added it, for a note from a sibling or a subtask
    )
    comments: tuple[CommentInfo, ...] = ()
    by: str | None = None  # the name of who wrote a note signed "you"


@dataclass(frozen=True)
class FileInfo:
    """A file attached to a task, as agents are told about it."""

    name: str
    size: int  # bytes
    added_at: datetime
    added_by: str = (
        "you"  # or the agent of the workflow that attached it: `build`, `review`…
    )


class InstructionLevel(StrEnum):
    ORGANISATION = "organisation"  # every project of the organisation
    WORKSPACE = "workspace"
    PROJECT = "project"


@dataclass(frozen=True)
class InstructionLayer:
    """Instructions for the agents on a project, from one level: its organisation, its workspace, or the project."""

    level: InstructionLevel
    name: str  # the workspace's or the project's name; empty for the organisation
    text: str


@dataclass(frozen=True)
class ProjectInfo:
    id: int
    name: str
    workspace: str  # the workspace's name
    instructions: tuple[
        InstructionLayer, ...
    ]  # the levels that apply, most general first
    setup: str = ""
    # The workflow its new tasks follow: what its tasks' agents run, until a task chooses otherwise.
    workflow_id: int | None = None
    workspace_id: str | None = None
    # The forge its repository is on (None: none was detected), whether its tasks get pull requests, and the origin the
    # owner confirmed its token may go to.
    forge: ForgeInfo | None = None
    pull_requests: bool = True
    forge_trusted: str | None = None
    # Where its tasks with no branch chosen are built and land; None, the remote's default branch.
    default_branch: str | None = None


class RunError(Exception):
    pass


class RunRefused(RunError, ValueError):
    """The run cannot start, stop or resume (a session of that agent is live, the agent isn't offered, …)."""


class TaskChanged(RunRefused):
    """A landing you approved from a coordinator's request on the task as it was: it moved or was saved again since, so
    nothing starts."""


class RunNotFound(RunError, LookupError):
    pass


class RunChanged(RunError):
    """A run was saved since it was read (CAS): read it again."""


class SessionFailed(RunError):
    """The agent session service refused, or failed, to start, resume, prompt or stop a session: the message says why.
    A build that failed after its sandbox cut the task's branch says what it left there: the branch it was cut from
    (`base`, `base_remote`), its family branch's (`family_base`, `family_base_remote`), and the branch a new branch was
    made from (`made_from`). Missing metadata never means that a branch was cut."""

    def __init__(
        self,
        *args: object,
        base: str | None = None,
        base_remote: str | None = None,
        family_base: str | None = None,
        family_base_remote: str | None = None,
        made_from: str | None = None,
    ) -> None:
        super().__init__(*args)
        self.base = base
        self.base_remote = base_remote
        self.family_base = family_base
        self.family_base_remote = family_base_remote
        self.made_from = made_from


class SessionBlocked(SessionFailed):
    """The agent session waits for an answer to a request: it takes no prompt until someone answers it."""


class NoChanges(RunRefused):
    """A task has no changes to show: `kind` says why (`nothing` built yet, `landed` with its `commit`, `gone` work)."""

    def __init__(
        self, message: str, kind: str = "nothing", commit: str | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.commit = commit


class LandingFailed(RunError):
    """Landing stopped, with the reason. Nothing that was committed is lost."""


class PullFailed(RunError):
    """A forge call for a task's pull request failed: the forge's refusal, or no access. The message is the reason for
    the owner and holds no token."""


class PullGone(PullFailed):
    """The forge has no such pull request any more."""


class PullConflict(PullFailed):
    """The forge can't merge the pull request: its branch conflicts with the target. A Done agent rebases it."""


class PullChecksFailed(PullFailed):
    """A check of the pull request failed: the message names them."""


class InvalidRecipe(RunError, ValueError):
    pass
