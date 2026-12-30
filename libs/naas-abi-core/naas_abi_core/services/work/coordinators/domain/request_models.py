"""Requests a coordinator's person approves: `coordinator_ask` and `coordinator_master_ask`, whose refusals reach the
coordinator as `CoordinatorError`.

A coordinator asks for what it may never do alone, up to `MAX_STEPS` steps on one task of its person's, run in order
once approved: land it, move it to any column, lift its hold, or switch "Lands when done" on or off. Or it asks for a
Master of its own, a request of the kind `master`: no steps, a task only when it names one, and a Master started for it
once approved. Its person approves it, or one of the project's request approvers when a step needs a right the person
doesn't hold (`work.approvers`)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import approve_right
from naas_abi_core.services.work.coordinators.domain.models import (
    ActionRefused,
    ColumnView,
    CoordinatorError,
    CoordinatorKey,
    Forbidden,
    InvalidRequest,
)

MAX_STEPS = 3  # steps in one request
MAX_OPEN_REQUESTS = 10  # open requests of one coordinator at once
MAX_REQUEST_REASON = (
    4_000  # the diagnosis and what each step will do: a note, not an essay
)
MAX_DECLINE_REASON = 4_000
MAX_MASTER_MESSAGE = 4_000  # what `coordinator_master_send` sends to its Master
# A coordinator's Master stops after this long with nothing to do: the master domain's `IDLE_STOP_MINUTES`, as its
# coordinator is told.
MASTER_IDLE_MINUTES = 15
STEPS = "land, move:<column>, lift-hold, landing:on or landing:off"
# What no request may ever hold, whoever asks: refused by name.
NEVER = {
    "discard": "Discarding work stays a person's: no request holds it.",
    "delete": "Deleting stays a person's: no request holds it.",
    "archive": "Archiving stays a person's: no request holds it.",
    "merge": "Merging stays a person's, on the forge: no request holds it.",
    "settings": "Settings stay an admin's: no request holds them.",
    "setting": "Settings stay an admin's: no request holds them.",
}


class RequestRefused(CoordinatorError):
    """A request that can't be asked or settled that way, and why: settled already, another coordinator's open on that
    task, too many open."""


class RequestNotFound(RequestRefused, LookupError):
    """No request of that number."""


class RightsUnread(RequestRefused):
    """The right of the coordinator's person could not be read at an approval: nothing changed, the request is still
    open; approve it again later."""


class NoMaster(CoordinatorError):
    """`coordinator_master_send` with no live Master of its own."""


class ChangedMeanwhile(ActionRefused):
    """An approved step on a task that moved or was saved again since the step was decided on: nothing changed."""


class RequestKind(StrEnum):
    """What a request asks for: steps on a task, or a Master of its coordinator's own."""

    STEPS = "steps"
    MASTER = "master"


class StepKind(StrEnum):
    LAND = "land"  # a person's Land or Retry (`LandingService.land`)
    MOVE = "move"  # a person's move by hand, to any column
    LIFT_HOLD = "lift-hold"  # what a person's start or resume does to a hold (`TaskBoard.take_over`)
    LANDING_ON = "landing:on"  # "Lands when done" (`TaskBoard.choose_landing`)
    LANDING_OFF = "landing:off"


@dataclass(frozen=True)
class Step:
    """One step of a request. A move names its column by id, and keeps the label the task's workflow gave it when asked."""

    kind: StepKind
    column: str | None = None
    label: str | None = None

    def __str__(self) -> str:
        return f"move:{self.column}" if self.kind is StepKind.MOVE else self.kind.value

    @property
    def words(self) -> str:
        """How the chat, the notes and the coordinator read it: "move it to Done"."""
        match self.kind:
            case StepKind.LAND:
                return "land it"
            case StepKind.MOVE:
                return f"move it to {self.label or self.column}"
            case StepKind.LIFT_HOLD:
                return "lift its hold"
            case StepKind.LANDING_ON:
                return "turn landing on"
        return "turn landing off"


def says(steps: tuple[Step, ...]) -> str:
    """The steps in order: "turn landing off, then move it to Done"."""
    return ", then ".join(step.words for step in steps)


