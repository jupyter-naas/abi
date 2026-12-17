"""The tasks agents file for their person's coordinator of their project. A refusal reaches the coordinator as `CoordinatorError`."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorError,
    CoordinatorKey,
    project_key,
)

MAX_NOTE = 20_000  # the most a note on a task holds (the board's own limit): a fold's note fits in it
MAX_PROPOSAL_REASON = (
    4_000  # why a coordinator settled a proposal as it did: a note, not an essay
)


class ProposalRefused(CoordinatorError):
    """A proposal that can't be settled that way, and why: settled already, another coordinator's, a task outside its
    project, or the board refusing."""


class Settled(StrEnum):
    """What became of a proposal: open until its coordinator, or the work service, settles it one of these ways."""

    OPEN = "open"
    FILED = "filed"  # a task of its own in the project's Incoming, from its origin
    FOLDED = "folded"  # a note on a task of the project
    SUBTASK = "subtask"  # a subtask of a task of the project
    DROPPED = "dropped"


@dataclass(frozen=True)
class ProposalDraft:
    """A task an agent filed with `task.new` in a project: its title and description, the task it came from
    (`origin_id`), the agent that made it, as notes name it ("the Builder agent of task 42"), and `person`, the owner of
    the agent's session, whose coordinator of the project settles it (None: no one's, filed as before)."""

    project_id: int
    origin_id: int
    by: str
    title: str
    description: str = ""
    person: str | None = None


@dataclass(frozen=True)
class Proposal:
    """A proposal as kept: open, or settled with the task it became or went into (`task_id`), the reason given, and who
    settled it (`by_work`: the timeout or a fallback, not the coordinator)."""

    id: int
    project_id: int
    origin_id: int
    by: str
    title: str
    description: str
    at: datetime
    state: Settled = Settled.OPEN
    settled_at: datetime | None = None
    task_id: int | None = None
    reason: str | None = None
    by_work: bool = False
    person: str = ""  # whose agent filed it: the person whose coordinator of the project settles it

    @property
    def key(self) -> CoordinatorKey:
        """The coordinator that settles it: its person's of its project."""
        return project_key(self.project_id, self.person)
