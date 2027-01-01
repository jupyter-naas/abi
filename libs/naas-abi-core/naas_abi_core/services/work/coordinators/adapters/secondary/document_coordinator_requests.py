"""What coordinators asked the owner for, in the work service's documents: `coordinator_requests/<organisation>:<n>`,
numbered by the organisation's counter `coordinator_requests`, in the coordinator's partition. A settle is a CAS on
its open state: read, check it is open, write by the version read, read again on a conflict. What a settled request
still owes (`follow_ups`) is kept in the same write. `owed_at` is a sparse field: its settle time while it owes
anything, null otherwise, so `owed` reads the owing ones by its index, oldest settle first, and never every request.
`settled_at` has an index of its own: `settled` reads the last ones of some coordinators by it.
A new request is written create-only."""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec, Value
from naas_abi_core.services.work.actor import Actor, actor_json
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    KEY,
    NUMBER,
    ORGANISATION,
    STATE,
    OrganisationDocuments,
    chunks,
    partition_of,
    person_of,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    key_of,
    key_text,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    FollowUp,
    RequestDraft,
    RequestKind,
    RequestState,
    Step,
    StepKind,
)
from naas_abi_core.services.work.store.documents import Collection, Stored, WorkStore

REQUESTS = Collection(
    "coordinator_requests",
    None,
    (
        ORGANISATION,
        KEY,
        NUMBER,
        STATE,
        FieldSpec(name="owed_at", type="datetime", indexed=True),
        FieldSpec(name="settled_at", type="datetime", indexed=True),
    ),
    person=person_of,
)
COUNTER = "coordinator_requests"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _request_data(request: CoordinatorRequest) -> dict[str, Value]:
    return {
        "number": request.id,
        "key": key_text(request.key),
        "state": request.state.value,
        "owed_at": request.settled_at or request.at if request.follow_ups else None,
        "task": request.task_id,
        "steps": [
            {"kind": step.kind.value, "column": step.column, "label": step.label}
            for step in request.steps
        ],
        "reason": request.reason,
        "stage": request.stage,
        "changed_at": request.changed_at,
        "at": request.at,
        "settled_at": request.settled_at,
        "outcome": request.outcome,
        "ran": request.ran,
        "kind": request.kind.value,
        "thread": request.thread_id,
        "follow_ups": [follow_up.value for follow_up in request.follow_ups],
        "settled_by": actor_json(request.settled_by),
    }


def _request(stored: Stored) -> CoordinatorRequest:
    data: dict[str, Any] = stored.data
    by = data["settled_by"]
    return CoordinatorRequest(
        data["number"],
        key_of(data["key"]),
        data["task"],
        tuple(
            Step(StepKind(step["kind"]), step["column"], step["label"])
            for step in data["steps"]
        ),
        data["reason"],
        data["stage"],
        utc(data["changed_at"]),
        utc(data["at"]),  # type: ignore[arg-type]
        RequestState(data["state"]),
        utc(data["settled_at"]),
        data["outcome"],
        data["ran"],
        RequestKind(data["kind"]),
        data["thread"],
        tuple(FollowUp(value) for value in data["follow_ups"]),
        Actor(by["id"], by["name"]) if by is not None else None,
    )


