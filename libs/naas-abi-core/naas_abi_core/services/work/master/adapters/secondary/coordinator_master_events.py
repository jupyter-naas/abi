"""Coordinators' Masters' lives told to their coordinators: each event is logged, then reaches the coordinators domain
(`Masters.told`), which writes it in the coordinator's chat and wakes it with an ending."""

import logging
from typing import Protocol

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey, Kind
from naas_abi_core.services.work.master.domain.models import MasterEvent

log = logging.getLogger(__name__)


class Told(Protocol):
    """The coordinators domain's side (`Masters.told`)."""

    async def told(
        self, key: CoordinatorKey, request_id: int | None, life: str, detail: str | None
    ) -> None: ...


class CoordinatorMasterEvents:
    def __init__(self, masters: Told) -> None:
        self._masters = masters

    async def told(self, event: MasterEvent) -> None:
        request = (
            f" (request {event.request_id})" if event.request_id is not None else ""
        )
        detail = f": {event.detail}" if event.detail else ""
        log.info(
            "the Master of %s%s is %s%s", event.label, request, event.life.value, detail
        )
        try:
            key = CoordinatorKey(
                Kind(event.key.kind.value), event.key.id, event.key.person
            )
            await self._masters.told(
                key, event.request_id, event.life.value, event.detail
            )
        except Exception:
            log.exception(
                "the coordinator of %s wasn't told its Master is %s",
                event.label,
                event.life.value,
            )