def parse_step(text: object) -> tuple[StepKind, str | None]:
    """A step as `--step` gives it, and a move's column as written (its id or label, checked against the task's workflow
    later). Raises Forbidden for what no request holds, InvalidRequest for any other name."""
    if not isinstance(text, str) or not text.strip():
        raise InvalidRequest(f"A step is one of {STEPS}.")
    step = text.strip()
    name, colon, rest = step.partition(":")
    if name.strip().lower() in NEVER:
        raise Forbidden(NEVER[name.strip().lower()])
    lowered = step.lower()
    for kind in (
        StepKind.LAND,
        StepKind.LIFT_HOLD,
        StepKind.LANDING_ON,
        StepKind.LANDING_OFF,
    ):
        if lowered == kind.value:
            return kind, None
    if name.strip().lower() == StepKind.MOVE.value:
        if not colon or not rest.strip():
            raise InvalidRequest(
                "A move names its column: move:<column>, like move:done."
            )
        return StepKind.MOVE, rest.strip()
    raise InvalidRequest(f"There is no step {step!r}: a step is one of {STEPS}.")


class RequestState(StrEnum):
    """What became of a request: open until its person (or an approver) approves or declines it, or the work service settles it."""

    OPEN = "open"
    APPROVED = "approved"  # every step ran
    DECLINED = "declined"
    FAILED = "failed"  # approved, and a step was refused: the ones after it never ran
    # Its task went, was archived, or moved or changed since it was asked: nothing ran. A Master's request: its coordinator
    # was switched off.
    STALE = "stale"
    REPLACED = "replaced"  # its coordinator asked again on the same task, or for a Master again


class FollowUp(StrEnum):
    """What a settled request still owes, kept with its settle and marked once done: what a stop in between left, the
    sweep runs (`Requests.sweep`)."""

    NOTE = "note"  # the task's note of an approved request's steps (another partition: the task's project)
    ENTRY = "entry"  # the `request` entry in the chat that asked it
    WAKE = "wake"  # its coordinator, or its thread, woken with the outcome


MASTER_SAYS = "start a Master for it"  # how a Master's request reads where steps would


@dataclass(frozen=True)
class RequestDraft:
    """A request as its coordinator asks it: its task's column (`stage`) and last change (`changed_at`) as they were
    then, which Approve checks again. A Master's has no steps, and a task only when it names one, whose column and
    last change nothing checks again: its stage is kept as it was, its `changed_at` None."""

    key: CoordinatorKey
    task_id: int | None
    steps: tuple[Step, ...]
    reason: str
    stage: str | None
    changed_at: datetime | None
    kind: RequestKind = RequestKind.STEPS
    thread_id: int | None = (
        None  # asked from one of its threads: its entries go there, its outcome wakes it
    )


@dataclass(frozen=True)
class CoordinatorRequest:
    """A request as kept: open, or settled at `settled_at` with its outcome (what came of each step, why it was declined
    or went stale) and how many of its steps ran. `thread_id`: the coordinator's thread that asked it."""

    id: int
    key: CoordinatorKey
    task_id: (
        int | None
    )  # a Master's request names a task only when its coordinator gave one
    steps: tuple[Step, ...]
    reason: str
    stage: str | None
    changed_at: datetime | None
    at: datetime
    state: RequestState = RequestState.OPEN
    settled_at: datetime | None = None
    outcome: str | None = None
    ran: int = 0
    kind: RequestKind = RequestKind.STEPS
    thread_id: int | None = (
        None  # the thread that asked; None: the coordinator's main session
    )
    follow_ups: tuple[FollowUp, ...] = ()  # settled: what it still owes
    settled_by: Actor | None = None  # who settled it; None: the work service

    @property
    def person(self) -> str:
        """Whose request it is: its coordinator's person."""
        return self.key.person

    @property
    def step_names(self) -> tuple[str, ...]:
        """Its steps as the approvers are asked about them: a Master's request is the one step `master`."""
        return (
            ("master",)
            if self.kind is RequestKind.MASTER
            else tuple(str(step) for step in self.steps)
        )

    @property
    def says(self) -> str:
        return MASTER_SAYS if self.kind is RequestKind.MASTER else says(self.steps)

    @property
    def for_master(self) -> bool:
        return self.kind is RequestKind.MASTER


