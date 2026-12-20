import logging
from typing import Any

import pytest

from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.services.notification.NotificationPorts import MAX_TITLE, NEEDS_YOU
from naas_abi_core.services.work.needs_you.adapters.contracts.needs_you_store_contract import (
    item,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.notification_service_notifications import (
    NotificationServiceNotifications,
)

pytestmark = pytest.mark.anyio


class Recording:
    def __init__(self, fails: bool = False) -> None:
        self.calls: list[tuple[str, Any, str | None]] = []
        self.fails = fails

    def notify(
        self, recipients, category, key, title, body, link, **values
    ) -> list[str]:
        self.calls.append(
            (
                "notify",
                (recipients, category, key, title, body, link, values),
                call_subject(),
            )
        )
        if self.fails:
            raise RuntimeError(f"down while sending {title}")
        return ["id"]

    def close(self, key: str) -> int:
        self.calls.append(("close", key, call_subject()))
        if self.fails:
            raise RuntimeError("down")
        return 1


async def test_an_item_is_sent_and_closed_as_the_engine():
    service = Recording()
    notifications = NotificationServiceNotifications(lambda: service)
    sent = item(title="Request 7\non task 44 " + "x" * 300)

    assert await notifications.notify(sent)
    assert await notifications.close(sent.key)

    [(_, (recipients, category, key, title, body, link, values), who), closed] = (
        service.calls
    )
    assert (recipients, category, key, link) == (
        list(sent.recipients),
        NEEDS_YOU,
        sent.key,
        sent.link,
    )
    assert len(title) <= MAX_TITLE and "\n" not in title
    assert body == sent.body
    assert values == {"container": sent.container, "closable_by_recipient": True}
    assert who == "engine" and closed == ("close", sent.key, "engine")


async def test_a_failure_is_a_warning_with_the_key_alone(caplog):
    notifications = NotificationServiceNotifications(lambda: Recording(fails=True))
    sent = item(title="Secret title")

    with caplog.at_level(logging.WARNING):
        assert not await notifications.notify(sent)
        assert not await notifications.close(sent.key)

    assert all(sent.key in r.getMessage() for r in caplog.records)
    assert len(caplog.records) == 2
    assert "Secret title" not in caplog.text


async def test_without_the_service_an_item_is_not_sent_and_is_sent_once_it_is_there():
    service: list[Recording] = []
    notifications = NotificationServiceNotifications(
        lambda: service[0] if service else None
    )

    assert not await notifications.notify(item())  # kept unsent: the next sync sends it
    assert await notifications.close("work/o1/request/7")  # nothing was sent
    service.append(Recording())
    assert await notifications.notify(item())
    assert [call[0] for call in service[0].calls] == ["notify"]
