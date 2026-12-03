"""The notification domain: idempotent notify, close by key, read and email
due, preferences, the gate, push and the jobs."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from naas_abi_core.engine.call_context import CallContext, use_call_context, user
from naas_abi_core.services.email.adapters.secondary.FilesystemAdapter import (
    FilesystemAdapter,
)
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    EngineEmailSender,
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationJobs import NotificationJobs
from naas_abi_core.services.notification.NotificationPorts import (
    AGENT_FINISHED,
    DEFAULT_PREFERENCES,
    MENTIONS,
    NEEDS_YOU,
    SECURITY,
    ClosedGate,
    Counts,
    DeviceNotFound,
    InvalidNotification,
    NotClosable,
    NotificationNotFound,
    NotificationsDisabled,
    OpenGate,
    Preferences,
    PushResult,
    Switches,
)
from naas_abi_core.services.notification.NotificationService import (
    SETTINGS_LINE,
    TEST_LINK,
    NotificationService,
)
from naas_abi_core.services.notification.webpush import (
    b64url_encode,
    generate_vapid_keys,
)

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


def browser_keys() -> tuple[str, str]:
    """A browser subscription's keys: a P-256 public key and a 16-byte secret."""
    from naas_abi_core.services.notification.webpush import b64url_decode

    public = generate_vapid_keys().public_key
    assert len(b64url_decode(public)) == 65
    return public, b64url_encode(b"0123456789abcdef")


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class FakePush:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict, str]] = []
        self.outcome = "sent"

    def send(self, device, message, vapid, subject):
        self.sent.append((device.id, json.loads(message.payload), message.urgency))
        return PushResult(self.outcome, 201 if self.outcome == "sent" else 410)


class FakePublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str, str | None, Counts]] = []

    def publish(self, recipient, change, notification_id, counts):
        self.messages.append((recipient, change, notification_id, counts))

    def changes(self, recipient: str = "bob") -> list[str]:
        return [m[1] for m in self.messages if m[0] == recipient]


class FakeEmail:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, recipient, subject, text):
        self.sent.append((recipient, subject, text))
        return True


@contextmanager
def as_user(principal_id: str):
    with use_call_context(CallContext(principal=user(principal_id))):
        yield


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def push():
    return FakePush()


@pytest.fixture
def live():
    return FakePublisher()


@pytest.fixture
def mail():
    return FakeEmail()


@pytest.fixture
def service(clock, push, live, mail):
    return NotificationService(
        NotificationMemoryStore(),
        push_sender=push,
        email=mail,
        publisher=live,
        gate=OpenGate(),
        vapid_store=MemoryVapidKeyStore(),
        clock=clock,
        push_runner=lambda work: work(),
        base_url="https://nexus.example",
    )


def notify(service, recipients=("bob",), key="approve-1", **values):
    arguments = {
        "category": NEEDS_YOU,
        "key": key,
        "title": "Approve the plan",
        "body": "The agent waits for your answer.",
        "link": "/workspace/w1/sessions/s1",
        **values,
    }
    return service.notify(list(recipients), **arguments)


def add_device(service, who="bob", endpoint=ENDPOINT):
    p256dh, auth = browser_keys()
    with as_user(who):
        return service.add_device(endpoint, p256dh, auth, "Laptop")


# -- notify --------------------------------------------------------------------------


def test_a_second_notify_with_the_same_key_sends_nothing_again(service, push, live):
    add_device(service)
    first = notify(service)
    again = notify(service)
    assert first == again and len(first) == 1
    assert len(push.sent) == 1
    assert live.changes() == ["created"]
    with as_user("bob"):
        assert service.counts() == Counts(open_waits=1, unread=1)


def test_a_second_notify_updates_the_text_of_an_open_item(service, push, live):
    add_device(service)
    notify(service)
    notify(service, title="Approve the new plan")
    with as_user("bob"):
        [item] = service.list_needs_you().items
    assert item.title == "Approve the new plan"
    assert len(push.sent) == 1
    assert live.changes() == ["created", "updated"]


def test_notify_after_close_changes_nothing(service, live):
    notify(service)
    assert service.close("approve-1") == 1
    assert notify(service, title="Again") == []
    with as_user("bob"):
        assert service.list_needs_you().items == []
        [item] = service.list_recent().items
    assert item.title == "Approve the plan" and not item.is_open


