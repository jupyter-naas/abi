"""The Masters' requests of one organisation, in the work service's documents, in the organisation's partition:

- `master_requests/<org>:<n>`: the request, with `has_output` and no output. Its number `n` counts per organisation
  (counter `master_requests`).
- `master_request_outputs/<org>:<n>`: what an approved request printed, read only when asked for (`latest(outputs=True)`,
  `get`): the board's snapshot lists requests without it.

A save is a CAS on the version the request was read at (`RequestChanged`): an approval, a denial or an expiry is saved
once. A save with an output writes the output first, then the request, through `WorkStore.write`: a reader never sees
`has_output` before the output is there.

From shape 2, a request holds `running_until`: until when the process that runs it holds it. A request of shape 1 holds
none. From shape 3, it holds `person` (indexed): the person of the Master that asked, so `latest_of` reads one
person's requests before its limit. A read gives an older one its person from `master`; one stored before shape 3 and
never saved since has no stored `person`, and `latest_of` reads those apart."""

from __future__ import annotations

import dataclasses
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Predicate,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.actor import actor_of
from naas_abi_core.services.work.master.domain.models import (
    Action,
    ApiAction,
    GitAction,
    MasterRequest,
    Outcome,
    Place,
    RequestChanged,
    RequestState,
    key_of,
    key_text,
    valid_person,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Put,
    Stored,
    WorkStore,
)

REQUESTS = Collection(
    "master_requests",
    "organisation",
    (
        FieldSpec(name="number", type="int", indexed=True),
        FieldSpec(name="state", type="string", indexed=True),
        FieldSpec(name="finished", type="bool", indexed=True),
        FieldSpec(name="created_at", type="datetime"),
        FieldSpec(name="decided_at", type="datetime"),
        FieldSpec(name="finished_at", type="datetime"),
        FieldSpec(name="person", type="string", indexed=True),
    ),
    schema=3,
    upcasts={
        1: lambda data: {**data, "running_until": None},
        2: lambda data: {**data, "person": key_of(data["master"]).person},
    },
    # A delete names no person (its id is `<org>:<n>`): no request is deleted.
    person=lambda _id, data: _person_of(data),
)
OUTPUTS = Collection("master_request_outputs", "organisation")


def _person_of(data: Any) -> str | None:
    """The person of a Master's request (`Collection.person`): its `person` field's, else its Master's."""
    if data is None:
        return None
    person = data.get("person")
    if not isinstance(person, str):
        master = data.get("master")
        person = key_of(master).person if isinstance(master, str) else None
    return person if valid_person(person) else None


COUNTER = "master_requests"


def _action_data(action: Action) -> dict[str, Value]:
    match action:
        case ApiAction(method, path, body):
            return {"kind": "api", "method": method, "path": path, "body": body}
        case GitAction(place, argv):
            return {
                "kind": "git",
                "place": {
                    "project_id": place.project_id,
                    "task_id": place.task_id,
                    "label": place.label,
                    "session_id": place.session_id,
                },
                "argv": list(argv),
            }
    raise AssertionError(action)


def _action(data: dict[str, Any]) -> Action:
    if data["kind"] == "api":
        return ApiAction(data["method"], data["path"], data.get("body"))
    place = data["place"]
    return GitAction(
        Place(
            place["project_id"],
            place.get("task_id"),
            place.get("label", ""),
            # Absent in a request stored before checkouts were sandboxes: none.
            place.get("session_id"),
        ),
        tuple(data["argv"]),
    )


def _data(
    request: MasterRequest, number: int, asked: dict[str, Any] | None = None
) -> dict[str, Value]:
    """`asked`: the stored request, whose Master stays as it was added."""
    outcome = request.outcome
    by = request.decided_by
    master = asked["master"] if asked else key_text(request.master)
    return {
        "number": number,
        "action": _action_data(request.action),
        "why": request.why,
        "created_at": request.created_at,
        "state": request.state.value,
        "comment": request.comment,
        "decided_at": request.decided_at,
        "decided_by": by.id if by is not None else None,
        "decided_by_name": by.name if by is not None else None,
        "finished": request.finished_at is not None,
        "finished_at": request.finished_at,
        "outcome": None
        if outcome is None
        else {"status": outcome.status, "code": outcome.code, "error": outcome.error},
        "has_output": bool(
            outcome is not None and (outcome.output or outcome.output_omitted)
        ),
        "master": master,
        "person": key_of(master).person,
        "master_label": asked.get("master_label") if asked else request.master_label,
        "master_run": asked.get("master_run") if asked else request.master_run,
        "running_until": request.running_until,
    }


