"""Coordinators: a chain per person, an agent for each of a person's projects, one for each of their workspaces and one
for their organisation, each switched on by its person. A coordinator follows its person's tasks alone (`owner_id`):
two people's coordinators never act on the same task. One starts when something in its scope needs it, takes what woke
it, and stops once it has had nothing to do for a while. Each has its conversation log, its person's and their Master's
messages, its operations, the waits put on it and the proposals it settles.

A coordinator's agent is an agent session, started, prompted and stopped through the `Runs` port: it works on no
task, in no checkout of its own."""

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from naas_abi_core.services.work.runs.domain.models import SessionState

WAIT_TIMEOUT_MINUTES = (
    10  # a wait goes to its person once open this long, across the whole chain
)
IDLE_STOP_MINUTES = 15  # a coordinator with nothing to do stops after this long
QUIET_MINUTES = 10  # a project with no task agent working this long wakes its coordinator to suggest the next task
MAX_MINUTES = 24 * 60
MAX_REASON = 8_000  # what woke a coordinator, sent as a prompt: a few screens at most
# A message to a coordinator, or its reply: sent as a prompt with a line saying who it is from, within MAX_REASON.
MAX_MESSAGE = 7_500
LOG_PAGE = 50  # entries in a page of a coordinator's log, unless asked for fewer
MAX_LOG_PAGE = 200
MAX_OPEN_THREADS = (
    6  # open threads per coordinator, unless Settings -> Coordinators says otherwise
)
MAX_OPEN_THREADS_SETTING = 50  # the most Settings may allow
MAX_THREAD_TITLE = 120  # a thread's title: one line, its session's label
MAX_THREAD_PROJECTS = 50
MAX_THREAD_TASKS = 50
MAX_SUMMARY = 4_000  # a wrap-up's summary, which goes in the main chat


class CoordinatorError(Exception):
    """A refusal shown as it is."""


class InvalidRequest(CoordinatorError, ValueError):
    pass


COULD_NOT_START = "It couldn't start: "  # how a refused or failed start is said


class CoordinatorNotFound(CoordinatorError, LookupError):
    """No project, workspace or organisation of that id."""


class StartRefused(CoordinatorError):
    """A coordinator can't start or stop now, and why: switched off, or the agent session service refused or failed."""


class ResumeRefused(StartRefused):
    """Its last conversation can't be resumed: its agent session is closed or failed, or gone. A fresh one starts."""


class NotDelivered(CoordinatorError):
    """What woke it couldn't be sent to its agent session: the service didn't take the prompt."""


class NotCoordinator(CoordinatorError):
    """An operation from an agent session that isn't a live coordinator's."""


class OutOfScope(CoordinatorError):
    """A task, project or coordinator outside the asking coordinator's scope (another project, or a task its person
    doesn't own), or a message it may not send."""


class Forbidden(OutOfScope):
    """Something no coordinator ever does: land, merge, discard, delete, change settings or workflows, create, change or
    delete a secret (it uses its scope's through `secret.list` and `secret.run`, and the organisation coordinator none),
    reach the Master, or move a task into a column that lands, is final or opens a pull request."""


class ActionRefused(CoordinatorError):
    """An operation on a task agent that the board, the runs or the agent session service refused, and why."""


# A reminder or a resume of a run that the task it names doesn't have.
NOT_ITS_RUN = "#{task} has no run {run}."
# A coordinator's own write that its person may not make themself (`ActionRights`): it may not either.
NOT_THEIR_RIGHT = (
    "Your person may not {what} themself (work:{action}), so you may not either."
)


class SettingsChanged(CoordinatorError):
    """The coordinators' settings, or one coordinator's, changed since they were read: read them again."""


class Kind(StrEnum):
    PROJECT = "project"
    WORKSPACE = "workspace"
    # The organisation coordinator: one above every workspace's of its organisation, its scope every project of each.
    ORGANISATION = "organisation"


ORGANISATION_LABEL = "Organisation coordinator"


KIND_ORDER = {Kind.ORGANISATION: 0, Kind.WORKSPACE: 1, Kind.PROJECT: 2}

# A task of another person, or of no one: as outside a coordinator's scope as another project's.
NOT_THEIRS = "#{task} is not your person's task: it is not in its scope."
MAX_PERSON = 128  # a person's principal id, as a key holds it
# What a person's id may not hold: it goes into document ids and partition keys (`project:3:<person>`).
NOT_IN_PERSON = frozenset(" /\\?#%:")


