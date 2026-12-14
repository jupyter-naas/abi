"""The board's way into proposals: an agent's `task.new` goes to the project coordinator of its session's owner through
this, as `board.ports.TaskProposals`, when that owner owns the task it came from too."""

import logging
from collections.abc import Awaitable, Callable

from naas_abi_core.services.work.board.domain.models import FiledAtOnce, ProposedTask
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    ProposalDraft,
    Settled,
)
from naas_abi_core.services.work.coordinators.domain.proposals import Proposals

log = logging.getLogger(__name__)


class BoardTaskProposals:
    def __init__(
        self,
        proposals: Proposals,
        session_owner: Callable[[str], Awaitable[str | None]] | None = None,
    ) -> None:
        """`session_owner(session_id)`: the person an agent session belongs to (its principal id), None when not known;
        without it, no proposal has a person, and each task is filed as before."""
        self._proposals = proposals
        self._session_owner = session_owner

    async def made_from(self, origin_id: int) -> int:
        return await self._proposals.made_from(origin_id)

    async def propose(self, draft: ProposedTask) -> int | None:
        """A proposal for the project coordinator of the session's owner, when that owner owns the task it came from
        too: the task it would file is theirs, in their coordinator's scope. Else, and when the owner can't be read
        (logged), it has no person: the board files the task as before."""
        person = await self._owner(draft)
        if person is not None and person != draft.origin_owner:
            person = None  # another person's agent on this task: its proposal is in neither person's chain
        kept = await self._proposals.propose(
            ProposalDraft(
                draft.project_id,
                draft.origin_id,
                draft.by,
                draft.title,
                draft.description,
                person,
            )
        )
        return kept.id if kept is not None else None

    async def _owner(self, draft: ProposedTask) -> str | None:
        if self._session_owner is None or draft.session_id is None:
            return None
        try:
            return await self._session_owner(draft.session_id)
        except Exception:
            # The agent's `task.new` mustn't fail for it: the task is filed as before.
            log.warning(
                "the owner of agent session %s can't be read: its proposal from #%s is filed as before",
                draft.session_id,
                draft.origin_id,
                exc_info=True,
            )
            return None

    async def hand_over(self, proposal_id: int) -> FiledAtOnce | None:
        proposal = await self._proposals.hand_over(proposal_id)
        if not proposal.by_work:
            return None  # open, for its coordinator
        why = proposal.reason or "the project coordinator couldn't take it"
        if proposal.state is Settled.FILED and proposal.task_id is not None:
            return FiledAtOnce(proposal.task_id, why)
        return FiledAtOnce(None, why)  # it couldn't be filed either: dropped
