"""The notification service authorizes every operation, in process and over
NATS alike: a user reaches only their own inbox, never ``Notify`` or
``Close``; the engine (core services) does."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    AuthorizationContract,
    PrimaryServer,
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.notification.adapters.primary.notification__primary_adapter__NATS import (
    NotificationPrimaryAdapterNATS,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationSecondaryAdapterNATSClient import (
    NotificationSecondaryAdapterNATSClient,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MENTIONS,
    NEEDS_YOU,
    DeviceNotFound,
    NotificationNotFound,
    OpenGate,
    Preferences,
    Switches,
)
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)
from naas_abi_core.services.notification.webpush import (
    b64url_encode,
    generate_vapid_keys,
)

SOMEONE = "someone"


def owner_service(iam) -> NotificationService:
    return wire(
        NotificationService(
            NotificationMemoryStore(),
            gate=OpenGate(),
            vapid_store=MemoryVapidKeyStore(),
            push_runner=lambda work: work(),
        ),
        iam,
    )


def wait_for(service, recipients, key="approve-1") -> list[str]:
    return service.notify(
        list(recipients), NEEDS_YOU, key, "Approve the plan", "", "/workspace/w1"
    )


# -- the producer actions, by the shared contract ---------------------------------------


class NotificationContract(AuthorizationContract):
    @pytest.fixture
    def owner(self, contract_iam, tmp_path):
        return owner_service(contract_iam)

    def primary(self, owner):
        return NotificationPrimaryAdapterNATS(owner, JWT_SECRET)

    def facade(self, nats_url, identity):
        return NotificationSecondaryAdapterNATSClient(
            nats_url, TEST_TOKENS.source(identity)
        )

    def close_facade(self, facade):
        facade.transport.close()


class TestNotify(NotificationContract):
    ACTION = "notification:Notify"

    def resource(self, owner):
        return f"abi:notification:inbox/{SOMEONE}"

    def call(self, service):
        assert len(wait_for(service, [SOMEONE])) == 1


class TestClose(NotificationContract):
    ACTION = "notification:Close"

    def prepare(self, owner):
        wait_for(owner, [SOMEONE])

    def resource(self, owner):
        return owner._guard.name("service")

    def call(self, service):
        service.close("approve-1")


# -- a user's own inbox, in process and over NATS ------------------------------------------


@contextmanager
def transport(kind: str, owner: NotificationService, identity: str) -> Iterator[Any]:
    """The service as a caller holds it: the owner, or a facade over NATS."""
    if kind == "in_process":
        yield owner
        return
    with nats_server() as url:
        server = PrimaryServer(url, NotificationPrimaryAdapterNATS(owner, JWT_SECRET))
        server.start()
        facade = NotificationSecondaryAdapterNATSClient(
            url, TEST_TOKENS.source(identity)
        )
        try:
            yield facade
        finally:
            facade.transport.close()
            server.stop()


def via_api(principal_id: str) -> CallContext:
    return CallContext(
        principal=Principal(id="api", kind="service_account", name="api"),
        on_behalf_of=Principal(id=principal_id, kind="user"),
    )


@pytest.fixture
def h():
    return IAMHarness(contract_iam())


@pytest.fixture
def owner(h):
    return owner_service(h.iam)


@pytest.fixture(params=["in_process", "nats"])
def kind(request):
    return request.param


def test_a_user_reads_only_their_own_inbox(h, owner, kind):
    bob, carol = h.user("bob"), h.user("carol")
    with as_service_account("engine"):
        [carols] = wait_for(owner, [carol.id])
        wait_for(owner, [bob.id], key="bob-1")
    with transport(kind, owner, "api") as service:
        with use_call_context(via_api(bob.id)):
            [mine] = service.list_needs_you().items
            assert mine.recipient == bob.id
            assert service.counts().open_waits == 1
            with pytest.raises(NotificationNotFound):
                service.get(carols)
            with pytest.raises(NotificationNotFound):
                service.close_wait(carols)
            assert service.mark_read([carols]) == 0
            prefs = service.set_preferences(
                Preferences({MENTIONS: Switches(email=False, push=False)})
            )
            assert prefs.switches(MENTIONS) == Switches(email=False, push=False)
            test = service.send_test()
            assert test.recipient == bob.id and test.closable_by_recipient
            assert not service.close_wait(test.id).closed_at is None
            key = service.vapid_public_key()
            assert service.list_devices() == []
            p256dh = generate_vapid_keys().public_key  # any P-256 point
            device = service.add_device(
                "https://fcm.googleapis.com/fcm/send/b1",
                p256dh,
                b64url_encode(b"0123456789abcdef"),
                "Laptop",
            )
            assert device.application_server_key == key and device.auth == ""
            assert [d.id for d in service.list_devices()] == [device.id]
        with use_call_context(via_api(carol.id)):
            assert service.list_devices() == []
            with pytest.raises(DeviceNotFound):
                service.remove_device(device.id)
            assert service.get(carols).is_unread
            assert service.get_preferences().switches(MENTIONS) == Switches(True, True)


def test_a_user_cannot_notify_or_close_by_key(h, owner, kind):
    bob, carol = h.user("bob"), h.user("carol")
    with as_service_account("engine"):
        wait_for(owner, [carol.id])
    with (
        transport(kind, owner, "api") as service,
        use_call_context(via_api(bob.id)),
    ):
        for recipients in ([carol.id], [bob.id]):
            with pytest.raises((ResourceNotFoundError, PermissionDeniedError)):
                wait_for(service, recipients, key="spoof")
        with pytest.raises((ResourceNotFoundError, PermissionDeniedError)):
            service.close("approve-1")
    with as_service_account("engine"):
        assert owner.close("approve-1") == 1  # still open: the user closed nothing


def test_the_engine_notifies_and_closes(h, owner, kind):
    bob, carol = h.user("bob"), h.user("carol")
    with transport(kind, owner, "engine") as service, as_service_account("engine"):
        assert len(wait_for(service, [bob.id, carol.id])) == 2
        assert service.close("approve-1") == 2


def test_a_module_notifies_only_with_a_grant(h, owner, kind):
    """A service account holds Notify only through a policy (an approved
    manifest gives it one)."""
    from naas_abi_core.services.iam.tests.iam_harness import statement

    module = h.service_account("module/acme/approvals")
    bob = h.user("bob")
    context = CallContext(
        principal=Principal(id=module.id, kind="service_account", name=module.name)
    )
    call: Callable[[Any], Any] = lambda service: wait_for(service, [bob.id])
    with transport(kind, owner, module.name or module.id) as service:
        with (
            use_call_context(context),
            pytest.raises((ResourceNotFoundError, PermissionDeniedError)),
        ):
            call(service)
        h.grant(
            module.id,
            statement(
                "Allow",
                ["notification:Notify", "notification:Close"],
                ["abi:notification:*"],
            ),
        )
        with use_call_context(context):
            assert len(call(service)) == 1
            assert service.close("approve-1") == 1
