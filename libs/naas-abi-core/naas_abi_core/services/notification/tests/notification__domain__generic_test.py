"""The ``INotificationDomain`` contract: the service in process, and the NATS
client over a local ``nats-server``. Each adapter's test subclasses
``GenericNotificationDomainTest`` and gives ``inbox``, what a caller holds of
``owner``, the service. Needs ``nats-server`` on ``PATH``."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    PrimaryServer,
    contract_iam,
    nats_server,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.notification.adapters.primary.notification__primary_adapter__NATS import (
    NotificationPrimaryAdapterNATS,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationSecondaryAdapterNATSClient import (
    NotificationSecondaryAdapterNATSClient,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MENTIONS,
    NEEDS_YOU,
    Counts,
    DeviceNotFound,
    INotificationDomain,
    InvalidNotification,
    NotClosable,
    NotificationNotFound,
    Preferences,
    PushDevice,
    Switches,
)
from naas_abi_core.services.notification.NotificationService_test import (
    ENDPOINT,
    browser_keys,
)
from naas_abi_core.services.notification.tests.notification_authorization_test import (
    owner_service,
    via_api,
)

ENGINE = "engine"
WORKSPACE = "abi:nexus:organization/org-1/nexus:workspace/ws-1"


class GenericNotificationDomainTest:
    @pytest.fixture
    def people(self) -> IAMHarness:
        return IAMHarness(contract_iam())

    @pytest.fixture
    def owner(self, people: IAMHarness) -> Any:
        return owner_service(people.iam)

    @pytest.fixture
    def bob(self, people: IAMHarness) -> str:
        return people.user("bob").id

    @pytest.fixture
    def carol(self, people: IAMHarness) -> str:
        return people.user("carol").id

    @pytest.fixture
    def inbox(self, owner: Any) -> INotificationDomain:
        """As ``api`` holds it, for the user of the call."""
        raise NotImplementedError

    @pytest.fixture
    def producer(self, owner: Any) -> INotificationDomain:
        """As ``engine`` holds it."""
        raise NotImplementedError

    @staticmethod
    def tell(producer: Any, people: list[str], key: str, **fields: Any) -> list[str]:
        given = {"title": "Approve", "body": "", "link": "/workspace/ws-1", **fields}
        category = given.pop("category", NEEDS_YOU)
        with as_service_account(ENGINE):
            return producer.notify(people, category, key, **given)

    def test_an_item_reads_as_it_was_given(self, owner, inbox, producer, bob):
        [item_id] = self.tell(
            producer,
            [bob],
            "run-1",
            title="Approuver l'été",
            body="Two\nlines",
            link="/workspace/ws-1/x?a=1",
            container=WORKSPACE,
            closable_by_recipient=True,
        )
        with use_call_context(via_api(bob)):
            item = inbox.get(item_id)
            assert (item.title, item.body, item.link) == (
                "Approuver l'été",
                "Two\nlines",
                "/workspace/ws-1/x?a=1",
            )
            assert (item.container, item.closable_by_recipient) == (WORKSPACE, True)
            assert (item.recipient, item.key, item.source) == (bob, "run-1", ENGINE)
            assert self.shown(item) == self.shown(owner.get(item_id))
            assert [self.shown(i) for i in inbox.list_needs_you().items] == [
                self.shown(item)
            ]

    @staticmethod
    def shown(item: Any) -> Any:
        """What a person's client shows: not the email's own book-keeping, nor
        the store's version."""
        return replace(
            item, email_due_at=None, emailed_at=None, email_attempts=0, version=0
        )

    def test_an_item_with_no_container_has_none(self, inbox, producer, bob):
        [item_id] = self.tell(producer, [bob], "run-1")
        with use_call_context(via_api(bob)):
            item = inbox.get(item_id)
        assert item.container is None and item.closable_by_recipient is False

    def test_one_item_for_each_recipient_and_key(self, inbox, producer, bob, carol):
        first = self.tell(producer, [bob, carol], "run-1")
        assert len(set(first)) == 2
        assert self.tell(producer, [bob, carol], "run-1", title="Again") == first
        with as_service_account(ENGINE):
            assert producer.close("run-1") == 2
            assert producer.close("run-1") == 0
        with use_call_context(via_api(bob)):
            assert inbox.list_needs_you().items == []
            [closed] = inbox.list_recent().items
            assert closed.title == "Again" and closed.closed_at is not None

    def test_the_pages_and_their_order(self, inbox, producer, bob):
        waits = [self.tell(producer, [bob], f"w{n}")[0] for n in range(3)]
        news = [
            self.tell(producer, [bob], f"m{n}", category=MENTIONS)[0] for n in range(3)
        ]
        with use_call_context(via_api(bob)):
            for listed, wanted in (
                (inbox.list_needs_you, waits),
                (inbox.list_recent, news[::-1]),
            ):
                first = listed(limit=2)
                assert [i.id for i in first.items] == wanted[:2] and first.cursor
                rest = listed(limit=2, cursor=first.cursor)
                assert [i.id for i in rest.items] == wanted[2:]
                assert rest.cursor is None

    def test_the_counts_and_the_marks(self, inbox, producer, bob):
        ids = [self.tell(producer, [bob], f"w{n}")[0] for n in range(3)]
        with use_call_context(via_api(bob)):
            assert inbox.counts() == Counts(open_waits=3, unread=3)
            assert inbox.mark_read(ids[:1]) == 1
            assert inbox.mark_read(ids[:1]) == 0
            assert inbox.get(ids[0]).read_at is not None
            assert inbox.mark_read(all=True) == 2
            assert inbox.counts() == Counts(open_waits=3, unread=0)

    def test_a_recipient_closes_only_a_wait_that_they_may(self, inbox, producer, bob):
        [closable] = self.tell(producer, [bob], "a", closable_by_recipient=True)
        [other] = self.tell(producer, [bob], "b")
        with use_call_context(via_api(bob)):
            assert inbox.close_wait(closable).closed_at is not None
            for refused in (closable, other):
                with pytest.raises(NotClosable):
                    inbox.close_wait(refused)
            assert [i.id for i in inbox.list_needs_you().items] == [other]

    def test_the_preferences(self, inbox, bob, carol):
        off = Switches(email=False, push=False)
        with use_call_context(via_api(bob)):
            before = inbox.get_preferences()
            assert before == before.complete() == Preferences().complete()
            changed = inbox.set_preferences(Preferences({MENTIONS: off}))
            assert changed.switches(MENTIONS) == off
            assert changed.switches(NEEDS_YOU) == before.switches(NEEDS_YOU)
            assert inbox.get_preferences() == changed
            with pytest.raises(InvalidNotification):
                inbox.set_preferences(Preferences({"no_such_category": off}))
        with use_call_context(via_api(carol)):
            assert inbox.get_preferences() == before

    def test_the_devices(self, owner, inbox, bob, carol):
        public, secret = browser_keys()
        with use_call_context(via_api(bob)):
            key = inbox.vapid_public_key()
            added = inbox.add_device(ENDPOINT, public, secret, "Laptop")
            assert (added.endpoint, added.label) == (ENDPOINT, "Laptop")
            assert added.application_server_key == key and added.works_with(key)
            assert self.listed(inbox.list_devices()) == self.listed(
                owner.list_devices()
            )
            with pytest.raises(InvalidNotification):
                inbox.add_device("http://not-a-push-service.example", public, secret)
        with use_call_context(via_api(carol)):
            assert inbox.list_devices() == []
            with pytest.raises(DeviceNotFound):
                inbox.remove_device(added.id)
        with use_call_context(via_api(bob)):
            inbox.remove_device(added.id)
            assert inbox.list_devices() == []

    @staticmethod
    def listed(devices: list[PushDevice]) -> list[PushDevice]:
        """What the device list shows. The browser's keys stay with the service."""
        return [
            replace(d, recipient="", p256dh="", auth="", version=0) for d in devices
        ]

    def test_a_test_item_is_a_wait_that_its_person_closes(self, inbox, bob):
        with use_call_context(via_api(bob)):
            item = inbox.send_test()
            assert item.recipient == bob and item.is_wait
            assert inbox.close_wait(item.id).id == item.id

    def test_an_item_of_someone_else_is_not_found(self, inbox, producer, bob, carol):
        [item_id] = self.tell(producer, [bob], "a", closable_by_recipient=True)
        with use_call_context(via_api(carol)):
            for named in (item_id, "no-such-item"):
                with pytest.raises(NotificationNotFound):
                    inbox.get(named)
                with pytest.raises(NotificationNotFound):
                    inbox.close_wait(named)
            assert inbox.mark_read([item_id]) == 0
            assert inbox.counts() == Counts(open_waits=0, unread=0)

    def test_what_a_producer_may_not_give(self, producer, bob):
        for wrong in (
            {"category": "no_such_category"},
            {"title": ""},
            {"title": "x" * 5000},
            {"link": "https://elsewhere.example"},
        ):
            with pytest.raises(InvalidNotification):
                self.tell(producer, [bob], "a", **wrong)


class TestNotificationService(GenericNotificationDomainTest):
    @pytest.fixture
    def inbox(self, owner: Any) -> INotificationDomain:
        return owner

    @pytest.fixture
    def producer(self, owner: Any) -> INotificationDomain:
        return owner


class TestNotificationNATSClient(GenericNotificationDomainTest):
    @pytest.fixture(scope="class")
    def nats_url(self) -> Iterator[str]:
        with nats_server() as url:
            yield url

    @pytest.fixture
    def served(self, owner: Any, nats_url: str) -> Iterator[str]:
        server = PrimaryServer(
            nats_url, NotificationPrimaryAdapterNATS(owner, JWT_SECRET)
        )
        server.start()
        yield nats_url
        server.stop()

    @staticmethod
    def client(url: str, identity: str) -> Iterator[INotificationDomain]:
        client = NotificationSecondaryAdapterNATSClient(
            url, TEST_TOKENS.source(identity)
        )
        yield client
        client.transport.close()

    @pytest.fixture
    def inbox(self, served: str) -> Iterator[INotificationDomain]:
        yield from self.client(served, "api")

    @pytest.fixture
    def producer(self, served: str) -> Iterator[INotificationDomain]:
        yield from self.client(served, ENGINE)
