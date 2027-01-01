"""The models of runs that other domains share: a task's workflow as runs follow it, runs (one agent session of a
stage), landings, pull request records, and what a run knows of its task and project."""

from collections.abc import Iterable, Mapping, Sequence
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
    WAITING = "waiting"  # it waits for a free place, then starts or resumes by itself
    STARTING = "starting"  # being started or resumed
    RUNNING = "running"
    NEEDS_YOU = "needs_you"  # stopped at a prompt before getting its brief
    FAILED = "failed"  # never started
    STOPPED = "stopped"  # the work service ended it
    EXITED = "exited"  # its agent session ended on its own

    @property
    def live(self) -> bool:
        return self in (
            RunStatus.WAITING,
            RunStatus.STARTING,
            RunStatus.RUNNING,
            RunStatus.NEEDS_YOU,
        )


class Origin(StrEnum):
    STARTED = "started"  # the work service started it
    LINKED = "linked"  # you linked an agent session you started yourself


class StopKind(StrEnum):
    """Why the work service stops a run by itself, and how it ends it."""

    GONE = "gone"  # its task was deleted or archived: stopped
    COLUMN = "column"  # its column's stay is over for it (the task left, changed workflow, approved, ...): stopped
    BASE = "base"  # its session was cut from a base the task refuses: failed


@dataclass(frozen=True)
class StopDue:
    """An automatic stop that could not be done (no agent ran where it was asked): the follow-up tries it again, if
    it is still due then (`RunService._still_due`). `stamp`: the task as it was then (`task_stamp`)."""

    kind: StopKind
    reason: str
    stamp: str = ""


class TellKind(StrEnum):
    """What a resumed session is told."""

    BACK = "back"  # its task entered its column: the notes since then, and what to do again
    WORKFLOW = "workflow"  # its task follows another workflow
    LANDING = "landing"  # why the task's landing failed
    MISSED = "missed"  # what happened since it stopped


@dataclass(frozen=True)
class Tell:
    """What a resumed session is told, as data: its text is made at each try of the resume, so that it holds the notes
    written while the resume waited. For `BACK`: the column the task entered (`stage`), the one it came from (`previous`),
    and when it entered that one (`since`)."""

    kind: TellKind
    stage: str = ""
    previous: str = ""
    since: datetime | None = None


@dataclass(frozen=True)
class RunEnd:
    """How a run had ended before its resume: what it goes back to when the resume does not take place."""

    status: RunStatus
    ended_at: datetime | None = None
    end_reason: str | None = None
    reminded_at: datetime | None = None
    error: str | None = None
    asked_at: datetime | None = None
    person: str | None = None


@dataclass(frozen=True)
class Asker:
    """Who asked for a start that waits, as the agent session service tells them apart (`Runs.asker`): the run's person
    themselves, with the kinds of login of their own that could run it then, or the `account` of their coordinator.
    `login`: the login that the session of the task's agent runs on, when a move of that agent asked for it: a login of
    the run's person, by its id."""

    logins: tuple[str, ...] = ()
    account: str | None = None
    account_name: str | None = None
    login: str | None = None


@dataclass(frozen=True)
class Caller:
    """What a call may do less than its person, for a start made later for that call (`Acting.caller`): `account`, the
    id of the service account that made it for them, and its `name`. A coordinator's account may do less than its
    person. None: the person themselves, or a first-party service for them."""

    account: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class PlaceWait:
    """The wait of a start or a resume for a free place (`places.StartQueue`). The run has it until it starts, fails or
    ends: also during a try, when its status is `STARTING`."""

    since: datetime  # when it was asked for: its position in the queue
    stage: str  # the task's column then: the wait is over once the task leaves it
    # The work service started it by itself for the task's stay in the column: no person asked for it.
    entry: bool = False
    # How many starts are ahead of it.
    ahead: int = 0
    # Its start call is made, and its result is not recorded yet.
    calling: bool = False
    # For a resume: what its session is told, and how the run had ended.
    tell: Tell | None = None
    end: RunEnd | None = None
    # Who asked for it: it starts as that call would have started it. None: an agent of the task on the organisation's
    # key, or the service.
    asker: Asker | None = None
    # Which call asked for it: each try has that call's limits. None: not known (it could not be read), so no try
    # starts anything.
    caller: Caller | None = None


class Kept(StrEnum):
    """Why the sandbox of a run stays once its task is finished, or once its person left."""

    ONLY_COPY = "only_copy"  # it has no clone: the work is nowhere else
    UNPUSHED = "unpushed"  # it holds work that is not on the forge
    UNREAD = "unread"  # it could not be looked into yet: it is tried again
    LANDING = "landing"
    FAILED = "failed"
    CONFLICT = "conflict"
    NOT_LANDED = "not_landed"
    IN_WORK = "in_work"  # its task is not finished


@dataclass(frozen=True)
class Look:
    """What a look into a run's sandbox found. `work`: what is not on the forge, in a few words each; empty when all
    of it is, or when there is no sandbox any more. `clone`: False when no clone of a repository is there."""

    work: tuple[str, ...] = ()
    clone: bool = True


@dataclass(frozen=True)
class Taker:
    """The workspace admin who takes a run's work over: their principal id, and how their commit names them."""

    person: str
    name: str
    email: str