def valid_person(person: object) -> bool:
    """Whether `person` can name a coordinator's person: a principal id as `call_subject()` gives it and a task's
    `owner_id` holds it (IAM's `usr_<ulid>`, `sa_<…>`), printable ASCII without a space, `/`, `\\`, `?`, `#`, `%` or `:`,
    up to MAX_PERSON characters. A key's text (`project:3:<person>`) and each document id that holds it split on `:`."""
    return (
        isinstance(person, str)
        and 0 < len(person) <= MAX_PERSON
        and person.isascii()
        and person.isprintable()
        and not NOT_IN_PERSON.intersection(person)
    )


@dataclass(frozen=True)
class CoordinatorKey:
    """Which coordinator: the one of `person` for project 3 (`id` its number), for workspace `w1`, or for organisation
    `o1` (`id` their string ids). Each person has a chain of their own: their project, workspace and organisation
    coordinators, which follow that person's tasks only. Keys sort as places list them: the organisation's, workspaces',
    then projects', and by person within each."""

    kind: Kind
    id: int | str
    person: str

    def __lt__(self, other: "CoordinatorKey") -> bool:
        return self.order < other.order

    @property
    def order(self) -> tuple[int, int, str, str]:
        return (
            KIND_ORDER[self.kind],
            self.id if isinstance(self.id, int) else 0,
            self.id if isinstance(self.id, str) else "",
            self.person,
        )

    def __post_init__(self) -> None:
        if self.kind is Kind.PROJECT:
            if isinstance(self.id, bool) or not isinstance(self.id, int):
                raise ValueError("A project coordinator's id is its project's number.")
        elif not isinstance(self.id, str) or not self.id:
            raise ValueError(
                f"A {self.kind.value} coordinator's id is its {self.kind.value}'s id."
            )
        if not valid_person(self.person):
            raise ValueError(
                "A coordinator's person is a principal id: printable ASCII, without a space, /, \\, ?, #, % or :."
            )

    def __str__(self) -> str:
        return f"{self.kind.value} {self.id} of {self.person}"

    @property
    def scope(self) -> tuple[Kind, int | str]:
        """Where it is, whoever's it is: its kind and id."""
        return self.kind, self.id

    def of(self, person: str) -> "CoordinatorKey":
        """The coordinator of the same place for another person."""
        return replace(self, person=person)

    @property
    def project_id(self) -> int:
        """A project coordinator's project. Raises ValueError for the others."""
        if self.kind is not Kind.PROJECT or not isinstance(self.id, int):
            raise ValueError(f"{self} is no project's coordinator.")
        return self.id


def project_key(project_id: int, person: str) -> CoordinatorKey:
    return CoordinatorKey(Kind.PROJECT, project_id, person)


def workspace_key(workspace_id: str, person: str) -> CoordinatorKey:
    return CoordinatorKey(Kind.WORKSPACE, workspace_id, person)


def organisation_key(organisation_id: str, person: str) -> CoordinatorKey:
    return CoordinatorKey(Kind.ORGANISATION, organisation_id, person)


def key_text(key: CoordinatorKey) -> str:
    """A key as one string, for a stored field and in document ids: `project:3:<person>`, `workspace:w1:<person>`,
    `organisation:o1:<person>`."""
    return f"{key.kind.value}:{key.id}:{key.person}"


def key_of(text: str) -> CoordinatorKey:
    """The key `key_text` gave. Raises ValueError."""
    head, colon, person = text.rpartition(":")
    kind, _, ident = head.partition(":")
    if not colon or not ident:
        raise ValueError(f"{text!r} is no coordinator's key.")
    parsed = Kind(kind)
    return CoordinatorKey(
        parsed, int(ident) if parsed is Kind.PROJECT else ident, person
    )


@dataclass(frozen=True)
class Recipe:
    """What a coordinator runs: blank model or effort is the agent's default."""

    provider: str = "claude"
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class CoordinatorSettings:
    """Settings -> Coordinators of an organisation, an Org Admin's: the default recipe of each kind, how long a wait
    stays with coordinators before it reaches their person, how long a coordinator with nothing to do runs before it
    stops, how long a project goes quiet before a coordinator suggests the next task, and the home project, where the
    organisation's coordinators run (None: none chosen yet)."""

    project_recipe: Recipe = Recipe()
    workspace_recipe: Recipe = Recipe()
    wait_timeout_minutes: int = WAIT_TIMEOUT_MINUTES
    idle_stop_minutes: int = IDLE_STOP_MINUTES
    organisation_recipe: Recipe = Recipe()
    max_open_threads: int = MAX_OPEN_THREADS  # open threads per coordinator: wrapped-up and closed ones don't count
    # How long a project's agents rest before its coordinator is woken to suggest the next task: 0, never.
    quiet_minutes: int = QUIET_MINUTES
    home_project: int | None = None
    # The stored version it was read at (0: none stored). Equality ignores it.
    version: int = field(default=0, compare=False)

    def default_recipe(self, kind: Kind) -> Recipe:
        if kind is Kind.PROJECT:
            return self.project_recipe
        if kind is Kind.WORKSPACE:
            return self.workspace_recipe
        return self.organisation_recipe


