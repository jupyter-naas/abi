"""The notification domain: items, categories, preferences, push devices, and
the ports of the service.

A notification is kept per recipient (a user principal id) and per producer
key: one item per (recipient, key). A wait is a notification of category
``needs_you``: it stays open until its producer closes it by its key.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol

# -- categories ---------------------------------------------------------------

NEEDS_YOU = "needs_you"
AGENT_FINISHED = "agent_finished"
MENTIONS = "mentions"
SECURITY = "security"

Category = Literal["needs_you", "agent_finished", "mentions", "security"]


@dataclass(frozen=True)
class CategorySpec:
    id: str
    label: str
    wait: bool
    email: bool  # the default of the Email switch
    push: bool  # the default of the Push switch


# The four fixed categories, in display order. The service owns them: each
# producer puts each notification in one of them. In-app is always on.
CATEGORIES: tuple[CategorySpec, ...] = (
    CategorySpec(NEEDS_YOU, "Needs you", wait=True, email=True, push=True),
    CategorySpec(AGENT_FINISHED, "Agent finished", wait=False, email=False, push=True),
    CategorySpec(MENTIONS, "Mentions", wait=False, email=True, push=True),
    CategorySpec(SECURITY, "Security alerts", wait=False, email=True, push=True),
)
CATEGORY_IDS = tuple(c.id for c in CATEGORIES)
_SPECS = {c.id: c for c in CATEGORIES}


def category_spec(category: str) -> CategorySpec:
    try:
        return _SPECS[category]
    except KeyError:
        raise InvalidNotification(
            f"Unknown category {category!r}; use one of {', '.join(CATEGORY_IDS)}"
        ) from None


# -- limits -------------------------------------------------------------------

MAX_RECIPIENTS = 500
MAX_KEY = 200
MAX_TITLE = 200
MAX_BODY = 1000
MAX_LINK = 2000
MAX_LABEL = 100
MAX_DEVICES = 20
MAX_PAGE = 100
DEFAULT_PAGE = 50
MAX_MARK_IDS = 500

# The two inbox lists. An item is in exactly one of them.
BUCKET_NEEDS_YOU = "needs_you"  # open waits
BUCKET_RECENT = "recent"  # everything else

Change = Literal["created", "updated", "read", "closed"]


# -- errors -------------------------------------------------------------------


class NotificationError(Exception):
    """Base of the notification service's errors."""


class InvalidNotification(NotificationError, ValueError):
    """A request field is missing, too long or not allowed."""


class NotificationNotFound(NotificationError):
    """No item with this id in the caller's inbox."""


class NotClosable(NotificationError):
    """The item is not a wait its recipient may close, or it is closed."""


class DeviceNotFound(NotificationError):
    """No push device with this id for the caller."""


class PushNotConfigured(NotificationError):
    """The service has no VAPID key: it is not wired with a secret service."""


class NotificationsDisabled(NotificationError):
    """The platform does not offer notifications (the gate is closed)."""


# -- the domain objects ---------------------------------------------------------


def item_id(recipient: str, source: str, key: str) -> str:
    """The id of the one item of ``recipient`` for ``key`` of producer
    ``source``: each producer has its own keys."""
    return hashlib.sha256(f"{recipient}\x00{source}\x00{key}".encode()).hexdigest()[:32]


