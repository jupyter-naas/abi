import dataclasses
from datetime import datetime

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalDraft,
    Settled,
)


class InMemoryProposalStore:
    def __init__(self) -> None:
        self._proposals: dict[int, Proposal] = {}
        self._next = 1

    async def add(self, draft: ProposalDraft, at: datetime) -> Proposal:
        proposal = Proposal(
            self._next,
            draft.project_id,
            draft.origin_id,
            draft.by,
            draft.title,
            draft.description,
            at,
            person=draft.person or "",
        )
        self._proposals[proposal.id] = proposal
        self._next += 1
        return proposal

    async def get(self, proposal_id: int) -> Proposal | None:
        return self._proposals.get(proposal_id)

    async def open(self, key: CoordinatorKey | None = None) -> list[Proposal]:
        return sorted(
            (
                p
                for p in self._proposals.values()
                if p.state is Settled.OPEN and (key is None or p.key == key)
            ),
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
        proposal = self._proposals.get(proposal_id)
        if proposal is None or proposal.state is not Settled.OPEN:
            return None
        settled = dataclasses.replace(
            proposal,
            state=state,
            settled_at=at,
            task_id=task_id,
            reason=reason,
            by_work=by_work,
        )
        self._proposals[proposal_id] = settled
        return settled

    async def made_from(self, origin_id: int) -> int:
        return sum(
            1
            for p in self._proposals.values()
            if p.origin_id == origin_id and p.state is not Settled.FILED
        )

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        opened = await self.open()
        return {key: sum(1 for p in opened if p.key == key) for key in keys}
