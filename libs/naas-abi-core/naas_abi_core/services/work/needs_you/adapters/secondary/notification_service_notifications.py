"""The "Needs you" items on ABI's notification service (`services/notification/AGENTS.md`, "The producer contract"):
category `needs_you`, the item's key (`work/...`), its recipients, fixed text, its link and its container, called as
the engine (`as_service_account("engine")`), in a worker thread, awaited. The recipient may close an item
(`closable_by_recipient`): that answers nothing, and the request stays open where it is.

Never raises: a failure is a warning with the key alone, never the text, and the sync tries it again. Without the
service (`resolve()` gives None), a `notify` sends nothing and fails, so the next sync sends it once the service is
there; a `close` succeeds (nothing was sent). With the feature not offered (`notify` keeps nothing), the call
succeeds."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.notification.NotificationPorts import (
    MAX_BODY,
    MAX_TITLE,
    NEEDS_YOU,
    INotificationDomain,
)
from naas_abi_core.services.work.needs_you.domain.models import Item

log = logging.getLogger(__name__)

ENGINE = "engine"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class NotificationServiceNotifications:
    def __init__(self, resolve: Callable[[], INotificationDomain | None]) -> None:
        """`resolve`: the engine's notification service, read at each call (None: none)."""
        self._resolve = resolve

    async def notify(self, item: Item) -> bool:
        notification = self._resolve()
        if notification is None:
            return False  # not sent: the next sync sends it, once the service is there

        def send() -> None:
            with as_service_account(ENGINE):
                notification.notify(
                    list(item.recipients),
                    NEEDS_YOU,
                    item.key,
                    _clip(" ".join(item.title.split()), MAX_TITLE),
                    _clip(item.body, MAX_BODY),
                    item.link,
                    container=item.container,
                    closable_by_recipient=True,
                )

        try:
            await asyncio.to_thread(send)
        except Exception as exc:  # noqa: BLE001 - tried again at the next sync
            log.warning(
                "work: item %s did not reach the inbox (%s)",
                item.key,
                type(exc).__name__,
            )
            return False
        return True

    async def close(self, key: str) -> bool:
        notification = self._resolve()
        if notification is None:
            return True

        def close() -> None:
            with as_service_account(ENGINE):
                notification.close(key)

        try:
            await asyncio.to_thread(close)
        except Exception as exc:  # noqa: BLE001 - tried again at the next sync
            log.warning(
                "work: item %s did not close in the inbox (%s)", key, type(exc).__name__
            )
            return False
        return True