def device_id(recipient: str, endpoint: str) -> str:
    return hashlib.sha256(f"{recipient}\x00{endpoint}".encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Notification:
    id: str
    recipient: str
    category: str
    key: str
    title: str
    body: str
    link: str
    created_at: datetime
    updated_at: datetime
    container: str | None = None
    # Who notified: the calling service account's name, else its principal id.
    source: str = ""
    closable_by_recipient: bool = False
    read_at: datetime | None = None
    closed_at: datetime | None = None
    email_due_at: datetime | None = None
    emailed_at: datetime | None = None
    # Failed sends of the email; the job stops after a few.
    email_attempts: int = 0
    # The store's version, for compare-and-set writes; 0 before it is stored.
    version: int = 0

    @property
    def is_wait(self) -> bool:
        return self.category == NEEDS_YOU

    @property
    def is_open(self) -> bool:
        return self.closed_at is None

    @property
    def is_unread(self) -> bool:
        return self.read_at is None

    @property
    def bucket(self) -> str:
        return BUCKET_NEEDS_YOU if self.is_wait and self.is_open else BUCKET_RECENT

    def changed(self, **values: object) -> Notification:
        return replace(self, **values)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Switches:
    email: bool
    push: bool


@dataclass(frozen=True)
class Preferences:
    """The Email and Push switches of each category. A missing category has
    its defaults (``CATEGORIES``)."""

    categories: dict[str, Switches] = field(default_factory=dict)

    def switches(self, category: str) -> Switches:
        found = self.categories.get(category)
        if found is not None:
            return found
        spec = category_spec(category)
        return Switches(email=spec.email, push=spec.push)

    def complete(self) -> Preferences:
        """Every category, defaults filled in, in display order."""
        return Preferences({c: self.switches(c) for c in CATEGORY_IDS})


DEFAULT_PREFERENCES = Preferences().complete()


@dataclass(frozen=True)
class PushDevice:
    """A browser's push subscription (the Push API's ``PushSubscription``)."""

    id: str
    recipient: str
    endpoint: str
    p256dh: str  # the browser's P-256 public key, base64url
    auth: str  # the browser's 16-byte auth secret, base64url
    label: str
    added_at: datetime
    # The VAPID public key the browser subscribed with; a new key makes the
    # subscription stop, and the user turns push on again.
    application_server_key: str = ""
    last_success_at: datetime | None = None
    failures: int = 0
    version: int = 0

    def works_with(self, public_key: str) -> bool:
        """Whether this subscription gets pushes signed with ``public_key``: it
        was made with that key. A subscription with no known key is stale too:
        the service never sends to it, and the device list says so."""
        return bool(self.application_server_key) and (
            self.application_server_key == public_key
        )


@dataclass(frozen=True)
class Counts:
    open_waits: int
    unread: int


@dataclass(frozen=True)
class InboxPage:
    items: list[Notification]
    cursor: str | None  # None: the last page


@dataclass(frozen=True)
class PushMessage:
    """What one push carries, before encryption. Short, and never a secret:
    the lock screen shows it."""

    payload: bytes
    ttl_seconds: int
    urgency: Literal["very-low", "low", "normal", "high"]
    topic: str | None = None


@dataclass(frozen=True)
class PushResult:
    # sent: the push service took it; gone: the subscription is no longer
    # valid (404, 410), remove the device; failed: anything else.
    outcome: Literal["sent", "gone", "failed"]
    status: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class VapidKeys:
    private_key: str  # the 32-byte P-256 scalar, base64url
    public_key: str  # the uncompressed point (65 bytes), base64url


# -- the primary port -------------------------------------------------------------


class INotificationDomain(ABC):
    """What callers ask of the notification service. Producers use ``notify``
    and ``close``; every other operation is on the caller's own inbox."""

    # Producers.
    @abstractmethod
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
        """Keep and send one item per recipient; the ids of the items kept
        (empty when the feature is off)."""

    @abstractmethod
    def close(self, key: str) -> int:
        """Close the open items with ``key`` for all recipients; how many."""

    # The caller's own inbox.
    @abstractmethod
    def list_needs_you(
        self, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> InboxPage:
        """Open waits, oldest first."""

    @abstractmethod
    def list_recent(
        self, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> InboxPage:
        """Every other item, newest first."""

    @abstractmethod
    def get(self, notification_id: str) -> Notification: ...

    @abstractmethod
    def counts(self) -> Counts: ...

    @abstractmethod
    def mark_read(self, ids: list[str] | None = None, *, all: bool = False) -> int:
        """Mark ``ids`` (or every unread item, ``all``) read; how many changed."""

    @abstractmethod
    def close_wait(self, notification_id: str) -> Notification:
        """Close a wait its producer marked closable by its recipient."""

    @abstractmethod
    def get_preferences(self) -> Preferences: ...

    @abstractmethod
    def set_preferences(self, preferences: Preferences) -> Preferences:
        """Change the given categories' switches; the full result."""

    @abstractmethod
    def list_devices(self) -> list[PushDevice]: ...

    @abstractmethod
    def add_device(
        self, endpoint: str, p256dh: str, auth: str, label: str = ""
    ) -> PushDevice: ...

    @abstractmethod
    def remove_device(self, device_id: str) -> None: ...

    @abstractmethod
    def vapid_public_key(self) -> str:
        """The application server key browsers subscribe with (base64url)."""

    @abstractmethod
    def send_test(self) -> Notification:
        """A closable wait to the caller, linked to Account › Notifications."""


# -- secondary ports ----------------------------------------------------------------


class StoreConflict(NotificationError):
    """A compare-and-set write lost: the stored version changed."""


class INotificationStore(ABC):
    """Where items, preferences and devices are kept. Writes with a version are
    compare-and-set: ``version`` 0 means create-only. A lost write raises
    ``StoreConflict``."""

    @abstractmethod
    def get(self, notification_id: str) -> Notification | None: ...

    @abstractmethod
    def put(self, item: Notification) -> Notification:
        """Write ``item`` if the stored version is ``item.version``; the item
        as stored, with its new version."""

    @abstractmethod
    def list_items(
        self,
        recipient: str,
        bucket: str,
        *,
        newest_first: bool,
        limit: int,
        cursor: str | None,
    ) -> InboxPage: ...

    @abstractmethod
    def open_with_key(self, key: str, source: str) -> list[Notification]:
        """Every item of producer ``source`` with ``key`` that is not closed,
        for every recipient."""

    @abstractmethod
    def unread(self, recipient: str, limit: int) -> list[Notification]:
        """At most ``limit`` unread items of ``recipient``."""

    @abstractmethod
    def counts(self, recipient: str) -> Counts:
        """Open waits, and unread items that are not closed."""

    @abstractmethod
    def email_due(self, now: datetime, limit: int) -> list[Notification]:
        """Items whose email is due at or before ``now``, oldest due first."""

    @abstractmethod
    def remove_old(self, before: datetime, limit: int) -> int:
        """Remove items last changed (``updated_at``: read, closed, new text)
        before ``before`` that are read or closed and are not open waits; how
        many."""

    @abstractmethod
    def get_preferences(self, recipient: str) -> Preferences | None: ...

    @abstractmethod
    def put_preferences(self, recipient: str, preferences: Preferences) -> None: ...

    @abstractmethod
    def list_devices(self, recipient: str) -> list[PushDevice]: ...

    @abstractmethod
    def get_device(self, recipient: str, device_id: str) -> PushDevice | None: ...

    @abstractmethod
    def put_device(self, device: PushDevice) -> PushDevice:
        """Write ``device`` (last writer wins); the device as stored."""

    @abstractmethod
    def update_device(self, device: PushDevice) -> PushDevice:
        """Write ``device`` only if it is still stored at ``device.version``;
        ``StoreConflict`` if it changed or was removed. A removed device never
        comes back this way."""

    @abstractmethod
    def remove_device(self, recipient: str, device_id: str) -> bool: ...

    def shutdown(self) -> None:
        """Release resources the store holds."""


class IPushSender(Protocol):
    """Delivers one encrypted, signed push to a push service."""

    def send(
        self, device: PushDevice, message: PushMessage, vapid: VapidKeys, subject: str
    ) -> PushResult: ...


class INotificationEmail(Protocol):
    """Mails one recipient (a principal id) from the default sender. False when
    the recipient has no address."""

    def send(self, recipient: str, subject: str, text: str) -> bool: ...


class ILivePublisher(Protocol):
    """Tells the recipient's open pages that the inbox changed (no secret, no
    text: the kind of change, the item id and the counts)."""

    def publish(
        self, recipient: str, change: str, notification_id: str | None, counts: Counts
    ) -> None: ...


class INotificationGate(Protocol):
    """Whether the platform offers notifications. When it does not, ``notify``
    keeps nothing and sends nothing."""

    def enabled(self) -> bool: ...


class ClosedGate:
    """The gate when nothing wires one: closed."""

    def enabled(self) -> bool:
        return False


class OpenGate:
    """A gate that is always open (tests, a deployment with no offer)."""

    def enabled(self) -> bool:
        return True


class IVapidKeyStore(Protocol):
    """Where the VAPID private key is kept."""

    def get(self) -> str | None: ...

    def set(self, private_key: str) -> None: ...
