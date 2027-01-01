"""Ports of requests the owner approves and of coordinators' Masters: adapters in `adapters/`, shared tests in
`adapters/contracts/`."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey, Place
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    FollowUp,
    MasterView,
    RequestDraft,
    RequestState,
    RequestTask,
)


@runtime_checkable
class CoordinatorRequests(Protocol):
    """What coordinators asked the owner for, open or settled. Shared tests in
    `adapters/contracts/coordinator_requests_contract.py`."""

    async def add(self, draft: RequestDraft, at: datetime) -> CoordinatorRequest:
        """Keeps it, open, with an id higher than any before."""
        ...

    async def get(self, request_id: int) -> CoordinatorRequest | None: ...

    async def open(self, key: CoordinatorKey | None = None) -> list[CoordinatorRequest]:
        """The open ones, of that coordinator or of all, oldest first."""
        ...

    async def settled(
        self, keys: Sequence[CoordinatorKey], limit: int
    ) -> list[CoordinatorRequest]:
        """The settled ones of these coordinators alone, whatever became of them: the `limit` settled last, the last
        settled first. None with no coordinator, or a limit under 1."""
        ...

    async def settle(
        self,
        request_id: int,
        state: RequestState,
        at: datetime,
        outcome: str,
        ran: int,
        follow_ups: tuple[FollowUp, ...] = (),
        by: Actor | None = None,
    ) -> CoordinatorRequest | None:
        """Settles it if it is still open (a CAS on its open state): it as settled, None when it was settled already (or
        there is none). `follow_ups`: what it owes once settled, kept in the same write; `by`: who settled it."""
        ...

    async def replace(
        self, request_id: int, draft: RequestDraft, at: datetime
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        """Asking again: settles request `request_id` as replaced if it is still open (a CAS on its open state), its
        outcome naming the new request, then keeps `draft` open as that request. The new one, and the old one as
        settled (None when it was settled already). A stop between the two leaves the old one replaced and no new one,
        never two open."""
        ...

    async def followed(self, request_id: int, follow_up: FollowUp) -> None:
        """Marks one follow-up of a settled request done. Safe to repeat."""
        ...

    async def owed(self) -> list[CoordinatorRequest]:
        """The settled requests with follow-ups left, settled first first."""
        ...

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        """How many each coordinator has open, read at once: what every board build shows."""
        ...


@runtime_checkable
class RequestTasks(Protocol):
    """The board and the landings, as an approved request changes them: each step goes through the owner's
    own path, as the web app's buttons do. Each raises ActionRefused, saying why, when the work service refuses.

    Each change checks and changes in one operation (a CAS on the task's card; the landing's own check for `land`): while
    the task is still in the column `expect` and, with `unchanged_since`, was last saved then. ChangedMeanwhile
    otherwise, and nothing changes. Shared tests in `adapters/contracts/request_tasks_contract.py`."""

    async def task(self, task_id: int) -> RequestTask | None:
        """The task, archived or not; None when there is none."""
        ...

    async def land(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        """The owner's Land or Retry: lands it now, in the background. `by`: whose landing the task's history says it
        is, the person who approved."""
        ...

    async def move(
        self,
        task_id: int,
        column: str,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        """The owner's move by hand, into any column of its workflow: the counts that hold it reset. `by`: whose move
        the task's history says it is."""
        ...

    async def lift_hold(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        """What the owner's own start or resume does to a hold: its send-backs, edge counts, refused landings, a vote in
        dispute and a pull request merged on the forge no longer hold it, and it stays where it is. A hold that this
        wouldn't lift is refused before anything is saved."""
        ...

    async def choose_landing(
        self,
        task_id: int,
        lands: bool,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        """The owner's "Lands when done" switch."""
        ...

    async def note(self, task_id: int, body: str) -> None:
        """A note on the task, signed `work`."""
        ...


@runtime_checkable
class CoordinatorMasters(Protocol):
    """Each coordinator's Master, started once the owner approves its request: one at a time per coordinator. Shared
    tests in `adapters/contracts/coordinator_masters_contract.py`."""

    async def master(self, key: CoordinatorKey) -> MasterView | None:
        """Its Master: live, starting, or how the last one ended. None before it ever had one."""
        ...

    async def start(
        self, place: Place, request_id: int, reason: str, by: Actor | None = None
    ) -> MasterView:
        """Starts a fresh Master for the coordinator, briefed with its request and reason, on Settings → Master's project
        and recipe: it as it starts, for `by`, the admin who approved it. Raises StartRefused, saying why, before
        anything starts: no project chosen, a reason too long, or a Master of its live or starting."""
        ...

    async def tell(self, key: CoordinatorKey, text: str) -> bool:
        """Sends `text` to its live Master as a prompt: False when it took nothing (its Master waits at a request).
        Raises NotDelivered when it has none live, or the agent session service doesn't take it."""
        ...