def _request(stored: Stored, output: str | None, omitted: bool) -> MasterRequest:
    data: dict[str, Any] = stored.data
    outcome = None
    if (kept := data.get("outcome")) is not None:
        outcome = Outcome(
            output=output,
            status=kept.get("status"),
            code=kept.get("code"),
            error=kept.get("error"),
            output_omitted=omitted,
        )
    return MasterRequest(
        data["number"],
        _action(data["action"]),
        data["why"],
        data["created_at"],
        RequestState(data["state"]),
        data.get("comment"),
        data.get("decided_at"),
        outcome,
        data.get("finished_at"),
        actor_of(data.get("decided_by"), data.get("decided_by_name")),
        master=key_of(data["master"]),
        master_label=data.get("master_label"),
        master_run=data.get("master_run"),
        running_until=data["running_until"],
        version=stored.version,
    )


class DocumentRequestLog:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._store = store
        self._organisation = organisation_id
        self._partition = Partition.organisation(organisation_id)

    def _id(self, number: int) -> str:
        return f"{self._organisation}:{number}"

    async def add(self, request: MasterRequest) -> MasterRequest:
        number = await self._store.next_number(self._partition, COUNTER)
        added = dataclasses.replace(request, id=number)
        writes: list[Put] = []
        if added.outcome is not None and added.outcome.output:
            writes.append(
                Put(
                    OUTPUTS,
                    self._id(number),
                    self._partition,
                    {"output": added.outcome.output},
                )
            )
        writes.append(
            Put(
                REQUESTS,
                self._id(number),
                self._partition,
                _data(added, number),
                if_version=0,
            )
        )
        versions = await self._store.write(writes)
        return dataclasses.replace(added, version=versions[-1] or 0)

    async def get(self, request_id: int) -> MasterRequest | None:
        stored = await self._store.get(REQUESTS, self._id(request_id))
        return await self._read(stored, outputs=True) if stored is not None else None

    async def save(self, request: MasterRequest) -> MasterRequest:
        document_id = self._id(request.id)
        stored = await self._store.get(REQUESTS, document_id)
        if stored is None:
            return request  # never added: nothing to save
        if stored.version != request.version:
            raise RequestChanged(
                f"Request {request.id} was saved since it was read: read it again."
            )
        writes: list[Put] = []
        if request.outcome is not None and request.outcome.output:
            writes.append(
                Put(
                    OUTPUTS,
                    document_id,
                    self._partition,
                    {"output": request.outcome.output},
                )
            )
        writes.append(
            Put(
                REQUESTS,
                document_id,
                self._partition,
                _data(request, request.id, stored.data),
                if_version=stored.version,
            )
        )
        try:
            versions = await self._store.write(writes)
        except VersionConflict as conflict:
            raise RequestChanged(
                f"Request {request.id} was saved since it was read: read it again."
            ) from conflict
        return _request(
            Stored(
                document_id,
                _data(request, request.id, stored.data),
                versions[-1] or 0,
                stored.created_at,
                stored.updated_at,
                stored.partition,
            ),
            request.outcome.output if request.outcome is not None else None,
            False,
        )

    async def pending(self) -> list[MasterRequest]:
        found = await self._store.all(
            REQUESTS,
            [
                ("organisation", "eq", self._organisation),
                ("state", "eq", RequestState.PENDING.value),
            ],
            order_by=("number", "asc"),
        )
        return [await self._read(stored, outputs=True) for stored in found]

    async def unfinished(self) -> list[MasterRequest]:
        found = await self._store.all(
            REQUESTS,
            [
                ("organisation", "eq", self._organisation),
                ("state", "eq", RequestState.APPROVED.value),
                ("finished", "eq", False),
            ],
            order_by=("number", "asc"),
        )
        return [await self._read(stored, outputs=True) for stored in found]

    async def latest(self, limit: int, outputs: bool = True) -> list[MasterRequest]:
        found, _ = await self._store.find(
            REQUESTS,
            [("organisation", "eq", self._organisation)],
            order_by=("number", "desc"),
            limit=limit,
        )
        return [await self._read(stored, outputs) for stored in found]

    async def latest_of(
        self, person: str, limit: int, outputs: bool = True
    ) -> list[MasterRequest]:
        org: Predicate = ("organisation", "eq", self._organisation)
        found, _ = await self._store.find(
            REQUESTS,
            [org, ("person", "eq", person)],
            order_by=("number", "desc"),
            limit=limit,
        )
        # Stored before shape 3 and never saved since: no stored `person` (the read's upcast gives it one).
        older = await self._store.all(
            REQUESTS, [org, ("person", "exists", False)], order_by=("number", "desc")
        )
        mine = [s for s in older if s.data["person"] == person]
        newest = sorted(
            [*found, *mine], key=lambda stored: stored.data["number"], reverse=True
        )[:limit]
        return [await self._read(stored, outputs) for stored in newest]

    async def _read(self, stored: Stored, outputs: bool) -> MasterRequest:
        if not stored.data.get("has_output"):
            return _request(stored, None, False)
        if not outputs:
            return _request(stored, None, True)
        output = await self._store.get(OUTPUTS, stored.id)
        return _request(
            stored, output.data.get("output") if output is not None else None, False
        )
