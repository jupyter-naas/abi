"""The items kept open, in the work service's documents: `needs_you_items/<organisation>:<ref>` (named by its SHA-256
when the ref is not short ASCII, `plain_id`), in the organisation's partition. Their numbers come from the
organisation's counter `needs_you_items`."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    ORGANISATION,
    OrganisationDocuments,
    plain_id,
)
from naas_abi_core.services.work.needs_you.domain.models import Item
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

ITEMS = Collection(
    "needs_you_items",
    "organisation",
    (ORGANISATION, FieldSpec(name="ref", type="string", indexed=True)),
)


def _item(stored: Stored) -> Item:
    data: dict[str, Any] = stored.data
    return Item(
        data["ref"],
        data["key"],
        tuple(data["recipients"]),
        data["title"],
        data["body"],
        data["link"],
        data["container"],
        data["notified"],
    )


class DocumentNeedsYouStore:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def all(self) -> list[Item]:
        items = [_item(stored) for stored in await self._documents.all(ITEMS)]
        return sorted(items, key=lambda item: item.ref)

    async def save(self, item: Item) -> None:
        await self._documents.put(
            ITEMS,
            self._id(item.ref),
            Partition.organisation(self._documents.organisation),
            {
                "ref": item.ref,
                "key": item.key,
                "recipients": list(item.recipients),
                "title": item.title,
                "body": item.body,
                "link": item.link,
                "container": item.container,
                "notified": item.notified,
            },
        )

    async def remove(self, ref: str) -> None:
        await self._documents.delete(ITEMS, [self._id(ref)])

    async def next_number(self) -> int:
        return await self._documents.next_number(ITEMS.name)

    def _id(self, ref: str) -> str:
        return plain_id(f"{self._documents.organisation}:{ref}")
