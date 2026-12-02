"""The notification service's adapters on other engine services: the live
publisher (bus), the email sender (email and IAM) and the VAPID key store
(secret)."""

from __future__ import annotations

import json
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.notification.NotificationPorts import Counts

# The bus topic of live inbox changes; the routing key is the recipient's
# principal id. Nexus relays each message to the Socket.IO room
# ``user:<principal id>``.
LIVE_TOPIC = "notification"
VAPID_SECRET = "notification/VAPID_PRIVATE_KEY"


def live_message(
    recipient: str, change: str, notification_id: str | None, counts: Counts
) -> bytes:
    """A small message: no title, no body, no link."""
    return json.dumps(
        {
            "recipient": recipient,
            "change": change,
            "id": notification_id,
            "counts": {"open_waits": counts.open_waits, "unread": counts.unread},
        },
        separators=(",", ":"),
    ).encode()


class BusLivePublisher:
    """Publishes inbox changes on the bus (pub/sub, every process that
    subscribes gets them). Never raises: a live update is best effort."""

    def __init__(self, bus: Any) -> None:
        self._bus = bus

    def publish(
        self, recipient: str, change: str, notification_id: str | None, counts: Counts
    ) -> None:
        try:
            self._bus.publish(
                LIVE_TOPIC,
                recipient,
                live_message(recipient, change, notification_id, counts),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"notification: live update not published: {exc}")


class NoLivePublisher:
    def publish(
        self, recipient: str, change: str, notification_id: str | None, counts: Counts
    ) -> None:
        return None


class EngineEmailSender:
    """Mails a principal from the email service's default sender
    (``from_email=""``). The address is the user's in IAM."""

    def __init__(self, email: Any, iam: Any) -> None:
        self._email, self._iam = email, iam

    def _principal(self, recipient: str) -> Any:
        """The stored user an inbox belongs to. The recipient is the id calls name the
        user by (``call_subject``): its principal id, or, for a user of the old Nexus
        login not yet linked, its Nexus id, which only ``resolve_user`` knows."""
        resolve = getattr(self._iam, "resolve_user", None)
        if callable(resolve):
            found = resolve(recipient)
            if found is not None:
                return found
        return self._iam.get_principal(recipient)

    def send(self, recipient: str, subject: str, text: str) -> bool:
        try:
            principal = self._principal(recipient)
        except Exception as exc:  # noqa: BLE001 - a missing user has no address
            logger.warning(f"notification: no user {recipient!r} to mail: {exc}")
            return False
        address = getattr(principal, "email", None)
        if getattr(principal, "kind", "user") != "user" or not address:
            return False
        self._email.send(
            to_email=address, subject=subject, text_body=text, from_email=""
        )
        return True


class SecretVapidKeyStore:
    """The VAPID private key in the secret service, as
    ``notification/VAPID_PRIVATE_KEY``. The value is never logged."""

    def __init__(self, secret: Any) -> None:
        self._secret = secret

    def get(self) -> str | None:
        value = self._secret.get(VAPID_SECRET, None)
        return value or None

    def set(self, private_key: str) -> None:
        self._secret.set(VAPID_SECRET, private_key)


class MemoryVapidKeyStore:
    def __init__(self, private_key: str | None = None) -> None:
        self.private_key = private_key

    def get(self) -> str | None:
        return self.private_key

    def set(self, private_key: str) -> None:
        self.private_key = private_key
