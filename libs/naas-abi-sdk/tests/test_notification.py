"""The notification facade: a module notifies and closes by key."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from naas_abi_proto.notification.v1 import notification_pb2 as pb

from naas_abi_sdk.module import ModuleDependencies
from naas_abi_sdk.permissions import default_manifest
from naas_abi_sdk.services import NotificationService, service_proxy
from naas_abi_sdk.services.errors import PermissionDenied
from naas_abi_sdk.services.notification import NEEDS_YOU
from naas_abi_sdk.transport import RPCError


def test_notify_sends_the_request_and_returns_the_kept_ids():
    client = AsyncMock()
    client.notify.return_value = pb.NotifyResponse(
        ids=pb.NotificationIds(ids=["a1", "b2"])
    )
    service = service_proxy("notification", client, None)
    assert isinstance(service, NotificationService)

    ids = asyncio.run(
        service.notify(
            ["user-1", "user-2"],
            NEEDS_YOU,
            "approval:42",
            "Approve the deploy",
            "The agent waits for your answer.",
            "/workspace/w1/approvals/42",
            container="abi:nexus:organization/o/workspace/w1",
        )
    )

    assert ids == ["a1", "b2"]
    request = client.notify.call_args.args[0]
    assert isinstance(request, pb.NotifyRequest)
    assert list(request.recipients) == ["user-1", "user-2"]
    assert (request.category, request.key) == (NEEDS_YOU, "approval:42")
    assert request.link == "/workspace/w1/approvals/42"
    assert request.container == "abi:nexus:organization/o/workspace/w1"
    assert request.closable_by_recipient is False


def test_notify_with_the_feature_off_returns_no_ids():
    client = AsyncMock()
    client.notify.return_value = pb.NotifyResponse(ids=pb.NotificationIds())
    service = NotificationService(client)
    ids = asyncio.run(service.notify(["u"], NEEDS_YOU, "k", "T", "", "/"))
    assert ids == []
    assert not client.notify.call_args.args[0].HasField("container")


def test_close_by_key_returns_how_many_closed():
    client = AsyncMock()
    client.close.return_value = pb.CloseResponse(closed=3)
    service = NotificationService(client)
    assert asyncio.run(service.close("approval:42")) == 3
    assert client.close.call_args.args[0].key == "approval:42"


def test_a_refusal_raises_the_domain_error():
    client = AsyncMock()
    client.close.side_effect = RPCError("PERMISSION_DENIED", "no Close")
    with pytest.raises(PermissionDenied):
        asyncio.run(NotificationService(client).close("k"))


def test_the_default_manifest_asks_for_notify_and_close_only():
    manifest = default_manifest(ModuleDependencies(services=("notification",)))
    [statement] = [s for s in manifest["statements"] if s["sid"] == "UseNotification"]
    assert statement["actions"] == ["notification:Notify", "notification:Close"]