def test_close_by_key_closes_the_item_for_each_recipient(service, live):
    notify(service, recipients=("bob", "carol", "dave"))
    notify(service, recipients=("bob",), key="other")
    assert service.close("approve-1") == 3
    assert service.close("approve-1") == 0
    for who in ("carol", "dave"):
        with as_user(who):
            assert service.counts() == Counts(open_waits=0, unread=0)
            [item] = service.list_recent().items
            assert item.closed_at == service._clock()
    with as_user("bob"):
        assert [i.key for i in service.list_needs_you().items] == ["other"]
    assert live.changes("carol") == ["created", "closed"]


def test_mark_read_and_close_clear_the_email_due(service, clock):
    notify(service, key="a")
    notify(service, key="b")
    notify(service, key="c", category=MENTIONS)
    store = service.adapter
    assert all(
        store.get(i).email_due_at == T0 + timedelta(minutes=15)
        for i in [x.id for x in store.unread("bob", 10)]
    )
    with as_user("bob"):
        waits = {i.key: i for i in service.list_needs_you().items}
        a, b = waits["a"], waits["b"]
        assert service.mark_read([a.id]) == 1
        assert service.mark_read([a.id]) == 0  # read already
    service.close("b")
    assert store.get(a.id).email_due_at is None and store.get(a.id).read_at == T0
    assert store.get(b.id).email_due_at is None
    with as_user("bob"):
        assert service.mark_read(all=True) == 1  # c
        assert service.counts() == Counts(open_waits=1, unread=0)


def test_the_preference_defaults(service):
    assert DEFAULT_PREFERENCES.categories == {
        NEEDS_YOU: Switches(email=True, push=True),
        AGENT_FINISHED: Switches(email=False, push=True),
        MENTIONS: Switches(email=True, push=True),
        SECURITY: Switches(email=True, push=True),
    }
    with as_user("bob"):
        assert service.get_preferences() == DEFAULT_PREFERENCES
        changed = service.set_preferences(
            Preferences({MENTIONS: Switches(email=False, push=False)})
        )
        assert changed.switches(MENTIONS) == Switches(email=False, push=False)
        assert changed.switches(NEEDS_YOU) == Switches(email=True, push=True)
        assert service.get_preferences() == changed
        with pytest.raises(InvalidNotification):
            service.set_preferences(Preferences({"digest": Switches(True, True)}))
    with as_user("carol"):
        assert service.get_preferences() == DEFAULT_PREFERENCES


def test_switches_decide_the_email_and_the_push(service, push):
    add_device(service)
    notify(service, key="done", category=AGENT_FINISHED)  # email off by default
    with as_user("bob"):
        service.set_preferences(
            Preferences({MENTIONS: Switches(email=True, push=False)})
        )
    notify(service, key="mention", category=MENTIONS)
    store = service.adapter
    by_key = {i.key: i for i in store.unread("bob", 10)}
    assert by_key["done"].email_due_at is None
    assert by_key["mention"].email_due_at is not None
    assert [p[1]["category"] for p in push.sent] == [AGENT_FINISHED]


def test_with_the_gate_closed_nothing_is_kept_or_sent(clock, push, live, mail):
    service = NotificationService(
        NotificationMemoryStore(),
        push_sender=push,
        email=mail,
        publisher=live,
        vapid_store=MemoryVapidKeyStore(),
        clock=clock,
        push_runner=lambda work: work(),
    )
    assert isinstance(service._gate, ClosedGate)  # nothing wired: closed
    add_device(service)
    assert notify(service) == []
    with as_user("bob"):
        assert service.counts() == Counts(0, 0)
        with pytest.raises(NotificationsDisabled):
            service.send_test()
    clock.advance(minutes=30)
    assert service.send_due_emails() == 0
    assert push.sent == [] and live.messages == [] and mail.sent == []


def test_a_failing_gate_is_closed(service):
    class Broken:
        def enabled(self):
            raise RuntimeError("offer unavailable")

    service.configure(gate=Broken())
    assert notify(service) == []