@dataclass(frozen=True)
class Taken:
    """What a take-over saved. `commit` on the task's branch, or the bytes of an `archive`: of the work folder, or of a
    clone. Neither: the forge has all of it already.
    `left`: what of the sandbox it could not save, in a few words each: the sandbox then stays."""

    commit: str | None = None
    archive: bytes | None = None
    left: tuple[str, ...] = ()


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
    # An automatic stop that could not be done: the follow-up tries it again while it is due. Cleared by a stop, a
    # resume, a refusal of the stop, or a follow-up that finds it no longer due.
    stop_due: StopDue | None = None
    op: str | None = None  # the stage change it was written with, if any
    task_version: int | None = (
        None  # the task card's version that change was written on
    )
    real: bool = True
    # The names (never a value) of the secrets its agent session got at its start, from its profile: the keys the
    # secret scan of the branch it works on uses. It follows the start: `()` while nothing was given (created, or
    # waiting for its start), what its `person` could get from just before the start call, `()` again once the start is
    # refused, and what the session got once it started. A start whose result is not known keeps what its person could
    # get: a session may run with it. None: not known (they could not be read, a linked run, or a run stored before).
    secret_keys: tuple[str, ...] | None = None
    # The principal id of the person it starts for, recorded with `secret_keys` just before the start call. None: no
    # start call was made, or a run stored before the field.
    person: str | None = None
    # Its wait for a free place, while it waits (and `person` is then whom it will start for).
    wait: PlaceWait | None = None
    # Whether its session cloned a repository of the project, so its work may be on a branch there. It follows the start
    # as `secret_keys` does: what the start would do from just before the start call, then what it did, and False once it
    # is refused. None: no start call was made, or a run stored before the field (`builds.cloned` reads it).
    cloned: bool | None = None
    # Its agent session is closed for good, its sandbox with it, since then: it never resumes, and the next run of its
    # agent starts a new session (`domain.closing`). None: it is not, or a linked run, whose session is its person's.
    closed_at: datetime | None = None
    # What the last look into its sandbox found, once its task has nothing to land (`Kept.UNPUSHED`, `Kept.UNREAD`);
    # None: not looked at.
    kept: Kept | None = None
    # Since when its person has no role left in the workspace: its agent is stopped and never starts again for them.
    # `stripped`: its sandbox holds none of their keys, logins and git tokens any more. A person who comes back clears
    # both.
    left_at: datetime | None = None
    stripped: bool = False
    # Where a workspace admin saved the work of its sandbox when they took it over (a commit, or the name of a file of
    # the task): nothing of it is only there any more.
    saved: str | None = None
    # Why the last take-over of its work did not end, once its caller waited no more: the task page says it.
    not_taken: str | None = None
    version: int = field(
        default=0, compare=False
    )  # the stored version it was read at; 0: never saved

    @property
    def live(self) -> bool:
        return self.status.live

    @property
    def closes(self) -> bool:
        """Whether it has an agent session that the work service started, and that is not closed yet."""
        return (
            self.origin is Origin.STARTED
            and self.session_id is not None
            and self.closed_at is None
        )

    @property
    def shown(self) -> RunStatus:
        """Its status as people and agents see it: a run that waits for a place still waits while a try is made."""
        return RunStatus.WAITING if self.wait is not None else self.status

    @property
    def ahead(self) -> int | None:
        """How many starts are ahead of it, while it waits for a free place."""
        return self.wait.ahead if self.wait is not None else None

    @property
    def not_begun(self) -> bool:
        """A first start that waits for a place: it has no session and no branch."""
        return self.wait is not None and self.session_id is None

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
class Cleared:
    """Whether an act that waited may take place now (`Clearance`). `refused`: it may not, and why. `held`: not now, and
    why; it is asked again. `unread` with it: what decides could not be read. None of them: it may."""

    refused: str | None = None
    held: str | None = None
    unread: bool = False


CLEAR = Cleared()


@dataclass(frozen=True)
class SessionStart:
    """What the stage engine asks the agent session service for: one agent session on a task, in the task's sandbox.
    `run_id` is the idempotency key: a repeat of the same start gives the same session. `branch` is the task's branch
    it works on (None: the project's checkout as it is); a build cuts it from `base` (None: the remote's default
    branch), or makes it from `new_from` when `new_branch`; a subtask's build cuts it from its `family` branch, itself
    cut from `base`. `brief` is its first prompt, which ends with the instructions of its organisation, workspace and
    project; a run with a clone is asked before it to run `setup`.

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
    # An agent that reads a branch built before (a reviewer, a helper, the landing agent): the branches its sandbox cuts
    # it from when the remote lacks it, the first one the remote has, as its build's did.
    cut_from: tuple[str, ...] = ()
    # The project's setup command. The agent runs it, not the platform: the first prompt of a start that clones the
    # repository asks for it.
    setup: str = ""
    organisation_id: str | None = None  # an organisation coordinator's scope
    on_behalf_of: str | None = None  # the principal id a Master runs for
    asker: Asker | None = None  # of a start that waited (`PlaceWait.asker`)
    # A start by hand that waited: its person's right to start runs on the task is read again before it.
    ask_right: bool = False
    # The labels of the task's column and of its agent there, for the session's readers.
    stage_label: str = ""
    agent_label: str = ""


@dataclass(frozen=True)
class MovedIn:
    """The newest move of a task into the column it is in, as its history says: when (`at`), and the person who made it
    (`by`, a principal id); `by` is None when an agent or the work service made it. `head`: the head commit of the
    task's branch just before a move into the column that lands, which is what that move approved ("" when the forge
    had no such branch); None when it was not read."""

    at: datetime
    by: str | None = None
    head: str | None = None


@dataclass(frozen=True)
class Recipient:
    """Whom an agent session starts for (`person`, a principal id), and the names (never a value) of the secrets it
    could give them: those of its profile that they may use now. `secret_keys` None: they could not be read. `clones`:
    its session would clone the project's repository; True also when the project's repository could not be read."""

    person: str | None
    secret_keys: tuple[str, ...] | None
    clones: bool = False


@dataclass(frozen=True)
class SessionStarted:
    """An agent session started or resumed. `waiting`: it stopped at a request before it took its prompt. For a build,
    the branch its sandbox cut the task's branch from (`base`, and `base_remote` when it was the remote's; a subtask's is
    its family branch), what that family branch is cut from (`family_base`), and the branch a new branch was made from
    (`made_from`). `cloned`: the project's repository was cloned into its sandbox."""

    session_id: str
    waiting: bool = False
    base: str | None = None
    base_remote: str | None = None
    family_base: str | None = None
    family_base_remote: str | None = None
    made_from: str | None = None
    # The names (never a value) of the secrets the session got from its profile; None: not known.
    secret_keys: tuple[str, ...] | None = None
    cloned: bool = False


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
    """Where a task's changes are: its branch, and the branches of the project's repository that it was cut from, the
    first one that the repository has (`builds.cut_from`). Empty: it was cut from the repository's default branch,
    and the project names none."""

    branch: str
    cut_from: tuple[str, ...]


