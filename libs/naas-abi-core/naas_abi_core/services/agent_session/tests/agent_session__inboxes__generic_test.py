"""The contracts of the two ports that send a wait to an inbox: ``WaitNotifier``
(a permission or a question of a session) and ``AccessRequestInbox`` (a
connection that a sandbox asks for).

Each adapter's test subclasses ``GenericWaitNotifierTest`` or
``GenericAccessRequestInboxTest`` and gives its adapter and ``open_keys``, the
items that are open now. The recording adapters are the doubles of the other
tests: they pass the same tests as the notification adapters that they stand for.
The adapters that send nothing (``...Noop...``) have one test: they never fail."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import CallContext, use_call_context, user
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    AccessRequest,
    AccessRequestInbox,
)
from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
    AccessRequestInboxNoopAdapter,
    AccessRequestInboxNotificationAdapter,
    AccessRequestInboxRecordingAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    WaitNotifierNoopAdapter,
    WaitNotifierRecordingAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.WaitNotifierNotificationAdapter import (
    WaitNotifierNotificationAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Session,
    WaitNotifier,
)
from naas_abi_core.services.agent_session.tests.agent_session__access_request_store__generic_test import (
    a_request,
)
from naas_abi_core.services.agent_session.tests.port_support import PROJECT, a_session
from naas_abi_core.services.agent_session.tests.support import FAKE, catalog
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import OpenGate
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)


def an_inbox() -> NotificationService:
    return NotificationService(
        NotificationMemoryStore(),
        gate=OpenGate(),
        vapid_store=MemoryVapidKeyStore(),
        push_runner=lambda work: work(),
    )


class Wired:
    """The services an inbox adapter is wired with."""

    def __init__(self, notification: Any, iam: Any = None) -> None:
        self.notification, self.iam = notification, iam

    def notification_available(self) -> bool:
        return self.notification is not None

    def iam_available(self) -> bool:
        return self.iam is not None


class Broken:
    """A notification service that answers nothing."""

    def __getattr__(self, name: str) -> Any:
        raise RuntimeError("the inbox does not answer")


def open_items(inbox: NotificationService, person: str) -> list[Any]:
    with use_call_context(CallContext(principal=user(person))):
        return inbox.list_needs_you().items


# -- a session's waits ----------------------------------------------------------------


class GenericWaitNotifierTest:
    @pytest.fixture
    def waits(self) -> WaitNotifier:
        raise NotImplementedError

    def open_keys(self, session: Session) -> list[str]:
        """The keys of the session's owner's open items."""
        raise NotImplementedError

    @staticmethod
    def key(session: Session, request_id: str) -> str:
        return f"agent_session/{session.id}/{request_id}"

    def test_each_wait_is_one_item_until_its_close(self, waits):
        session = a_session()
        waits.open(session, "r1", EventKind.PERMISSION, "rm -rf")
        waits.open(session, "r2", EventKind.QUESTION, "Which one?")
        assert sorted(self.open_keys(session)) == [
            self.key(session, "r1"),
            self.key(session, "r2"),
        ]
        waits.close(session, "r1")
        assert self.open_keys(session) == [self.key(session, "r2")]
        waits.close(session, "r2")
        assert self.open_keys(session) == []

    def test_an_open_or_a_close_done_again_changes_nothing(self, waits):
        session = a_session()
        waits.open(session, "r1", EventKind.PERMISSION, "rm -rf")
        waits.open(session, "r1", EventKind.PERMISSION, "rm -rf")
        assert self.open_keys(session) == [self.key(session, "r1")]
        waits.close(session, "r1")
        waits.close(session, "r1")
        waits.close(session, "never-opened")
        assert self.open_keys(session) == []

    def test_a_wait_that_another_service_took_opens_no_item(self, waits):
        session = a_session(container=PROJECT, taken_requests=("r1",))
        waits.open(session, "r1", EventKind.PERMISSION, "rm -rf")
        waits.open(session, "r2", EventKind.PERMISSION, "ls")
        assert self.open_keys(session) == [self.key(session, "r2")]
        waits.close(session, "r1")
        assert self.open_keys(session) == [self.key(session, "r2")]

    @pytest.mark.anyio
    async def test_a_taker_is_asked_for_a_session_of_a_project_only(self, waits):
        asked: list[str] = []

        async def takes(session: Session) -> bool:
            asked.append(session.id)
            return True

        assert await waits.taken(a_session(container=PROJECT)) is False  # none bound
        waits.take_with(takes)
        assert await waits.taken(a_session("in-project", container=PROJECT)) is True
        assert await waits.taken(a_session("in-workspace")) is False
        assert asked == ["in-project"]

        async def fails(session: Session) -> bool:
            raise RuntimeError("the work service does not answer")

        waits.take_with(fails)
        assert await waits.taken(a_session(container=PROJECT)) is False

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"


class TestWaitNotifierRecording(GenericWaitNotifierTest):
    @pytest.fixture
    def waits(self) -> WaitNotifier:
        self.adapter = WaitNotifierRecordingAdapter()
        return self.adapter

    def open_keys(self, session: Session) -> list[str]:
        return sorted(self.adapter.open_keys)


class TestWaitNotifierNotification(GenericWaitNotifierTest):
    @pytest.fixture
    def waits(self) -> WaitNotifier:
        self.inbox = an_inbox()
        adapter = WaitNotifierNotificationAdapter(catalog(FAKE))
        adapter.wire_services(Wired(self.inbox))
        return adapter

    def open_keys(self, session: Session) -> list[str]:
        return [item.key for item in open_items(self.inbox, session.owner)]


def _notifier(notification: Any) -> WaitNotifier:
    adapter = WaitNotifierNotificationAdapter(catalog(FAKE))
    adapter.wire_services(Wired(notification))
    return adapter


@pytest.mark.parametrize(
    "waits",
    [WaitNotifierNoopAdapter(), _notifier(None), _notifier(Broken())],
    ids=["noop", "no inbox", "an inbox that fails"],
)
def test_a_wait_with_no_inbox_never_fails(waits: WaitNotifier):
    waits.open(a_session(), "r1", EventKind.PERMISSION, "rm -rf")
    waits.close(a_session(), "r1")


# -- a sandbox's requests -------------------------------------------------------------


class GenericAccessRequestInboxTest:
    @pytest.fixture
    def inbox(self) -> AccessRequestInbox:
        raise NotImplementedError

    def open_keys(self) -> list[str]:
        """The keys of the approver's open items."""
        raise NotImplementedError

    @staticmethod
    def key(request: AccessRequest) -> str:
        return f"agent_session/access/{request.id}"

    def test_each_request_is_one_item_until_its_close(self, inbox):
        first, second = a_request("chunk-1"), a_request("chunk-2", host="b.example.com")
        inbox.open(first)
        inbox.open(second)
        assert sorted(self.open_keys()) == sorted([self.key(first), self.key(second)])
        inbox.close(first)
        assert self.open_keys() == [self.key(second)]
        inbox.close(second)
        assert self.open_keys() == []

    def test_an_open_or_a_close_done_again_changes_nothing(self, inbox):
        request = a_request()
        inbox.open(request)
        inbox.open(request)
        assert self.open_keys() == [self.key(request)]
        inbox.close(request)
        inbox.close(request)
        inbox.close(a_request("never-opened"))
        assert self.open_keys() == []

    def test_an_answered_request_closes_its_item(self, inbox):
        """The close names the request as it is after its answer."""
        request = a_request()
        inbox.open(request)
        inbox.close(replace(request, version=request.version + 1))
        assert self.open_keys() == []


