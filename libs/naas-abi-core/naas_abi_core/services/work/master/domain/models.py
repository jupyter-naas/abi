"""The Master: an agent that repairs the live work service for one person. It reads what its person may at once, and
changes anything only through requests its person approves in the web app (or one of the project's request approvers,
when a step needs a right its person doesn't hold). It acts on its person's tasks alone: a task of another person's,
or of no one's, is refused as not in its scope.

A Master's agent is an agent session, started, prompted and stopped through the `AgentLauncher` port (the `Runs` port
binds it): it works on no task, in its project's sandbox."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from naas_abi_core.services.work.actor import Actor

# How long a write waits for its person's answer before `master.*` hands back, so no agent's tool timeout cuts it:
# `master_wait(id)` waits as long again.
WAIT = 90.0
# A request nobody answered goes: it never runs once expired.
EXPIRE_AFTER = timedelta(minutes=30)
# How long an approved request stays held by the process that runs it: the process renews it while it runs (every
# quarter of it), and a request whose hold went past is one whose process is gone.
RUN_LEASE = timedelta(minutes=2)
MAX_WHY = 2_000
MAX_BODY = 256_000  # one answer holds about 1 MB


class MasterError(Exception):
    """A refusal `master.*` hands back as it is."""


class NotMaster(MasterError):
    """The agent session asking isn't a live Master's."""


class NotMine(MasterError):
    """A task of another person's, or of no one's: not in the asking Master's scope."""


class InvalidRequest(MasterError, ValueError):
    pass


class RequestNotFound(MasterError, LookupError):
    pass


class RightsUnread(MasterError):
    """Whether the Master still acts for its person could not be read at an approval: nothing changed, the request is
    still pending; approve it again later."""


class GitUnavailable(MasterError):
    """The sandbox can't run git for the Master now."""


class PlaceRefused(MasterError):
    """git was asked to run where no sandbox or checkout of the task or project is, or the read can't be made safe."""


class MasterKind(StrEnum):
    """Whose Master it is: a person's own, or a coordinator's, of a project, a workspace or the organisation."""

    PERSON = "person"
    PROJECT = "project"
    WORKSPACE = "workspace"
    ORGANISATION = "organisation"


@dataclass(frozen=True, order=True)
class MasterKey:
    """Which Master, and whose: a person's own, one per person per organisation (`person o1` of that person), or the one
    of a coordinator, keyed as that coordinator is (`project 3`, `workspace w1`, `organisation o1`, each of the
    coordinator's person). A project's id is its number; the others are string ids. `person` is a principal id, short
    ASCII with no `/`, `\\`, `#` or `:`: it goes in document ids."""

    kind: MasterKind
    id: int | str
    person: str

    def __post_init__(self) -> None:
        if self.kind is MasterKind.PROJECT:
            if isinstance(self.id, bool) or not isinstance(self.id, int):
                raise ValueError("A project's Master is keyed by its project's number.")
        elif not isinstance(self.id, str) or not self.id:
            raise ValueError(
                f"The {self.kind.value} Master {self.id!r} is keyed by a string id."
            )
        if not valid_person(self.person):
            raise ValueError(
                f"A Master's person is a principal id, not {self.person!r}."
            )

    @property
    def personal(self) -> bool:
        """A person's own Master: started, picked up again and stopped from their panel."""
        return self.kind is MasterKind.PERSON

    def __str__(self) -> str:
        return f"{self.kind.value} {self.id} of {self.person}"


def person_key(organisation_id: str, person: str) -> MasterKey:
    """A person's own Master of an organisation: Start, New and Stop in their panel."""
    return MasterKey(MasterKind.PERSON, organisation_id, person)


def key_text(key: MasterKey) -> str:
    """A key as one string, for a document id or a stored field: `person:o1:<person>`, `project:3:<person>`."""
    return f"{key.kind.value}:{key.id}:{key.person}"


def key_of(text: str) -> MasterKey:
    """The key `key_text` gave. Raises ValueError."""
    rest, colon, person = text.rpartition(":")
    kind, _, ident = rest.partition(":")
    if not colon or not ident:
        raise ValueError(f"No Master's key: {text!r}.")
    parsed = MasterKind(kind)
    return MasterKey(
        parsed, int(ident) if parsed is MasterKind.PROJECT else ident, person
    )


MAX_PERSON = 128
NOT_IN_PERSON = frozenset(" /\\?#%:")


def valid_person(person: object) -> bool:
    """A principal id that may go in a key: as the coordinators' keys take it."""
    return (
        isinstance(person, str)
        and 0 < len(person) <= MAX_PERSON
        and person.isascii()
        and person.isprintable()
        and not NOT_IN_PERSON.intersection(person)
    )


