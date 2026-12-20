"""The audit events of ``notification`` (``EventService.emit``): a
notification sent or closed by a producer, and a person's reads, closed
waits, preferences, push devices and tests. Ids, categories, keys and counts
only: no event holds a notification's title or body, a push endpoint or a
push key."""

from __future__ import annotations

import datetime
from typing import Annotated, Any, ClassVar

from pydantic import Field

from naas_abi_core.services.event.ontologies.modules.EventOntology import (
    LogProcess,
    RDFEntity,
)

_NS = "http://ontology.naas.ai/abi/notification/"


def _uris(*names: str) -> dict[str, str]:
    base = {
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "user": f"{_NS}user",
    }
    camel = {
        "notification_id": "notificationId",
        "category": "category",
        "key": "key",
        "producer": "producer",
        "container": "container",
        "count": "count",
        "categories": "categories",
        "device_id": "deviceId",
    }
    base.update({name: f"{_NS}{camel[name]}" for name in names})
    return base


class _NotificationEvent(LogProcess, RDFEntity):
    created_at: (
        Annotated[datetime.datetime, Field(description="When the event occurred.")]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: (
        Annotated[
            datetime.datetime, Field(description="Date of creation of the resource.")
        ]
        | None
    ) = None
    creator: (
        Annotated[
            Any, Field(description="An entity responsible for making the resource.")
        ]
        | None
    ) = None
    user: (
        Annotated[
            str,
            Field(
                description="The person whose inbox it is (for a producer's "
                "close: the producer)."
            ),
        ]
        | None
    ) = None


class _ItemEvent(_NotificationEvent):
    _property_uris: ClassVar[dict] = _uris(
        "notification_id", "category", "key", "producer", "container"
    )
    _object_properties: ClassVar[set[str]] = set()

    notification_id: Annotated[str, Field(description="The notification.")] | None = (
        None
    )
    category: Annotated[str, Field(description="Its category.")] | None = None
    key: Annotated[str, Field(description="The producer's key of the item.")] | None = (
        None
    )
    producer: (
        Annotated[str, Field(description="The service or account that sent it.")] | None
    ) = None
    container: (
        Annotated[str, Field(description="The container it is about, if any.")] | None
    ) = None


class NotificationSent(_ItemEvent):
    """A producer put a notification in a person's inbox."""

    _class_uri: ClassVar[str] = f"{_NS}NotificationSent"
    _name: ClassVar[str] = "NotificationSent"


class NotificationTestSent(_ItemEvent):
    """A person sent a test wait to their own inbox."""

    _class_uri: ClassVar[str] = f"{_NS}NotificationTestSent"
    _name: ClassVar[str] = "NotificationTestSent"


class NotificationWaitClosed(_ItemEvent):
    """A person closed a wait of their inbox that its producer made closable
    by its recipient."""

    _class_uri: ClassVar[str] = f"{_NS}NotificationWaitClosed"
    _name: ClassVar[str] = "NotificationWaitClosed"


class NotificationsClosed(_NotificationEvent):
    """A producer closed the open items of one of its keys, for every
    recipient."""

    _class_uri: ClassVar[str] = f"{_NS}NotificationsClosed"
    _name: ClassVar[str] = "NotificationsClosed"
    _property_uris: ClassVar[dict] = _uris("key", "producer", "count")
    _object_properties: ClassVar[set[str]] = set()

    key: Annotated[str, Field(description="The producer's key.")] | None = None
    producer: (
        Annotated[str, Field(description="The service or account that closed it.")]
        | None
    ) = None
    count: Annotated[int, Field(description="How many items it closed.")] | None = None


class NotificationsRead(_NotificationEvent):
    """A person marked items of their inbox read."""

    _class_uri: ClassVar[str] = f"{_NS}NotificationsRead"
    _name: ClassVar[str] = "NotificationsRead"
    _property_uris: ClassVar[dict] = _uris("count")
    _object_properties: ClassVar[set[str]] = set()

    count: Annotated[int, Field(description="How many items it marked.")] | None = None


class NotificationPreferencesSet(_NotificationEvent):
    """A person changed their Email and Push switches."""

    _class_uri: ClassVar[str] = f"{_NS}NotificationPreferencesSet"
    _name: ClassVar[str] = "NotificationPreferencesSet"
    _property_uris: ClassVar[dict] = _uris("categories")
    _object_properties: ClassVar[set[str]] = set()

    categories: (
        Annotated[str, Field(description="The categories it names, comma-separated.")]
        | None
    ) = None


class _DeviceEvent(_NotificationEvent):
    _property_uris: ClassVar[dict] = _uris("device_id")
    _object_properties: ClassVar[set[str]] = set()

    device_id: (
        Annotated[
            str, Field(description="The device's id (never its endpoint or keys).")
        ]
        | None
    ) = None


class PushDeviceAdded(_DeviceEvent):
    """A person added a push device."""

    _class_uri: ClassVar[str] = f"{_NS}PushDeviceAdded"
    _name: ClassVar[str] = "PushDeviceAdded"


class PushDeviceRemoved(_DeviceEvent):
    """A person removed a push device."""

    _class_uri: ClassVar[str] = f"{_NS}PushDeviceRemoved"
    _name: ClassVar[str] = "PushDeviceRemoved"