class LandingStatus(StrEnum):
    LANDING = "landing"
    LANDED = "landed"
    FAILED = "failed"  # the task stays in Done with the reason, and can be retried
    CONFLICT = (
        "conflict"  # the rebase hit a conflict: the task went back to In progress
    )
    NOT_LANDED = "not_landed"  # its landing is off: Done keeps its checkout and branch until you discard them
    DISCARDING = "discarding"
    DISCARDED = "discarded"  # its checkout and branch are gone, without landing


# A landing that is landed with nothing on a branch (`TaskLanding.nothing`): the project names no repository, and no
# build cloned one. The only copy of the work is in the task's sandbox and files.
NO_REPOSITORY = "no_repository"


@dataclass(frozen=True)
class TaskLanding:
    """The latest attempt to land a task's branch onto its base, or what became of its work when its landing is off. It
    lives in its task's project (`project_id`, never changed). `version` is the stored version it was read or saved at
    (0: never saved): a save of a landing saved since is refused (`LandingChanged`)."""

    task_id: int
    project_id: int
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
    # A new branch the task made: the pull request link its push printed, and what became of the branch when it wasn't
    # pushed (no remote) or wasn't deleted with discarded work (it holds some), and why.
    pull_request: str | None = None
    branch_note: str | None = None
    # A landing through the task's pull request names it (`pull_request` is its link), says what it waits for while
    # checks run ("Waiting for checks on PR 41"), and, once merged, the note of what could not be done.
    pull_number: int | None = None
    waiting: str | None = None
    # The person the landing acts for (a principal id): who moved the task or asked for it. A landing that waits for
    # checks goes on for them after a restart (`Acting`); None: no person, and it does not go on.
    acting_for: str | None = None
    # Why it is landed with nothing on a branch: `NO_REPOSITORY`. None: its work landed, its branch had no commits, or
    # the landing was stored before the field.
    nothing: str | None = None
    # The head commit of the task's branch that was approved: read before its move into the column that lands, or when a
    # person asked for a Retry ("" when the forge had no such branch). Only that head lands, and an agent's retry keeps
    # it. None: it was not read, or there is no repository.
    approved: str | None = None
    version: int = field(default=0, compare=False)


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
    """The repository a project's tasks land in: its `source_control` id, `acme/app` on the default forge, or
    `github:acme/app` on a named forge (the forge is part of the id)."""

    repository: str

    @property
    def forge_name(self) -> str | None:
        """The named forge the repository is on (`github`); None on the default forge."""
        name, colon, _ = self.repository.partition(":")
        return name if colon else None


@dataclass(frozen=True)
class WorkToPush:
    """The work of a build that moves its task on: the forge must have it, on `branch` of `repository`. `since`: when the
    task entered the column that builds."""

    task_id: int
    repository: str
    branch: str
    since: datetime | None = None


@dataclass(frozen=True)
class PullRequestRecord:
    """A task's pull request, or why it has none: a task has at most one record. `number` is None while there is no pull
    request, with the `reason` (subtasks, landing off, a target the remote lacks, the project's switch) or when opening
    it failed (`failed`: the task stays in the column, and a retry opens it). `pushed` is the head commit of its branch as
    the work service last read it on the forge (the agent pushes it), `pushed_head` that branch; `forge` is the
    repository the refresh reads it in. `read_at` is when the forge last answered. `conflict_head` is the head commit the task was last sent back to
    its builder for, its pull request conflicting with its base: the same head conflicting again isn't sent back again.
    `opened_base` is the branch its pull request was last opened into, or had its base set to: `base` is what the forge
    says now, which a hand on the forge may have changed. `moved_on_forge`: its base was changed on the forge, which the
    reason says; meanwhile `held_reason` and `held_failed` keep the reason and the failure the record had before, which
    come back once its base is back (a failed read in between changes neither). `review_entered`: the task's last entry
    into the column that opens its pull request gave it one (an entry that gives none clears it), so Done merges only
    `reviewed`, the first head of its branch that this stay in the column read (None until a read finds the branch).
    `reviewed_from` is the head of the task's own branch read with it: the same commit, except for a task that lands on
    a new branch, whose `reviewed` is the new branch's head once the work service put the task's branch onto it. Done
    lands such a task's branch on its new branch only at `reviewed_from`. Each entry clears both; a re-open in the
    column never moves them. `pushed` stays the lease of the next push. It
    lives in its task's project (`project_id`, never changed); `version` is the stored version it was read or saved at
    (0: never saved), and a save of a record saved since is refused (`PullRequestChanged`)."""

    task_id: int
    project_id: int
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
    review_entered: bool = False
    reviewed: str | None = None
    reviewed_from: str | None = None
    version: int = field(default=0, compare=False)

    @property
    def summary(self) -> str:
        return checks_summary(self.checks)


