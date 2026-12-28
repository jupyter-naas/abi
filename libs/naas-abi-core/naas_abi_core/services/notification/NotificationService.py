"""The notification service: an inbox per user, web push and a delayed email.

Wired with IAM (an owner), every operation is authorized against the
``notification`` catalog: producers on ``Notify`` (each recipient's
``inbox/<principal id>``) and ``Close`` (``service/-``), users on their own
inbox. A facade over NATS (``NotificationSecondaryAdapterNATSClient``) checks
nothing: the owner it calls checks, as the request's verified caller.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    as_service_account,
    call_subject,
    current_call_context,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    BusLivePublisher,
    EngineEmailSender,
    NoLivePublisher,
    SecretVapidKeyStore,
)
from naas_abi_core.services.notification.iam_catalog import (
    CATALOG,
    INBOX,
    SERVICE_TYPE,
)
from naas_abi_core.services.notification.NotificationPorts import (
    CATEGORY_IDS,
    DEFAULT_PAGE,
    MAX_BODY,
    MAX_DEVICES,
    MAX_KEY,
    MAX_LABEL,
    MAX_LINK,
    MAX_MARK_IDS,
    MAX_PAGE,
    MAX_RECIPIENTS,
    MAX_TITLE,
    NEEDS_YOU,
    ClosedGate,
    Counts,
    DeviceNotFound,
    ILivePublisher,
    InboxPage,
    INotificationDomain,
    INotificationEmail,
    INotificationGate,
    INotificationStore,
    InvalidNotification,
    IPushSender,
    IVapidKeyStore,
    NotClosable,
    Notification,
    NotificationNotFound,
    NotificationsDisabled,
    Preferences,
    PushDevice,
    PushMessage,
    PushNotConfigured,
    StoreConflict,
    VapidKeys,
    category_spec,
    device_id,
    item_id,
)
from naas_abi_core.services.notification.ontologies.modules.NotificationEventOntology import (
    NotificationPreferencesSet,
    NotificationsClosed,
    NotificationSent,
    NotificationsRead,
    NotificationTestSent,
    NotificationWaitClosed,
    PushDeviceAdded,
    PushDeviceRemoved,
)
from naas_abi_core.services.notification.webpush import (
    DEFAULT_PUSH_HOSTS,
    MAX_PLAINTEXT,
    HttpxPushSender,
    b64url_decode,
    endpoint_host_allowed,
    generate_vapid_keys,
    load_public_key,
    vapid_keys_from,
)
from naas_abi_core.services.ServiceBase import ServiceBase

if TYPE_CHECKING:
    from naas_abi_core.engine.IEngine import IEngine

TEST_LINK = "/account/notifications"
TEST_TITLE = "Test notification"
TEST_BODY = "Notifications work. Close this test when you see it."
SETTINGS_LINE = "Change this in Account › Notifications"
# Push text is short: the lock screen shows it.
PUSH_TITLE = 120
PUSH_BODY = 240
MAX_ATTEMPTS = 8  # compare-and-set retries
MAX_EMAIL_ATTEMPTS = 3
EMAIL_RETRY = timedelta(minutes=5)
EMAIL_BATCH = 100
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LINE_BREAKS = re.compile(r"[\t\r\n\u2028\u2029\x85]+")
# How long a VAPID key read from the secret service is used before it is read
# again: two engines that made a key at the same first start agree after it.
VAPID_REREAD = timedelta(minutes=5)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _text(
    value: object,
    name: str,
    limit: int,
    *,
    required: bool = True,
    one_line: bool = True,
) -> str:
    """``value`` without control characters. A ``one_line`` field (all but a
    body) gets a space for each line break: a title is an email subject."""
    if not isinstance(value, str):
        raise InvalidNotification(f"{name} must be a string")
    if one_line:
        value = _LINE_BREAKS.sub(" ", value)
    value = _CONTROL.sub("", value).strip()
    if required and not value:
        raise InvalidNotification(f"{name} is required")
    if len(value) > limit:
        raise InvalidNotification(f"{name} is longer than {limit} characters")
    return value


def _link(value: object) -> str:
    """A path in the web app: never another site (``//host``, ``https:``)."""
    link = _text(value, "link", MAX_LINK)
    if not link.startswith("/") or link.startswith("//") or "\\" in link:
        raise InvalidNotification("link must be a path in the web app, like /path")
    return link


def _clip(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


class NotificationService(ServiceBase, INotificationDomain):
    """Keeps notifications per user, pushes them to the user's browsers and
    mails the ones still unread after a delay.

    Secondary ports: the store, the push sender, email, the live publisher
    and the gate. ``set_services`` wires the ones not given from the engine
    (the bus, email and IAM, the secret service); the gate stays closed until
    ``configure`` sets one.
    """

    def __init__(
        self,
        store: INotificationStore,
        *,
        push_sender: IPushSender | None = None,
        email: INotificationEmail | None = None,
        publisher: ILivePublisher | None = None,
        gate: INotificationGate | None = None,
        vapid_store: IVapidKeyStore | None = None,
        email_delay: timedelta = timedelta(minutes=15),
        retention: timedelta = timedelta(days=90),
        push_ttl_seconds: int = 24 * 3600,
        push_hosts: tuple[str, ...] = DEFAULT_PUSH_HOSTS,
        base_url: str = "",
        vapid_subject: str | None = None,
        clock: Callable[[], datetime] = _utcnow,
        push_runner: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        super().__init__()
        self._store = store
        self._push_sender = push_sender
        self._email = email
        self._publisher = publisher
        self._gate: INotificationGate = gate or ClosedGate()
        self._vapid_store = vapid_store
        self._wired = {
            "email": email is not None,
            "publisher": publisher is not None,
            "vapid_store": vapid_store is not None,
        }
        self.email_delay = email_delay
        self.retention = retention
        self.push_ttl_seconds = push_ttl_seconds
        self.push_hosts = tuple(push_hosts)
        self.base_url = base_url.rstrip("/")
        self.vapid_subject = vapid_subject
        self._clock = clock
        self._push_runner = push_runner
        self._push_pool: ThreadPoolExecutor | None = None
        self._owns_sender = push_sender is None
        self._push_lock = threading.Lock()
        self._vapid_keys: VapidKeys | None = None
        self._vapid_read_at: datetime | None = None
        self._vapid_lock = threading.Lock()
        self._guard = ServiceGuard.of(CATALOG, self)

    # -- wiring ------------------------------------------------------------------------

    @property
    def adapter(self) -> INotificationStore:
        """The store, as other services name their secondary adapter."""
        return self._store

    def set_services(self, services: IEngine.Services) -> None:
        super().set_services(services)
        if hasattr(self._store, "wire_services"):
            self._store.wire_services(services)  # type: ignore[attr-defined]
        if not self._wired["publisher"] and services.bus_available():
            self._publisher = BusLivePublisher(services.bus)
        if (
            not self._wired["email"]
            and services.email_available()
            and services.iam_available()
        ):
            self._email = EngineEmailSender(services.email, services.iam)
        if not self._wired["vapid_store"] and services.secret_available():
            self._vapid_store = SecretVapidKeyStore(services.secret)

    def configure(
        self,
        *,
        gate: INotificationGate | None = None,
        base_url: str | None = None,
        vapid_subject: str | None = None,
    ) -> None:
        """Set the gate (whether the platform offers notifications) and the
        web app's base URL for links in email. Nexus calls this at start. The
        VAPID key pair is made now if the secret service has none."""
        if gate is not None:
            self._gate = gate
        if base_url is not None:
            self.base_url = base_url.rstrip("/")
        if vapid_subject is not None:
            self.vapid_subject = vapid_subject
        if self._vapid_store is not None:
            try:
                self._vapid()
            except Exception as exc:  # noqa: BLE001 - push stays off, the rest works
                logger.warning(f"notification: no VAPID key: {exc}")

    def enabled(self) -> bool:
        """Whether the gate is open; a failing gate is closed."""
        try:
            return bool(self._gate.enabled())
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"notification: the gate failed, treated as closed: {exc}")
            return False

    def shutdown(self) -> None:
        """Stop the push pool (pushes waiting are dropped) and close what the
        service made, then the store."""
        with self._push_lock:
            pool, self._push_pool = self._push_pool, None
            sender = self._push_sender if self._owns_sender else None
            if self._owns_sender:
                self._push_sender = None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        close = getattr(sender, "close", None)
        if callable(close):
            close()
        self._store.shutdown()

    # -- producers ---------------------------------------------------------------------------

    def notify(
        self,
        recipients: list[str],
        category: str,
        key: str,
        title: str,
        body: str,
        link: str,
        container: str | None = None,
        closable_by_recipient: bool = False,
    ) -> list[str]:
        spec = category_spec(category)
        key = _text(key, "key", MAX_KEY)
        title = _text(title, "title", MAX_TITLE)
        body = _text(body, "body", MAX_BODY, required=False, one_line=False)
        link = _link(link)
        if container is not None:
            container = _text(container, "container", MAX_LINK, required=False) or None
        people = self._recipients(recipients)
        for recipient in people:
            self._guard.require("Notify", INBOX, recipient)
        if not self.enabled():
            return []
        source = self._source()
        kept: list[str] = []
        for recipient in people:
            item = self._notify_one(
                recipient,
                category,
                key,
                title,
                body,
                link,
                container,
                closable_by_recipient=closable_by_recipient and spec.wait,
                source=source,
            )
            if item is not None:
                kept.append(item.id)
        return kept

    def close(self, key: str) -> int:
        key = _text(key, "key", MAX_KEY)
        self._guard.require("Close", SERVICE_TYPE)
        closed = 0
        # A producer closes its own keys only.
        source = self._source()
        for item in self._store.open_with_key(key, source):
            if self._close_item(item) is not None:
                closed += 1
        if closed:
            self._emit(
                NotificationsClosed(
                    user=call_subject(), key=key, producer=source, count=closed
                )
            )
        return closed

    # -- the caller's own inbox ----------------------------------------------------------------

    def list_needs_you(
        self, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> InboxPage:
        me = self._me("List")
        return self._store.list_items(
            me,
            "needs_you",
            newest_first=False,
            limit=_limit(limit),
            cursor=cursor or None,
        )

    def list_recent(
        self, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> InboxPage:
        me = self._me("List")
        return self._store.list_items(
            me, "recent", newest_first=True, limit=_limit(limit), cursor=cursor or None
        )

    def get(self, notification_id: str) -> Notification:
        me = self._me("Get")
        return self._mine(me, notification_id)

    def counts(self) -> Counts:
        return self._store.counts(self._me("List"))

    def mark_read(self, ids: list[str] | None = None, *, all: bool = False) -> int:
        me = self._me("MarkRead")
        if all:
            items: list[Notification] = []
            changed = 0
            for _ in range(1000):  # at most 500 000 items, always ends
                items = [i for i in self._store.unread(me, 500) if i.is_unread]
                if not items:
                    break
                changed += sum(1 for i in items if self._read_item(i, publish=False))
            if changed:
                self._publish(me, "read", None)
                self._emit(NotificationsRead(user=me, count=changed))
            return changed
        wanted = list(dict.fromkeys(ids or []))
        if len(wanted) > MAX_MARK_IDS:
            raise InvalidNotification(f"Mark at most {MAX_MARK_IDS} items at once")
        changed_ids: list[str] = []
        for notification_id in wanted:
            item = self._store.get(notification_id) if notification_id else None
            if item is None or item.recipient != me or not item.is_unread:
                continue  # gone (cleaned up), not the caller's, or read already
            if self._read_item(item, publish=False):
                changed_ids.append(item.id)
        if changed_ids:
            self._publish(me, "read", changed_ids[0] if len(changed_ids) == 1 else None)
            self._emit(NotificationsRead(user=me, count=len(changed_ids)))
        return len(changed_ids)

    def close_wait(self, notification_id: str) -> Notification:
        me = self._me("CloseWait")
        item = self._mine(me, notification_id)
        if not (item.is_wait and item.closable_by_recipient and item.is_open):
            raise NotClosable("Only its producer can close this item, or it is closed")
        closed = self._close_item(item)
        if closed is not None:
            self._emit(_item_event(NotificationWaitClosed, me, closed))
        return closed if closed is not None else self._mine(me, notification_id)

    def get_preferences(self) -> Preferences:
        return self._preferences_of(self._me("GetPreferences"))

    def set_preferences(self, preferences: Preferences) -> Preferences:
        me = self._me("SetPreferences")
        for category in preferences.categories:
            if category not in CATEGORY_IDS:
                category_spec(category)  # raises InvalidNotification
        stored = self._store.get_preferences(me) or Preferences()
        merged = Preferences({**stored.categories, **preferences.categories}).complete()
        self._store.put_preferences(me, merged)
        self._emit(
            NotificationPreferencesSet(
                user=me, categories=",".join(sorted(preferences.categories))
            )
        )
        return merged

    def list_devices(self) -> list[PushDevice]:
        me = self._me("ListDevices")
        return [_without_keys(d) for d in self._store.list_devices(me)]

    def add_device(
        self, endpoint: str, p256dh: str, auth: str, label: str = ""
    ) -> PushDevice:
        me = self._me("AddDevice")
        endpoint = _text(endpoint, "endpoint", MAX_LINK)
        if not endpoint_host_allowed(endpoint, self.push_hosts):
            raise InvalidNotification(
                "endpoint is not a push service this platform sends to"
            )
        try:
            load_public_key(b64url_decode(_text(p256dh, "p256dh", 200)))
            if len(b64url_decode(_text(auth, "auth", 100))) != 16:
                raise ValueError("auth")
        except (ValueError, TypeError):
            raise InvalidNotification(
                "p256dh and auth must be the subscription's keys"
            ) from None
        label = _text(label or "", "label", MAX_LABEL, required=False)
        vapid = self._vapid()
        known = self._store.list_devices(me)
        identifier = device_id(me, endpoint)
        if len(known) >= MAX_DEVICES and all(d.id != identifier for d in known):
            raise InvalidNotification(
                f"At most {MAX_DEVICES} devices; remove one first"
            )
        device = self._store.put_device(
            PushDevice(
                id=identifier,
                recipient=me,
                endpoint=endpoint,
                p256dh=p256dh.strip(),
                auth=auth.strip(),
                label=label,
                added_at=self._clock(),
                application_server_key=vapid.public_key,
            )
        )
        # The device's id: never its endpoint (a capability URL) or its keys.
        self._emit(PushDeviceAdded(user=me, device_id=device.id))
        return _without_keys(device)

    def remove_device(self, device_id: str) -> None:
        me = self._me("RemoveDevice")
        if not device_id or not self._store.remove_device(me, device_id):
            raise DeviceNotFound(f"No device {device_id}")
        self._emit(PushDeviceRemoved(user=me, device_id=device_id))

    def vapid_public_key(self) -> str:
        self._me("GetPreferences")
        return self._vapid().public_key

    def send_test(self) -> Notification:
        me = self._me("SendTest")
        if not self.enabled():
            raise NotificationsDisabled("The platform does not offer notifications")
        item = self._notify_one(
            me,
            NEEDS_YOU,
            f"test:{uuid.uuid4().hex}",
            TEST_TITLE,
            TEST_BODY,
            TEST_LINK,
            None,
            closable_by_recipient=True,
            source="notification",
            sent=NotificationTestSent,
        )
        assert item is not None  # a new key: never closed
        return item

    # -- jobs ---------------------------------------------------------------------------------

    def send_due_emails(self, now: datetime | None = None) -> int:
        """Mail each item whose email is due, while it is unread (and open,
        for a wait) and the recipient's Email switch is on. The send is
        claimed first with a compare-and-set write of ``emailed_at``, so two
        runs never send one email twice. Runs as the engine (a job)."""
        now = now or self._clock()
        if self._email is None or not self.enabled():
            # Off: nothing goes, and ``email_due_at`` stays. When the platform
            # offers the feature again, an item still unread gets its email.
            return 0
        sent = 0
        preferences: dict[str, Preferences] = {}
        for _ in range(50):
            due = self._store.email_due(now, EMAIL_BATCH)
            progressed = False
            for item in due:
                outcome = self._email_one(item, now, preferences)
                progressed = progressed or outcome is not None
                sent += 1 if outcome else 0
            if len(due) < EMAIL_BATCH or not progressed:
                break
        return sent

    def remove_old(self, now: datetime | None = None) -> int:
        """Remove items read or closed and older than the retention period
        (open waits and unread items stay). Runs as the engine (a job)."""
        cutoff = (now or self._clock()) - self.retention
        removed = 0
        for _ in range(200):
            batch = self._store.remove_old(cutoff, 500)
            removed += batch
            if batch < 500:
                break
        return removed

    # -- internals ---------------------------------------------------------------------------

    def _emit(self, event: object) -> None:
        """An audit event; emit never raises, and a service with no event
        service records none."""
        if self.services_wired and self.services.events_available():
            self.services.events.emit(event)

    def _me(self, action: str) -> str:
        me = call_subject()
        if me is None:
            raise ResourceNotFoundError(message="An anonymous call has no inbox")
        self._guard.require(action, INBOX, me)
        return me

    def _mine(self, me: str, notification_id: str) -> Notification:
        item = self._store.get(notification_id) if notification_id else None
        if item is None or item.recipient != me:
            raise NotificationNotFound(f"No notification {notification_id}")
        return item

    @staticmethod
    def _recipients(recipients: list[str]) -> list[str]:
        if isinstance(recipients, str) or not isinstance(recipients, (list, tuple)):
            raise InvalidNotification("recipients must be a list of principal ids")
        people = list(
            dict.fromkeys(r.strip() for r in recipients if isinstance(r, str))
        )
        people = [p for p in people if p]
        if not people:
            raise InvalidNotification("recipients is empty")
        if len(people) > MAX_RECIPIENTS:
            raise InvalidNotification(f"At most {MAX_RECIPIENTS} recipients")
        return people

    @staticmethod
    def _source() -> str:
        principal = current_call_context().principal
        return principal.name or principal.id

    def _preferences_of(self, recipient: str) -> Preferences:
        return (self._store.get_preferences(recipient) or Preferences()).complete()

    def _notify_one(
        self,
        recipient: str,
        category: str,
        key: str,
        title: str,
        body: str,
        link: str,
        container: str | None,
        *,
        closable_by_recipient: bool,
        source: str,
        sent: type[NotificationSent | NotificationTestSent] = NotificationSent,
    ) -> Notification | None:
        """The item made or changed (its ``sent`` event: ids, never its title
        or body); the same item when nothing changed; None when it is closed."""
        identifier = item_id(recipient, source, key)
        for _ in range(MAX_ATTEMPTS):
            existing = self._store.get(identifier)
            now = self._clock()
            if existing is None:
                switches = self._preferences_of(recipient).switches(category)
                item = Notification(
                    id=identifier,
                    recipient=recipient,
                    category=category,
                    key=key,
                    title=title,
                    body=body,
                    link=link,
                    created_at=now,
                    updated_at=now,
                    container=container,
                    source=source,
                    closable_by_recipient=closable_by_recipient,
                    email_due_at=now + self.email_delay if switches.email else None,
                )
                try:
                    kept = self._store.put(item)
                except StoreConflict:
                    continue  # made at the same time: update it instead
                self._publish(recipient, "created", kept.id)
                self._emit(_item_event(sent, recipient, kept))
                if switches.push:
                    self._schedule_push(kept)
                return kept
            if not existing.is_open:
                return None  # closed: a new wait uses a new key
            if (existing.title, existing.body, existing.link, existing.container) == (
                title,
                body,
                link,
                container,
            ):
                return existing
            try:
                kept = self._store.put(
                    existing.changed(
                        title=title,
                        body=body,
                        link=link,
                        container=container,
                        updated_at=now,
                    )
                )
            except StoreConflict:
                continue
            self._publish(recipient, "updated", kept.id)
            self._emit(_item_event(sent, recipient, kept))
            return kept
        raise StoreConflict(identifier)

    def _close_item(self, item: Notification) -> Notification | None:
        for _ in range(MAX_ATTEMPTS):
            if not item.is_open:
                return None
            now = self._clock()
            try:
                kept = self._store.put(
                    item.changed(
                        closed_at=now,
                        read_at=item.read_at or now if item.is_wait else item.read_at,
                        email_due_at=None,
                        updated_at=now,
                    )
                )
            except StoreConflict:
                fresh = self._store.get(item.id)
                if fresh is None:
                    return None
                item = fresh
                continue
            self._publish(kept.recipient, "closed", kept.id)
            return kept
        raise StoreConflict(item.id)

    def _read_item(self, item: Notification, *, publish: bool) -> bool:
        for _ in range(MAX_ATTEMPTS):
            if not item.is_unread:
                return False
            now = self._clock()
            try:
                kept = self._store.put(
                    item.changed(read_at=now, email_due_at=None, updated_at=now)
                )
            except StoreConflict:
                fresh = self._store.get(item.id)
                if fresh is None:
                    return False
                item = fresh
                continue
            if publish:
                self._publish(kept.recipient, "read", kept.id)
            return True
        raise StoreConflict(item.id)

    def _publish(
        self, recipient: str, change: str, notification_id: str | None
    ) -> None:
        publisher = self._publisher or NoLivePublisher()
        try:
            counts = self._store.counts(recipient)
        except Exception as exc:  # noqa: BLE001 - a live update is best effort
            logger.warning(f"notification: counts not read for a live update: {exc}")
            return
        publisher.publish(recipient, change, notification_id, counts)

    def _email_one(
        self, item: Notification, now: datetime, preferences: dict[str, Preferences]
    ) -> bool | None:
        """True: sent; False: not due any more (cleared); None: changed since."""
        if item.recipient not in preferences:
            preferences[item.recipient] = self._preferences_of(item.recipient)
        wanted = (
            item.is_unread
            and (item.is_open or not item.is_wait)
            and preferences[item.recipient].switches(item.category).email
        )
        try:
            claimed = self._store.put(
                item.changed(
                    email_due_at=None, emailed_at=now if wanted else item.emailed_at
                )
            )
        except StoreConflict:
            return None  # another run claimed it, or the item changed
        if not wanted:
            return False
        try:
            assert self._email is not None
            delivered = self._email.send(
                claimed.recipient, claimed.title, self._email_text(claimed)
            )
        except Exception as exc:  # noqa: BLE001 - one failure never stops the job
            attempts = claimed.email_attempts + 1
            retry = attempts < MAX_EMAIL_ATTEMPTS
            logger.warning(
                f"notification: email of {claimed.id} not sent (attempt {attempts}"
                f"{', tried again later' if retry else ', stopped'}): {exc}"
            )
            self._release_claim(claimed, attempts, now + EMAIL_RETRY if retry else None)
            return False
        return bool(delivered)

    def _release_claim(
        self, item: Notification, attempts: int, due: datetime | None
    ) -> None:
        """After a failed send: the email is not sent, so ``emailed_at`` goes,
        and it is due again at ``due`` (None: given up). The item may have
        changed meanwhile (new text from its producer): read it again. Read
        or closed since, it needs no email."""
        current: Notification | None = item
        for _ in range(MAX_ATTEMPTS):
            if current is None:
                return
            wanted = current.is_unread and (current.is_open or not current.is_wait)
            try:
                self._store.put(
                    current.changed(
                        emailed_at=None,
                        email_attempts=attempts,
                        email_due_at=due if wanted else None,
                    )
                )
                return
            except StoreConflict:
                current = self._store.get(item.id)

    def _email_text(self, item: Notification) -> str:
        lines = [item.title, ""]
        if item.body:
            lines += [item.body, ""]
        lines += [f"{self.base_url}{item.link}", "", SETTINGS_LINE, ""]
        return "\n".join(lines)

    def _push_subject(self) -> str:
        if self.vapid_subject:
            return self.vapid_subject
        if self.base_url.startswith("https://"):
            return self.base_url
        return "mailto:no-reply@localhost"

    def _vapid(self) -> VapidKeys:
        """The VAPID key pair: read from the secret service, made there if it
        has none. The secret service has no create-only write: two engines at
        the same first start can each write a key, and the one written last
        stays. A key read is used for ``VAPID_REREAD`` only, so each engine
        then uses the stored key."""
        now = self._clock()
        if self._vapid_fresh(now):
            assert self._vapid_keys is not None
            return self._vapid_keys
        store = self._vapid_store
        if store is None:
            raise PushNotConfigured("No secret service holds the VAPID key")
        with self._vapid_lock:
            if self._vapid_fresh(now):
                assert self._vapid_keys is not None
                return self._vapid_keys
            with as_service_account("engine"):
                private_key = store.get()
                if private_key is None:
                    store.set(generate_vapid_keys().private_key)
                    private_key = store.get()  # what is kept, whoever wrote last
                    logger.info("notification: made a new VAPID key pair")
            if private_key is None:
                raise PushNotConfigured("The VAPID key was not kept")
            if self._vapid_keys is None or self._vapid_keys.private_key != private_key:
                self._vapid_keys = vapid_keys_from(private_key)
            self._vapid_read_at = now
            return self._vapid_keys

    def _vapid_fresh(self, now: datetime) -> bool:
        read_at = self._vapid_read_at
        return (
            self._vapid_keys is not None
            and read_at is not None
            and timedelta(0) <= now - read_at < VAPID_REREAD
        )

    def _push_message(self, item: Notification) -> PushMessage | None:
        """The push of ``item``, at most ``MAX_PLAINTEXT`` bytes: a long one
        loses its body, then its link (the page opens the inbox).
        None if it is still too long."""
        payload: dict[str, object] = {
            "title": _clip(item.title, PUSH_TITLE),
            "body": _clip(item.body, PUSH_BODY),
            "link": item.link,
            "id": item.id,
            # The item id, not the key: keys are unique per producer only, and
            # a tag replaces the device's notification with the same tag.
            "tag": item.id,
            "category": item.category,
        }
        data = json.dumps(payload, ensure_ascii=False).encode()
        for shorter in ({"body": ""}, {"link": ""}):
            if len(data) <= MAX_PLAINTEXT:
                break
            payload.update(shorter)
            data = json.dumps(payload, ensure_ascii=False).encode()
        if len(data) > MAX_PLAINTEXT:
            logger.warning(f"notification: push of {item.id} not sent: too long")
            return None
        return PushMessage(
            payload=data,
            ttl_seconds=self.push_ttl_seconds,
            urgency="high" if item.category == NEEDS_YOU else "normal",
        )

    def _schedule_push(self, item: Notification) -> None:
        if self._vapid_store is None:
            return
        message = self._push_message(item)
        if message is None:
            return
        recipient = item.recipient
        work = lambda: self._deliver(recipient, message)
        if self._push_runner is not None:
            self._push_runner(work)
            return
        with self._push_lock:
            if self._push_pool is None:
                self._push_pool = ThreadPoolExecutor(
                    max_workers=4, thread_name_prefix="abi-notification-push"
                )
            self._push_pool.submit(work)

    def _sender(self) -> IPushSender:
        with self._push_lock:
            if self._push_sender is None:
                self._push_sender = HttpxPushSender()
            return self._push_sender

    def _deliver(self, recipient: str, message: PushMessage) -> None:
        """Push ``message`` to each device of ``recipient`` (outside the
        producer's call). Nothing goes when the platform stopped offering the
        feature since the push was scheduled. Never raises."""
        try:
            if not self.enabled():
                return
            vapid = self._vapid()
            sender = self._sender()
            subject = self._push_subject()
            for device in self._store.list_devices(recipient):
                if not device.works_with(vapid.public_key):
                    continue  # subscribed with an old or unknown key: cannot work
                result = sender.send(device, message, vapid, subject)
                if result.outcome == "gone":
                    self._store.remove_device(recipient, device.id)
                elif result.outcome == "sent":
                    self._record(device, success=True)
                else:
                    logger.warning(
                        f"notification: push to device {device.id} failed "
                        f"({result.status}): {result.detail}"
                    )
                    self._record(device, success=False)
        except Exception as exc:  # noqa: BLE001 - a push never breaks anything
            logger.warning(f"notification: push not delivered: {exc}")

    def _record(self, device: PushDevice, *, success: bool) -> None:
        """Write a push's outcome on the device as it is stored now. A device
        removed meanwhile (by its user, during a slow push) stays removed."""
        current: PushDevice | None = device
        for _ in range(3):
            current = self._store.get_device(device.recipient, device.id)
            if current is None:
                return
            changed = (
                _with(current, last_success_at=self._clock(), failures=0)
                if success
                else _with(current, failures=current.failures + 1)
            )
            try:
                self._store.update_device(changed)
                return
            except StoreConflict:
                continue  # changed or removed meanwhile: read it again


def _limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = DEFAULT_PAGE
    return max(1, min(MAX_PAGE, value or DEFAULT_PAGE))


def _with(device: PushDevice, **values: object) -> PushDevice:
    from dataclasses import replace

    return replace(device, **values)  # type: ignore[arg-type]


def _without_keys(device: PushDevice) -> PushDevice:
    """A device as callers see it: the browser's keys stay in the store."""
    return _with(device, p256dh="", auth="")


def _item_event(
    event: type[NotificationSent | NotificationTestSent | NotificationWaitClosed],
    user: str,
    item: Notification,
) -> NotificationSent | NotificationTestSent | NotificationWaitClosed:
    """An item's audit event: its ids, never its title, body or link."""
    return event(
        user=user,
        notification_id=item.id,
        category=item.category,
        key=item.key,
        producer=item.source,
        container=item.container,
    )
