import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.models import WORK
from naas_abi_core.services.work.coordinators.domain.models import (
    ActionRefused,
    ColumnView,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    ChangedMeanwhile,
    RequestTask,
)

T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
COLUMNS = (
    ColumnView("incoming", "Incoming"),
    ColumnView("scoping", "Scoping", split=True),
    ColumnView("ready", "Ready"),
    ColumnView("in_progress", "In progress"),
    ColumnView("review", "Review"),
    ColumnView("security", "Security"),
    ColumnView("done", "Done", lands=True, final=True),
)


class InMemoryRequestTasks:
    """Tasks by id on a Standard-like workflow. Each change moves the task's `changed_at` on by a minute.

    `refuse` maps an act (`land`, `move`, `lift_hold`, `choose_landing`, `note`) to why the next one is refused; `fail`
    maps one to an exception the next one raises, as a bug would; `meanwhile` maps one to what happens just before the
    next one checks the task (someone else's change). `stays_held` keeps a hold that lifting wouldn't clear, which
    lifting then refuses before changing anything. `done` lists each act that changed something, in order."""

    def __init__(self) -> None:
        self.tasks: dict[int, RequestTask] = {}
        self.notes: dict[int, list[tuple[str, str]]] = {}
        self.landed: list[int] = []
        self.done: list[tuple] = []
        self.refuse: dict[str, str] = {}
        self.fail: dict[str, Exception] = {}
        self.meanwhile: dict[str, Callable[[], None]] = {}
        self.stays_held = False
        self.by: list[Actor | None] = []  # who approved each move and landing
        self._next = 1

    def add(
        self,
        project_id: int = 1,
        stage: str = "review",
        archived: bool = False,
        held: str | None = None,
        lands: bool = True,
        owner_id: str | None = None,
        gates: frozenset[tuple[str, str]] = frozenset(),
        gates_beside_landing: frozenset[tuple[str, str]] = frozenset(),
    ) -> int:
        """`gates`: the moves that approve a stage, as (from, to); none by default. `gates_beside_landing`: those that
        still do when the move lands the task."""
        task_id = self._next
        self._next += 1
        self.tasks[task_id] = RequestTask(
            task_id,
            project_id,
            stage,
            COLUMNS,
            T0,
            archived,
            held,
            lands,
            owner_id,
            gates,
            gates_beside_landing,
        )
        return task_id

    def change(self, task_id: int, **changes) -> None:
        """Changes the task as someone else would, moving its `changed_at` on."""
        task = self.tasks[task_id]
        self.tasks[task_id] = dataclasses.replace(
            task, changed_at=task.changed_at + timedelta(minutes=1), **changes
        )

    async def task(self, task_id: int) -> RequestTask | None:
        return self.tasks.get(task_id)

    async def land(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        task = self._live("land", task_id, expect, unchanged_since)
        self.by.append(by)
        if not any(c.lands and c.id == task.stage for c in task.columns):
            raise ActionRefused("Move the task to Done to land it.")
        self.landed.append(task_id)
        self.done.append(("land", task_id))

    async def move(
        self,
        task_id: int,
        column: str,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        task = self._live("move", task_id, expect, unchanged_since)
        self.by.append(by)
        if all(c.id != column for c in task.columns):
            raise ActionRefused(f"There is no column {column}.")
        self.change(task_id, stage=column, held=None)  # a move by hand lifts a hold
        self.done.append(("move", task_id, column))

    async def lift_hold(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        task = self._live("lift_hold", task_id, expect, unchanged_since)
        self.by.append(by)
        if self.stays_held:
            raise ActionRefused(f"Task {task_id} would stay held: {task.held}")
        self.change(task_id, held=None)
        self.done.append(("lift_hold", task_id))

    async def choose_landing(
        self,
        task_id: int,
        lands: bool,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        self._live("choose_landing", task_id, expect, unchanged_since)
        self.by.append(by)
        self.change(task_id, lands=lands)
        self.done.append(("choose_landing", task_id, lands))

    async def note(self, task_id: int, body: str) -> None:
        self._live("note", task_id)
        self.notes.setdefault(task_id, []).append((WORK, body))

    def _live(
        self,
        act: str,
        task_id: int,
        expect: str | None = None,
        unchanged_since: datetime | None = None,
    ) -> RequestTask:
        if (happens := self.meanwhile.pop(act, None)) is not None:
            happens()
        if act in self.fail:
            raise self.fail.pop(act)
        if act in self.refuse:
            raise ActionRefused(self.refuse.pop(act))
        task = self.tasks.get(task_id)
        if task is None:
            raise ActionRefused(f"No task {task_id}.")
        if task.archived:
            raise ActionRefused(f"Task {task_id} is archived: unarchive it first.")
        if expect is not None and task.stage != expect:
            raise ChangedMeanwhile(f"Task {task_id} moved meanwhile.")
        if unchanged_since is not None and task.changed_at != unchanged_since:
            raise ChangedMeanwhile(f"Task {task_id} changed meanwhile.")
        return task
