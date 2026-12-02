"""Schedules: a template for tasks and the times to make one from it. Each due time creates a fresh task."""

from dataclasses import dataclass, field
from datetime import datetime

MAX_CRON = 200
MAX_ZONE = 100
# Each run adds its date to the title (` · 26 Oct 2027 08:00`) and a task's title holds 200 characters.
MAX_TITLE = 170


class ScheduleError(Exception):
    pass


class InvalidSchedule(ScheduleError, ValueError):
    """A refusal that says what to change."""


class ScheduleNotFound(ScheduleError, LookupError):
    pass


class ScheduleFileNotFound(ScheduleError, LookupError):
    pass


class ScheduleChanged(ScheduleError):
    """A save of a schedule that changed since it was read: read it again, and change it again."""


class ScheduleBusy(ScheduleError):
    """Run now, refused: the task of the schedule's last run is still open."""

    def __init__(self, task_id: int) -> None:
        super().__init__(
            f"#{task_id} is still open: run it again once it is in its final column or archived."
        )
        self.task_id = task_id


class RunFailed(ScheduleError):
    """A run could not create its task: the reason is the run's outcome."""


@dataclass(frozen=True)
class StartChoice:
    """The start agent's provider, model and effort."""

    provider: str
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class Template:
    """What each run makes its task from. It is checked when saved, and again by every run."""

    project_id: int
    workflow_id: int | None  # None until checked: the project's workflow
    stage: (
        str | None
    )  # the start column; None until checked: the first column of the workflow
    title: str
    description: str = ""
    links: tuple[str, ...] = ()
    target: str | None = None
    lands: bool = True
    # A new branch is named after each run's task (`<id>-<slug>`): a fixed name would collide from the second run on.
    new_branch: bool = False
    new_from: str | None = None
    choice: StartChoice | None = None


@dataclass(frozen=True)
class ScheduleFile:
    """A file of a schedule: every run's task gets a copy. Its bytes stay in the repository."""

    id: int
    schedule_id: int
    name: str  # cleaned, unique in its schedule whatever the case
    content_type: str
    size: int
    sha256: str
    added_at: datetime


@dataclass(frozen=True)
class LastRun:
    """What the latest due time that was handled came to."""

    due: datetime  # the due time handled (the time of the click, for run now)
    at: datetime  # when it was handled
    task_id: (
        int | None
    )  # the task it made, or the open one it skipped for; None for a failure
    outcome: (
        str  # `created #N`, `skipped: #N still open`, `failed: <reason>`, `caught up`
    )


@dataclass(frozen=True)
class Schedule:
    id: int
    template: Template
    cron: str  # as typed
    timezone: str  # an IANA zone
    created_at: datetime
    updated_at: datetime
    # Runs are looked for after this instant: when the schedule was made, resumed or given other times, then the due time
    # each run handled. The next due time is the first one after it.
    cursor: datetime
    paused: bool = False
    last_run: LastRun | None = None
    # The latest task a run made, which a due run waits for (a skipped or failed run leaves it alone).
    latest_task: int | None = None
    files: tuple[ScheduleFile, ...] = field(default=(), hash=False)
    # Its creator, an ABI principal id: its runs make tasks that are theirs. None: no one's, and it always runs.
    owner_id: str | None = None
    # Why the work service paused it: its owner lost its project. None for one paused by hand, or running.
    paused_reason: str | None = None
    # The stored version it was read at: a save of a schedule changed since is refused (`ScheduleChanged`). 0: never
    # stored. Equality ignores it.
    version: int = field(default=0, compare=False)


@dataclass(frozen=True)
class ScheduleJob:
    """What fires a schedule at its due times: one job for each active schedule."""

    schedule_id: int
    cron: str
    timezone: str