# Landing: what the landing ports (`Lands`, `Retargeting`, `Forges`) and the git ports are asked, and what they answer.


@dataclass(frozen=True)
class Checkout:
    """Where git runs for landing: the checkout of task `task_id` in its sandbox, or, with no task, the project's shared
    checkout (where family branches and new branches live until they are pushed). The adapter of the git ports finds
    it from the ids."""

    project_id: int
    task_id: int | None = None


@dataclass(frozen=True)
class SecretFound:
    """A commit that would land holds a secret's value: which secret, the commit's short id (the branch's head, when the
    forge's diff of the whole branch found it), and the file, never the value."""

    name: str
    commit: str
    path: str | None = None  # None: the commit's message


@dataclass(frozen=True)
class CommitChange:
    """What one commit between a task's base and its branch brings, for the landing scan: a file it adds or changes, as
    the commit leaves it, with that file in each of its parents; or, with no path, its message."""

    commit: str
    path: str | None
    content: bytes = field(repr=False)
    before: tuple[bytes, ...] = field(
        default=(), repr=False
    )  # the file in each parent: empty where it had none


@dataclass(frozen=True)
class LandSpec:
    """What landing a task's branch needs: rebase it onto its base in the task's checkout, fast-forward the base, push
    the base if it tracks a remote, then remove the task's checkout and its branch. A base that tracks a remote branch
    is landed on there first, from the task's checkout, and the base of the project's checkout follows when it can.
    First, no commit that would land may hold the value of a secret of the project's agents (`SecretScan`).

    On the forge (`source_control`), with no git: the branch the agent pushed is opened as a pull request into `base`
    in `repository` and merged at once, pinned to its head, then deleted. A `base` the forge lacks is made from
    `create_from` first (a family branch, a new branch)."""

    task_id: int
    project_id: int
    branch: str
    base: str | None = None  # None: what the project's checkout has checked out
    repository: str | None = None  # the task's repository, by its `source_control` id
    # A parent's family branch: its checkout is opened on the branch first when no agent opened it.
    opens: bool = False
    # `base` is a new branch the task made, from `made_from` (None: git says where from): once landed, it is pushed with
    # an upstream, for a pull request.
    new_branch: bool = False
    made_from: str | None = None
    # A subtask landing on its family branch: its parent `family_task`, whose checkout may have the family branch
    # checked out. If it has, the branch fast-forwards there; checked out anywhere else, git's refusal stands.
    family_task: int | None = None
    # A new branch whose pull request was opened at QA: `lease` is the commit pushed for it last. Landing pushes over it
    # with `--force-with-lease` against that commit, so a branch rebuilt since still goes through.
    lease: str | None = None
    # Where `base` is made from on the forge when it isn't there: the family's base for a family branch, the branch a
    # new branch was made from. None: a base the forge lacks fails the landing.
    create_from: str | None = None
    # The title and the body of the pull request a landing on the forge opens.
    title: str = ""
    body: str = ""
    # The head of `branch` that was reviewed (a new-branch task's, read at QA): a branch at another head, or gone, lands
    # nothing (HeadNotReviewed), and the merge is pinned to it. None: the branch lands at its head now.
    pin: str | None = None
    # The head of `branch` when its landing started, so when its approval was given (`""`: the forge had no such
    # branch): a branch pushed to since lands nothing (LandingFailed), and a Retry lands its head then. None: not read.
    approved: str | None = None

    @property
    def project(self) -> Checkout:
        return Checkout(self.project_id)

    @property
    def checkout(self) -> Checkout:
        return Checkout(self.project_id, self.task_id)

    @property
    def family_checkout(self) -> Checkout | None:
        if self.family_task is None:
            return None
        return Checkout(self.project_id, self.family_task)


@dataclass(frozen=True)
class LandResult:
    base: str
    commit: str | None = None  # the base's new head, once landed
    pushed_to: str | None = (
        None  # the remote branch the base was pushed to; None when it tracks none
    )
    conflicts: tuple[
        str, ...
    ] = ()  # the rebase stopped on these files and was aborted: nothing landed
    onto: str | None = (
        None  # the base's head before the fast-forward: its work is onto..commit
    )
    secrets_found: tuple[
        SecretFound, ...
    ] = ()  # commits that would land hold these values: nothing landed
    # A new branch: the pull request link its push printed, or why it wasn't pushed (no remote), or that a retry found
    # it pushed without its link kept.
    pull_request: str | None = None
    unpushed: str | None = None
    # A base that tracks a remote branch lands there first: when the base of the project's checkout couldn't follow,
    # why, and how to update it. None when it followed.
    note: str | None = None
    # The remote branch a conflict or a secret was found against (`origin/main`): what the builder rebases onto. None
    # for a base that tracks none.
    against: str | None = None
    # The forge can't merge the branch into its base (a conflict): nothing landed. The forge names no files, so
    # `conflicts` is empty.
    conflict: bool = False
    # The pull request a landing on the forge opened and merged: its number.
    pull_number: int | None = None
    # With `conflict`: what the forge said of it (Forgejo names the paths changed on both sides), for the builder.
    conflict_detail: str | None = None