class TestAccessRequestInboxRecording(GenericAccessRequestInboxTest):
    @pytest.fixture
    def inbox(self) -> AccessRequestInbox:
        self.adapter = AccessRequestInboxRecordingAdapter()
        return self.adapter

    def open_keys(self) -> list[str]:
        return sorted(self.adapter.open_keys)


class TestAccessRequestInboxNotification(GenericAccessRequestInboxTest):
    @pytest.fixture
    def inbox(self) -> AccessRequestInbox:
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        h = IAMHarness(iam)
        h.register("ws-1")
        self.approver = h.user("ann")
        h.user("bob")  # may answer nothing: no item
        h.grant(
            self.approver.id, statement("Allow", ["agent_session:ApproveAccess"], ["*"])
        )
        self.service = an_inbox()
        adapter = AccessRequestInboxNotificationAdapter(
            lambda container: f"{container}/agent_session:sandbox_policy/main"
        )
        adapter.wire_services(Wired(self.service, iam))
        return adapter

    def open_keys(self) -> list[str]:
        return [item.key for item in open_items(self.service, self.approver.id)]


def _request_inbox(notification: Any) -> AccessRequestInbox:
    adapter = AccessRequestInboxNotificationAdapter(lambda container: "x")
    adapter.wire_services(Wired(notification, Broken()))
    return adapter


@pytest.mark.parametrize(
    "inbox",
    [AccessRequestInboxNoopAdapter(), _request_inbox(None), _request_inbox(Broken())],
    ids=["noop", "no inbox", "an inbox that fails"],
)
def test_a_request_with_no_inbox_never_fails(inbox: AccessRequestInbox):
    inbox.open(a_request())
    inbox.close(a_request())
