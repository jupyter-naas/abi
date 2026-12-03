"""What woke each coordinator, waiting to be sent to it, in the work service's documents: `coordinator_reasons/
<organisation>:<n>`, numbered by the organisation's counter `coordinator_reasons`, in the coordinator's partition.
`thread` is null for its main session's."""

from __future__ import annotations

from collections import Counter
from typing import Any

from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    KEY,
    NUMBER,
    ORGANISATION,
    THREAD,
    OrganisationDocuments,
    partition_of,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Reason,
    key_of,
    key_text,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Stored,
    WorkStore,
)

REASONS = Collection("coordinator_reasons", None, (ORGANISATION, KEY, THREAD, NUMBER))
COUNTER = "coordinator_reasons"


def _reason(stored: Stored) -> Reason:
    data: dict[str, Any] = stored.data
    return Reason(
        data["number"],
        key_of(data["key"]),
        data["text"],
        data["thread"],
        data["task"],
        data["message"],
    )


class DocumentCoordinatorReasons:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def add(
        self,
        key: CoordinatorKey,
        text: str,
        thread: int | None = None,
        task_id: int | None = None,
        message: bool = False,
    ) -> Reason:
        number = await self._documents.next_number(COUNTER)
        await self._documents.put(
            REASONS,
            self._documents.numbered(number),
            partition_of(key),
            {
                "number": number,
                "key": key_text(key),
                "thread": thread,
                "text": text,
                "task": task_id,
                "message": message,
            },
        )
        return Reason(number, key, text, thread, task_id, message)

    async def pending(
        self, key: CoordinatorKey, thread: int | None = None
    ) -> list[Reason]:
        return [_reason(stored) for stored in await self._of(key, thread)]

    async def counts(self) -> dict[CoordinatorKey, int]:
        main = await self._documents.all(REASONS, ("thread", "eq", None))
        return dict(Counter(key_of(stored.data["key"]) for stored in main))

    async def remove(self, reason_id: int) -> None:
        await self._documents.delete(REASONS, [self._documents.numbered(reason_id)])

    async def clear(self, key: CoordinatorKey, thread: int | None = None) -> None:
        await self._documents.write(
            [
                Delete(REASONS, stored.id, stored.partition)
                for stored in await self._of(key, thread)
            ]
        )

    async def _of(self, key: CoordinatorKey, thread: int | None) -> list[Stored]:
        return await self._documents.all(
            REASONS,
            ("key", "eq", key_text(key)),
            ("thread", "eq", thread),
            order_by=("number", "asc"),
        )