@dataclass(frozen=True)
class Consent:
    """A person's consent that their coordinator acts for them: who gave it (the person), and when. Given at each
    switch-on, revoked at a switch-off."""

    by: str
    at: datetime


@dataclass(frozen=True)
class CoordinatorConfig:
    """One coordinator's own settings, its person's: its switch (off by default), its recipe (None: the default of its
    kind), and the person's consent, recorded at its switch-on (None while it is off)."""

    key: CoordinatorKey
    enabled: bool = False
    recipe: Recipe | None = None
    consent: Consent | None = None
    # The stored version it was read at (0: none stored). Equality ignores it.
    version: int = field(default=0, compare=False)


@dataclass(frozen=True)
class ScopeProject:
    id: int
    name: str
    workspace: str = ""  # its workspace's name: the organisation coordinator's scope spans workspaces
    workspace_id: str = ""


@dataclass(frozen=True)
class ScopeWorkspace:
    """A workspace in the organisation coordinator's scope."""

    id: str
    name: str


@dataclass(frozen=True)
class Place:
    """What a coordinator covers, for its person (`key.person`): their tasks there alone. A project's covers its project;
    a workspace's every project of the workspace; the organisation coordinator's every project of every workspace of its
    organisation (`workspaces` lists them all, those with no project too), and has no workspace. `instructions` are the levels of instructions that apply, as briefs end
    with them."""

    key: CoordinatorKey
    workspace_id: str | None  # None for the organisation coordinator's
    workspace: str  # "" for the organisation coordinator's
    project: str | None  # None for a workspace's and the organisation's
    projects: tuple[
        ScopeProject, ...
    ]  # its scope: the project itself, every project of the workspace, or every project
    instructions: str = ""
    workspaces: tuple[
        ScopeWorkspace, ...
    ] = ()  # the organisation's: every workspace, by id
    organisation_id: str | None = None

    @property
    def person(self) -> str:
        """Whose coordinator it is: the person whose tasks it follows."""
        return self.key.person

    def owns(self, owner_id: str | None) -> bool:
        """Whether a task of `owner_id` is its person's: one with no owner is no coordinator's."""
        return owner_id is not None and owner_id == self.key.person

    @property
    def label(self) -> str:
        """How its session and the web app name it: "Coordinator · acme", "Coordinator · acme/web" or "Organisation
        coordinator". Each person sees their own alone, so the label names no person."""
        if self.key.kind is Kind.ORGANISATION:
            return ORGANISATION_LABEL
        return f"Coordinator · {self.workspace}" + (
            f"/{self.project}" if self.project is not None else ""
        )

    def coordinator_name(self, key: CoordinatorKey) -> str | None:
        """How the Master names a coordinator in the organisation's scope (`workspace:acme`, `acme/web`,
        `organisation`), from the organisation's place alone; None for one it doesn't cover, or another person's."""
        if key.person != self.key.person:
            return None
        if key.kind is Kind.ORGANISATION:
            return (
                Kind.ORGANISATION.value
                if key.id == self.organisation_id or self.organisation_id is None
                else None
            )
        if key.kind is Kind.WORKSPACE:
            return next(
                (f"workspace:{w.name}" for w in self.workspaces if w.id == key.id), None
            )
        return next(
            (f"{p.workspace}/{p.name}" for p in self.projects if p.id == key.id), None
        )


@dataclass(frozen=True)
class ChatKey:
    """A coordinator's main chat (`thread` None), or one of its threads: what has a log, a read mark, reasons waiting
    to go in and an agent session of its own."""

    coordinator: CoordinatorKey
    thread: int | None = None

    def __str__(self) -> str:
        return str(self.coordinator) + (
            f" thread {self.thread}" if self.thread is not None else ""
        )


class PersonsRightLost(str):
    """Why a coordinator may not act for its person, when that is the person's own right alone (they are suspended, have
    no role where it is, or no longer hold the right to it): it can come back, and the coordinator then works again. Any
    other reason (its account, its consent) is a plain string, and stands until its person switches it on again."""


