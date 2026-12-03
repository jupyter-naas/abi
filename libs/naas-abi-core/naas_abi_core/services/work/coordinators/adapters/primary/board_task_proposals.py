"""The board's way into proposals: an agent's `task.new`, in a project whose coordinator is on,
goes to the coordinator through this, as `board.ports.TaskProposals`."""

from naas_abi_core.services.work.board.domain.models import FiledAtOnce, ProposedTask
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    ProposalDraft,
    Settled,
)
from naas_abi_core.services.work.coordinators.domain.proposals import Proposals


class BoardTaskProposals:
    def __init__(self, proposals: Proposals) -> None:
        self._proposals = proposals

    async def made_from(self, origin_id: int) -> int:
        return await self._proposals.made_from(origin_id)

    async def propose(self, draft: ProposedTask) -> int | None:
        kept = await self._proposals.propose(
            ProposalDraft(
                draft.project_id,
                draft.origin_id,
                draft.by,
                draft.title,
                draft.description,
            )
        )
        return kept.id if kept is not None else None

    async def hand_over(self, proposal_id: int) -> FiledAtOnce | None:
        proposal = await self._proposals.hand_over(proposal_id)
        if not proposal.by_work:
            return None  # open, for its coordinator
        why = proposal.reason or "the project coordinator couldn't take it"
        if proposal.state is Settled.FILED and proposal.task_id is not None:
            return FiledAtOnce(proposal.task_id, why)
        return FiledAtOnce(None, why)  # it couldn't be filed either: dropped