def test_notify_checks_its_fields(service):
    for bad in (
        {"category": "digest"},
        {"key": ""},
        {"title": " "},
        {"title": "x" * 201},
        {"link": "https://elsewhere.example/x"},
        {"link": "//elsewhere.example/x"},
        {"link": "relative/path"},
    ):
        with pytest.raises(InvalidNotification):
            notify(service, **bad)
    with pytest.raises(InvalidNotification):
        service.notify([], NEEDS_YOU, "k", "t", "", "/")
    with pytest.raises(InvalidNotification):
        service.notify("bob", NEEDS_YOU, "k", "t", "", "/")  # type: ignore[arg-type]


def test_only_a_wait_is_closable_by_its_recipient(service):
    notify(service, key="plain", category=MENTIONS, closable_by_recipient=True)
    notify(service, key="locked")
    with as_user("bob"):
        items = {i.key: i for i in service.list_recent().items}
        assert not items["plain"].closable_by_recipient
        [locked] = service.list_needs_you().items
        with pytest.raises(NotClosable):
            service.close_wait(locked.id)


def test_send_test_puts_a_closable_wait_in_the_callers_inbox(service, push, live):
    add_device(service)
    with as_user("bob"):
        item = service.send_test()
        assert item.recipient == "bob" and item.category == NEEDS_YOU
        assert item.closable_by_recipient and item.link == TEST_LINK
        assert service.counts() == Counts(open_waits=1, unread=1)
        closed = service.close_wait(item.id)
        assert not closed.is_open and closed.read_at is not None
        assert service.counts() == Counts(open_waits=0, unread=0)
        with pytest.raises(NotClosable):
            service.close_wait(item.id)
        second = service.send_test()
    assert second.id != item.id  # a new key each time
    assert [p[2] for p in push.sent] == ["high", "high"]
    assert live.changes() == ["created", "closed", "created"]


def test_a_user_sees_only_their_own_items(service):
    notify(service, recipients=("carol",))
    with as_user("carol"):
        [item] = service.list_needs_you().items
    with as_user("bob"):
        assert service.list_needs_you().items == []
        with pytest.raises(NotificationNotFound):
            service.get(item.id)
        with pytest.raises(NotificationNotFound):
            service.close_wait(item.id)
        assert service.mark_read([item.id]) == 0
    with as_user("carol"):
        assert service.get(item.id).is_unread


# -- push -------------------------------------------------------------------------------


def test_the_push_payload_and_urgency(service, push):
    add_device(service)
    notify(service, title="T" * 200, body="B" * 900)
    notify(service, key="done", category=AGENT_FINISHED)
    [(device, payload, urgency), (_, _, normal)] = push.sent
    assert urgency == "high" and normal == "normal"
    assert set(payload) == {"title", "body", "link", "id", "tag", "category"}
    assert len(payload["title"]) <= 120 and len(payload["body"]) <= 240
    assert payload["tag"] == payload["id"] and payload["link"].startswith("/")
    with as_user("bob"):
        [kept] = service.list_devices()
    assert kept.id == device and kept.last_success_at == T0 and kept.failures == 0


def test_a_gone_device_is_removed(service, push):
    add_device(service)
    push.outcome = "gone"
    notify(service)
    with as_user("bob"):
        assert service.list_devices() == []


def test_add_device_checks_the_endpoint_and_keys(service):
    p256dh, auth = browser_keys()
    with as_user("bob"):
        for endpoint in (
            "http://fcm.googleapis.com/x",
            "https://intranet.example/push",
            "https://user:pw@fcm.googleapis.com/x",
        ):
            with pytest.raises(InvalidNotification):
                service.add_device(endpoint, p256dh, auth)
        with pytest.raises(InvalidNotification):
            service.add_device(ENDPOINT, "bm90IGEga2V5", auth)
        with pytest.raises(InvalidNotification):
            service.add_device(ENDPOINT, p256dh, b64url_encode(b"short"))
        device = service.add_device(
            "https://web.push.apple.com/abc", p256dh, auth, "iPhone"
        )
        # The browser's keys are kept, never given back.
        assert device.p256dh == "" and device.auth == ""
        assert device.application_server_key == service.vapid_public_key()
        again = service.add_device("https://web.push.apple.com/abc", p256dh, auth)
        assert again.id == device.id and len(service.list_devices()) == 1
        service.remove_device(device.id)
        with pytest.raises(DeviceNotFound):
            service.remove_device(device.id)