@dataclass(frozen=True)
class CoordinatorSession:
    """One coordinator's agent session, as last started: with what, and whether it is live. Saved before the agent
    session service is asked to start it (`launching`), with its `run_id`: after a restart cut the start, the next
    start with the same run id gives the session the first one made, if any. `session_id`: its agent session, which a
    start resumes when its recipe's provider is the same. `thread_id`: the agent of one of the coordinator's threads,
    None for its main session."""

    key: CoordinatorKey
    provider: str
    model: str | None = None
    effort: str | None = None
    session_id: str | None = None
    live: bool = False
    run_id: str | None = None
    launching: bool = False
    label: str = ""  # "Coordinator · acme/web"; a thread's "Thread · <title>"
    thread_id: int | None = None
    resume: bool = False  # the start under way resumes `session_id`
    # Its session ended by itself (stopped, failed or lost), and with reasons waiting it starts again by itself, once
    # its wait is over. Never after a stop on purpose (its person's Stop, a switch-off, an idle stop, its end). A halt
    # for its person's right alone keeps it owed: it starts again once the right is back.
    owed: bool = False
    # A halt for its person's right cut it, and it was not started since: back, what it still holds starts it too.
    cut: bool = False

    @property
    def chat(self) -> ChatKey:
        return ChatKey(self.key, self.thread_id)


@dataclass(frozen=True)
class Reason:
    """What woke a coordinator, or one of its threads (`thread_id`), waiting to be sent to its agent: about a task
    (`task_id`), or a message someone wrote, which it gets first."""

    id: int
    key: CoordinatorKey
    text: str
    thread_id: int | None = None
    task_id: int | None = None
    message: bool = False


@dataclass(frozen=True)
class SeenAgent:
    """An agent session as the agent session service last reported it: its state, and since when, in epoch seconds."""

    state: SessionState = SessionState.STARTING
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
        """Its turn ended: it takes a prompt."""
        return self.state in (SessionState.READY, SessionState.IDLE)

    @property
    def working(self) -> bool:
        return self.state is SessionState.RUNNING

    @property
    def blocked(self) -> bool:
        """It waits for an answer to a request."""
        return self.state is SessionState.WAITING

    @property
    def ended(self) -> bool:
        return self.state.ended

    @property
    def failed(self) -> bool:
        """Its agent never started: it never runs again, and a new start is a fresh one."""
        return self.state is SessionState.FAILED

    @property
    def up(self) -> bool:
        """Its agent really started (ready, at work, waiting or idle): not one still starting, nor one that failed."""
        return self.state in (
            SessionState.READY,
            SessionState.RUNNING,
            SessionState.WAITING,
            SessionState.IDLE,
        )


@dataclass(frozen=True)
class CoordinatorLaunch:
    """A coordinator to start, fresh or resuming the agent session `resume`. A fresh one gets its brief as its first
    prompt. `run_id` is the start's idempotency key. `on`: the organisation coordinator's, the coordinators switched on
    as it starts, which its brief names, each `(workspace, project)` by name, `project` None for a workspace's.
    `organisation_on`: a project's or a workspace's, whether the organisation coordinator is switched on as it starts,
    so its brief names it among those it escalates to. `thread`: a thread's agent, on its coordinator's place and
    recipe. `threads`: coordinator threads run, so its brief lists opening threads and linking tasks."""

    run_id: str
    place: Place
    provider: str
    model: str | None = None
    effort: str | None = None
    resume: str | None = None
    on: tuple[tuple[str, str | None], ...] = ()
    organisation_on: bool = False
    thread: "ThreadLaunch | None" = (
        None  # the agent of one of its threads: its brief is the thread's
    )
    threads: bool = False

    @property
    def label(self) -> str:
        """How its session is named: the coordinator's label, or "Thread · <title>"."""
        return self.thread.label if self.thread is not None else self.place.label


@dataclass(frozen=True)
class Launched:
    """A coordinator's agent session, started or resumed. `waiting`: it stopped at a request before it took its brief."""

    session_id: str
    waiting: bool = False


@dataclass(frozen=True)
class CoordinatorState:
    """A coordinator as the API shows it: its settings, and its agent's state. `recipe` is what it runs (its own or the
    default of its kind), `inherits` whether that is the default. `queued`: reasons not sent to it yet."""

    key: CoordinatorKey
    label: str
    enabled: bool
    recipe: Recipe
    inherits: bool
    live: bool
    starting: bool
    session_id: str | None
    resumes: bool
    queued: int
    error: str | None
    stop_unanswered: bool = False  # `error` is a stop the service didn't answer, not a start refused or failed
    # `error` is why its session stopped, its conversation kept: it goes on by itself, so what it holds stays with it.
    stopped: bool = False

    @property
    def failed_to_start(self) -> bool:
        """Not running, nor starting, because its last start was refused or failed: what it holds can't wait on it."""
        return (
            not self.live
            and not self.starting
            and self.error is not None
            and not self.stop_unanswered
            and not self.stopped
        )