# A coordinator's Master that has had nothing to do this long stops, as a coordinator does.
IDLE_STOP_MINUTES = 15
MAX_OUTCOME = 4_000  # what `master_finish` hands its coordinator
MAX_REASON = 8_000  # the coordinator's reason, quoted in its Master's brief: as a reason that wakes a coordinator


@dataclass(frozen=True)
class MasterFor:
    """The coordinator a Master is started for, as the coordinators domain names it: `label` as the web app shows it
    ("Coordinator · acme/web", "Organisation coordinator"), `sender` as its messages are marked ("the acme/web
    coordinator", for "From the acme/web coordinator:")."""

    kind: MasterKind
    id: int | str
    label: str
    sender: str
    person: str  # the coordinator's person: its Master's too

    @property
    def key(self) -> MasterKey:
        return MasterKey(self.kind, self.id, self.person)

    @property
    def target(self) -> str:
        """How `master_coordinator_send` names it, whatever its name: `organisation`, `workspace:w1`, `project:3`."""
        return (
            "organisation"
            if self.kind is MasterKind.ORGANISATION
            else f"{self.kind.value}:{self.id}"
        )


class MasterEnd(StrEnum):
    """How a coordinator's Master ended."""

    FINISHED = "finished"  # it ran `master_finish`, with its outcome
    IDLE = "idle"  # nothing to do for the idle stop, with none of its write requests waiting
    STOPPED = "stopped"  # its person stopped it
    GONE = "gone"  # its agent session ended
    FAILED = "failed"  # it didn't start, and why


class MasterLife(StrEnum):
    """What listeners hear of a coordinator's Master: it starts, it started, or how it ended."""

    STARTING = "starting"
    STARTED = "started"
    FINISHED = MasterEnd.FINISHED.value
    IDLE = MasterEnd.IDLE.value
    STOPPED = MasterEnd.STOPPED.value
    GONE = MasterEnd.GONE.value
    FAILED = MasterEnd.FAILED.value


@dataclass(frozen=True)
class MasterEvent:
    """A coordinator's Master starting, started or ended, told to its listeners (the coordinators hear it). `detail` is
    the outcome it finished with, or why it didn't start."""

    key: MasterKey
    label: str  # its coordinator's
    request_id: int | None
    life: MasterLife
    detail: str | None = None


@dataclass(frozen=True)
class MasterSession:
    """One Master: what runs it, and whether it is live. `MasterAgent` starts and stops each, a person's and one per
    coordinator, keyed by `key`. Saved before the agent session service is asked to start it (`launching`), with its
    `run_id`: after a restart cut the start, a start with the same run id gives the session the first one made, if any.
    `session_id`: its agent session, which its person's Start resumes."""

    key: MasterKey
    project_id: int
    provider: str
    model: str | None = None
    effort: str | None = None
    session_id: str | None = None
    live: bool = False
    run_id: str | None = None
    launching: bool = False
    label: str | None = None  # a coordinator's Master: its coordinator's label
    sender: str | None = (
        None  # a coordinator's Master: who its coordinator speaks for, as `MasterFor.sender`
    )
    request_id: int | None = None  # the coordinator's request it was started for
    reason: str | None = None  # the coordinator's reason, as its brief quotes it
    started_at: datetime | None = None
    ended: MasterEnd | None = None  # how a coordinator's Master last ended
    outcome: str | None = None  # what it finished with
    resume: bool = False  # the start under way resumes `session_id`
    # The admin it runs for, as its start named them: a start that a restart cut is asked again for them, and only
    # they pick its conversation up again.
    by: Actor | None = None
    # A person's own Master that lost its conversation: what was lost, as its panel says it, kept with the fresh conversation that
    # took its place, until New or the next Start after that one ran. `kept_sessions`: the lost sessions whose sandbox
    # may still hold files, oldest first, for its person to close. `after_loss`: where its fresh conversation is.
    notice: str | None = None
    kept_sessions: tuple[str, ...] = ()
    after_loss: "AfterLoss | None" = None


class AfterLoss(StrEnum):
    """Where the fresh conversation of a person's own Master is, after a loss:
    - `owed`: it starts by itself, once its wait is over;
    - `held`: nothing starts it by itself any more (its person's Stop, the last wait, a lasting refusal), or it stopped on
      an error: its person's Start does, and the panel still says what was lost;
    - `ran`: its agent was up: the next Start ends what the panel says."""

    OWED = "owed"
    HELD = "held"
    RAN = "ran"


