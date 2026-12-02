"""Nexus and the core ``notification`` service: the gate, the service, the live relay.

* **The gate.** The service keeps nothing and sends nothing while the platform does not
  offer the feature ``notifications`` ("Platform access", ``services/iam/platform_offer``).
  Nexus gives the service a gate that reads that offer (``PlatformOfferGate``), and the web
  app's base URL for the links in its email, at start (``configure``).
* **The service.** The routes call the engine's ``notification`` service (the owner on the
  serving engine, a NATS facade on a client one) as ``api`` for the signed-in user, so the
  user's own rights apply (``call``).
* **Live.** The service publishes each change of an inbox on the bus (pub/sub, topic
  ``notification``, routing key the recipient's principal id). Each API process relays
  them to the Socket.IO room ``user:<principal id>`` (``start_live_relay``). Only the
  expected fields go through, and only to the room of the message's recipient: the web
  reads the item again through the routes, never text from the bus.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

FEATURE = "notifications"
# The bus topic of the core service's live messages (``NotificationEngineAdapters.LIVE_TOPIC``).
LIVE_TOPIC = "notification"
# The Socket.IO event the web listens to.
LIVE_EVENT = "notification"
CHANGES = frozenset({"created", "updated", "read", "closed"})
# A principal id: no space, no wildcard, not empty, not long.
_PRINCIPAL = re.compile(r"^[A-Za-z0-9_.:@\-]{1,200}$")
_ITEM_ID = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")

_T = TypeVar("_T")

_relay_installed = False


def offered() -> bool:
    """Whether the platform offers notifications: "Platform access" names the feature
    (or, while there is none, the deployment's ``enabled_features``)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import feature_exists

    return feature_exists(FEATURE)


class PlatformOfferGate:
    """The core service's gate (``INotificationGate``): open while the platform offers
    the feature. Read from any thread; the offer is kept a few seconds by the process."""

    def enabled(self) -> bool:
        return offered()


def require_offered() -> None:
    """A route dependency: 404 while the platform does not offer notifications, as if
    the route did not exist."""
    if not offered():
        raise HTTPException(status_code=404, detail="Not Found")


def notification_service(request: Request) -> Any:
    """The engine's ``notification`` service (``app.state.notification`` in tests)."""
    found = getattr(request.app.state, "notification", None)
    if found is not None:
        return found
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if services.notification_available():
            return services.notification
    except Exception:  # noqa: BLE001 - no engine: the routes answer 503
        logger.debug("No notification service", exc_info=True)
    raise HTTPException(status_code=503, detail="Notifications are not available")


async def call(user_id: str, operation: Callable[[], _T]) -> _T:
    """Run ``operation`` (a call of the service) off the loop, as ``api`` on behalf of
    ``user_id``: the service's inbox is always this user's own."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
    from naas_abi_core.engine.call_context import use_call_context

    context = AUTHZ.context(user_id)

    def run() -> _T:
        with use_call_context(context):
            return operation()

    return await run_in_threadpool(run)


# The longest push endpoint a device can have (``DeviceBody.endpoint``).
MAX_ENDPOINT = 2000


async def release_device_at_sign_out(request: Any, user_id: str, endpoint: object) -> bool:
    """At sign-out: the service forgets the device of ``user_id`` whose push endpoint is
    ``endpoint`` (the browser that signs out), so that browser gets no more of this
    person's pushes. It runs in the logout request, so the browser does not wait for it
    before it ends the session. Another person's device with the same endpoint stays.
    Never raises: True when a device was removed."""
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > MAX_ENDPOINT:
        return False
    try:
        if not offered():
            return False
        service = notification_service(request)
        from naas_abi_core.engine.call_context import call_subject
        from naas_abi_core.services.notification.NotificationPorts import device_id

        def remove() -> bool:
            subject = call_subject()
            if subject is None:
                return False
            service.remove_device(device_id(subject, endpoint))
            return True

        return await call(user_id, remove)
    except Exception as exc:  # noqa: BLE001 - no device, or no service: the sign-out goes on
        logger.info(f"[notifications] no push device removed at sign-out: {exc}")
        return False


def configure(engine: Any, base_url: str) -> bool:
    """Give the engine's own service its gate and the web app's base URL (Nexus's
    ``frontend_url``); False when this engine has none (a client engine)."""
    configure_notifications = getattr(engine, "configure_notifications", None)
    if configure_notifications is None:
        return False
    return bool(configure_notifications(gate=PlatformOfferGate(), base_url=base_url))


# -- live -------------------------------------------------------------------------------------


def user_room(principal_id: str) -> str:
    """The Socket.IO room of one person's sockets."""
    return f"user:{principal_id}"


def relayed(payload: bytes) -> tuple[str, dict[str, Any]] | None:
    """The recipient and what the web gets of one bus message, or None for a message
    that is not of the expected form: ``recipient``, ``change`` (created, updated, read,
    closed), ``id`` and ``counts`` (``open_waits``, ``unread``). Other fields are dropped."""
    try:
        message = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not isinstance(message, dict):
        return None
    recipient, change = message.get("recipient"), message.get("change")
    item_id, counts = message.get("id"), message.get("counts")
    if not isinstance(recipient, str) or not _PRINCIPAL.match(recipient):
        return None
    if change not in CHANGES:
        return None
    if item_id is not None and (not isinstance(item_id, str) or not _ITEM_ID.match(item_id)):
        return None
    if not isinstance(counts, dict):
        return None
    numbers = {}
    for name in ("open_waits", "unread"):
        value = counts.get(name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        numbers[name] = value
    return recipient, {"change": change, "id": item_id, "counts": numbers}


def relay_message(loop: asyncio.AbstractEventLoop, payload: bytes, emit: Any = None) -> bool:
    """Emit one bus message to its recipient's room, from the bus's thread; whether it
    was of the expected form."""
    found = relayed(payload)
    if found is None:
        logger.warning("[notifications] a live message of an unexpected form was dropped")
        return False
    recipient, data = found
    if emit is None:
        from naas_abi.apps.nexus.apps.api.app.services.websocket.runtime import sio

        emit = sio.emit

    async def _emit() -> None:
        try:
            await emit(LIVE_EVENT, data, room=user_room(recipient))
        except Exception:  # noqa: BLE001 - best effort, as the bus message itself
            logger.exception("[notifications] sio.emit failed")

    if loop.is_closed():
        logger.debug("[notifications] event loop closed; live message dropped")
        return True
    coroutine = _emit()
    try:
        asyncio.run_coroutine_threadsafe(coroutine, loop)
    except RuntimeError:  # closed meanwhile
        coroutine.close()
        logger.debug("[notifications] event loop closed; live message dropped")
    return True


def start_live_relay(bus: Any = None) -> bool:
    """Subscribe this process to the service's live messages and relay them to the user
    rooms. Once per process; False when there is no bus or no running loop."""
    global _relay_installed
    if _relay_installed:
        return True
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("[notifications] no running event loop; live relay disabled")
        return False
    if bus is None:
        try:
            from naas_abi import ABIModule

            services = ABIModule.get_instance().engine.services
            available = getattr(services, "bus_available", None)
            if callable(available) and not available():
                logger.warning("[notifications] no bus; the inbox updates on reload only")
                return False
            bus = services.bus
        except Exception:  # noqa: BLE001 - no engine or no bus: no live updates
            logger.warning("[notifications] no bus; live relay disabled", exc_info=True)
            return False
    bus.subscribe(LIVE_TOPIC, "#", lambda payload: relay_message(loop, payload))
    _relay_installed = True
    logger.info("[notifications] live relay subscribed to the bus")
    return True


__all__ = [
    "FEATURE",
    "LIVE_EVENT",
    "LIVE_TOPIC",
    "PlatformOfferGate",
    "call",
    "configure",
    "notification_service",
    "offered",
    "relay_message",
    "relayed",
    "release_device_at_sign_out",
    "require_offered",
    "start_live_relay",
    "user_room",
]