class EntryKind(StrEnum):
    """What an entry of a coordinator's conversation log is:
    - `you`: a message from its person, with their name;
    - `reply`: what the coordinator answered, through `coordinator_reply`, the only way its words reach the chat;
    - `woke`: what woke it, when no message did (a wait, its person's Wake);
    - `action`: something it did through one of its operations;
    - `escalation`: a wait it handed up;
    - `message`: from another coordinator or the Master (`author` set), or to another coordinator (`recipient` set): the
      organisation coordinator's to any workspace's or project's, a workspace's to its projects';
    - `proposal`: a task an agent filed, for it to settle;
    - `request`: steps it asked its person to approve on a task, or a Master of its own, and how the request ended;
    - `master`: its Master's life: started, didn't start, finished with its outcome, stopped idle or by its person, or
      gone;
    - `thread`: in the main chat, one of its threads opened, wrapped up or closed, as fields (`ThreadEvent`);
    - `lost`: its agent session lost its conversation, so its next session starts fresh, as fields (`LostSession`).

    A thread's own log holds the same kinds, but `thread` and `master`: `you` for my messages there, its agent's
    `reply` and `action` entries."""

    YOU = "you"
    REPLY = "reply"
    WOKE = "woke"
    ACTION = "action"
    ESCALATION = "escalation"
    MESSAGE = "message"
    PROPOSAL = "proposal"
    REQUEST = "request"
    MASTER = "master"
    THREAD = "thread"
    LOST = "lost"


# What its person hasn't read until they open the chat: what the coordinator says, hands up, proposes or asks for, and
# how its Master fares. A `request` entry recording the person's own Approve or Decline (`RequestOutcome.by_you`), or a
# `master` one recording their own Stop (`MasterNews.by_you`), is no news to them: see `unread`. A `thread` entry is news too,
# but for one of my own doing (`ThreadEvent.by_you`): I opened or closed the thread.
UNREAD_KINDS = frozenset(
    {
        EntryKind.REPLY,
        EntryKind.ESCALATION,
        EntryKind.MESSAGE,
        EntryKind.PROPOSAL,
        EntryKind.REQUEST,
        EntryKind.MASTER,
        EntryKind.THREAD,
        EntryKind.LOST,
    }
)


def whole_number(value: object, usage: str) -> int:
    """A task's or a proposal's number as an operation gives it: a whole number from 1. Raises InvalidRequest(usage)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidRequest(usage)
    return value


@dataclass(frozen=True)
class ProposalOutcome:
    """How a `proposal` entry settled its proposal, so no reader parses its wording: the proposal's number, how
    (`filed`, `folded`, `subtask` or `dropped`), whether the work service settled it rather than its coordinator, and
    what the entry says after the proposal's quoted title (where it went and why)."""

    proposal_id: int
    how: str
    by_work: bool
    rest: str


@dataclass(frozen=True)
class RequestOutcome:
    """What a `request` entry says about its request, as fields, so no reader parses its wording: the request's number,
    its steps as asked (`landing:off`, `move:done`), its state (`open` when it was asked, else how it ended: `approved`,
    `declined`, `failed`, `stale` or `replaced`), how many of its steps ran, and the rest: the reason it was asked for,
    or what came of it. `kind`: `steps`, or `master` for a Master of its own, which has no steps."""

    request_id: int
    steps: tuple[str, ...]
    state: str
    ran: int = 0
    detail: str = ""
    by_you: bool = False  # it ended by its person's own click (Approve, Decline, stale on Approve): they've read it
    kind: str = "steps"


@dataclass(frozen=True)
class MasterNews:
    """What a `master` entry says about the coordinator's Master, as fields: the request it was started for, how it
    fares (`started`, `failed` for didn't start, `finished`, `idle`, `stopped` or `gone`) and the rest (its outcome, or
    why it didn't start). `by_you`: its person's own Stop, which is no news to them."""

    request_id: int | None
    life: str
    detail: str = ""
    by_you: bool = False


@dataclass(frozen=True)
class MasterSender:
    """Which Master writes to a coordinator: a coordinator's own, by its coordinator's key, the request it was started
    for and its coordinator's label. The person's own Master is no `MasterSender` (None)."""

    key: CoordinatorKey
    request_id: int | None = None
    label: str = ""


class ThreadEventKind(StrEnum):
    OPENED = "opened"
    WRAPPED_UP = "wrapped_up"
    CLOSED = "closed"


@dataclass(frozen=True)
class ThreadEvent:
    """What a `thread` entry of the main chat says, as fields, so no reader parses its wording: the thread's id and
    title, what happened, who did it (a person's name, or the coordinator's label for an opening or a wrap-up by its
    agent, or `work` when its last project went), the wrap-up's summary, and whether it was my own doing (an opening or
    a Close by me), which I've read already."""

    thread_id: int
    event: ThreadEventKind
    title: str
    by: str
    summary: str = ""
    by_you: bool = False


