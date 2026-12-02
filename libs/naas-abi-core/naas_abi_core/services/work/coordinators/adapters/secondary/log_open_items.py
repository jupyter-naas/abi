from collections.abc import Callable, Mapping

from naas_abi_core.services.work.coordinators.domain.conversations import unanswered
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    LogTally,
)
from naas_abi_core.services.work.coordinators.ports import ConversationLog
from naas_abi_core.services.work.coordinators.proposal_ports import ProposalStore


def _none() -> Mapping[CoordinatorKey, int]:
    return {}


class LogOpenItems:
    """What a coordinator still has to do: the messages said to it since its last reply, from its log, its
    open proposals, when `proposals` are given, and the waits it holds, as `held` counts them in memory. A
    thread's: my messages since its last reply, and the waits it holds, as `held_threads` counts them."""

    def __init__(
        self,
        entries: ConversationLog,
        proposals: ProposalStore | None = None,
        held: Callable[[], Mapping[CoordinatorKey, int]] = _none,
        held_threads: Callable[[], Mapping[int, int]] = dict,
    ) -> None:
        self._entries = entries
        self._proposals = proposals
        self._held = held
        self._held_threads = held_threads

    async def count(self, key: CoordinatorKey) -> int:
        opened = (
            (await self._proposals.open_counts([key]))[key]
            if self._proposals is not None
            else 0
        )
        return await unanswered(self._entries, key) + opened + self._held().get(key, 0)

    async def count_thread(self, key: CoordinatorKey, thread: int) -> int:
        """My messages in the thread since its agent's last reply, and the waits it holds."""
        return await unanswered(self._entries, key, thread) + self._held_threads().get(
            thread, 0
        )

    async def count_all(
        self,
        keys: list[CoordinatorKey],
        proposals: Mapping[CoordinatorKey, int] | None = None,
        tallies: dict[CoordinatorKey, LogTally] | None = None,
    ) -> dict[CoordinatorKey, int]:
        if self._proposals is None:
            opened: Mapping[CoordinatorKey, int] = {}
        else:
            opened = (
                proposals
                if proposals is not None
                else await self._proposals.open_counts(keys)
            )
        if tallies is None:
            tallies = await self._entries.tallies(keys)
        held = self._held()
        return {
            key: tallies[key].unanswered + opened.get(key, 0) + held.get(key, 0)
            for key in keys
        }
