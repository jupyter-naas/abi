"""NATS RPC client for the notification kernel domain.

Implements ``INotificationDomain`` by calling a remote
``NotificationPrimaryAdapterNATS``. It checks nothing: the owner checks each
call as the verified caller of the request (the client's token, with a
delegation for the current call's user). Calls are never replayed after a
transport failure.
"""

from __future__ import annotations

from typing import TypeVar

from google.protobuf.message import Message
from naas_abi_proto.common.v1 import common_pb2
from naas_abi_proto.notification.v1 import notification_pb2 as pb

from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import NatsRPCClient
from naas_abi_core.services.iam.guard import raise_authorization_error
from naas_abi_core.services.notification.adapters.notification_nats_contract import (
    AUTH_HEADER,
    ERROR_CODES,
    SUBJECT_PREFIX,
    counts_from_pb,
    device_from_pb,
    notification_from_pb,
    page_from_pb,
    preferences_from_pb,
    preferences_to_pb,
)
from naas_abi_core.services.notification.NotificationPorts import (
    DEFAULT_PAGE,
    Counts,
    InboxPage,
    INotificationDomain,
    Notification,
    Preferences,
    PushDevice,
)

_ResponseT = TypeVar("_ResponseT", bound=Message)


def _raise_for_error(error: common_pb2.CallError) -> None:
    """The exception ``NotificationPrimaryAdapterNATS`` encoded."""
    raise_authorization_error(error.code, error.message)
    for error_type, code, _retryable in ERROR_CODES:
        if error.code == code:
            raise error_type(error.message)
    raise RuntimeError(f"notification NATS RPC failed ({error.code}): {error.message}")


class NotificationNATSTransport(NatsRPCClient):
    """The connection of a ``NotificationSecondaryAdapterNATSClient``. Its own
    object: the domain's ``close(key)`` must not hide the transport's
    ``close()``, which releases the connection."""

    def __init__(
        self, nats_url: str, credentials: TokenSource, timeout_seconds: float = 10.0
    ) -> None:
        super().__init__(
            nats_url, credentials, timeout_seconds, auth_header=AUTH_HEADER
        )

    def rpc(
        self, operation: str, request: Message, response_cls: type[_ResponseT]
    ) -> _ResponseT:
        request.context.CopyFrom(self._context())  # type: ignore[attr-defined]
        response = self._call(f"{SUBJECT_PREFIX}.{operation}", request, response_cls)
        if response.HasField("error"):
            _raise_for_error(response.error)  # type: ignore[attr-defined]
        return response


class NotificationSecondaryAdapterNATSClient(INotificationDomain):
    """Calls a remote ``NotificationPrimaryAdapterNATS`` over NATS RPC.
    ``transport.close()`` releases the connection; ``close(key)`` is the
    domain's."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.transport = NotificationNATSTransport(
            nats_url, credentials, timeout_seconds
        )

    @property
    def adapter(self) -> NotificationSecondaryAdapterNATSClient:
        """Itself: the engine checks a service's ``adapter`` to tell a remote
        facade from an owner."""
        return self

    def _rpc(
        self, operation: str, request: Message, response_cls: type[_ResponseT]
    ) -> _ResponseT:
        return self.transport.rpc(operation, request, response_cls)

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
        request = pb.NotifyRequest(
            recipients=list(recipients),
            category=category,
            key=key,
            title=title,
            body=body,
            link=link,
            closable_by_recipient=closable_by_recipient,
        )
        if container is not None:
            request.container = container
        return list(self._rpc("notify", request, pb.NotifyResponse).ids.ids)

    def close(self, key: str) -> int:
        return self._rpc("close", pb.CloseRequest(key=key), pb.CloseResponse).closed

    def list_needs_you(
        self, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> InboxPage:
        request = pb.ListNeedsYouRequest(limit=limit)
        if cursor:
            request.cursor = cursor
        return page_from_pb(
            self._rpc("list_needs_you", request, pb.ListNeedsYouResponse).page
        )

    def list_recent(
        self, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> InboxPage:
        request = pb.ListRecentRequest(limit=limit)
        if cursor:
            request.cursor = cursor
        return page_from_pb(
            self._rpc("list_recent", request, pb.ListRecentResponse).page
        )

    def get(self, notification_id: str) -> Notification:
        response = self._rpc("get", pb.GetRequest(id=notification_id), pb.GetResponse)
        return notification_from_pb(response.notification)

    def counts(self) -> Counts:
        return counts_from_pb(
            self._rpc("counts", pb.CountsRequest(), pb.CountsResponse).counts
        )

    def mark_read(self, ids: list[str] | None = None, *, all: bool = False) -> int:
        request = pb.MarkReadRequest(ids=list(ids or []), all=all)
        return self._rpc("mark_read", request, pb.MarkReadResponse).changed

    def close_wait(self, notification_id: str) -> Notification:
        response = self._rpc(
            "close_wait", pb.CloseWaitRequest(id=notification_id), pb.CloseWaitResponse
        )
        return notification_from_pb(response.notification)

    def get_preferences(self) -> Preferences:
        response = self._rpc(
            "get_preferences", pb.GetPreferencesRequest(), pb.GetPreferencesResponse
        )
        return preferences_from_pb(response.preferences)

    def set_preferences(self, preferences: Preferences) -> Preferences:
        request = pb.SetPreferencesRequest(preferences=preferences_to_pb(preferences))
        response = self._rpc("set_preferences", request, pb.SetPreferencesResponse)
        return preferences_from_pb(response.preferences)

    def list_devices(self) -> list[PushDevice]:
        response = self._rpc(
            "list_devices", pb.ListDevicesRequest(), pb.ListDevicesResponse
        )
        return [device_from_pb(d) for d in response.devices.devices]

    def add_device(
        self, endpoint: str, p256dh: str, auth: str, label: str = ""
    ) -> PushDevice:
        request = pb.AddDeviceRequest(
            endpoint=endpoint, p256dh=p256dh, auth=auth, label=label
        )
        return device_from_pb(
            self._rpc("add_device", request, pb.AddDeviceResponse).device
        )

    def remove_device(self, device_id: str) -> None:
        self._rpc(
            "remove_device",
            pb.RemoveDeviceRequest(id=device_id),
            pb.RemoveDeviceResponse,
        )

    def vapid_public_key(self) -> str:
        response = self._rpc(
            "vapid_public_key", pb.VapidPublicKeyRequest(), pb.VapidPublicKeyResponse
        )
        return response.public_key

    def send_test(self) -> Notification:
        response = self._rpc("send_test", pb.SendTestRequest(), pb.SendTestResponse)
        return notification_from_pb(response.notification)
