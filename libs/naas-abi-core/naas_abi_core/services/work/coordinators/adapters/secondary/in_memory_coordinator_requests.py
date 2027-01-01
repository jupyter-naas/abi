import dataclasses
from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    FollowUp,
    RequestDraft,
    RequestState,
)


class InMemoryCoordinatorRequests:
    def __init__(self) -> None:
        self._requests: dict[int, CoordinatorRequest] = {}
        self._next = 1

    async def add(self, draft: RequestDraft, at: datetime) -> CoordinatorRequest:
        request = CoordinatorRequest(
            self._next,
            draft.key,
            draft.task_id,
            draft.steps,
            draft.reason,
            draft.stage,
            draft.changed_at,
            at,
            kind=draft.kind,
            thread_id=draft.thread_id,
        )
        self._requests[request.id] = request
        self._next += 1
        return request

    async def get(self, request_id: int) -> CoordinatorRequest | None:
        return self._requests.get(request_id)

    async def open(self, key: CoordinatorKey | None = None) -> list[CoordinatorRequest]:
        return sorted(
            (
                r
                for r in self._requests.values()
                if r.state is RequestState.OPEN and (key is None or r.key == key)
            ),
            key=lambda r: (r.at, r.id),
        )

    async def settled(
        self, keys: Sequence[CoordinatorKey], limit: int
    ) -> list[CoordinatorRequest]:
        found = [
            r
            for r in self._requests.values()
            if r.state is not RequestState.OPEN and r.key in keys
        ]
        newest = sorted(found, key=lambda r: (r.settled_at or r.at, r.id), reverse=True)
        return newest[: max(limit, 0)]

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
        request = self._requests.get(request_id)
        if request is None or request.state is not RequestState.OPEN:
            return None
        settled = dataclasses.replace(
            request,
            state=state,
            settled_at=at,
            outcome=outcome,
            ran=ran,
            follow_ups=follow_ups,
            settled_by=by,
        )
        self._requests[request_id] = settled
        return settled

    async def replace(
        self, request_id: int, draft: RequestDraft, at: datetime
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        replaced = await self.settle(
            request_id,
            RequestState.REPLACED,
            at,
            f"replaced by request {self._next}",
            0,
        )
        return await self.add(draft, at), replaced

    async def followed(self, request_id: int, follow_up: FollowUp) -> None:
        request = self._requests.get(request_id)
        if request is not None and follow_up in request.follow_ups:
            left = tuple(f for f in request.follow_ups if f is not follow_up)
            self._requests[request_id] = dataclasses.replace(request, follow_ups=left)

    async def owed(self) -> list[CoordinatorRequest]:
        return sorted(
            (
                r
                for r in self._requests.values()
                if r.follow_ups and r.state is not RequestState.OPEN
            ),
            key=lambda r: (r.settled_at or r.at, r.id),
        )

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        opened = await self.open()
        return {key: sum(1 for r in opened if r.key == key) for key in keys}
