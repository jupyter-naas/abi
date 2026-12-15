"""The waits of a session in its owner's "Needs you" inbox: a real
notification service (memory store, the gate open, a push sender that
records) and the fake ACP agent."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from acp.agent.connection import AgentSideConnection
from acp.schema import PermissionOption, ToolCallUpdate

from naas_abi_core import logger
from naas_abi_core.engine.call_context import CallContext, use_call_context, user
from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
    AgentSessionServiceConfiguration,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session import AgentSessionPorts as ports
from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.WaitNotifierNotificationAdapter import (
    NO_SESSION_TITLE,
    UNKNOWN_AGENT,
    WaitNotifierNotificationAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
    Profile,
    Session,
    SessionEvent,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.testing.fake_acp_agent import FakeAcpAgent
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_NO_MODE,
    build,
    catalog,
    of_kind,
    wait_for,
    wait_request,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MAX_BODY,
    MAX_TITLE,
    NEEDS_YOU,
    ClosedGate,
    Notification,
    OpenGate,
    PushResult,
)
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)
from naas_abi_core.services.notification.webpush import (
    b64url_encode,
    generate_vapid_keys,
)

OWNER = "usr_alice"
OTHER = "usr_bob"
# What the fake agent writes as its permission's title: never in an item.
AGENT_TEXT = "rm -rf"


class RecordingPush:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def send(self, device, message, vapid, subject):
        self.sent.append(json.loads(message.payload))
        return PushResult("sent", 201)


@contextmanager
def as_user(principal_id: str) -> Iterator[None]:
    with use_call_context(CallContext(principal=user(principal_id))):
        yield


def notification_service(gate: Any = None) -> NotificationService:
    service = NotificationService(
        NotificationMemoryStore(),
        push_sender=RecordingPush(),
        gate=gate or OpenGate(),
        vapid_store=MemoryVapidKeyStore(),
        push_runner=lambda work: work(),
    )
    public = generate_vapid_keys().public_key
    with as_user(OWNER):
        service.add_device(
            "https://fcm.googleapis.com/fcm/send/alice",
            public,
            b64url_encode(b"0123456789abcdef"),
            "Laptop",
        )
    return service


def pushes(notifications: NotificationService) -> list[dict[str, Any]]:
    return cast(RecordingPush, notifications._push_sender).sent


def needs_you(
    notifications: NotificationService, who: str = OWNER
) -> list[Notification]:
    with as_user(who):
        return notifications.list_needs_you().items


def recent(notifications: NotificationService, who: str = OWNER) -> list[Notification]:
    with as_user(who):
        return notifications.list_recent().items


def wired(tmp_path: Path, notifications: Any, **values: Any) -> AgentSessionService:
    """The service with the notification adapter, wired as the engine does."""
    profiles = catalog(*values.pop("profiles", (FAKE, FAKE_NO_MODE)))
    service = build(
        tmp_path,
        waits=WaitNotifierNotificationAdapter(profiles),
        profiles=profiles,
        **values,
    )
    service.set_services(IEngine.Services(notification=notifications))
    return service


@pytest.fixture
def notifications() -> NotificationService:
    return notification_service()


@pytest.fixture
def service(tmp_path: Path, notifications: NotificationService):
    service = wired(tmp_path, notifications)
    service.start_runner("engine-1")
    yield service
    service.stop_runner()


def start(service: AgentSessionService, prompt: str, title: str = "Fix the build"):
    with as_user(OWNER):
        return service.start(
            workspace_id="ws-1", profile_id="fake", title=title, prompt=prompt
        )


def key(session_id: str, request: SessionEvent) -> str:
    return f"agent_session/{session_id}/{request.data['request_id']}"


def wait_open_items(
    notifications: NotificationService, count: int = 1
) -> list[Notification]:
    """The owner's open items, once there are ``count``: the runner opens a
    wait just after it stores the request and the ``waiting`` status."""

    def found() -> list[Notification] | None:
        items = needs_you(notifications)
        return items if len(items) == count else None

    items = wait_for(found, what=f"{count} open item(s)")
    assert items is not None
    return items


def wait_closed(notifications: NotificationService, item_key: str) -> Notification:
    def closed() -> Notification | None:
        items = [i for i in recent(notifications) if i.key == item_key]
        return items[0] if items and not items[0].is_open else None

    item = wait_for(closed, what=f"the item {item_key} to close")
    assert item is not None and not needs_you(notifications)
    return item


# -- open ------------------------------------------------------------------------


def test_a_permission_request_is_one_item_with_the_fixed_text(service, notifications):
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    assert AGENT_TEXT in json.dumps(request.data)  # the session page has it
    [item] = wait_open_items(notifications)
    assert item.category == NEEDS_YOU and item.recipient == OWNER
    assert item.title == "Fake asks for permission"
    assert item.body == "Session: Fix the build"
    assert item.key == key(session.id, request)
    assert item.link == f"/workspace/ws-1/agent-sessions/{session.id}"
    assert item.container == session.container
    assert item.closable_by_recipient and item.source == "engine"
    assert AGENT_TEXT not in item.title + item.body
    [push] = pushes(notifications)
    assert push["title"] == item.title and AGENT_TEXT not in json.dumps(push)
    service.answer(session.id, request.data["request_id"], Answer(option_id="allow"))
    wait_turn_end(service, session.id, request.turn_id)
    wait_closed(notifications, item.key)


def test_a_question_is_an_item_too(service, notifications):
    session = start(service, "question", title="")
    question = wait_request(service, session.id, EventKind.QUESTION)
    [item] = wait_open_items(notifications)
    assert item.title == "Fake has a question"
    assert item.body == NO_SESSION_TITLE
    assert item.key == key(session.id, question)
    assert "colour" not in (item.title + item.body).lower()
    service.answer(
        session.id,
        question.data["request_id"],
        Answer(action="accept", content={"colour": "blue"}),
    )
    wait_turn_end(service, session.id, question.turn_id)
    wait_closed(notifications, item.key)


def test_a_second_open_of_a_wait_keeps_one_item_and_sends_no_push(
    service, notifications
):
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    wait_open_items(notifications)
    service.waits.open(
        service.get(session.id),
        request.data["request_id"],
        EventKind.PERMISSION,
        "again",
    )
    assert len(needs_you(notifications)) == 1
    assert len(pushes(notifications)) == 1
    service.cancel(session.id)


def test_only_the_owner_sees_the_item(service, notifications):
    session = start(service, "permission")
    wait_request(service, session.id, EventKind.PERMISSION)
    wait_open_items(notifications)
    assert needs_you(notifications, OTHER) == []
    assert recent(notifications, OTHER) == []
    with as_user(OTHER):
        assert notifications.counts().open_waits == 0
    service.cancel(session.id)


# -- each end closes it ------------------------------------------------------------


def test_cancel_closes_the_item(service, notifications):
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    with as_user(OWNER):
        assert service.cancel(session.id) is True
    wait_turn_end(service, session.id, request.turn_id)
    wait_closed(notifications, key(session.id, request))


def test_close_of_the_session_closes_the_item(service, notifications):
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    with as_user(OWNER):
        service.close(session.id)
    wait_closed(notifications, key(session.id, request))


def test_an_engine_shutdown_closes_the_item_before_it_returns(tmp_path, notifications):
    service = wired(tmp_path, notifications)
    service.start_runner("engine-1")
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    service.stop_runner()
    [item] = recent(notifications)
    assert item.key == key(session.id, request) and not item.is_open
    assert service.store.get_session(session.id).state == SessionState.STOPPED


class _AbandonsItsRequest(FakeAcpAgent):
    """Asks for permission, then ends its turn with the request still open."""

    async def _do_abandon(self, session_id: str, cancelled: asyncio.Event) -> Any:
        assert self.client is not None
        asyncio.ensure_future(
            self.client.request_permission(
                session_id=session_id,
                tool_call=ToolCallUpdate(tool_call_id="t1", title="Run make"),
                options=[
                    PermissionOption(option_id="allow", name="Allow", kind="allow_once")
                ],
            )
        )
        return await self._do_hold(session_id, cancelled)


def test_the_turn_s_end_closes_the_item(tmp_path, notifications):
    agents = tmp_path / "agents"

    async def agent(spec, end):
        state = agents / spec.owner / spec.session_id
        conn = AgentSideConnection(
            cast(Any, _AbandonsItsRequest(str(state), in_process=True)),
            ByteStreamTransport(end),
            listening=False,
        )
        await conn.listen()

    service = wired(
        tmp_path, notifications, transport=AgentTransportInMemoryAdapter(agent)
    )
    service.start_runner("engine-1")
    try:
        session = start(service, "abandon")
        request = wait_request(service, session.id, EventKind.PERMISSION)
        wait_open_items(notifications)
        (agents / OWNER / session.id / "release").write_text("")
        end = wait_turn_end(service, session.id, request.turn_id)
        assert end.data["stop_reason"] == "end_turn"
        wait_closed(notifications, key(session.id, request))
    finally:
        service.stop_runner()


def crash(service: AgentSessionService) -> None:
    """The engine stops with no shutdown: its loop ends, nothing is written."""
    runner = service.runner
    loop = runner._loop
    assert loop is not None and runner._thread is not None
    loop.call_soon_threadsafe(loop.stop)
    runner._thread.join(timeout=5)
    runner._loop = None
    runner.instance_id = None


def crashed_with_a_wait(tmp_path: Path, notifications: NotificationService):
    """A first engine opens a wait, then crashes: the second one shares its store."""
    store = SessionStoreInMemoryAdapter()
    first = wired(tmp_path, notifications, store=store)
    first.start_runner("engine-1")
    session = start(first, "permission")
    request = wait_request(first, session.id, EventKind.PERMISSION)
    wait_state(first, session.id, "waiting")
    wait_open_items(notifications)
    crash(first)
    return store, session, request


def store_the_turn_s_end(
    store: SessionStoreInMemoryAdapter, session_id: str, turn_id: str, **changes: Any
) -> None:
    """The turn's end is stored, and the session write after it failed: the
    session still lists the turn and its open request."""
    left = store.get_session(session_id)
    store.append_event(
        SessionEvent(
            session_id=session_id,
            seq=left.last_seq + 1,
            at=datetime.now(UTC),
            kind=EventKind.TURN_END,
            data={"turn_id": turn_id, "stop_reason": "end_turn"},
            turn_id=turn_id,
        )
    )
    if changes:
        store.put_session(left.but(**changes))


def test_the_cleanup_of_a_crashed_runner_closes_the_item(tmp_path, notifications):
    store, session, request = crashed_with_a_wait(tmp_path, notifications)
    second = wired(tmp_path, notifications, store=store)
    second.start_runner("engine-2")
    try:
        assert store.get_session(session.id).state == SessionState.STOPPED
        wait_closed(notifications, key(session.id, request))
    finally:
        second.stop_runner()


def test_the_cleanup_closes_the_item_when_the_turn_s_end_is_stored(
    tmp_path, notifications
):
    store, session, request = crashed_with_a_wait(tmp_path, notifications)
    store_the_turn_s_end(store, session.id, request.turn_id)
    second = wired(tmp_path, notifications, store=store)
    second.start_runner("engine-2")
    try:
        cleaned = store.get_session(session.id)
        assert cleaned.state == SessionState.STOPPED and cleaned.open_requests == ()
        # No answer event: the end was stored before the request's answer.
        assert not of_kind(second, session.id, EventKind.PERMISSION_ANSWER)
        wait_closed(notifications, key(session.id, request))
    finally:
        second.stop_runner()


def test_the_bring_up_closes_the_item_when_the_turn_s_end_is_stored(
    tmp_path, notifications
):
    store, session, request = crashed_with_a_wait(tmp_path, notifications)
    # Stopped (no cleanup to do), but the turn and its request are still listed.
    store_the_turn_s_end(
        store, session.id, request.turn_id, state=SessionState.STOPPED, runner=None
    )
    second = wired(tmp_path, notifications, store=store)
    second.start_runner("engine-2")
    try:
        assert len(needs_you(notifications)) == 1
        with as_user(OWNER):
            turn = second.prompt(session.id, "text")
        wait_turn_end(second, session.id, turn)
        assert store.get_session(session.id).open_requests == ()
        assert not of_kind(second, session.id, EventKind.PERMISSION_ANSWER)
        wait_closed(notifications, key(session.id, request))
    finally:
        second.stop_runner()


def left_stopped_with_a_wait(store: SessionStoreInMemoryAdapter, session_id: str):
    """A cleanup that failed: the session is stopped, names no runner, and
    still lists its turn and its open request."""
    left = store.get_session(session_id)
    store.put_session(left.but(state=SessionState.STOPPED, runner=None))


def test_the_close_of_a_session_with_no_live_agent_closes_the_item(
    tmp_path, notifications
):
    store, session, request = crashed_with_a_wait(tmp_path, notifications)
    left_stopped_with_a_wait(store, session.id)
    second = wired(tmp_path, notifications, store=store)
    second.start_runner("engine-2")  # it adopts nothing: the session is stopped
    try:
        assert len(needs_you(notifications)) == 1
        assert not second.runner.is_live(session.id)
        with as_user(OWNER):
            closed = second.close(session.id)
        assert closed.state == SessionState.CLOSED and closed.open_requests == ()
        assert store.get_session(session.id).open_requests == ()
        wait_closed(notifications, key(session.id, request))
    finally:
        second.stop_runner()


class _CommitsThenFails(SessionStoreInMemoryAdapter):
    """A write that clears the open requests is stored, then its reply is lost."""

    def __init__(self) -> None:
        super().__init__()
        self.armed = False

    def put_session(self, session: Session) -> Session:
        stored = super().put_session(session)
        if self.armed and not session.open_requests:
            self.armed = False
            raise RuntimeError("the reply was lost")
        return stored


def test_a_write_with_an_unknown_outcome_still_closes_the_item(tmp_path, notifications):
    store = _CommitsThenFails()
    first = wired(tmp_path, notifications, store=store)
    first.start_runner("engine-1")
    session = start(first, "permission")
    request = wait_request(first, session.id, EventKind.PERMISSION)
    wait_state(first, session.id, "waiting")
    wait_open_items(notifications)
    crash(first)
    left_stopped_with_a_wait(store, session.id)
    second = wired(tmp_path, notifications, store=store)
    second.start_runner("engine-2")
    try:
        store.armed = True
        with as_user(OWNER), pytest.raises(RuntimeError):
            second.close(session.id)
        assert store.get_session(session.id).state == SessionState.CLOSED
        wait_closed(notifications, key(session.id, request))
    finally:
        second.stop_runner()


# -- the owner closes it in the inbox ------------------------------------------------


def test_the_owner_closes_the_item_and_the_request_stays_open(service, notifications):
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)
    [item] = wait_open_items(notifications)
    with as_user(OWNER):
        notifications.close_wait(item.id)
    assert needs_you(notifications) == []
    assert service.get(session.id).open_request_ids == (request.data["request_id"],)
    assert not of_kind(service, session.id, EventKind.PERMISSION_ANSWER)
    service.answer(session.id, request.data["request_id"], Answer(option_id="allow"))
    wait_turn_end(service, session.id, request.turn_id)
    assert [i.key for i in recent(notifications)] == [item.key]


# -- failures and the feature off ------------------------------------------------------


class _Failing:
    def notify(self, *args: Any, **kwargs: Any) -> list[str]:
        raise RuntimeError(f"store down while writing {AGENT_TEXT}")

    def close(self, key: str) -> int:
        raise RuntimeError(f"store down while closing {AGENT_TEXT}")


def test_a_failing_notification_service_never_stops_the_turn(tmp_path):
    seen: list[str] = []
    sink = logger.add(lambda message: seen.append(str(message)), level="WARNING")
    service = wired(tmp_path, _Failing())
    service.start_runner("engine-1")
    try:
        session = start(service, "permission")
        request = wait_request(service, session.id, EventKind.PERMISSION)
        request_id = request.data["request_id"]
        service.answer(session.id, request_id, Answer(option_id="allow"))
        end = wait_turn_end(service, session.id, request.turn_id)
        assert end.data["stop_reason"] == "end_turn"
        wait_state(service, session.id, "idle")
    finally:
        service.stop_runner()
        logger.remove(sink)
    warnings = [line for line in seen if request_id in line]
    assert len(warnings) == 2  # the open and the close
    assert all(session.id in line for line in warnings)
    assert not any(AGENT_TEXT in line or "Fix the build" in line for line in seen)


def test_the_feature_off_sends_nothing_and_the_session_works(tmp_path):
    notifications = notification_service(gate=ClosedGate())
    service = wired(tmp_path, notifications)
    service.start_runner("engine-1")
    try:
        session = start(service, "permission")
        request = wait_request(service, session.id, EventKind.PERMISSION)
        service.answer(
            session.id, request.data["request_id"], Answer(option_id="allow")
        )
        wait_turn_end(service, session.id, request.turn_id)
    finally:
        service.stop_runner()
    assert needs_you(notifications) == [] and recent(notifications) == []
    assert pushes(notifications) == []


# -- engine wiring -----------------------------------------------------------------


def configured(tmp_path: Path) -> AgentSessionService:
    return AgentSessionServiceConfiguration.model_validate(
        {
            "store": "in_memory",
            "live": "in_memory",
            "transport": {
                "adapter": "in_memory",
                "config": {"state_root": str(tmp_path / "agents")},
            },
            # No offer check (Nexus registers it): the development setting.
            "single_user_development": True,
            "offer_check": False,
            "programs": [
                {
                    "id": "fake",
                    "command": "fake-acp-agent",
                    "model_env": "FAKE_MODEL",
                    "mode": "default",
                    "models": {"fake-model": "fake-own-model"},
                }
            ],
            "profiles": [{"id": "fake", "program": "fake", "model": "fake-model"}],
        }
    ).load()


def run_a_permission(service: AgentSessionService) -> None:
    service.start_runner("engine-1")
    try:
        session = start(service, "permission")
        request = wait_request(service, session.id, EventKind.PERMISSION)
        service.answer(
            session.id, request.data["request_id"], Answer(option_id="allow")
        )
        assert request.turn_id is not None
        wait_turn_end(service, session.id, request.turn_id)
    finally:
        service.stop_runner()


def test_an_engine_with_no_notification_service_sends_no_wait(tmp_path):
    service = configured(tmp_path)
    assert isinstance(service.waits, WaitNotifierNotificationAdapter)
    IEngine.Services(agent_session=service).wire_services()
    run_a_permission(service)  # works, and has nowhere to send


def test_an_engine_with_both_services_sends_the_waits_to_the_inbox(tmp_path):
    notifications = notification_service()
    service = configured(tmp_path)
    IEngine.Services(agent_session=service, notification=notifications).wire_services()
    service.start_runner("engine-1")
    try:
        session = start(service, "permission")
        request = wait_request(service, session.id, EventKind.PERMISSION)
        [item] = wait_open_items(notifications)
        # The profile has no name: its id is its name.
        assert item.title == "fake asks for permission"
        service.answer(
            session.id, request.data["request_id"], Answer(option_id="allow")
        )
        wait_closed(notifications, item.key)
    finally:
        service.stop_runner()


# -- the text ------------------------------------------------------------------------


def a_session(**values: Any) -> Session:
    now = datetime.now(UTC)
    defaults: dict[str, Any] = {
        "id": "s1",
        "owner": OWNER,
        "workspace_id": "ws-1",
        "profile_id": "fake",
        "state": SessionState.WAITING,
        "created_at": now,
        "updated_at": now,
        "last_activity_at": now,
        "container": "workspace/ws-1",
        "title": "Fix the build",
    }
    return Session(**{**defaults, **values})


class _Recording:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def notify(self, recipients: list[str], *args: Any, **kwargs: Any) -> list[str]:
        names = ("category", "key", "title", "body", "link")
        self.calls.append((recipients, {**dict(zip(names, args)), **kwargs}))
        return ["id"]


class _OneProfile:
    """A resolver that gives one profile as it is, with no check of its
    fields (a catalog refuses an empty or a long name), or none at all."""

    def __init__(self, profile: Profile | None) -> None:
        self.profile = profile

    def resolve(self, profile_id: str, workspace_id: str | None) -> Profile:
        if self.profile is None:
            raise LookupError(profile_id)
        return self.profile


def sent(
    profiles: tuple[Profile, ...] | _OneProfile,
    session: Session,
    kind=EventKind.PERMISSION,
):
    resolver = profiles if isinstance(profiles, _OneProfile) else catalog(*profiles)
    adapter = WaitNotifierNotificationAdapter(cast(Any, resolver))
    recording = _Recording()
    adapter.wire_services(IEngine.Services(notification=cast(Any, recording)))
    adapter.open(session, "r1", kind, f"Run {AGENT_TEXT} /")
    [(recipients, values)] = recording.calls
    assert recipients == [OWNER]
    return values


def test_the_item_carries_the_container_and_the_closable_flag():
    values = sent((FAKE,), a_session())
    assert values["container"] == "workspace/ws-1"
    assert values["closable_by_recipient"] is True
    assert values["key"] == "agent_session/s1/r1"


def test_the_profile_name_is_the_agent_name():
    assert sent((FAKE,), a_session())["title"] == "Fake asks for permission"


def test_an_unknown_profile_or_a_profile_with_no_name_is_your_agent():
    assert sent((), a_session())["title"] == f"{UNKNOWN_AGENT} asks for permission"
    assert (
        sent(_OneProfile(None), a_session())["title"]
        == f"{UNKNOWN_AGENT} asks for permission"
    )
    nameless = replace(FAKE, name="  ")
    assert (
        sent(_OneProfile(nameless), a_session(), EventKind.QUESTION)["title"]
        == f"{UNKNOWN_AGENT} has a question"
    )


def test_long_text_is_cut_to_the_limits():
    long_name = replace(FAKE, name="Agent " * 100)
    values = sent(
        _OneProfile(long_name), a_session(title="Line one\nline two " + "x" * 2000)
    )
    assert len(values["title"]) <= MAX_TITLE
    assert values["title"].endswith("… asks for permission")
    assert len(values["body"]) <= MAX_BODY
    assert values["body"].startswith("Session: Line one line two x")


def test_ids_in_the_link_are_quoted():
    values = sent((FAKE,), a_session(workspace_id="a/b", id="s 1"))
    assert values["link"] == "/workspace/a%2Fb/agent-sessions/s%201"


# -- the work service takes a wait ----------------------------------------------------

UNDER_PROJECT = "nexus:workspace/ws-1/work:project/3"


@pytest.fixture
def under_a_project(monkeypatch):
    """Every session is under a `work:project` (no IAM here to place it)."""
    monkeypatch.setattr(ports, "under_work_project", lambda container: True)


class Taker:
    """A work service's answer, asked on the runner's loop."""

    def __init__(self, answer: Any = True) -> None:
        self.answer = answer
        self.asked: list[str] = []
        self.release = threading.Event()  # for a slow answer
        self.slow = False

    async def __call__(self, session: Session) -> bool:
        self.asked.append(session.id)
        while self.slow and not self.release.is_set():
            await asyncio.sleep(0.01)
        if isinstance(self.answer, Exception):
            raise self.answer
        return bool(self.answer)


def test_a_wait_the_work_service_takes_is_recorded_and_opens_no_item_here(
    service, notifications, under_a_project
):
    taker = Taker(True)
    service.take_waits_with(taker)
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)

    request_id = request.data["request_id"]
    stored = service.store.get_session(session.id)
    assert taker.asked == [session.id]
    assert stored.taken_requests == (request_id,)
    assert needs_you(notifications) == [] and pushes(notifications) == []

    service.answer(session.id, request_id, Answer(option_id="allow"))
    wait_turn_end(service, session.id, request.turn_id)
    assert service.store.get_session(session.id).taken_requests == ()


@pytest.mark.parametrize("answer", [False, RuntimeError("down")])
def test_a_wait_the_work_service_does_not_take_or_fails_on_is_the_owners_item(
    service, notifications, under_a_project, answer
):
    service.take_waits_with(Taker(answer))
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)

    [item] = wait_open_items(notifications)
    assert item.key == key(session.id, request)
    assert service.store.get_session(session.id).taken_requests == ()
    service.cancel(session.id)


def test_an_answer_past_the_time_takes_nothing(
    service, notifications, under_a_project, monkeypatch
):
    monkeypatch.setattr(ports, "TAKE_SECONDS", 0.2)
    taker = Taker(True)
    taker.slow = True  # answers only once released: never, here
    service.take_waits_with(taker)
    session = start(service, "permission")
    request = wait_request(service, session.id, EventKind.PERMISSION)

    [item] = wait_open_items(notifications)
    assert item.key == key(session.id, request)
    assert service.store.get_session(session.id).taken_requests == ()
    taker.release.set()
    service.cancel(session.id)


def test_the_runner_s_loop_runs_its_other_sessions_while_it_waits_for_the_answer(
    service, notifications, under_a_project, monkeypatch
):
    monkeypatch.setattr(ports, "TAKE_SECONDS", 60.0)
    taker = Taker(True)
    taker.slow = True
    service.take_waits_with(taker)
    asking = start(service, "permission")
    wait_for(lambda: taker.asked, what="the work service to be asked")

    other = start(service, "text", title="Other")  # the same runner, the same loop
    wait_for(
        lambda: of_kind(service, other.id, EventKind.TURN_END),
        what="the other session's turn to end",
    )

    taker.release.set()
    request = wait_request(service, asking.id, EventKind.PERMISSION)
    assert service.store.get_session(asking.id).taken_requests == (
        request.data["request_id"],
    )
    assert needs_you(notifications) == []
    service.cancel(asking.id)


def test_a_cancel_while_the_work_service_is_asked_opens_no_request(
    service, notifications, under_a_project, monkeypatch
):
    """The turn is cancelled while the work service is asked about a request
    that opens: the cancel closed the open requests, and this one with them.
    It never opens: no event, no item, no open request. The agent hears it
    cancelled, and its turn ends."""
    monkeypatch.setattr(ports, "TAKE_SECONDS", 60.0)
    taker = Taker(True)
    taker.slow = True
    service.take_waits_with(taker)
    session = start(service, "permission")
    wait_for(lambda: taker.asked, what="the work service to be asked")
    turn = service.store.get_session(session.id).current_turn_id
    assert turn is not None

    with as_user(OWNER):
        assert service.cancel(session.id)
    taker.release.set()

    end = wait_turn_end(service, session.id, turn)
    assert end.data["stop_reason"] == "cancelled"
    stored = service.store.get_session(session.id)
    assert stored.open_requests == () and stored.taken_requests == ()
    assert of_kind(service, session.id, EventKind.PERMISSION) == []
    assert needs_you(notifications) == []


class _AsksTwice(FakeAcpAgent):
    """Asks for permission, then again once the file `next` is in its state
    folder, with the first request still open; then holds."""

    async def _do_twice(self, session_id: str, cancelled: asyncio.Event) -> Any:
        assert self.client is not None
        for n, tool in enumerate(("t1", "t2")):
            if n:
                while not (self.state / "next").exists():
                    await asyncio.sleep(0.01)
            asyncio.ensure_future(
                self.client.request_permission(
                    session_id=session_id,
                    tool_call=ToolCallUpdate(tool_call_id=tool, title="Run make"),
                    options=[
                        PermissionOption(
                            option_id="allow", name="Allow", kind="allow_once"
                        )
                    ],
                )
            )
        return await self._do_hold(session_id, cancelled)


def test_a_second_request_taken_after_a_first_that_was_not_records_each_alone(
    tmp_path, notifications, under_a_project
):
    """The coordinator is switched on between two requests of one session: the
    first stays the owner's item, the second opens none here, and the work
    service sees a session with a request it did not take."""
    agents = tmp_path / "agents"

    async def agent(spec, end):
        state = agents / spec.owner / spec.session_id
        conn = AgentSideConnection(
            cast(Any, _AsksTwice(str(state), in_process=True)),
            ByteStreamTransport(end),
            listening=False,
        )
        await conn.listen()

    service = wired(
        tmp_path, notifications, transport=AgentTransportInMemoryAdapter(agent)
    )
    taker = Taker(False)
    service.take_waits_with(taker)
    service.start_runner("engine-1")
    try:
        session = start(service, "twice")
        first = wait_request(service, session.id, EventKind.PERMISSION)
        [item] = wait_open_items(notifications)
        assert item.key == key(session.id, first)

        taker.answer = True  # the coordinator is switched on
        (agents / OWNER / session.id / "next").write_text("")
        wait_for(
            lambda: len(service.store.get_session(session.id).open_requests) == 2,
            what="the second request",
        )

        stored = service.store.get_session(session.id)
        [(first_id, _), (second_id, _)] = stored.open_requests
        assert first_id == first.data["request_id"]
        assert stored.taken_requests == (second_id,)
        assert [i.key for i in needs_you(notifications)] == [item.key]
        service.cancel(session.id)
    finally:
        service.stop_runner()


def _wired_adapter() -> tuple[WaitNotifierNotificationAdapter, _Recording]:
    adapter = WaitNotifierNotificationAdapter(cast(Any, catalog(FAKE)))
    recording = _Recording()
    adapter.wire_services(IEngine.Services(notification=cast(Any, recording)))
    return adapter, recording


def test_a_request_recorded_as_taken_opens_no_item_here():
    adapter, recording = _wired_adapter()
    session = a_session(
        open_requests=(("r1", "permission"), ("r2", "permission")),
        taken_requests=("r2",),
    )
    adapter.open(session, "r2", EventKind.PERMISSION, "t")
    adapter.open(session, "r1", EventKind.PERMISSION, "t")

    assert [values["key"] for _, values in recording.calls] == ["agent_session/s1/r1"]


def test_a_session_under_no_work_project_never_asks_the_work_service():
    taker = Taker(True)
    adapter, _ = _wired_adapter()
    adapter.take_with(taker)

    assert not asyncio.run(adapter.taken(a_session()))
    assert asyncio.run(adapter.taken(a_session(container=UNDER_PROJECT)))
    assert taker.asked == ["s1"]


def test_the_service_binds_its_waits_to_the_work_service(tmp_path, notifications):
    service = wired(tmp_path, notifications)
    service.take_waits_with(Taker(True))
    assert asyncio.run(service.waits.taken(a_session(container=UNDER_PROJECT)))
    service.take_waits_with(None)
    assert not asyncio.run(service.waits.taken(a_session(container=UNDER_PROJECT)))