@dataclass(frozen=True)
class LostSession:
    """What a `lost` entry says of the agent session whose conversation was lost: its id, and whether its sandbox is
    known to be gone (`replaced`: the session was closed). Else the session stays stopped with its sandbox (`kept`), and
    its person closes it once they no longer need its files."""

    session_id: str
    replaced: bool = False


@dataclass(frozen=True)
class NewEntry:
    """An entry to add to a coordinator's log. `author`: who wrote it, for `you` and a message received; `recipient`: whom
    a message it sent went to; `task_id`: the task it is about, if any; `settled`: how a proposal was settled.
    `thread_id`: the thread whose log it belongs to, None for the main chat."""

    key: CoordinatorKey
    kind: EntryKind
    text: str
    at: datetime
    author: str | None = None
    recipient: str | None = None
    task_id: int | None = None
    settled: ProposalOutcome | None = None  # a `proposal` entry that settled one
    request: RequestOutcome | None = None  # a `request` entry: asked, or how it ended
    master: MasterNews | None = None  # a `master` entry: its Master's life
    thread_id: int | None = None
    thread: ThreadEvent | None = None  # a `thread` entry of the main chat
    lost: LostSession | None = None  # a `lost` entry: the session it lost

    @property
    def addressed(self) -> bool:
        return addressed(self.kind, self.recipient)

    @property
    def by_you(self) -> bool:
        """Whether it records its person's own doing, which is no news to them."""
        return by_you(self.request, self.master, self.thread)

    @property
    def chat(self) -> ChatKey:
        return ChatKey(self.key, self.thread_id)


@dataclass(frozen=True)
class LogEntry:
    """An entry of a coordinator's log, as kept: its id grows with each entry, across every coordinator."""

    id: int
    key: CoordinatorKey
    kind: EntryKind
    text: str
    at: datetime
    author: str | None = None
    recipient: str | None = None
    task_id: int | None = None
    settled: ProposalOutcome | None = None  # a `proposal` entry that settled one
    request: RequestOutcome | None = None  # a `request` entry: asked, or how it ended
    master: MasterNews | None = None  # a `master` entry: its Master's life
    thread_id: int | None = (
        None  # the thread whose log it belongs to, None for the main chat
    )
    thread: ThreadEvent | None = None  # a `thread` entry of the main chat
    lost: LostSession | None = None  # a `lost` entry: the session it lost

    @property
    def addressed(self) -> bool:
        return addressed(self.kind, self.recipient)

    @property
    def chat(self) -> ChatKey:
        return ChatKey(self.key, self.thread_id)

    @property
    def unread(self) -> bool:
        """Whether it counts as unread once past its person's read mark."""
        return self.kind in UNREAD_KINDS and not by_you(
            self.request, self.master, self.thread
        )


def addressed(kind: EntryKind, recipient: str | None) -> bool:
    """Whether an entry was said to the coordinator, which answers it: its person's, or a message it got."""
    return kind is EntryKind.YOU or (kind is EntryKind.MESSAGE and recipient is None)


def by_you(
    request: RequestOutcome | None,
    master: MasterNews | None,
    thread: ThreadEvent | None,
) -> bool:
    """Whether an entry records its person's own doing: an Approve or a Decline, a Stop of its Master, a thread opened or
    closed by them."""
    return (
        (request is not None and request.by_you)
        or (master is not None and master.by_you)
        or (thread is not None and thread.by_you)
    )


@dataclass(frozen=True)
class LogTally:
    """One coordinator's log, counted in one read: entries of `UNREAD_KINDS` after its person's read mark (`unread`), the
    escalations among them, and the entries said to it since its last reply (`unanswered`)."""

    unread: int = 0
    escalations: int = 0
    unanswered: int = 0


@dataclass(frozen=True)
class LogCounts:
    """What a coordinator's chat shows next to it: entries its person hasn't read, the escalations among them, what the
    coordinator still has to do (messages it hasn't answered yet, its open proposals), its open proposals alone, and its
    requests waiting for an answer, which are its person's to settle (or an approver's), not its own."""

    unread: int = 0
    escalations: int = 0
    open_items: int = 0
    proposals: int = 0
    requests: int = 0
    thread_unread: int = (
        0  # what I haven't read in its threads, beside its main chat's `unread`
    )


@dataclass(frozen=True)
class BoardView:
    """The board as a coordinator reads it: every task (the web app's JSON), every session of each, by task id, and the
    open waits, when the board has them."""

    tasks: list[dict]
    sessions: dict[int, list[dict]]
    waits: list[dict]


# Waits and the operations on task agents.

