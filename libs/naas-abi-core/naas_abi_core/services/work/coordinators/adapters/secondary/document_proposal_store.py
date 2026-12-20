"""The tasks agents filed for their project's coordinator, in the work service's documents:
`coordinator_proposals/<organisation>:<n>`, numbered by the organisation's counter `coordinator_proposals`, in the
project's partition (its coordinator's), with the person whose coordinator settles it (`person`). A settle is a CAS on its open state: read, check it is open, write by the
version read, read again on a conflict."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec, Value
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    NUMBER,
    ORGANISATION,
    STATE,
    OrganisationDocuments,
    chunks,
    person_field,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalDraft,
    Settled,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

PROPOSALS = Collection(
    "coordinator_proposals",
    "project",
    (
        ORGANISATION,
        NUMBER,
        STATE,
        FieldSpec(name="origin", type="int", indexed=True),
    ),
    person=person_field,
)
COUNTER = "coordinator_proposals"


def _proposal_data(proposal: Proposal) -> dict[str, Value]:
    return {
        "number": proposal.id,
        "state": proposal.state.value,
        "origin": proposal.origin_id,
        "by": proposal.by,
        "title": proposal.title,
        "description": proposal.description,
        "at": proposal.at,
        "settled_at": proposal.settled_at,
        "task": proposal.task_id,
        "reason": proposal.reason,
        "by_work": proposal.by_work,
        "person": proposal.person,
    }


def _proposal(stored: Stored) -> Proposal:
    data: dict[str, Any] = stored.data
    return Proposal(
        data["number"],
        data["project"],
        data["origin"],
        data["by"],
        data["title"],
        data["description"],
        utc(data["at"]),  # type: ignore[arg-type]
        Settled(data["state"]),
        utc(data["settled_at"]),
        data["task"],
        data["reason"],
        data["by_work"],
        data.get("person") or "",
    )


class DocumentProposalStore:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def add(self, draft: ProposalDraft, at: datetime) -> Proposal:
        number = await self._documents.next_number(COUNTER)
        proposal = Proposal(
            number,
            draft.project_id,
            draft.origin_id,
            draft.by,
            draft.title,
            draft.description,
            utc(at),  # type: ignore[arg-type]
            person=draft.person or "",
        )
        await self._documents.put(
            PROPOSALS,
            self._documents.numbered(number),
            Partition.project(draft.project_id),
            _proposal_data(proposal),
        )
        return proposal

    async def get(self, proposal_id: int) -> Proposal | None:
        stored = await self._documents.get(
            PROPOSALS, self._documents.numbered(proposal_id)
        )
        return _proposal(stored) if stored is not None else None

    async def open(self, key: CoordinatorKey | None = None) -> list[Proposal]:
        if key is not None and key.kind is not Kind.PROJECT:
            return []  # only a project's coordinator settles proposals
        of_key = () if key is None else (("project", "eq", key.project_id),)
        opened = await self._documents.all(
            PROPOSALS, ("state", "eq", Settled.OPEN.value), *of_key
        )
        found = (_proposal(s) for s in opened)
        return sorted(
            (p for p in found if key is None or p.person == key.person),
            key=lambda p: (p.at, p.id),
        )

    async def settle(
        self,
        proposal_id: int,
        state: Settled,
        at: datetime,
        task_id: int | None,
        reason: str | None,
        by_work: bool,
    ) -> Proposal | None:
        document_id = self._documents.numbered(proposal_id)
        stored = await self._documents.get(PROPOSALS, document_id)
        if stored is None:
            return None
        settled: list[Proposal] = []

        def settle(stored: Stored | None) -> dict[str, Value] | None:
            settled.clear()
            if stored is None or stored.data["state"] != Settled.OPEN.value:
                return None
            proposal = dataclasses.replace(
                _proposal(stored),
                state=state,
                settled_at=utc(at),
                task_id=task_id,
                reason=reason,
                by_work=by_work,
            )
            settled.append(proposal)
            return _proposal_data(proposal)

        await self._documents.change(
            PROPOSALS, document_id, Partition.project(stored.data["project"]), settle
        )
        return settled[0] if settled else None

    async def made_from(self, origin_id: int) -> int:
        return await self._documents.count(
            PROPOSALS,
            ("origin", "eq", origin_id),
            ("state", "ne", Settled.FILED.value),
        )

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        counts = dict.fromkeys(keys, 0)
        projects = sorted({key.project_id for key in keys if key.kind is Kind.PROJECT})
        for part in chunks(projects):
            for stored in await self._documents.all(
                PROPOSALS,
                ("state", "eq", Settled.OPEN.value),
                ("project", "in", list(part)),
            ):
                person = stored.data.get("person") or ""
                found = (stored.data["project"], person)
                for key in keys:
                    if (
                        key.kind is Kind.PROJECT
                        and (key.project_id, key.person) == found
                    ):
                        counts[key] += 1
        return counts
