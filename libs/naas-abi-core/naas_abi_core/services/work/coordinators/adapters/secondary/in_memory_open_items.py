from collections.abc import Mapping

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    LogTally,
)


class InMemoryOpenItems:
    """`counts`: how many open items each coordinator has; `threads`: each thread's, by id. None by default."""

    def __init__(
        self,
        counts: dict[CoordinatorKey, int] | None = None,
        threads: dict[int, int] | None = None,
    ) -> None:
        self.counts = dict(counts or {})
        self.threads = dict(threads or {})

    async def count(self, key: CoordinatorKey) -> int:
        return self.counts.get(key, 0)

    async def count_thread(self, key: CoordinatorKey, thread: int) -> int:
        return self.threads.get(thread, 0)

    async def count_all(
        self,
        keys: list[CoordinatorKey],
        proposals: Mapping[CoordinatorKey, int] | None = None,
        tallies: dict[CoordinatorKey, LogTally] | None = None,
    ) -> dict[CoordinatorKey, int]:
        return {key: self.counts.get(key, 0) for key in keys}