SESSION_EVENTS = 20  # the latest events of an agent session `coordinator_session` shows, unless asked for others
MAX_SESSION_EVENTS = 200
MAX_ANSWER = 2_000  # an answer to an agent session's open request


@dataclass(frozen=True)
class ColumnView:
    """A column of a task's workflow, as the operations check moves against it."""

    id: str
    label: str
    lands: bool = False
    final: bool = False
    split: bool = False
    pull_request: bool = False


@dataclass(frozen=True)
class SessionView:
    """A run of a task: its agent (`agent`, its id in the workflow, `label` as the board names it), the column it works
    for, and its agent session (`session_id`) once started. `ended_at` and `end_reason` when and how it ended (what an
    `ended` wait says), `origin` whether the work service started it or a person linked its agent session, `role`
    what its agent does there (a helper's exit leaves nothing undone), and `owner` the person its agent session belongs
    to (None: not known), the only one whose coordinators act on it."""

    id: str
    agent: str
    label: str
    column: str
    # "waiting" (for a free place), "starting", "running", "needs_you", "failed", "stopped" or "exited"
    status: str
    session_id: str | None = None
    error: str | None = None
    ended_at: datetime | None = None
    end_reason: str | None = None
    origin: str = "started"  # "started" by the work service, or "linked": an agent session a person linked by hand
    role: str = "builds"  # its agent's role in the column: "plans", "builds", "reviews", "helps" or "lands"
    owner: str | None = None

    @property
    def live(self) -> bool:
        return self.status in ("waiting", "starting", "running", "needs_you")


@dataclass(frozen=True)
class TaskView:
    """A task as the operations act on it: its column, where agents may move it from there (`moves`), its workflow's
    columns, its runs newest first, the agent sessions linked to it by hand, and why it is held or its landing failed.
    `lands`: its landing is on; `landing`: its latest landing's status (landing, failed, ...), None before it ever had
    one; `landing_at`: when that landing started, which tells one attempt from the next. `owner_id`: the person it
    belongs to, whose coordinators alone act on it (None: no one's, no coordinator's)."""

    id: int
    project_id: int
    title: str
    stage: str
    columns: tuple[ColumnView, ...]
    moves: tuple[str, ...] = ()
    sessions: tuple[SessionView, ...] = ()
    linked: tuple[str, ...] = ()
    archived: bool = False
    held: str | None = None
    landing_error: str | None = None
    lands: bool = True
    landing: str | None = None
    landing_at: datetime | None = None
    # Why it landed with nothing on a branch: "no_repository", its project names none.
    nothing: str | None = None
    parent_id: int | None = (
        None  # a subtask's parent: a link takes top-level tasks alone
    )
    owner_id: str | None = None
    # The owner of each agent session of `linked`, in the same order (None: not known).
    linked_owners: tuple[str | None, ...] = ()

    def column(self, column_id: str) -> ColumnView | None:
        return next((c for c in self.columns if c.id == column_id), None)

    def label(self, column_id: str) -> str:
        column = self.column(column_id)
        return column.label if column is not None else column_id

    def session_owner(self, session_id: str) -> str | None:
        """The person an agent session of the task belongs to: its run's, else a linked one's; None when not known."""
        for session in self.sessions:
            if session.session_id == session_id and session.owner is not None:
                return session.owner
        for linked, owner in zip(self.linked, self.linked_owners, strict=False):
            if linked == session_id:
                return owner
        return None


@dataclass(frozen=True)
class CreatedTask:
    """A task a coordinator created: its id, its title as kept, and the label of the column it went to."""

    task_id: int
    title: str
    column: str


@dataclass(frozen=True)
class RoutedWait:
    """A wait put on a coordinator, as the routing keeps it: on `holder` (the project's coordinator of the person the wait
    is on, or the one up that person's chain it was escalated to: their workspace's or organisation's), or on that
    person since (`on_you`), for having been open
    too long (`timed_out`), escalated (`escalated_by` and `why`), or because its coordinator was off or couldn't start
    (`why` alone). It moves only that way, never back. `began`: when the wait began, which the timeout counts from
    across the whole chain; `handed`: its coordinator was woken with it. `thread`: one of `holder`'s threads holds it,
    a wait that began on a task the thread followed; whom it is on stays `holder`, for the KPI and the inbox. Once on
    you it keeps the thread it was with. `project_id`: the project of its task, the partition it is kept in."""

    wait_id: str
    task_id: int
    kind: str
    holder: CoordinatorKey
    began: datetime
    at: datetime  # when it last changed hands
    on_you: bool = False
    timed_out: bool = False
    escalated_by: str | None = None
    why: str | None = None
    handed: bool = False
    thread: int | None = None
    project_id: int | None = None


