"""Ports of proposals, the API's alone: adapters in `adapters/`, shared tests in `adapters/contracts/`."""

from datetime import datetime
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalDraft,
    Settled,
)


@runtime_checkable
class ProposalStore(Protocol):
    """The tasks agents filed for their project's coordinator to settle, open or settled. Shared tests in
    `adapters/contracts/proposal_store_contract.py`."""

    async def add(self, draft: ProposalDraft, at: datetime) -> Proposal:
        """Keeps it, open, with an id higher than any before."""
        ...

    async def get(self, proposal_id: int) -> Proposal | None: ...

    async def open(self, key: CoordinatorKey | None = None) -> list[Proposal]:
        """The open ones, of that coordinator or of all, oldest first."""
        ...

    async def settle(
        self,
        proposal_id: int,
        state: Settled,
        at: datetime,
        task_id: int | None,
        reason: str | None,
        by_work: bool,
    ) -> Proposal | None:
        """Settles it if it is still open: it as settled, None when it was settled already (or there is none)."""
        ...

    async def made_from(self, origin_id: int) -> int:
        """How many came from that task and became no task of their own: open, folded, made subtasks or dropped. A filed
        one counts as the task it became does."""
        ...

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        """How many each coordinator has open, read at once: what every board build shows."""
        ...


@runtime_checkable
class ProposalTasks(Protocol):
    """The board, as settling proposals changes it. Shared tests in `adapters/contracts/proposal_tasks_contract.py`.
    Each raises ProposalRefused, saying why, when the board refuses."""

    async def project_of(self, task_id: int) -> int | None:
        """The project of a task that may still change (not archived); None when there is none, or it is archived."""
        ...

    async def owner_of(self, task_id: int) -> str | None:
        """The owner of a task that may still change (`owner_id`); None when it has none, there is none, or it is
        archived."""
        ...

    async def file(self, proposal: Proposal, author: str, note: str) -> tuple[int, str]:
        """A task of its own in the project's Incoming, from its origin as an agent's `task.new` makes it, with
        `note` on it signed `author`: its id and the column's label. It carries the proposal's idempotency key
        (`proposal:<organisation>:<id>`): filing the same proposal again gets the task the first filing made, and no second note
        that is the same."""
        ...

    async def subtask(self, proposal: Proposal, parent_id: int, note: str) -> int:
        """A subtask of `parent_id` as late subtasks are added, the parent's note naming the project coordinator,
        with `note` on it: its id. It carries the proposal's idempotency key: adding the same proposal again gets the
        subtask the first add made, also once the parent is archived. A parent gone or archived is refused otherwise."""
        ...

    async def note(self, task_id: int, author: str, body: str) -> None:
        """A note on the task. Raises ProposalRefused when it is gone or archived."""
        ...
