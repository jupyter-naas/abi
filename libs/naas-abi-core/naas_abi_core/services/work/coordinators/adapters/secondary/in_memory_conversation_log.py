from dataclasses import fields

from naas_abi_core.services.work.coordinators.domain.models import (
    ChatKey,
    CoordinatorKey,
    EntryKind,
    LogEntry,
    LogTally,
    NewEntry,
)


class InMemoryConversationLog:
    def __init__(self) -> None:
        self.entries: list[LogEntry] = []
        self.reads: dict[ChatKey, int] = {}
        self._next = 1

    async def add(self, entry: NewEntry) -> LogEntry:
        kept = LogEntry(
            self._next, **{f.name: getattr(entry, f.name) for f in fields(entry)}
        )
        self._next += 1
        self.entries.append(kept)
        return kept

    def _of(self, key: CoordinatorKey, thread: int | None = None) -> list[LogEntry]:
        return [e for e in self.entries if e.key == key and e.thread_id == thread]

    async def page(
        self,
        key: CoordinatorKey,
        before: int | None,
        limit: int,
        thread: int | None = None,
    ) -> list[LogEntry]:
        older = [e for e in self._of(key, thread) if before is None or e.id < before]
        return older[-limit:] if limit > 0 else []

    async def after(
        self, key: CoordinatorKey, after: int, limit: int, thread: int | None = None
    ) -> list[LogEntry]:
        return [e for e in self._of(key, thread) if e.id > after][:limit]

    async def count(
        self,
        key: CoordinatorKey,
        after: int,
        kinds: frozenset[EntryKind],
        thread: int | None = None,
    ) -> int:
        return sum(1 for e in self._of(key, thread) if e.id > after and e.kind in kinds)

    async def addressed(
        self, key: CoordinatorKey, after: int, thread: int | None = None
    ) -> int:
        return sum(1 for e in self._of(key, thread) if e.id > after and e.addressed)

    async def last(
        self, key: CoordinatorKey, kind: EntryKind, thread: int | None = None
    ) -> int:
        return max((e.id for e in self._of(key, thread) if e.kind is kind), default=0)

    async def read_up_to(self, key: CoordinatorKey, thread: int | None = None) -> int:
        return self.reads.get(ChatKey(key, thread), 0)

    async def tallies(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, LogTally]:
        return {key: await self._tally(key, None) for key in keys}

    async def thread_tallies(
        self, threads: list[tuple[CoordinatorKey, int]]
    ) -> dict[int, LogTally]:
        return {thread: await self._tally(key, thread) for key, thread in threads}

    async def _tally(self, key: CoordinatorKey, thread: int | None) -> LogTally:
        read = await self.read_up_to(key, thread)
        return LogTally(
            sum(1 for e in self._of(key, thread) if e.id > read and e.unread),
            await self.count(key, read, frozenset({EntryKind.ESCALATION}), thread),
            await self.addressed(
                key, await self.last(key, EntryKind.REPLY, thread), thread
            ),
        )

    async def mark_read(
        self, key: CoordinatorKey, entry_id: int, thread: int | None = None
    ) -> None:
        chat = ChatKey(key, thread)
        self.reads[chat] = max(self.reads.get(chat, 0), entry_id)