class StartRefused(MasterError):
    """The Master can't be set up, started or stopped now, and why: no project chosen, its project gone, or the agent
    session service refused or failed."""


@dataclass(frozen=True)
class MasterSettings:
    """What Settings chose for the Masters of an organisation: the project they run in (the one holding the work
    service's code), and their agent recipe."""

    project_id: int | None = None
    provider: str = "claude"
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class MasterProject:
    id: int
    name: str
    workspace: str = ""  # its workspace's name
    workspace_id: str | None = None


class AgentState(StrEnum):
    """An agent session's state, as the agent session service reports it (the values of the runs' `SessionState`)."""

    STARTING = "starting"
    READY = "ready"
    RUNNING = "running"  # a turn is in progress
    WAITING = "waiting"  # an open request waits for an answer
    IDLE = "idle"  # its turn ended
    RESUMING = "resuming"
    CLOSED = "closed"
    FAILED = "failed"


@dataclass(frozen=True)
class SeenAgent:
    """A Master's agent session as the service last reported it: its state, and since when, in epoch seconds."""

    state: AgentState = AgentState.STARTING
    since: float = 0.0
    # A failed session (its agent never started), or one that stopped on an error: why, as the service said it. None
    # when a failed one said nothing, and for one that stopped with no error (an idle stop).
    error: str | None = None
    # That failure is one a retry cannot clear (no login of its person can run it, …): only a change does.
    lasting: bool = False
    # A stopped session whose agent no longer has its conversation: only a fresh session goes on.
    lost: bool = False
    # Its sandbox is known to be another one than the one that held that conversation. False in doubt: files that were
    # not pushed may still be in it, so nothing closes the session.
    replaced: bool = False

    @property
    def ready(self) -> bool:
        """Its turn is over: what the idle stop reads."""
        return self.state in (AgentState.READY, AgentState.IDLE)

    @property
    def ended(self) -> bool:
        return self.state in (AgentState.CLOSED, AgentState.FAILED)

    @property
    def failed(self) -> bool:
        """Its agent never started: it never runs again, and a new start is a fresh one."""
        return self.state is AgentState.FAILED

    @property
    def up(self) -> bool:
        """Its agent really started (ready, at work, waiting or idle): not one still starting, nor one that failed."""
        return self.state in (
            AgentState.READY,
            AgentState.RUNNING,
            AgentState.WAITING,
            AgentState.IDLE,
        )


@dataclass(frozen=True)
class MasterLaunch:
    """A Master to start in its project's sandbox: fresh, or resuming its agent session `resume` (a person's own Master alone).
    `run_id` is the start's idempotency key."""

    run_id: str
    project_id: int
    provider: str
    model: str | None = None
    effort: str | None = None
    resume: str | None = None
    # A coordinator's Master: who it is for, the request and the reason it was started with. Always fresh.
    coordinator: MasterFor | None = field(default=None, kw_only=True)
    request_id: int | None = field(default=None, kw_only=True)
    reason: str | None = field(default=None, kw_only=True)
    # The admin who started it, for whom it runs.
    by: Actor | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class Launched:
    """A Master's agent session, started or resumed. `waiting`: it stopped at a request before it took its brief."""

    session_id: str
    waiting: bool = False


@dataclass(frozen=True)
class MasterState:
    """What the web app shows of a person's Master: whether it runs (or is starting), its agent session, and what runs
    it. `error` is why the last start failed, or why it stopped; `resumes`, whether Start picks its last conversation up
    again. `notice`: its last conversation was lost, what was lost and what to do; it stays while the fresh one runs.
    `kept_session_ids`: the lost sessions kept with their sandbox, for its person to close."""

    live: bool
    starting: bool
    session_id: str | None
    project_id: int | None
    provider: str | None
    model: str | None
    effort: str | None
    resumes: bool
    error: str | None = None
    notice: str | None = None
    kept_session_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class CoordinatorMasterState:
    """A coordinator's Master, as the board's snapshot lists it: its coordinator, the request it was started for,
    whether it runs (or starts), its agent session, on what recipe, since when, and how it last ended."""

    key: MasterKey
    label: str
    request_id: int | None
    live: bool
    starting: bool
    error: str | None
    session_id: str | None
    provider: str
    model: str | None
    effort: str | None
    started_at: datetime | None
    ended: MasterEnd | None = None
    outcome: str | None = None


class RequestKind(StrEnum):
    API = "api"
    GIT = "git"


class RequestState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


@dataclass(frozen=True)
class ApiAction:
    """A call of the work API: a `work` operation."""

    method: str
    path: str
    body: Any = None  # JSON, or None for no body

    kind = RequestKind.API