@dataclass(frozen=True)
class DiscardSpec:
    """What throwing a task's work away needs: its checkout, uncommitted files included, and its branch. With
    `new_branch`, `base` is a new branch the task made: it goes too, when it holds nothing the branch it was made from
    lacks."""

    task_id: int
    project_id: int
    branch: str
    base: str | None = None
    new_branch: bool = False
    repository: str | None = None  # the task's repository, by its `source_control` id
    # The branch a new branch was made from: the new branch goes only while it holds nothing that one lacks.
    made_from: str | None = None

    @property
    def project(self) -> Checkout:
        return Checkout(self.project_id)

    @property
    def checkout(self) -> Checkout:
        return Checkout(self.project_id, self.task_id)


@dataclass(frozen=True)
class DiscardResult:
    """What discarding left: why a new branch the task made stays, None when it went, or there was none."""

    kept: str | None = None


@dataclass(frozen=True)
class BranchPush:
    """Where a new branch was pushed, `origin/125-fix-login`, and the pull request link the remote printed; with no
    remote to push it to, why it wasn't."""

    pushed_to: str | None
    pull_request: str | None = None
    unpushed: str | None = None


@dataclass(frozen=True)
class BaseFollow:
    """Whether the base of the project's checkout followed a landing onto its remote branch. `commit`: where that base
    is afterwards (None when the project has no such branch, `missing`, or git couldn't say). It moved, or had nothing
    to do (it holds the landed commit already), when nothing else is set; otherwise what kept it: uncommitted files of
    the project's checkout the move would overwrite (`in_the_way`), commits the remote lacks (`own`, the first few as
    `abc1234 Subject`, of `own_count`), checked out in another checkout (`elsewhere`, as git names it), no such branch
    there (`missing`), or git's own reason (`refused`)."""

    commit: str | None
    in_the_way: tuple[str, ...] = ()
    own: tuple[str, ...] = ()
    own_count: int = 0
    elsewhere: str | None = None
    refused: str | None = None
    missing: bool = False

    @property
    def followed(self) -> bool:
        return not (
            self.in_the_way
            or self.own_count
            or self.elsewhere
            or self.refused
            or self.missing
        )


class BaseState(StrEnum):
    """What bringing a branch up to date with the remote branch it tracks came to."""

    CURRENT = "current"  # it was at the remote's commit already
    FAST_FORWARDED = "fast_forwarded"  # it moved to the remote's commit
    NOTHING_TO_DO = "nothing_to_do"  # it is ahead of its remote, or tracks none
    COULD_NOT = "could_not"  # see `BaseUpdate.reason`
    # The remote couldn't be reached, or didn't answer in time: nothing moved, see `BaseUpdate.reason`.
    FETCH_FAILED = "fetch_failed"


@dataclass(frozen=True)
class BaseUpdate:
    """The outcome of bringing a branch up to date. `remote_branch` is the branch it follows (`origin/main`), when it
    tracks one; `commit` where the local branch is afterwards, when git could say; `reason` is set when the state is
    COULD_NOT or FETCH_FAILED: a sentence naming what stopped it.

    Where a build is cut from: `cut_from` names the remote branch (`origin/main`) and `cut_at` its commit as last
    fetched, whenever the branch tracks one that is there, whatever became of the local branch; both None when the
    build is cut from the local branch as it is (it tracks none, its remote branch is gone, or was never fetched).
    `unpushed` counts the local branch's commits that remote branch lacks, and `first_unpushed` names the first few of
    them, oldest first, as `b93375b Subject`, for the task's note. `diverged`: the local branch has commits of its own and
    lacks the remote branch's commit it is cut at, so a plain push of it is rejected."""

    state: BaseState
    remote_branch: str | None = None
    commit: str | None = None
    reason: str | None = None
    cut_from: str | None = None
    cut_at: str | None = None
    unpushed: int = 0
    first_unpushed: tuple[str, ...] = ()
    diverged: bool = False


@dataclass(frozen=True)
class PushSpec:
    """What pushing a task's branch for its pull request needs: first, no commit in `base..branch` may hold a value of
    `secrets`. It pushes `branch` to the remote `base` tracks (else `origin`) as `head` (the branch itself when None; a
    new branch the task makes, for a new-branch task), the first time with an upstream, after a send-back (`lease`: the
    commit it pushed last) with `--force-with-lease` against that commit.

    On the forge (`source_control`), with no git: the agent pushed `branch` from its sandbox; the push reads its head in
    `repository`, scans what it adds to `base` for the values of the project's agents' secrets (`SecretScan`), and
    pushes nothing."""

    task_id: int
    project_id: int
    branch: str
    base: str
    head: str | None = None
    lease: str | None = None
    repository: str | None = None  # the task's repository, by its `source_control` id
    # Done pushes before it merges: the task's checkout must hold nothing uncommitted, as landing requires, since
    # removing it after the merge loses it.
    clean: bool = False
    # The head of `branch` that was reviewed (a re-open in the column that opens the pull request of a new-branch task):
    # a branch with work at another head is put nowhere (HeadNotReviewed), so `head` keeps what was reviewed.
    pin: str | None = None

    @property
    def project(self) -> Checkout:
        return Checkout(self.project_id)

    @property
    def checkout(self) -> Checkout:
        return Checkout(self.project_id, self.task_id)


