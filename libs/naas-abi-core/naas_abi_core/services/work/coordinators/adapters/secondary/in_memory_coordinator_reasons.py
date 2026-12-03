from collections import Counter

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Reason,
)


class InMemoryCoordinatorReasons:
    def __init__(self) -> None:
        self._reasons: dict[int, Reason] = {}
        self._next = 1

    async def add(
        self,
        key: CoordinatorKey,
        text: str,
        thread: int | None = None,
        task_id: int | None = None,
        message: bool = False,
    ) -> Reason:
        reason = Reason(self._next, key, text, thread, task_id, message)
        self._reasons[reason.id] = reason
        self._next += 1
        return reason

    async def pending(
        self, key: CoordinatorKey, thread: int | None = None
    ) -> list[Reason]:
        return [
            r for r in self._reasons.values() if r.key == key and r.thread_id == thread
        ]

    async def counts(self) -> dict[CoordinatorKey, int]:
        return dict(
            Counter(r.key for r in self._reasons.values() if r.thread_id is None)
        )

    async def remove(self, reason_id: int) -> None:
        self._reasons.pop(reason_id, None)

    async def clear(self, key: CoordinatorKey, thread: int | None = None) -> None:
        for reason in await self.pending(key, thread):
            del self._reasons[reason.id]
