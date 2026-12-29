"""Each coordinator's conversation log, and how far the owner read it, in the work service's documents.

- `coordinator_log/<organisation>:<n>`: one entry, numbered by the organisation's counter `coordinator_log`, in its
  coordinator's partition. `thread` is null for the main chat. `by_you` and `addressed` are copied out of the entry, so
  a count reads them alone; how a proposal, a request, a Master or a thread fared is kept as JSON.
- `coordinator_log_reads/<chat>`: the owner's read mark of one chat (`project:3`, `project:3:thread:7`), in its
  coordinator's partition, moved only up, by CAS.
"""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec, Predicate, Value
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    KEY,
    NUMBER,
    ORGANISATION,
    THREAD,
    OrganisationDocuments,
    chat_id,
    chunks,
    partition_of,
    person_of,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    UNREAD_KINDS,
    CoordinatorKey,
    EntryKind,
    LogEntry,
    LogTally,
    LostSession,
    MasterNews,
    NewEntry,
    ProposalOutcome,
    RequestOutcome,
    ThreadEvent,
    ThreadEventKind,
    key_text,
)
from naas_abi_core.services.work.store.documents import Collection, Stored, WorkStore

ENTRIES = Collection(
    "coordinator_log",
    None,
    (
        ORGANISATION,
        KEY,
        THREAD,
        NUMBER,
        FieldSpec(name="kind", type="string", indexed=True),
        FieldSpec(name="by_you", type="bool", indexed=True),
        FieldSpec(name="addressed", type="bool", indexed=True),
    ),
    person=person_of,
)
READS = Collection(
    "coordinator_log_reads",
    None,
    (ORGANISATION, KEY, THREAD, FieldSpec(name="entry", type="int")),
    person=person_of,
)
COUNTER = "coordinator_log"
ESCALATIONS = frozenset({EntryKind.ESCALATION})


def _values(kinds: frozenset[EntryKind]) -> list[Value]:
    return [kind.value for kind in sorted(kinds)]


def _settled_data(settled: ProposalOutcome | None) -> Value:
    if settled is None:
        return None
    return {
        "proposal_id": settled.proposal_id,
        "how": settled.how,
        "by_work": settled.by_work,
        "rest": settled.rest,
    }


def _request_data(request: RequestOutcome | None) -> Value:
    if request is None:
        return None
    return {
        "request_id": request.request_id,
        "steps": list(request.steps),
        "state": request.state,
        "ran": request.ran,
        "detail": request.detail,
        "by_you": request.by_you,
        "kind": request.kind,
    }


def _master_data(master: MasterNews | None) -> Value:
    if master is None:
        return None
    return {
        "request_id": master.request_id,
        "life": master.life,
        "detail": master.detail,
        "by_you": master.by_you,
    }


def _event_data(event: ThreadEvent | None) -> Value:
    if event is None:
        return None
    return {
        "thread_id": event.thread_id,
        "event": event.event.value,
        "title": event.title,
        "by": event.by,
        "summary": event.summary,
        "by_you": event.by_you,
    }


def _lost_data(lost: LostSession | None) -> Value:
    if lost is None:
        return None
    return {"session_id": lost.session_id, "replaced": lost.replaced}


def _entry(stored: Stored, key: CoordinatorKey) -> LogEntry:
    data: dict[str, Any] = stored.data
    settled, request, master, event = (
        data["settled"],
        data["request"],
        data["master"],
        data["event"],
    )
    lost = data.get("lost")  # absent in an entry stored before lost sessions
    return LogEntry(
        data["number"],
        key,
        EntryKind(data["kind"]),
        data["text"],
        utc(data["at"]),  # type: ignore[arg-type]
        author=data["author"],
        recipient=data["recipient"],
        task_id=data["task"],
        settled=None
        if settled is None
        else ProposalOutcome(
            settled["proposal_id"], settled["how"], settled["by_work"], settled["rest"]
        ),
        request=None
        if request is None
        else RequestOutcome(
            request["request_id"],
            tuple(request["steps"]),
            request["state"],
            request["ran"],
            request["detail"],
            request["by_you"],
            request["kind"],
        ),
        master=None
        if master is None
        else MasterNews(
            master["request_id"], master["life"], master["detail"], master["by_you"]
        ),
        thread_id=data["thread"],
        thread=None
        if event is None
        else ThreadEvent(
            event["thread_id"],
            ThreadEventKind(event["event"]),
            event["title"],
            event["by"],
            event["summary"],
            event["by_you"],
        ),
        lost=None
        if lost is None
        else LostSession(lost["session_id"], lost["replaced"]),
    )