@dataclass(frozen=True)
class PushResult:
    """What pushing left: where the pull request goes. `head` and `base` are branch names on the remote; `commit` the
    commit pushed (with `nothing` or `unpushed`, the branch's head when the forge has the branch: Done compares it with
    the head that was reviewed). `branch_commit` is the head of the task's branch that it read: `commit` too, unless the
    work went onto a new branch (`head`), whose head after that is `commit`. With `secrets_found`, the work service put
    nothing anywhere and opens no pull request; on a forge the agent pushed the branch before the scan, so the values
    are there already. With `unpushed`, nothing was put anywhere, and it says why (the project has no such remote, the
    remote lacks the base, the branch has no commits ahead of it). With `nothing`,
    that is why: the branch has no commit that both the base and the remote's target, as last fetched, lack, so a pull
    request would hold nothing. `nothing` is the commit it was compared against: the remote target's, or else the
    base's, whichever holds the whole branch."""

    remote: str | None = None
    head: str | None = None
    base: str | None = None
    commit: str | None = None
    secrets_found: tuple[SecretFound, ...] = ()
    unpushed: str | None = None
    nothing: str | None = None
    branch_commit: str | None = None


@dataclass(frozen=True)
class MergedSpec:
    """What is left once a task's pull request is merged on its forge: fetch the remote the base tracks, fast-forward
    `base` in the project's checkout, then remove the task's checkout, the local `branch` and, when `head` is given,
    that branch on the remote. A merged pull request is the proof the branch landed: a rebase merge rewrites its
    commits, so no ancestor check holds."""

    task_id: int
    project_id: int
    branch: str
    base: str
    head: str | None = (
        None  # the branch the pull request came from on the remote, deleted there if it is still there
    )
    # The commit the forge merged (the pull request's head). Nothing is removed unless the local branch holds no more
    # than it and the task's checkout nothing uncommitted: work added since a merge by hand would be lost.
    merged: str | None = None
    # Nothing merged: the commit the work service pushed to `head` last. The remote branch is deleted only while it
    # still points there, so commits someone else pushed on it stay.
    lease: str | None = None
    repository: str | None = None  # the task's repository, by its `source_control` id

    @property
    def project(self) -> Checkout:
        return Checkout(self.project_id)

    @property
    def checkout(self) -> Checkout:
        return Checkout(self.project_id, self.task_id)


@dataclass(frozen=True)
class MergedResult:
    """What was found after a pull request merged: the target's head (`commit`), where the work started (`onto`: its
    work is onto..commit) and the remote branch it fast-forwarded from. `note` says what could not be done (the base
    that could not fast-forward, a remote branch that stayed) and what to do about it; nothing is undone."""

    commit: str | None = None
    onto: str | None = None
    pushed_to: str | None = None
    note: str | None = None
    # The branch or the task's checkout holds work the merged pull request doesn't (added or left uncommitted since a
    # merge by hand): what it is. Nothing was fetched, moved or removed.
    unmerged: str | None = None


@dataclass(frozen=True)
class LandedWork:
    """A subtask's work that landed on its family's base, in a family without a family branch: the subtasks after it
    build on that commit."""

    task_id: int
    commit: str


@dataclass(frozen=True)
class RetargetSpec:
    """What moving a started task's landing onto another branch needs, in the project's checkout: the base its work was
    cut from (`old`), the branch to land on now (`new`: a local one, one only a remote has, or with `create` one to make
    at the commit the work was cut from: `old`'s, or its remote branch's), the task's work branches that haven't landed,
    and the commits its subtasks landed on `old`. With `undo`, it puts back what an accepted change wrote, for one the
    board refused after: `new` is the local branch that change answered, `made` the commit of the branch it made, if
    any."""

    project_id: int
    old: str
    new: str
    branches: tuple[str, ...] = ()
    landed: tuple[LandedWork, ...] = ()
    create: bool = False
    undo: bool = False
    made: str | None = None
    # The remote branch of `old` the work was cut from: where each work branch started is read against it, while the
    # project's checkout has it. None for work cut from the local branch.
    old_remote: str | None = None
    # With `undo`: the work branches and the remote branch each remembered, which the change removed (`RetargetResult`).
    remotes: tuple[tuple[str, str], ...] = ()
    repository: str | None = (
        None  # the project's repository, by its `source_control` id
    )

    @property
    def project(self) -> Checkout:
        return Checkout(self.project_id)


@dataclass(frozen=True)
class RetargetResult:
    base: str  # the local branch the work lands on now: `new`, or the local branch tracking a remote's `new`
    made: str | None = (
        None  # the commit of the local branch the change made: a new one, or one tracking a remote's
    )
    # Each work branch that remembered a remote branch of the old base, and that branch: the change removed them, and
    # an undo writes them back.
    remotes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ForgeFound:
    """The forge a checkout's remote is on, as it was detected, or why none was found."""

    forge: ForgeInfo | None = None
    reason: str | None = None


class Ending(StrEnum):
    """How a landing through the task's pull request ended."""

    MERGED = (
        "merged"  # the pull request is merged and the project's checkout is up to date
    )
    FAILED = "failed"  # a Retry fixes it, once the cause is gone: no agent can help
    REFUSED = "refused"  # git refusing, a branch the agent did not push: the Done agent can clear the way
    CONFLICT = "conflict"  # the forge can't merge it into its base: the task goes back to its builder, who rebases
    SECRETS = (
        "secrets"  # a commit holds a secret's value: the task goes back to its builder
    )
    LEFT = "left"  # the task left the column that lands while the landing waited: the landing already ended
    NOTHING = "nothing"  # the branch has no commits ahead of its target: landed with nothing merged, cleaned up


@dataclass(frozen=True)
class PullOutcome:
    """What came of landing through the task's pull request. `number` and `url` name the pull request, whatever came of
    it."""

    ending: Ending
    error: str | None = None
    number: int | None = None
    url: str | None = None
    merged: MergedResult | None = None
    found: tuple[SecretFound, ...] = ()
    # A conflict: what the forge said of it (Forgejo names the paths changed on both sides), for the builder.
    conflict_detail: str | None = None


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
    # The repository its tasks land in (None: it names none, so nothing lands), and whether its tasks get a pull request
    # at QA (else Done opens one and merges it at once).
    forge: ForgeInfo | None = None
    pull_requests: bool = True
    # Where its tasks with no branch chosen are built and land; None, the remote's default branch.
    default_branch: str | None = None


