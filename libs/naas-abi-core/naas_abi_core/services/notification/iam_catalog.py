"""The ``notification`` action catalog.

A user's inbox is a personal resource: ``inbox/<principal id>``. Every user
reaches their own inbox through ``builtin.self`` (the self rows: read, mark
read, close a closable wait, preferences, devices, a test). ``Notify`` and
``Close`` are producer actions, not self rows: the engine holds them, and a
service account only through an approved manifest. A user cannot notify
another user.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)

SERVICE = "notification"
SUBJECT_PREFIX = "abi.svc.notification.v1"
INBOX = "inbox"
SERVICE_TYPE = "service"
EVENTS = "http://ontology.naas.ai/abi/notification/"

# The audit event each write action's operation records
# (``NotificationEventOntology``): ids, categories, keys and counts only.
EVENTS_OF: dict[str, tuple[str, ...]] = {
    "MarkRead": ("NotificationsRead",),
    "CloseWait": ("NotificationWaitClosed",),
    "SetPreferences": ("NotificationPreferencesSet",),
    "AddDevice": ("PushDeviceAdded",),
    "RemoveDevice": ("PushDeviceRemoved",),
    "SendTest": ("NotificationTestSent",),
    "Notify": ("NotificationSent",),
    "Close": ("NotificationsClosed",),
}


def _action(
    name: str,
    level: str,
    types: tuple[str, ...],
    *subjects: str,
    description: str = "",
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=types,
        subjects=tuple(f"{SUBJECT_PREFIX}.{s}" for s in subjects),
        description=description,
        events=event_types(EVENTS, *EVENTS_OF.get(name, ())),
    )


# The actions every user holds on their own inbox (``roles.PLATFORM_TYPES``).
SELF_ACTIONS = (
    "List",
    "Get",
    "MarkRead",
    "CloseWait",
    "GetPreferences",
    "SetPreferences",
    "ListDevices",
    "AddDevice",
    "RemoveDevice",
    "SendTest",
)

CATALOG = ActionCatalog(
    service=SERVICE,
    version=2,
    resource_types=(
        ResourceType(
            INBOX,
            id="opaque",
            placement="platform",
            personal=True,
            description="A user's notifications, preferences and push devices: inbox/<principal id>.",
        ),
        ResourceType(SERVICE_TYPE, id="singleton", placement="platform"),
    ),
    actions=(
        _action(
            "List",
            "list",
            (INBOX,),
            "list_needs_you",
            "list_recent",
            "counts",
            description="List the inbox and count its open waits and unread items.",
        ),
        _action("Get", "read", (INBOX,), "get", description="Read one item."),
        _action(
            "MarkRead", "write", (INBOX,), "mark_read", description="Mark items read."
        ),
        _action(
            "CloseWait",
            "write",
            (INBOX,),
            "close_wait",
            description="Close a wait its producer made closable by its recipient.",
        ),
        _action(
            "GetPreferences",
            "read",
            (INBOX,),
            "get_preferences",
            "vapid_public_key",
            description="Read the Email and Push switches, and the push key.",
        ),
        _action(
            "SetPreferences",
            "write",
            (INBOX,),
            "set_preferences",
            description="Change the Email and Push switches.",
        ),
        _action(
            "ListDevices",
            "list",
            (INBOX,),
            "list_devices",
            description="List push devices.",
        ),
        _action(
            "AddDevice",
            "write",
            (INBOX,),
            "add_device",
            description="Add a push device.",
        ),
        _action(
            "RemoveDevice",
            "write",
            (INBOX,),
            "remove_device",
            description="Remove a push device.",
        ),
        _action(
            "SendTest",
            "write",
            (INBOX,),
            "send_test",
            description="Send a test wait to one's own inbox.",
        ),
        _action(
            "Notify",
            "write",
            (INBOX,),
            "notify",
            description="Put a notification in the recipient's inbox (producers).",
        ),
        _action(
            "Close",
            "write",
            (SERVICE_TYPE,),
            "close",
            description="Close the open items of a key for every recipient (producers).",
        ),
    ),
)