def test_the_vapid_key_is_made_once_and_kept(clock):
    keys = MemoryVapidKeyStore()
    first = NotificationService(
        NotificationMemoryStore(), vapid_store=keys, clock=clock
    )
    first.configure(gate=OpenGate())
    stored = keys.private_key
    assert stored is not None
    second = NotificationService(
        NotificationMemoryStore(), vapid_store=keys, clock=clock
    )
    with as_user("bob"):
        assert second.vapid_public_key() == first.vapid_public_key()
    assert keys.private_key == stored


def test_a_device_of_an_old_key_gets_no_push(service, push):
    add_device(service)
    service._vapid_keys = generate_vapid_keys()  # the key changed
    notify(service)
    assert push.sent == []


# -- the jobs -----------------------------------------------------------------------------


class Directory:
    def get_principal(self, principal_id):
        return SimpleNamespace(kind="user", email=f"{principal_id}@example.com")


@pytest.fixture
def mailed(tmp_path, clock, live):
    directory = tmp_path / "email"
    email = EmailService(FilesystemAdapter(directory=str(directory)))
    service = NotificationService(
        NotificationMemoryStore(),
        email=EngineEmailSender(email, Directory()),
        publisher=live,
        gate=OpenGate(),
        clock=clock,
        base_url="https://nexus.example/",
    )
    return service, directory


def emails(directory) -> list[bytes]:
    if not directory.exists():
        return []
    return [p.read_bytes() for p in sorted(directory.glob("*.eml"))]


def email_message(raw: bytes):
    from email import policy
    from email.parser import BytesParser

    return BytesParser(policy=policy.default).parsebytes(raw)


def test_one_email_after_the_delay_and_none_on_a_second_run(mailed, clock):
    service, directory = mailed
    notify(service)
    jobs = NotificationJobs(service)
    clock.advance(minutes=14)
    assert service.send_due_emails() == 0
    clock.advance(minutes=1)
    context = SimpleNamespace(log=lambda _message: None)
    assert jobs.email(context) == {"sent": 1}
    assert jobs.email(context) == {"sent": 0}
    [raw] = emails(directory)
    message = email_message(raw)
    assert message["To"] == "bob@example.com"
    assert message["Subject"] == "Approve the plan"
    text = message.get_content()
    assert "https://nexus.example/workspace/w1/sessions/s1" in text
    assert SETTINGS_LINE in text
    assert service.adapter.unread("bob", 1)[0].emailed_at == clock.now


def test_no_email_when_the_item_was_read_first(mailed, clock):
    service, directory = mailed
    notify(service)
    with as_user("bob"):
        service.mark_read(all=True)
    clock.advance(minutes=20)
    assert service.send_due_emails() == 0
    assert emails(directory) == []


def test_no_email_for_a_closed_wait_or_a_switch_turned_off(mailed, clock):
    service, directory = mailed
    notify(service, key="closed")
    notify(service, key="off", category=MENTIONS)
    service.close("closed")
    with as_user("bob"):
        service.set_preferences(
            Preferences({MENTIONS: Switches(email=False, push=True)})
        )
    clock.advance(minutes=20)
    assert service.send_due_emails() == 0
    assert emails(directory) == []
    assert service.adapter.email_due(clock.now, 10) == []


def test_a_failed_email_is_tried_again_then_stopped(clock):
    class Failing:
        calls = 0

        def send(self, recipient, subject, text):
            Failing.calls += 1
            raise RuntimeError("relay down")

    service = NotificationService(
        NotificationMemoryStore(), email=Failing(), gate=OpenGate(), clock=clock
    )
    notify(service)
    for _ in range(5):
        clock.advance(minutes=16)
        service.send_due_emails()
    assert Failing.calls == 3
    assert service.adapter.email_due(clock.now + timedelta(days=1), 10) == []


def test_cleanup_removes_old_read_or_closed_items(service, clock):
    notify(service, key="read", category=MENTIONS)
    notify(service, key="closed")
    notify(service, key="open-wait")
    notify(service, key="unread", category=MENTIONS)
    with as_user("bob"):
        read = [i for i in service.list_recent().items if i.key == "read"]
        service.mark_read([read[0].id])
    service.close("closed")
    clock.advance(days=91)
    assert service.remove_old() == 2
    with as_user("bob"):
        keys = {i.key for i in service.list_recent().items}
        keys |= {i.key for i in service.list_needs_you().items}
    assert keys == {"open-wait", "unread"}