class RunError(Exception):
    pass


class RunRefused(RunError, ValueError):
    """The run cannot start, stop or resume (a session of that agent is live, the agent isn't offered, …)."""


class DefaultBranchUnknown(RunError):
    """The forge did not say which branch of a repository is the default one: its words say why. That decides nothing:
    it can say it later."""


class NoDefaultBranch(DefaultBranchUnknown):
    """The forge answered: it names no default branch for the repository, or the repository has no branch yet."""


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


class NoPlace(SessionFailed):
    """The engine runs as many live agents as it may: nothing was started or resumed. The same call works once an agent
    gives its place back."""


class NotAsked(SessionFailed):
    """The work service could not read what the call needs, so it did not make it: nothing was done, and this says
    nothing about the session."""


class SessionBlocked(SessionFailed):
    """The agent session waits for an answer to a request: it takes no prompt until someone answers it."""


class SessionGone(SessionFailed):
    """The agent session can't be resumed: the service says it is closed or failed. A new one starts. (A session not found
    is not gone: IAM gives "not found" to a caller who may not read it too.)"""


# The codes of a failed start that a retry cannot clear: only a change does (the person adds or fixes a login, a profile
# change, the offer of logins). The agent session service names them in the session's `error` event. Not
# `login_not_in_person`: it says who made the call (a recovery not made in person), not what the person has, and the
# next start may be made for them: it waits as any other failure, longer each time.
LASTING_FAILURES = frozenset({"no_credential", "login_not_offered", "login_not_usable"})
# The code of a resume whose agent no longer has the conversation: no later resume can bring it back.
CONVERSATION_LOST = "conversation_lost"
# What its `error` event says of the sandbox: only this value says that the sandbox which held the conversation is gone.
SANDBOX_REPLACED = "replaced"


# The code of a session whose resume failed: it stays stopped, and can be resumed again.
RESUME_FAILED = "resume_failed"
# The codes of a start that found no login or key it may run on, or that the workspace's offer refused. Not
# `usage_limit`: that session goes on by itself at the reset.
REFUSED_STARTS = LASTING_FAILURES | {"login_not_in_person", "offer_refused"}


@dataclass(frozen=True)
class SessionFailure:
    """Why an agent session failed or stopped, as the agent session service said it: its text, its code and, for a lost
    conversation, what it says of its sandbox (`replaced`, `kept`). `at_start`: its agent did not come up (a login can
    be refused to an agent that runs, too)."""

    reason: str | None = None
    code: str | None = None
    sandbox: str | None = None
    at_start: bool = False

    @property
    def lost(self) -> bool:
        """Its conversation is gone: only a fresh session goes on."""
        return self.code == CONVERSATION_LOST

    @property
    def replaced(self) -> bool:
        """The sandbox that held the lost conversation is gone, and an empty one took its place. False in doubt: files
        that were not pushed may still be in it."""
        return self.lost and self.sandbox == SANDBOX_REPLACED

    @property
    def not_resumed(self) -> bool:
        """The resume of an ended session did not bring its agent back."""
        return (
            self.lost
            or self.code == RESUME_FAILED
            or (self.at_start and self.code in REFUSED_STARTS)
        )

    @property
    def said(self) -> str:
        """Why, in the service's words, never empty."""
        return self.reason or self.code or "its agent session stopped on an error."

    @property
    def lasting(self) -> bool:
        """A retry cannot clear it: only a change does."""
        return self.code in LASTING_FAILURES


class SandboxUnread(RunError):
    """A run's sandbox could not be looked into, or a credential of it could not be taken away: nothing is known, and
    nothing is decided. The next check tries again."""


class KeysStay(SandboxUnread):
    """A credential of a run's sandbox still works, as it could not be taken away: the message names it."""


class TakeOverRefused(RunError, ValueError):
    """A run's work can't be taken over now: the message says why. Its sandbox stays as it is."""


class PushUnsafe(RunError):
    """A run's work can't be pushed from its sandbox: programs of its person could run beside the credential of the
    push. Nothing was done: its files can still be saved."""


class SessionUnavailable(SessionFailed):
    """The agent session service does not serve the call here now (this process runs no agent): nothing was done, and
    the same call may work shortly."""


class OfferNotRead(SessionUnavailable):
    """The service could not read the offer of this one workspace, or whether the person may use agent sessions there:
    nothing was done. A call for another workspace may work now."""


