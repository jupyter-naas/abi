"""NATS RPC primary adapter for the notification kernel domain.

Serves a ``NotificationService`` (the owner) on
``abi.svc.notification.v1.<operation>`` (``naas_abi_proto/notification/v1``).
Each request is authenticated with ``Nats-Auth-Token`` first and runs as its
verified caller; the service authorizes it. Errors are always a normal
response with a ``CallError``, never a crashed handler.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import nats
from google.protobuf.message import DecodeError, Message
from naas_abi_proto.common.v1 import common_pb2
from naas_abi_proto.notification.v1 import notification_pb2 as pb
from nats.micro.request import Request

from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import TokenVerifier
from naas_abi_core.engine.nats_dispatch import DomainRPCDispatcher
from naas_abi_core.engine.nats_rpc import (
    RequestPayloadError,
    authenticate_request,
    request_payload,
    respond_protobuf,
)
from naas_abi_core.engine.nats_sessions import ServicePrimary
from naas_abi_core.engine.nats_tracing import TracedService, add_traced_service
from naas_abi_core.services.iam.guard import authorization_error_code
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.notification.adapters.notification_nats_contract import (
    ERROR_CODES,
    SERVICE_NAME,
    SERVICE_VERSION,
    SUBJECT_PREFIX,
    counts_to_pb,
    device_to_pb,
    notification_to_pb,
    page_to_pb,
    preferences_from_pb,
    preferences_to_pb,
)
from naas_abi_core.services.notification.NotificationPorts import (
    INotificationDomain,
)


def _optional(request: Message, field: str) -> str | None:
    return getattr(request, field) if request.HasField(field) else None


class NotificationPrimaryAdapterNATS(ServicePrimary):
    """Serves the notification domain over NATS RPC (request/reply)."""

    def __init__(self, service: INotificationDomain, verifier: TokenVerifier) -> None:
        self._domain = service
        self._verifier = verifier
        self._dispatch = DomainRPCDispatcher(SERVICE_NAME)
        self._service: TracedService | None = None
        self._endpoints: dict[str, tuple[type[Message], type[Message], Callable]] = {
            "notify": (pb.NotifyRequest, pb.NotifyResponse, self._notify),
            "close": (pb.CloseRequest, pb.CloseResponse, self._close),
            "list_needs_you": (
                pb.ListNeedsYouRequest,
                pb.ListNeedsYouResponse,
                self._list_needs_you,
            ),
            "list_recent": (
                pb.ListRecentRequest,
                pb.ListRecentResponse,
                self._list_recent,
            ),
            "get": (pb.GetRequest, pb.GetResponse, self._get),
            "counts": (pb.CountsRequest, pb.CountsResponse, self._counts),
            "mark_read": (pb.MarkReadRequest, pb.MarkReadResponse, self._mark_read),
            "close_wait": (
                pb.CloseWaitRequest,
                pb.CloseWaitResponse,
                self._close_wait,
            ),
            "get_preferences": (
                pb.GetPreferencesRequest,
                pb.GetPreferencesResponse,
                self._get_preferences,
            ),
            "set_preferences": (
                pb.SetPreferencesRequest,
                pb.SetPreferencesResponse,
                self._set_preferences,
            ),
            "list_devices": (
                pb.ListDevicesRequest,
                pb.ListDevicesResponse,
                self._list_devices,
            ),
            "add_device": (pb.AddDeviceRequest, pb.AddDeviceResponse, self._add_device),
            "remove_device": (
                pb.RemoveDeviceRequest,
                pb.RemoveDeviceResponse,
                self._remove_device,
            ),
            "vapid_public_key": (
                pb.VapidPublicKeyRequest,
                pb.VapidPublicKeyResponse,
                self._vapid_public_key,
            ),
            "send_test": (pb.SendTestRequest, pb.SendTestResponse, self._send_test),
        }

    async def start(self, nc: nats.NATS) -> None:
        """Register the ``notification`` NATS service on ``nc`` (connected).
        Calling this more than once is a no-op."""
        if self._service is not None:
            return
        service = await add_traced_service(
            nc,
            name=SERVICE_NAME,
            version=SERVICE_VERSION,
            description="ABI kernel notification domain, exposed over NATS RPC (v1).",
        )
        for name in self._endpoints:
            await service.add_endpoint(
                name=name,
                subject=f"{SUBJECT_PREFIX}.{name}",
                handler=self._handler(name),
            )
        self._service = service

    async def stop(self) -> None:
        service = self._service
        self._service = None
        try:
            if service is not None:
                await service.stop()
        finally:
            self._dispatch.close()

    def _handler(self, name: str) -> Callable[[Request], Any]:
        request_cls, response_cls, call = self._endpoints[name]

        async def handle(request: Request) -> None:
            await self._handle(request, request_cls, response_cls, call)

        return handle

    async def _handle(
        self,
        request: Request,
        request_cls: type[Message],
        response_cls: type[Message],
        call: Callable[[Any], Message],
    ) -> None:
        caller = await authenticate_request(request, self._verifier, response_cls)
        if caller is None:
            return
        parsed = request_cls()
        try:
            parsed.ParseFromString(await request_payload(request))
        except RequestPayloadError as exc:
            await _respond_error(request, response_cls, exc.code, exc.message, False)
            return
        except DecodeError:
            await _respond_error(
                request,
                response_cls,
                "INVALID_ARGUMENT",
                "invalid protobuf request",
                False,
            )
            return
        try:
            # The domain port is synchronous: run it on the domain's workers,
            # never on the shared event loop.
            response = await self._dispatch.call(call, parsed, caller)
        except (PermissionDeniedError, ResourceNotFoundError) as exc:
            await _respond_error(
                request,
                response_cls,
                authorization_error_code(exc) or "PERMISSION_DENIED",
                str(exc),
                False,
            )
            return
        except Exception as exc:  # noqa: BLE001 - a handler never crashes the service
            for error_type, code, retryable in ERROR_CODES:
                if isinstance(exc, error_type):
                    await _respond_error(
                        request, response_cls, code, str(exc), retryable
                    )
                    return
            logger.opt(exception=True).error(
                f"NotificationPrimaryAdapterNATS: unexpected error on {request.subject!r}"
            )
            await _respond_error(
                request, response_cls, "INTERNAL", "internal error", True
            )
            return
        await respond_protobuf(request, response, response_cls)

    # -- endpoints -------------------------------------------------------------------

    def _notify(self, req: pb.NotifyRequest) -> pb.NotifyResponse:
        ids = self._domain.notify(
            list(req.recipients),
            req.category,
            req.key,
            req.title,
            req.body,
            req.link,
            container=_optional(req, "container"),
            closable_by_recipient=req.closable_by_recipient,
        )
        return pb.NotifyResponse(ids=pb.NotificationIds(ids=ids))

    def _close(self, req: pb.CloseRequest) -> pb.CloseResponse:
        return pb.CloseResponse(closed=self._domain.close(req.key))

    def _list_needs_you(self, req: pb.ListNeedsYouRequest) -> pb.ListNeedsYouResponse:
        page = self._domain.list_needs_you(req.limit or 50, _optional(req, "cursor"))
        return pb.ListNeedsYouResponse(page=page_to_pb(page))

    def _list_recent(self, req: pb.ListRecentRequest) -> pb.ListRecentResponse:
        page = self._domain.list_recent(req.limit or 50, _optional(req, "cursor"))
        return pb.ListRecentResponse(page=page_to_pb(page))

    def _get(self, req: pb.GetRequest) -> pb.GetResponse:
        return pb.GetResponse(notification=notification_to_pb(self._domain.get(req.id)))

    def _counts(self, req: pb.CountsRequest) -> pb.CountsResponse:
        return pb.CountsResponse(counts=counts_to_pb(self._domain.counts()))

    def _mark_read(self, req: pb.MarkReadRequest) -> pb.MarkReadResponse:
        changed = self._domain.mark_read(list(req.ids), all=req.all)
        return pb.MarkReadResponse(changed=changed)

    def _close_wait(self, req: pb.CloseWaitRequest) -> pb.CloseWaitResponse:
        item = self._domain.close_wait(req.id)
        return pb.CloseWaitResponse(notification=notification_to_pb(item))

    def _get_preferences(
        self, req: pb.GetPreferencesRequest
    ) -> pb.GetPreferencesResponse:
        preferences = self._domain.get_preferences()
        return pb.GetPreferencesResponse(preferences=preferences_to_pb(preferences))

    def _set_preferences(
        self, req: pb.SetPreferencesRequest
    ) -> pb.SetPreferencesResponse:
        preferences = self._domain.set_preferences(preferences_from_pb(req.preferences))
        return pb.SetPreferencesResponse(preferences=preferences_to_pb(preferences))

    def _list_devices(self, req: pb.ListDevicesRequest) -> pb.ListDevicesResponse:
        devices = self._domain.list_devices()
        return pb.ListDevicesResponse(
            devices=pb.PushDevices(devices=[device_to_pb(d) for d in devices])
        )

    def _add_device(self, req: pb.AddDeviceRequest) -> pb.AddDeviceResponse:
        device = self._domain.add_device(req.endpoint, req.p256dh, req.auth, req.label)
        return pb.AddDeviceResponse(device=device_to_pb(device))

    def _remove_device(self, req: pb.RemoveDeviceRequest) -> pb.RemoveDeviceResponse:
        self._domain.remove_device(req.id)
        return pb.RemoveDeviceResponse()

    def _vapid_public_key(
        self, req: pb.VapidPublicKeyRequest
    ) -> pb.VapidPublicKeyResponse:
        return pb.VapidPublicKeyResponse(public_key=self._domain.vapid_public_key())

    def _send_test(self, req: pb.SendTestRequest) -> pb.SendTestResponse:
        return pb.SendTestResponse(
            notification=notification_to_pb(self._domain.send_test())
        )


async def _respond_error(
    request: Request,
    response_cls: type[Message],
    code: str,
    message: str,
    retryable: bool,
) -> None:
    response = response_cls()
    response.error.CopyFrom(  # type: ignore[attr-defined]
        common_pb2.CallError(code=code, message=message, retryable=retryable)
    )
    await respond_protobuf(request, response, response_cls)
