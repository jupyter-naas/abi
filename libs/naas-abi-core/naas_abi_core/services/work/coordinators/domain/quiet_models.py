"""What the quiet-project wake reads: a project's tasks as the board has them, and the candidates it names."""

from dataclasses import dataclass


@dataclass(frozen=True)
class QuietColumn:
    """A column of a task's workflow, as picking the next task needs it."""

    id: str
    label: str
    agents: bool = (
        False  # it has agents of its own: none, it waits for its owner (Ready)
    )
    builds: bool = False  # one of its agents builds (In progress, on Standard)
    incoming: bool = False  # where tasks from sources land
    split: bool = False  # tasks split here (Scoping)


@dataclass(frozen=True)
class QuietTask:
    """A task on the board (not archived), with its workflow's columns in order. `held`: why the work service holds it;
    `starts_after`: a starts-after link of it hasn't landed, wherever it sits, so its build would wait once moved;
    `linked`: an agent is linked to it."""

    id: int
    project_id: int
    title: str
    stage: str
    columns: tuple[QuietColumn, ...]
    parent_id: int | None = None
    held: str | None = None
    starts_after: bool = False
    linked: bool = False
    owner_id: str | None = (
        None  # whose task it is: only that person's coordinator suggests it
    )


@dataclass(frozen=True)
class Candidate:
    """A task a quiet project's coordinator may ask to start: a Ready one moves to the first column that builds, an
    Incoming one to the column right after Incoming. `column` is the label of the column it is in, `to` the id it moves
    to."""

    id: int
    title: str
    column: str
    to: str
    ready: bool

    @property
    def step(self) -> str:
        return f"move:{self.to}"
