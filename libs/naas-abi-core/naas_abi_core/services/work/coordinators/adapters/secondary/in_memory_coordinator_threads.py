from collections import defaultdict
from dataclasses import replace

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    CoordinatorThread,
    NewThread,
    ThreadStatus,
)


class InMemoryCoordinatorThreads:
    def __init__(self) -> None:
        self.threads: dict[int, CoordinatorThread] = {}
        self._next = 1

    async def add(self, thread: NewThread) -> CoordinatorThread:
        kept = CoordinatorThread(
            self._next,
            thread.key,
            thread.title,
            thread.opening,
            thread.opener,
            thread.projects,
            thread.tasks,
            ThreadStatus.OPEN,
            thread.at,
            thread.at,
        )
        self.threads[kept.id] = kept
        self._next += 1
        return kept

    async def get(self, thread_id: int) -> CoordinatorThread | None:
        return self.threads.get(thread_id)

    async def of(self, key: CoordinatorKey) -> list[CoordinatorThread]:
        return [t for _, t in sorted(self.threads.items()) if t.key == key]

    async def opened(self) -> list[CoordinatorThread]:
        return [t for _, t in sorted(self.threads.items()) if t.is_open]

    async def unclosed(self) -> list[CoordinatorThread]:
        return [
            t
            for _, t in sorted(self.threads.items())
            if t.status is not ThreadStatus.CLOSED
        ]

    async def listed(self, ended: int) -> list[CoordinatorThread]:
        by_key: dict[CoordinatorKey, list[CoordinatorThread]] = defaultdict(list)
        for thread in self.threads.values():
            if not thread.is_open:
                by_key[thread.key].append(thread)
        kept = {t.id for t in self.threads.values() if t.is_open}
        for threads in by_key.values():
            threads.sort(key=lambda t: (t.ended_at or t.updated_at, t.id), reverse=True)
            kept |= {t.id for t in threads[: max(ended, 0)]}
        return [self.threads[i] for i in sorted(kept)]

    async def save(self, thread: CoordinatorThread) -> None:
        self.threads[thread.id] = replace(thread)