class DocumentConversationLog:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def add(self, entry: NewEntry) -> LogEntry:
        number = await self._documents.next_number(COUNTER)
        await self._documents.put(
            ENTRIES,
            self._documents.numbered(number),
            partition_of(entry.key),
            {
                "number": number,
                "key": key_text(entry.key),
                "thread": entry.thread_id,
                "kind": entry.kind.value,
                "by_you": entry.by_you,
                "addressed": entry.addressed,
                "text": entry.text,
                "at": entry.at,
                "author": entry.author,
                "recipient": entry.recipient,
                "task": entry.task_id,
                "settled": _settled_data(entry.settled),
                "request": _request_data(entry.request),
                "master": _master_data(entry.master),
                "event": _event_data(entry.thread),
                "lost": _lost_data(entry.lost),
            },
        )
        return LogEntry(
            number,
            entry.key,
            entry.kind,
            entry.text,
            utc(entry.at),  # type: ignore[arg-type]
            entry.author,
            entry.recipient,
            entry.task_id,
            entry.settled,
            entry.request,
            entry.master,
            entry.thread_id,
            entry.thread,
            entry.lost,
        )

    async def page(
        self,
        key: CoordinatorKey,
        before: int | None,
        limit: int,
        thread: int | None = None,
    ) -> list[LogEntry]:
        below = () if before is None else (("number", "lt", before),)
        newest = await self._documents.first(
            ENTRIES,
            *self._chat(key, thread),
            *below,
            order_by=("number", "desc"),
            limit=limit,
        )
        return [_entry(stored, key) for stored in reversed(newest)]

    async def after(
        self, key: CoordinatorKey, after: int, limit: int, thread: int | None = None
    ) -> list[LogEntry]:
        oldest = await self._documents.first(
            ENTRIES,
            *self._chat(key, thread),
            ("number", "gt", after),
            order_by=("number", "asc"),
            limit=limit,
        )
        return [_entry(stored, key) for stored in oldest]

    async def count(
        self,
        key: CoordinatorKey,
        after: int,
        kinds: frozenset[EntryKind],
        thread: int | None = None,
    ) -> int:
        if not kinds:
            return 0
        return await self._documents.count(
            ENTRIES,
            *self._chat(key, thread),
            ("number", "gt", after),
            ("kind", "in", _values(kinds)),
        )

    async def addressed(
        self, key: CoordinatorKey, after: int, thread: int | None = None
    ) -> int:
        return await self._documents.count(
            ENTRIES,
            *self._chat(key, thread),
            ("number", "gt", after),
            ("addressed", "eq", True),
        )

    async def last(
        self, key: CoordinatorKey, kind: EntryKind, thread: int | None = None
    ) -> int:
        latest = await self._documents.first(
            ENTRIES,
            *self._chat(key, thread),
            ("kind", "eq", kind.value),
            order_by=("number", "desc"),
            limit=1,
        )
        return int(latest[0].data["number"]) if latest else 0

    async def read_up_to(self, key: CoordinatorKey, thread: int | None = None) -> int:
        stored = await self._documents.get(READS, chat_id(key, thread))
        return int(stored.data["entry"]) if stored is not None else 0

    async def thread_tallies(
        self, threads: list[tuple[CoordinatorKey, int]]
    ) -> dict[int, LogTally]:
        reads = await self._reads([key for key, _ in threads])
        return {
            thread: await self._tally(key, thread, reads.get(chat_id(key, thread), 0))
            for key, thread in threads
        }

    async def tallies(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, LogTally]:
        reads = await self._reads(keys, ("thread", "eq", None))
        return {
            key: await self._tally(key, None, reads.get(chat_id(key), 0))
            for key in keys
        }

    async def mark_read(
        self, key: CoordinatorKey, entry_id: int, thread: int | None = None
    ) -> None:
        def moved(stored: Stored | None) -> dict[str, Value] | None:
            if stored is not None and int(stored.data["entry"]) >= entry_id:
                return None
            return {"key": key_text(key), "thread": thread, "entry": entry_id}

        await self._documents.change(
            READS, chat_id(key, thread), partition_of(key), moved
        )

    def _chat(self, key: CoordinatorKey, thread: int | None) -> tuple[Predicate, ...]:
        return (("key", "eq", key_text(key)), ("thread", "eq", thread))

    async def _reads(
        self, keys: list[CoordinatorKey], *predicates: Predicate
    ) -> dict[str, int]:
        """The read marks of these coordinators' chats, by chat id: one read per 500 coordinators."""
        reads: dict[str, int] = {}
        for part in chunks(sorted({key_text(key) for key in keys})):
            for stored in await self._documents.all(
                READS, ("key", "in", list(part)), *predicates
            ):
                reads[stored.id] = int(stored.data["entry"])
        return reads

    async def _tally(
        self, key: CoordinatorKey, thread: int | None, read: int
    ) -> LogTally:
        chat = self._chat(key, thread)
        unread = await self._documents.count(
            ENTRIES,
            *chat,
            ("number", "gt", read),
            ("kind", "in", _values(UNREAD_KINDS)),
            ("by_you", "eq", False),
        )
        escalations = await self.count(key, read, ESCALATIONS, thread)
        unanswered = await self.addressed(
            key, await self.last(key, EntryKind.REPLY, thread), thread
        )
        return LogTally(unread, escalations, unanswered)