class NoChanges(RunRefused):
    """A task has no changes to show: `kind` says why (`nothing` built yet, `landed` with its `commit`, `gone` work,
    `no_repository`: it finished with nothing to land)."""

    def __init__(
        self, message: str, kind: str = "nothing", commit: str | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.commit = commit


class LandingFailed(RunError):
    """Landing stopped, with the reason. Nothing that was committed is lost."""


def pushed_since(branch: str, approved: str, head: str | None) -> str:
    """Why a branch pushed to after its landing was approved lands nothing. `approved` "": it was not on the forge."""
    was = f"at {approved[:8]}" if approved else "not on the forge"
    now = f"at {head[:8]}" if head else "gone"
    return (
        f"{branch} was {was} when its landing was approved and is {now}, so nothing merged: read what changed, then "
        "Retry to land it."
    )


class PullFailed(RunError):
    """A forge call for a task's pull request failed: the forge's refusal, or no access. The message is the reason for
    the owner and holds no token."""


class PullGone(PullFailed):
    """The forge has no such pull request any more."""


class PullConflict(PullFailed):
    """The forge can't merge the pull request: its branch conflicts with the target. The builder rebases it. `detail`:
    what the forge said of the conflict (Forgejo names the paths changed on both sides), for the builder's note."""

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = forge_says(detail)


CONFLICT_DETAIL = (
    500  # the most characters of what the forge said of a conflict that a note shows
)


def forge_says(detail: str | None) -> str | None:
    """What the forge said of a conflict, on one line and cut to `CONFLICT_DETAIL` characters; None when it said
    nothing."""
    text = " ".join((detail or "").split())
    if not text:
        return None
    return text if len(text) <= CONFLICT_DETAIL else text[: CONFLICT_DETAIL - 1] + "…"


class PullChecksFailed(PullFailed):
    """A check of the pull request failed: the message names them."""


class PullUnreachable(PullFailed):
    """The forge, or what reaches it, did not answer."""


class PullHeadChanged(PullFailed):
    """The pull request's head is not the commit the merge was pinned to: nothing merged."""


class LandingChanged(RunError):
    """A task's landing was saved since it was read (CAS): read it again."""


class PullRequestChanged(RunError):
    """A task's pull request record was saved since it was read (CAS): read it again."""


class SandboxUnreachable(RunError, ConnectionError):
    """The sandbox that holds a checkout git runs in for landing did not answer."""


class WorkGone(LandingFailed):
    """The task's checkout, or a parent's family branch, is gone. A landing that went through after the work service
    stopped waiting for it leaves them so: the Lander then looks for it in the base's history."""


class GitTimedOut(LandingFailed):
    """A git command that was given a time limit didn't answer in time, and was stopped."""


class GitRefused(LandingFailed):
    """git refused to land the branch: leftovers in the task's checkout, the project's checkout with changes in the
    way, the base checked out in another checkout or not a fast-forward, a push the remote rejected. The landing agent
    can clear the way. Anything else that stops a landing (a checkout gone, its sandbox failing) is a plain
    LandingFailed."""


class NotPushed(GitRefused):
    """The forge has no such branch: the task's agent did not push it."""


class NotLanded(GitRefused):
    """The clean-up after a landing found the task's branch holding commits the branch it landed on lacks (one made in
    the task's checkout after the push, say): it removes nothing, so that work stays, and a Retry lands it. Never a note
    on a landed task."""


class RetargetRefused(RunError):
    """A started task's work can't land on the branch asked for: it lacks where the work started, or a commit a subtask
    landed, or git can't make or find it. Nothing was written."""


class Unopened(StrEnum):
    """Why landing can't check a branch for a secret: it says who can go on (`scan.unscannable`)."""

    REFUSED = "refused"  # the secret service can't scan it: gone, or not the work service's to scan
    NOT_YOURS = "not_yours"  # not known whether a run got it, and the person who moves the task can't use it
    NOT_READ = "not_read"  # the secrets of an agent profile, which the person who moves the task can't read


class SecretsUnopened(Exception):
    """Some of a project's secrets can't be scanned, so landing can't check a branch for them: each by name, never a
    value, with why (`why`, the same for all in a sequence of names)."""

    def __init__(
        self,
        names: Mapping[str, Unopened] | Sequence[str],
        why: Unopened = Unopened.REFUSED,
    ) -> None:
        self.reasons: dict[str, Unopened] = (
            dict(names) if isinstance(names, Mapping) else dict.fromkeys(names, why)
        )
        super().__init__(", ".join(self.reasons))

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.reasons)


class SecretsInPush(RunError):
    """A push for a task's landing through its pull request found commits holding the value of a project secret: the
    work service puts nothing anywhere and merges nothing. On a forge the agent pushed the branch before the scan, so
    the values are there already. Names the secret, the commit and the file, never the value."""

    def __init__(self, found: tuple[SecretFound, ...]) -> None:
        super().__init__(f"{len(found)} secret value(s) found in the branch")
        self.found = found


class NothingToLand(RunError):
    """A push for a task's landing through its pull request found that its branch has no commits ahead of its target:
    there is nothing for the forge to merge. `commit` is the commit it was compared against:
    the remote target's as fetched, or else the base's. `base` is the local branch the push was for, `target` its
    branch on the remote."""

    def __init__(self, commit: str, base: str, target: str) -> None:
        super().__init__(f"no commits ahead of {target} ({commit[:8]})")
        self.commit, self.base, self.target = commit, base, target


class HeadNotReviewed(RunError):
    """A push for a task's landing through its pull request found its branch at a head other than the one that was
    reviewed: the head its pull request was opened or updated at in the column that opens it, which its record keeps
    (`reviewed`; for a task that lands on a new branch, the head of its own branch, `reviewed_from`). Nothing was
    published, and nothing is merged. `number` is the pull request's, None when opening it failed
    there; `reviewed` the head that was reviewed, None when the record has a pull request and no such head; `head` the
    branch's head now, None when the forge does not have the branch."""

    def __init__(
        self, number: int | None, reviewed: str | None, head: str | None
    ) -> None:
        subject = f"PR #{number}'s head" if number is not None else "The task's branch"
        if reviewed is None:
            pull = f"PR #{number}" if number is not None else "The task's pull request"
            said = f"{pull} has no head that was reviewed"
        else:
            now = f"it is {head[:8]} now" if head else "it is not on the forge now"
            said = f"{subject} moved after the review at {reviewed[:8]}: {now}"
        super().__init__(said)
        self.number, self.reviewed, self.head = number, reviewed, head


class InvalidRecipe(RunError, ValueError):
    pass
