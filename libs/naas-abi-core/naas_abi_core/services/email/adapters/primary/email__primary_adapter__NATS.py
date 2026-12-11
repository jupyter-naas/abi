"""NATS RPC primary adapter for the email kernel domain.

Exposes a real ``IEmailAdapter`` (or, in practice, the ``EmailService``
domain wrapping one) as a NATS micro-service (see
``naas_abi_core/proto/email/v1/email.proto`` for the wire contract and
``naas_abi_core/proto/README.md`` for why it lives there). This is the
server side; the matching client is ``EmailSecondaryAdapterNATSClient``.

Auth (see ``naas_abi_core.engine.nats_auth``): every incoming request
must carry an engine token, verified against the JWKS, in the ``Nats-Auth-Token`` header
(``AUTH_HEADER``, imported from ``email_nats_contract`` below -- that's a
neutral module neither adapter owns, so this file and the client's don't
depend on each other; see that module's docstring for why).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

import nats
import nats.micro
from google.protobuf.message import DecodeError, Message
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
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.email.v1 import email_pb2
from naas_abi_core.services.email.adapters.email_nats_contract import (
    AUTH_HEADER,
    SERVICE_NAME,
    SERVICE_VERSION,
    SUBJECT_PREFIX,
)
from naas_abi_core.services.email.EmailPorts import (
    EmailAttachment,
    EmailDeliveryError,
    IEmailAdapter,
    InvalidRecipient,
    SentEmail,
    SentEmailNotFound,
    SentEmailsNotKept,
    SentEmailSummary,
)
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.iam.guard import authorization_error_code
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from nats.micro.request import Request

__all__ = [
    "AUTH_HEADER",
    "SERVICE_NAME",
    "SERVICE_VERSION",
    "SUBJECT_PREFIX",
    "EmailPrimaryAdapterNATS",
]

_RequestT = TypeVar("_RequestT", bound=Message)
_ResponseT = TypeVar("_ResponseT", bound=Message)


def _summary_to_pb(summary: SentEmailSummary) -> email_pb2.SentEmailSummary:
    return email_pb2.SentEmailSummary(
        message_id=summary.message_id,
        sent_at=summary.sent_at,
        size=summary.size,
        subject=summary.subject,
        to=summary.to,
        sender=summary.sender,
        snippet=summary.snippet,
    )


def _pb_to_attachments(
    pb_attachments: list[email_pb2.EmailAttachment],
) -> list[EmailAttachment] | None:
    """Convert the wire attachments into the port's ``EmailAttachment`` list.

    An empty repeated field is treated the same as "no attachments" (``None``)
    -- see the ``.proto`` file's comment: ``EmailMessageBuilder.build_email_message``
    already treats ``attachments=None`` and ``attachments=[]`` identically
    (``for attachment in attachments or []``), so no extra presence tracking
    is needed here.
    """
    if not pb_attachments:
        return None
    return [
        EmailAttachment(
            filename=pb.filename,
            content=pb.content,
            mime_type=pb.mime_type,
            content_id=pb.content_id if pb.HasField("content_id") else None,
            is_inline=pb.is_inline,
        )
        for pb in pb_attachments
    ]


class EmailPrimaryAdapterNATS(ServicePrimary):
    """Serves email over NATS RPC (request/reply).

    Wraps a real adapter *or* the domain service and registers one NATS
    micro-service endpoint for ``send``, the only non-streaming method on
    ``IEmailAdapter``. The endpoint authenticates the caller via
    ``Nats-Auth-Token`` before doing anything else, then decodes the
    Protobuf request, calls straight through to the wrapped object, and
    encodes a Protobuf response. Errors -- auth failures, anything
    unexpected -- are always reported as a normal response carrying a
    populated ``CallError``, never as a crashed handler or a raw NATS-level
    error.

    Accepts either an ``IEmailAdapter`` (a bare secondary adapter, e.g. in
    tests) or an ``EmailService`` (the real engine-loaded domain service) --
    deliberately, not for convenience: wrapping the raw adapter instead of
    the domain service would silently skip ``EmailService``'s event
    publishing (``EmailSent``/``EmailError``) for every remote caller, which
    would only diverge from in-process behaviour, not match it.
    ``EngineNATSLoader`` always passes the domain service.
    """

    def __init__(
        self,
        adapter: IEmailAdapter | EmailService,
        verifier: TokenVerifier,
    ) -> None:
        self._adapter = adapter
        self._verifier = verifier
        self._dispatch = DomainRPCDispatcher(SERVICE_NAME)
        self._service: TracedService | None = None

    async def start(self, nc: nats.NATS) -> None:
        """Register the ``email`` NATS service on ``nc``.

        ``nc`` must already be connected -- this adapter never manages the
        connection lifecycle itself, only the service/endpoints layered on
        top of it. Calling this more than once is a no-op.
        """
        if self._service is not None:
            return

        service = await add_traced_service(
            nc,
            name=SERVICE_NAME,
            version=SERVICE_VERSION,
            description="ABI kernel email domain, exposed over NATS RPC (v1).",
        )
        await service.add_endpoint(
            name="send",
            subject=f"{SUBJECT_PREFIX}.send",
            handler=self._handle_send,
        )
        for name, handler in (
            ("list_sent", self._handle_list_sent),
            ("get_sent", self._handle_get_sent),
            ("delete_sent", self._handle_delete_sent),
        ):
            await service.add_endpoint(
                name=name, subject=f"{SUBJECT_PREFIX}.{name}", handler=handler
            )
        self._service = service

    async def stop(self) -> None:
        """Deregister the service, draining its subscriptions."""
        service = self._service
        self._service = None
        try:
            if service is not None:
                await service.stop()
        finally:
            self._dispatch.close()

    # ------------------------------------------------------------------
    # Shared request handling: auth, decode, dispatch, encode.
    # ------------------------------------------------------------------

    async def _handle(
        self,
        request: Request,
        request_cls: type[_RequestT],
        response_cls: Callable[..., _ResponseT],
        call: Callable[[_RequestT], _ResponseT],
    ) -> None:
        caller = await authenticate_request(request, self._verifier, response_cls)
        if caller is None:
            return

        parsed_request = request_cls()
        try:
            parsed_request.ParseFromString(await request_payload(request))
        except RequestPayloadError as exc:
            await self._respond_error(
                request, response_cls, exc.code, exc.message, retryable=False
            )
            return
        except DecodeError:
            await self._respond_error(
                request,
                response_cls,
                "INVALID_ARGUMENT",
                "invalid protobuf request",
                retryable=False,
            )
            return

        try:
            # The adapter port is synchronous and may block for seconds (network
            # round trips, slow backends). Every primary shares ONE event loop and
            # ONE connection (nats_runtime), so run the call on a worker thread:
            # inline it would stall every other endpoint of every service in the
            # process, plus nats-py's own PING/PONG handling.
            response = await self._dispatch.call(call, parsed_request, caller)
        except (PermissionDeniedError, ResourceNotFoundError) as exc:
            await self._respond_error(
                request,
                response_cls,
                authorization_error_code(exc) or "PERMISSION_DENIED",
                str(exc),
                retryable=False,
            )
            return
        except SentEmailsNotKept as exc:
            await self._respond_error(
                request, response_cls, "SENT_EMAILS_NOT_KEPT", str(exc), retryable=False
            )
            return
        except InvalidRecipient as exc:
            # Its own code (the client maps it back); its message names no value.
            await self._respond_error(
                request, response_cls, "INVALID_RECIPIENT", str(exc), retryable=False
            )
            return
        except SentEmailNotFound as exc:
            await self._respond_error(
                request, response_cls, "SENT_EMAIL_NOT_FOUND", str(exc), retryable=False
            )
            return
        except EmailDeliveryError as exc:
            # The cause (no sender, the provider's refusal) goes back to the
            # caller: a module that sends mail can then log why it failed.
            logger.warning(f"EmailPrimaryAdapterNATS: mail not sent: {exc}")
            await self._respond_error(
                request,
                response_cls,
                "EMAIL_DELIVERY_FAILED",
                str(exc),
                retryable=False,
            )
            return
        except Exception:  # noqa: BLE001 - a handler must never crash the service
            logger.opt(exception=True).error(
                f"EmailPrimaryAdapterNATS: unexpected error handling {request.subject!r}"
            )
            await self._respond_error(
                request, response_cls, "INTERNAL", "internal error", retryable=True
            )
            return

        await respond_protobuf(request, response, response_cls)

    @staticmethod
    async def _respond_error(
        request: Request,
        response_cls: Callable[..., Message],
        code: str,
        message: str,
        *,
        retryable: bool,
    ) -> None:
        response = response_cls(
            error=common_pb2.CallError(code=code, message=message, retryable=retryable)
        )
        await respond_protobuf(request, response, response_cls)

    # ------------------------------------------------------------------
    # Endpoint handlers -- one per non-streaming IEmailAdapter method.
    # ------------------------------------------------------------------

    async def _handle_send(self, request: Request) -> None:
        await self._handle(
            request,
            email_pb2.SendRequest,
            email_pb2.SendResponse,
            self._call_send,
        )

    def _call_send(self, req: email_pb2.SendRequest) -> email_pb2.SendResponse:
        message_id = self._adapter.send(
            to_email=req.to_email if req.HasField("to_email") else None,
            subject=req.subject,
            text_body=req.text_body,
            html_body=req.html_body if req.HasField("html_body") else None,
            from_email=req.from_email,
            from_name=req.from_name if req.HasField("from_name") else None,
            reply_to=req.reply_to if req.HasField("reply_to") else None,
            attachments=_pb_to_attachments(list(req.attachments)),
            to_emails=list(req.to_emails) if req.to_emails else None,
            cc_emails=list(req.cc_emails) if req.cc_emails else None,
        )
        response = email_pb2.SendResponse()
        if message_id is not None:
            response.message_id = message_id
        return response

    async def _handle_list_sent(self, request: Request) -> None:
        await self._handle(
            request,
            email_pb2.ListSentRequest,
            email_pb2.ListSentResponse,
            self._call_list_sent,
        )

    def _call_list_sent(
        self, req: email_pb2.ListSentRequest
    ) -> email_pb2.ListSentResponse:
        summaries = self._adapter.list_sent(
            limit=req.limit, before=req.before if req.HasField("before") else None
        )
        return email_pb2.ListSentResponse(
            messages=email_pb2.SentEmailSummaries(
                messages=[_summary_to_pb(s) for s in summaries]
            )
        )

    async def _handle_get_sent(self, request: Request) -> None:
        await self._handle(
            request,
            email_pb2.GetSentRequest,
            email_pb2.GetSentResponse,
            self._call_get_sent,
        )

    def _call_get_sent(
        self, req: email_pb2.GetSentRequest
    ) -> email_pb2.GetSentResponse:
        sent: SentEmail = self._adapter.get_sent(req.message_id)
        return email_pb2.GetSentResponse(
            message=email_pb2.SentEmail(
                summary=_summary_to_pb(sent.summary), raw=sent.raw
            )
        )

    async def _handle_delete_sent(self, request: Request) -> None:
        await self._handle(
            request,
            email_pb2.DeleteSentRequest,
            email_pb2.DeleteSentResponse,
            self._call_delete_sent,
        )

    def _call_delete_sent(
        self, req: email_pb2.DeleteSentRequest
    ) -> email_pb2.DeleteSentResponse:
        self._adapter.delete_sent(req.message_id)
        return email_pb2.DeleteSentResponse()