# Threads: focused side conversations of a coordinator, each worked by an agent session of its own.


class ThreadStatus(StrEnum):
    OPEN = "open"
    WRAPPED_UP = "wrapped_up"
    CLOSED = "closed"


THREAD_ORDER = {
    ThreadStatus.OPEN: 0,
    ThreadStatus.WRAPPED_UP: 1,
    ThreadStatus.CLOSED: 2,
}
THREAD_PREFIX = "Thread · "


@dataclass(frozen=True)
class Opener:
    """Who opened a thread: its coordinator's person, by name (`principal_id` when known), or the coordinator itself
    (`coordinator`, when its person's message asked it to)."""

    name: str
    principal_id: str | None = None
    coordinator: bool = False


@dataclass(frozen=True)
class NewThread:
    """A thread to keep: its coordinator, title, opening message, who opened it, its projects and the tasks it follows."""

    key: CoordinatorKey
    title: str
    opening: str
    opener: Opener
    projects: tuple[int, ...]
    tasks: tuple[int, ...]
    at: datetime


@dataclass(frozen=True)
class CoordinatorThread:
    """A thread as kept. `id` is global, the `<n>` of its address. `projects` and `tasks` by id, in the order they
    joined. `summary`: its last wrap-up's. `ended_at`: when it was last wrapped up or closed. `followed`: since when it
    follows each task it followed after its opening, or again since it reopened, a task missing from it since the
    thread opened: a wait on a task goes to the thread only when it began after that."""

    id: int
    key: CoordinatorKey
    title: str
    opening: str
    opener: Opener
    projects: tuple[int, ...]
    tasks: tuple[int, ...]
    status: ThreadStatus
    opened_at: datetime
    updated_at: datetime
    summary: str = ""
    ended_at: datetime | None = None
    followed: tuple[tuple[int, datetime], ...] = ()

    @property
    def is_open(self) -> bool:
        return self.status is ThreadStatus.OPEN

    def follows_since(self, task_id: int) -> datetime | None:
        """Since when the thread follows the task, or None when it doesn't."""
        if task_id not in self.tasks:
            return None
        return dict(self.followed).get(task_id, self.opened_at)

    def with_tasks(
        self, tasks: tuple[int, ...], since: datetime | None = None
    ) -> "CoordinatorThread":
        """The thread following `tasks`: each one it followed before keeps its time, a new one is followed `since` (now)."""
        known = {task_id: self.follows_since(task_id) for task_id in self.tasks}
        followed = tuple(
            (task_id, at)
            for task_id in tasks
            if (at := known.get(task_id) or since) is not None
        )
        return replace(self, tasks=tasks, followed=followed)

    def refollowed(self, since: datetime) -> "CoordinatorThread":
        """Reopened: it follows its tasks again from `since`, not from when it last did."""
        return replace(self, followed=tuple((task_id, since) for task_id in self.tasks))

    @property
    def label(self) -> str:
        """How its agent session and the web app name it: "Thread · <title>"."""
        return f"{THREAD_PREFIX}{self.title}"

    @property
    def chat(self) -> ChatKey:
        return ChatKey(self.key, self.id)


@dataclass(frozen=True)
class ThreadLaunch:
    """What a thread's agent is started with, beside its coordinator's place: the thread, and its projects as they are in
    that scope, for its brief."""

    thread: CoordinatorThread
    projects: tuple[ScopeProject, ...]

    @property
    def label(self) -> str:
        return self.thread.label


@dataclass(frozen=True)
class ThreadRun:
    """A thread's agent as the API shows it: live, starting, its agent session, and why its last start was refused or
    failed, or (`stop_unanswered`) why a stop the service didn't answer may have left its session open, or (`stopped`)
    why its session stopped, its conversation kept: these two are no failed start."""

    live: bool = False
    starting: bool = False
    session_id: str | None = None
    error: str | None = None
    stop_unanswered: bool = False
    stopped: bool = False

    @property
    def failed(self) -> bool:
        return (
            self.error is not None
            and not self.stop_unanswered
            and not self.stopped
            and not self.live
            and not self.starting
        )


@dataclass(frozen=True)
class TaskMark:
    """What a thread last heard of a task it follows: its column, its latest landing (`landing`, its status, and
    `landing_at`, when it started) and whether it was held. A change from it wakes the thread once; kept across restarts,
    so a restart neither repeats one nor loses one. `project_id`: the task's project, the partition it is kept in."""

    thread_id: int
    task_id: int
    stage: str
    landing: str | None = None
    landing_at: datetime | None = None
    held: bool = False
    project_id: int | None = None


SECRETS_FORBIDDEN = "Coordinators use secrets through `secret.list` and `secret.run`, and never create, change or delete one."
