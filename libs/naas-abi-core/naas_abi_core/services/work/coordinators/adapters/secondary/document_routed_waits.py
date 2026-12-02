"""The waits put on coordinators, in the work service's documents: `coordinator_routed_waits/<organisation>:<wait>`,
in the partition of the wait's project (the platform's when it has none). A wait id that isn't short ASCII without `/`
is named by its SHA-256 (`plain_id`); the field `wait_id` keeps it as it is."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    ORGANISATION,
    OrganisationDocuments,
    plain_id,
    project_partition,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    RoutedWait,
    key_of,
    key_text,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Stored,
    WorkStore,
)

ROUTED = Collection(
    "coordinator_routed_waits",
    None,
    (
        ORGANISATION,
        FieldSpec(name="wait_id", type="string", indexed=True),
        FieldSpec(name="holder", type="string", indexed=True),
    ),
)


def _routed(stored: Stored) -> RoutedWait:
    data: dict[str, Any] = stored.data
    return RoutedWait(
        data["wait_id"],
        data["task"],
        data["kind"],
        key_of(data["holder"]),
        utc(data["began"]),  # type: ignore[arg-type]
        utc(data["at"]),  # type: ignore[arg-type]
        on_you=data["on_you"],
        timed_out=data["timed_out"],
        escalated_by=data["escalated_by"],
        why=data["why"],
        handed=data["handed"],
        thread=data["thread"],
        project_id=data["project_id"],
    )


class DocumentRoutedWaits:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def all(self) -> list[RoutedWait]:
        routed = [_routed(stored) for stored in await self._documents.all(ROUTED)]
        return sorted(routed, key=lambda r: r.wait_id)

    async def save(self, routed: RoutedWait) -> None:
        await self._documents.put(
            ROUTED,
            self._id(routed.wait_id),
            project_partition(routed.project_id),
            {
                "wait_id": routed.wait_id,
                "task": routed.task_id,
                "kind": routed.kind,
                "holder": key_text(routed.holder),
                "began": routed.began,
                "at": routed.at,
                "on_you": routed.on_you,
                "timed_out": routed.timed_out,
                "escalated_by": routed.escalated_by,
                "why": routed.why,
                "handed": routed.handed,
                "thread": routed.thread,
                "project_id": routed.project_id,
            },
        )

    async def remove(self, wait_ids: list[str]) -> None:
        await self._documents.write(
            [Delete(ROUTED, self._id(wait_id)) for wait_id in wait_ids]
        )

    def _id(self, wait_id: str) -> str:
        return plain_id(f"{self._documents.organisation}:{wait_id}")