@dataclass(frozen=True)
class MasterView:
    """A coordinator's Master, as the coordinators domain reads it: the request it was started for, whether it runs
    or is starting, its agent session, since when, and how it last ended (`finished`, `idle`, `stopped`, `gone` or `failed`) with its
    outcome, or why its last start or close failed (`error`). `session_id`: its agent session."""

    request_id: int | None
    live: bool
    starting: bool
    session_id: str | None = None
    started_at: datetime | None = None
    ended: str | None = None
    outcome: str | None = None
    error: str | None = None

    @property
    def running(self) -> bool:
        """Live or starting: the one Master its coordinator may have."""
        return self.live or self.starting


@dataclass(frozen=True)
class RequestTask:
    """A task as requests check it: its column, its workflow's columns, its last change, whether it is archived, why it
    is held, and whether it lands when done."""

    id: int
    project_id: int
    stage: str
    columns: tuple[ColumnView, ...]
    changed_at: datetime
    archived: bool = False
    held: str | None = None
    lands: bool = True
    owner_id: str | None = (
        None  # whose task it is: a coordinator asks only on its person's
    )
    # The moves that approve a stage on its workflow, as (from, to) column ids (`workflow.crosses_a_gate`): such a
    # move needs `approve:<column>` too.
    gates: frozenset[tuple[str, str]] = frozenset()
    # Those of `gates` that still approve a stage when the move lands the task: the right to land stands for the approval
    # of the column that lands, not for any other gate on the way (`crosses_a_gate(lands=True)`).
    gates_beside_landing: frozenset[tuple[str, str]] = frozenset()
    # Whether it would land on entering the column that lands, landing on or off aside, as the person's own move reads
    # it: False when the engine lands no task, it landed already, it is archived, or it has no repository.
    landable: bool = True

    def column(self, wanted: str) -> ColumnView | None:
        """A column by its id, or by its label in any case."""
        text = wanted.strip()
        return next((c for c in self.columns if c.id == text), None) or next(
            (c for c in self.columns if c.label.lower() == text.lower()), None
        )

    def label(self, column_id: str) -> str:
        return next((c.label for c in self.columns if c.id == column_id), column_id)


def step_rights(
    step: Step, stage: str, task: RequestTask | None, lands: bool | None = None
) -> tuple[str, ...]:
    """The rights `step` needs from the column `stage`, as `RequestApprovers` checks them: its own name;
    `approve:<column>` for a move that approves a stage on the task's workflow, as a person's own move needs
    `work:ApproveStage` there too; and `land` for a move into the column that lands while landing is on (`lands`;
    None: the task's own) and the task would land (`RequestTask.landable`), which lands the task: as for a person's own
    move, the right to land stands for the approval of that column."""
    needed = [str(step)]
    if step.kind is StepKind.MOVE and step.column is not None and task is not None:
        on = task.lands if lands is None else lands
        landing = (
            on
            and task.landable
            and step.column != stage
            and any(c.lands and c.id == step.column for c in task.columns)
        )
        gates = task.gates_beside_landing if landing else task.gates
        if (stage, step.column) in gates:
            needed.append(approve_right(step.column))
        if landing:
            needed.append(StepKind.LAND.value)
    return tuple(needed)


def rights(
    steps: tuple[Step, ...], stage: str, task: RequestTask | None
) -> tuple[str, ...]:
    """The rights a request's steps need, in order from the column `stage` it was asked in: each move leaves the task
    in its column for the next step, and a step that turns landing on or off counts for the next moves."""
    needed: list[str] = []
    lands = task.lands if task is not None else None
    for step in steps:
        needed.extend(
            r for r in step_rights(step, stage, task, lands) if r not in needed
        )
        if step.kind is StepKind.MOVE and step.column is not None:
            stage = step.column
        elif step.kind is StepKind.LANDING_ON:
            lands = True
        elif step.kind is StepKind.LANDING_OFF:
            lands = False
    return tuple(needed)