class DocumentCoordinatorRequests:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def add(self, draft: RequestDraft, at: datetime) -> CoordinatorRequest:
        number = await self._documents.next_number(COUNTER)
        request = CoordinatorRequest(
            number,
            draft.key,
            draft.task_id,
            draft.steps,
            draft.reason,
            draft.stage,
            utc(draft.changed_at),
            utc(at),  # type: ignore[arg-type]
            kind=draft.kind,
            thread_id=draft.thread_id,
        )
        await self._documents.put(
            REQUESTS,
            self._documents.numbered(number),
            partition_of(draft.key),
            _request_data(request),
            if_version=0,
        )
        return request

    async def get(self, request_id: int) -> CoordinatorRequest | None:
        stored = await self._documents.get(
            REQUESTS, self._documents.numbered(request_id)
        )
        return _request(stored) if stored is not None else None

    async def open(self, key: CoordinatorKey | None = None) -> list[CoordinatorRequest]:
        of_key = () if key is None else (("key", "eq", key_text(key)),)
        opened = await self._documents.all(
            REQUESTS, ("state", "eq", RequestState.OPEN.value), *of_key
        )
        return sorted((_request(s) for s in opened), key=lambda r: (r.at, r.id))

    async def settled(
        self, keys: Sequence[CoordinatorKey], limit: int
    ) -> list[CoordinatorRequest]:
        found: list[CoordinatorRequest] = []
        for part in chunks(sorted({key_text(key) for key in keys})):
            found += map(
                _request,
                await self._documents.first(
                    REQUESTS,
                    ("key", "in", list(part)),
                    ("settled_at", "gt", EPOCH),
                    order_by=("settled_at", "desc"),
                    limit=limit,
                ),
            )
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
        settled: list[CoordinatorRequest] = []

        def settle(stored: Stored | None) -> dict[str, Value] | None:
            settled.clear()
            if stored is None or stored.data["state"] != RequestState.OPEN.value:
                return None
            request = dataclasses.replace(
                _request(stored),
                state=state,
                settled_at=utc(at),
                outcome=outcome,
                ran=ran,
                follow_ups=follow_ups,
                settled_by=by,
            )
            settled.append(request)
            return _request_data(request)

        await self._change(request_id, settle)
        return settled[0] if settled else None

    async def replace(
        self, request_id: int, draft: RequestDraft, at: datetime
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        """Takes the new request's number first, so the old one's outcome names it; then settles the old one, then keeps
        the new one: a stop in between leaves the old one replaced and no new one."""
        number = await self._documents.next_number(COUNTER)
        replaced = await self.settle(
            request_id, RequestState.REPLACED, at, f"replaced by request {number}", 0
        )
        request = CoordinatorRequest(
            number,
            draft.key,
            draft.task_id,
            draft.steps,
            draft.reason,
            draft.stage,
            utc(draft.changed_at),
            utc(at),  # type: ignore[arg-type]
            kind=draft.kind,
            thread_id=draft.thread_id,
        )
        await self._documents.put(
            REQUESTS,
            self._documents.numbered(number),
            partition_of(draft.key),
            _request_data(request),
            if_version=0,
        )
        return request, replaced

    async def followed(self, request_id: int, follow_up: FollowUp) -> None:
        def done(stored: Stored | None) -> dict[str, Value] | None:
            if stored is None or follow_up.value not in stored.data["follow_ups"]:
                return None
            request = _request(stored)
            left = tuple(f for f in request.follow_ups if f is not follow_up)
            return _request_data(dataclasses.replace(request, follow_ups=left))

        await self._change(request_id, done)

    async def owed(self) -> list[CoordinatorRequest]:
        owing = await self._documents.all(
            REQUESTS, ("owed_at", "gt", EPOCH), order_by=("owed_at", "asc")
        )
        requests = [r for r in map(_request, owing) if r.state is not RequestState.OPEN]
        return sorted(requests, key=lambda r: (r.settled_at or r.at, r.id))

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        counts = dict.fromkeys(keys, 0)
        for part in chunks(sorted({key_text(key) for key in keys})):
            for stored in await self._documents.all(
                REQUESTS,
                ("state", "eq", RequestState.OPEN.value),
                ("key", "in", list(part)),
            ):
                counts[key_of(stored.data["key"])] += 1
        return counts

    async def _change(self, request_id: int, change: Any) -> None:
        stored = await self._documents.get(
            REQUESTS, self._documents.numbered(request_id)
        )
        if stored is None:
            return
        await self._documents.change(
            REQUESTS,
            self._documents.numbered(request_id),
            partition_of(key_of(stored.data["key"])),
            change,
        )