@dataclass(frozen=True)
class Place:
    """Where git runs: a task's sandbox (`task_id`), or its project's checkout (`task_id` None). `label` says what it is
    for, as its person reads it (`task 44's sandbox`, `project web's checkout`). A checkout is the clone in the asking
    Master's own sandbox: `session_id` names that Master's agent session (None for a task's sandbox)."""

    project_id: int
    task_id: int | None = None
    label: str = ""
    session_id: str | None = None


@dataclass(frozen=True)
class GitAction:
    place: Place
    argv: tuple[str, ...]

    kind = RequestKind.GIT


Action = ApiAction | GitAction


@dataclass(frozen=True)
class GitRun:
    """git in a place: `argv` after `git`, never through a shell. A read runs without a command the repository
    configures: no clean or smudge filter, no signature check. `config` holds `name=value` pairs that git gets as
    `-c name=value` before the subcommand, where they win over the repository's configuration."""

    argv: tuple[str, ...]
    timeout: float = 120.0
    read: bool = False
    config: tuple[str, ...] = ()


@dataclass(frozen=True)
class GitResult:
    code: int
    stdout: str = ""
    stderr: str = ""
    truncated: bool = False
    timed_out: bool = False
    redacted: bool = (
        False  # what git printed held a credential, and it was hidden (`***`)
    )


@dataclass(frozen=True)
class Outcome:
    """What an approved request did. `error` says why it failed."""

    output: str | None = None
    status: int | None = None  # an `api` call's HTTP status
    code: int | None = None  # git's exit code
    error: str | None = None
    output_omitted: bool = (
        False  # it has an output, left out where it was read (the board snapshot's log)
    )

    @property
    def failed(self) -> bool:
        return (
            self.error is not None or (self.status or 0) >= 400 or (self.code or 0) != 0
        )


@dataclass(frozen=True)
class MasterRequest:
    """A write a Master asked for: kept forever, as the log."""

    id: int
    action: Action
    why: str
    created_at: datetime
    state: RequestState = RequestState.PENDING
    comment: str | None = None  # its approver's, on approving or denying
    decided_at: datetime | None = None
    outcome: Outcome | None = None  # once an approved request ran
    finished_at: datetime | None = None
    decided_by: Actor | None = None  # who approved or denied it; None before then
    master: MasterKey = field(kw_only=True)  # which Master asked
    master_label: str | None = field(
        default=None, kw_only=True
    )  # a coordinator's Master: its coordinator's label
    # The run id the asking Master was started under: which of a coordinator's Masters, one after the other, asked.
    master_run: str | None = field(default=None, kw_only=True)
    # Approved and not finished: until when the process that runs it holds it (`RUN_LEASE`). None once it finished, and
    # for a request approved before holds were kept.
    running_until: datetime | None = field(default=None, kw_only=True)
    # The stored version it was read at (0: never stored). Equality ignores it.
    version: int = field(default=0, compare=False, kw_only=True)

    @property
    def kind(self) -> RequestKind:
        return self.action.kind

    @property
    def expires_at(self) -> datetime:
        return self.created_at + EXPIRE_AFTER

    @property
    def settled(self) -> bool:
        """Answered for good: denied, expired, or approved and run."""
        return self.state is not RequestState.PENDING and (
            self.state is not RequestState.APPROVED or self.finished_at is not None
        )

    def decided(
        self,
        state: RequestState,
        comment: str | None,
        now: datetime,
        by: Actor | None = None,
    ) -> "MasterRequest":
        return replace(
            self, state=state, comment=comment, decided_at=now, decided_by=by
        )

    def finished(self, outcome: Outcome, now: datetime) -> "MasterRequest":
        return replace(self, outcome=outcome, finished_at=now, running_until=None)

    def abandoned(self, now: datetime) -> bool:
        """Approved, not finished, and no process holds it now: the process that ran it is gone."""
        return (
            self.state is RequestState.APPROVED
            and self.finished_at is None
            and (self.running_until is None or self.running_until <= now)
        )

    def asked_by(self, session: MasterSession) -> bool:
        """Whether this Master asked for it. A person's own Master goes by its key: its Start picks its conversation up
        again under a new run, and its requests with it. A coordinator's Master is always fresh: only what it asked in
        its own life, under its own run, is its own, never an earlier Master's of the same coordinator."""
        if self.master != session.key:
            return False
        return session.key.personal or self.master_run == session.run_id


class RequestChanged(MasterError):
    """The request was saved by someone else since it was read: read it again."""


@dataclass(frozen=True)
class ApiReply:
    status: int
    body: Any  # JSON, the text of a reply that isn't, or None for an empty one
    truncated: bool = False