# -- review round 1 ---------------------------------------------------------------


def test_a_long_push_payload_keeps_the_devices(service, push):
    """A link of 2000 non-ASCII characters still fits: the push drops its
    body, then its link. No device is removed."""
    add_device(service)
    notify(service, link="/w/" + "é" * 1990, body="é" * 900)
    [(_, payload, _)] = push.sent
    assert payload["link"] == "" and payload["body"] == ""
    assert payload["tag"] == payload["id"]
    with as_user("bob"):
        assert len(service.list_devices()) == 1


def test_a_payload_too_long_for_the_sender_is_a_failure_not_a_gone_device():
    from naas_abi_core.services.notification.NotificationPorts import PushMessage
    from naas_abi_core.services.notification.webpush import HttpxPushSender

    p256dh, auth = browser_keys()
    device = SimpleNamespace(
        endpoint=ENDPOINT, p256dh=p256dh, auth=auth, id="d1", recipient="bob"
    )
    result = HttpxPushSender().send(
        device,  # type: ignore[arg-type]
        PushMessage(payload=b"x" * 5000, ttl_seconds=60, urgency="normal"),
        generate_vapid_keys(),
        "mailto:ops@example.com",
    )
    assert result.outcome == "failed"
    bad = SimpleNamespace(endpoint=ENDPOINT, p256dh="bm90IGEga2V5", auth=auth)
    result = HttpxPushSender().send(
        bad,  # type: ignore[arg-type]
        PushMessage(payload=b"{}", ttl_seconds=60, urgency="normal"),
        generate_vapid_keys(),
        "mailto:ops@example.com",
    )
    assert result.outcome == "gone"


def producer(name: str):
    from naas_abi_core.engine.call_context import service_account

    return use_call_context(CallContext(principal=service_account(name)))


def test_each_producer_has_its_own_keys(service):
    with producer("module/a"):
        [a] = notify(service, key="approval:42", title="From A")
    with producer("module/b"):
        [b] = notify(service, key="approval:42", title="From B")
        assert service.close("approval:42") == 1  # its own only
    assert a != b
    with as_user("bob"):
        [open_wait] = service.list_needs_you().items
        assert open_wait.id == a and open_wait.title == "From A"
        assert open_wait.source == "module/a"
    with producer("module/a"):
        assert service.close("approval:42") == 1


def test_line_breaks_leave_the_title_key_and_label(service, mail, clock):
    [identifier] = notify(
        service, title="Approve\r\nBcc: x@example.com", key="k\n1", body="a\nb"
    )
    item = service.adapter.get(identifier)
    assert item.title == "Approve Bcc: x@example.com"
    assert item.key == "k 1" and item.body == "a\nb"
    p256dh, auth = browser_keys()
    with as_user("bob"):
        device = service.add_device(ENDPOINT, p256dh, auth, "My\nphone")
    assert device.label == "My phone"


def test_the_title_with_a_line_break_goes_by_email(tmp_path, clock, live):
    service = NotificationService(
        NotificationMemoryStore(),
        email=EngineEmailSender(
            EmailService(FilesystemAdapter(directory=str(tmp_path))), Directory()
        ),
        gate=OpenGate(),
        clock=clock,
    )
    notify(service, title="Line one\nline two")
    clock.advance(minutes=16)
    assert service.send_due_emails() == 1
    [raw] = emails(tmp_path)
    assert email_message(raw)["Subject"] == "Line one line two"


def test_a_user_of_the_nexus_login_named_by_its_nexus_id_gets_the_email(
    tmp_path, clock
):
    """Calls name a user of the old Nexus login, not linked yet, by its Nexus id:
    the inbox is kept under that id, and the email still finds the user's address."""
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.IAMService import (
        LEGACY_NEXUS_ISSUER,
        IAMService,
    )

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with as_service_account("engine"):
        iam.ensure_user(LEGACY_NEXUS_ISSUER, "user-1", email="ana@example.com")
    directory = tmp_path / "email"
    service = NotificationService(
        NotificationMemoryStore(),
        email=EngineEmailSender(
            EmailService(FilesystemAdapter(directory=str(directory))), iam
        ),
        gate=OpenGate(),
        clock=clock,
    )
    notify(service, recipients=("user-1",))
    clock.advance(minutes=16)
    with as_service_account("engine"):
        assert service.send_due_emails() == 1
    [raw] = emails(directory)
    assert email_message(raw)["To"] == "ana@example.com"


def test_a_device_removed_during_a_push_stays_removed(service, push):
    add_device(service)

    class RemovingPush(FakePush):
        def send(self, device, message, vapid, subject):
            with as_user("bob"):
                service.remove_device(device.id)  # the user, meanwhile
            return super().send(device, message, vapid, subject)

    service._push_sender = RemovingPush()
    notify(service)
    with as_user("bob"):
        assert service.list_devices() == []


def test_a_failed_email_is_due_again_after_the_text_changed(clock):
    class Failing:
        def __init__(self, service_ref):
            self.service_ref = service_ref

        def send(self, recipient, subject, text):
            # The producer changes the text while the send fails.
            notify(self.service_ref[0], title="New text")
            raise RuntimeError("relay down")

    ref: list = []
    service = NotificationService(
        NotificationMemoryStore(), email=Failing(ref), gate=OpenGate(), clock=clock
    )
    ref.append(service)
    [identifier] = notify(service)
    clock.advance(minutes=16)
    assert service.send_due_emails() == 0
    item = service.adapter.get(identifier)
    assert item.title == "New text" and item.emailed_at is None
    assert item.email_due_at == clock.now + timedelta(minutes=5)
    assert item.email_attempts == 1


def test_shutdown_stops_the_push_pool(clock, live):
    service = NotificationService(
        NotificationMemoryStore(),
        gate=OpenGate(),
        vapid_store=MemoryVapidKeyStore(),
        publisher=live,
        clock=clock,
    )
    add_device(service)
    notify(service)  # the pool and the sender are made now
    service.shutdown()
    assert service._push_pool is None and service._push_sender is None


def test_the_vapid_key_is_read_again_after_a_while(clock):
    keys = MemoryVapidKeyStore()
    service = NotificationService(
        NotificationMemoryStore(), vapid_store=keys, clock=clock
    )
    with as_user("bob"):
        first = service.vapid_public_key()
        keys.private_key = (
            generate_vapid_keys().private_key
        )  # another engine wrote last
        assert service.vapid_public_key() == first
        clock.advance(minutes=6)
        assert service.vapid_public_key() != first


# -- review round 1 of the whole job ----------------------------------------------


class Switch:
    """A gate the platform can turn off after items were made."""

    def __init__(self) -> None:
        self.on = True

    def enabled(self) -> bool:
        return self.on


def test_no_email_goes_after_the_platform_stops_offering_the_feature(clock):
    gate = Switch()
    mail = FakeEmail()
    service = NotificationService(
        NotificationMemoryStore(), email=mail, gate=gate, clock=clock
    )
    [identifier] = notify(service)
    gate.on = False
    clock.advance(minutes=20)
    assert service.send_due_emails() == 0
    assert mail.sent == []
    # The email stays due: it goes if the feature comes back while unread.
    assert service.adapter.get(identifier).email_due_at == T0 + timedelta(minutes=15)
    gate.on = True
    assert service.send_due_emails() == 1
    assert [m[0] for m in mail.sent] == ["bob"]


def test_no_push_goes_after_the_platform_stops_offering_the_feature(clock, push):
    gate = Switch()
    queued: list = []
    service = NotificationService(
        NotificationMemoryStore(),
        push_sender=push,
        gate=gate,
        vapid_store=MemoryVapidKeyStore(),
        clock=clock,
        push_runner=queued.append,
    )
    add_device(service)
    notify(service)
    assert len(queued) == 1
    gate.on = False
    queued[0]()
    assert push.sent == []


def test_the_push_tag_is_the_item_id_not_the_producers_key(service, push):
    """Keys are unique per producer only: two producers with one key must not
    replace each other's notification on the device."""
    add_device(service)
    with producer("first"):
        [first] = notify(service, key="approval:42")
    with producer("second"):
        [second] = notify(service, key="approval:42")
    assert first != second
    assert [p[1]["tag"] for p in push.sent] == [first, second]
