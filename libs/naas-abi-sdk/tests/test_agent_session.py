"""SDK agent sessions facade: wire values, and a follow that opens again after
its engine drained, from the last seq, with no duplicate."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb

from naas_abi_sdk.services import FACTORIES
from naas_abi_sdk.services.errors import NotFound
from naas_abi_sdk.transport import RPCError


def _event(seq: int, kind: str = "text") -> pb.AgentSessionEvent:
    event = pb.AgentSessionEvent(
        session_id="s-1", seq=seq, kind=kind, data=json.dumps({"n": seq}).encode()
    )
    event.at.GetCurrentTime()
    return event


def _frame(*events: pb.AgentSessionEvent, end: bool = False) -> bytes:
    return pb.FollowFrame(events=list(events), end=end).SerializeToString()


class Owners:
    """Each open serves the next stream of frames; a stream ends ``done``."""

    def __init__(self, streams, refuse=None):
        self.streams, self.refuse = list(streams), refuse
        self.opened: list[pb.Follow] = []
        self.frames: list[bytes] = []

    async def connect(self):
        return SimpleNamespace(max_payload=1024 * 1024)

    async def call(self, subject, request, response_type, transfer=None):
        operation = subject.rsplit(".", 1)[1]
        if operation == "open":
            if self.refuse is not None:
                raise self.refuse
            self.opened.append(pb.Follow.FromString(request.metadata))
            # The last stream again once the list is used up.
            stream = self.streams.pop(0) if len(self.streams) > 1 else self.streams[0]
            self.frames = list(stream)
            return response_type(id=f"{'a' * 32}:s", chunk_bytes=request.chunk_bytes)
        if operation in ("start", "close"):
            return response_type()
        if not self.frames:
            return response_type(done=True, sequence=request.sequence)
        frame = self.frames.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return response_type(data=frame, frame_end=True, sequence=request.sequence)


def _sessions(owner):
    return FACTORIES["agent_session"](SimpleNamespace(_transport=owner))


async def _all(iterator):
    return [event async for event in iterator]


def test_a_follow_opens_again_after_a_drain_from_its_last_seq():
    owner = Owners(
        [
            [_frame(_event(3), _event(4))],  # then done: the engine drained
            [_frame(_event(4), _event(5)), _frame(_event(6, "status"), end=True)],
        ]
    )
    events = asyncio.run(_all(_sessions(owner).follow("s-1", after_seq=2)))
    assert [e.seq for e in events] == [3, 4, 5, 6]
    assert events[0].data == {"n": 3} and events[-1].kind == "status"
    assert [(o.session_id, o.after_seq) for o in owner.opened] == [
        ("s-1", 2),
        ("s-1", 4),
    ]


def test_a_refused_follow_raises_at_once():
    owner = Owners([], refuse=RPCError("NOT_FOUND", "Session s-1 not found"))
    with pytest.raises(NotFound):
        asyncio.run(_all(_sessions(owner).follow("s-1")))


def test_start_and_answer_send_their_values():
    client = AsyncMock()
    client.start.return_value = pb.StartResponse(
        session=pb.AgentSession(id="s-1", state="starting", owner="m")
    )
    client.answer.return_value = pb.AnswerResponse()
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        session = await sessions.start(
            workspace_id="ws-1", profile_id="fake", prompt="hello"
        )
        await sessions.answer("s-1", "r-1", action="accept", content={"n": 1})
        return session

    session = asyncio.run(drive())
    assert (session.id, session.state, session.owner) == ("s-1", "starting", "m")
    sent = client.start.call_args.args[0]
    assert [(b.type, b.text) for b in sent.prompt] == [("text", "hello")]
    answer = client.answer.call_args.args[0]
    assert answer.action == "accept" and json.loads(answer.content) == {"n": 1}
    assert not answer.HasField("option_id")


def test_profile_calls_send_their_values_and_read_the_views():
    client = AsyncMock()
    stored = pb.AgentProfile(
        id="reviewer",
        version=1,
        workspace_id="ws-1",
        spec=pb.ProfileSpec(
            name="Reviewer",
            program="claude-code",
            model="claude-sonnet-5",
            tools=["ask"],
            runs="sandbox",
            secrets={"model_key": "WORKSPACE_MODEL_KEY"},
        ),
    )
    client.list_profiles.return_value = pb.ListProfilesResponse(
        items=[pb.ProfileView(profile=stored, usable=True, model_offered=False)]
    )
    client.create_profile.return_value = pb.CreateProfileResponse(profile=stored)
    client.get_profile.return_value = pb.GetProfileResponse(
        profile=pb.ProfileView(profile=stored, usable=True, model_offered=True)
    )
    client.update_profile.return_value = pb.UpdateProfileResponse(profile=stored)
    client.delete_profile.return_value = pb.DeleteProfileResponse()
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        views = await sessions.list_profiles(workspace_id="ws-1")
        created = await sessions.create_profile(
            "reviewer",
            {
                "name": "Reviewer",
                "program": "claude-code",
                "model": "claude-sonnet-5",
                "secrets": {"model_key": "WORKSPACE_MODEL_KEY"},
            },
            workspace_id="ws-1",
        )
        await sessions.update_profile(
            "reviewer",
            {"name": "R", "program": "p", "model": "m"},
            workspace_id="ws-1",
            version=1,
        )
        await sessions.get_profile("reviewer", workspace_id="ws-1", stored=True)
        await sessions.delete_profile("reviewer", workspace_id="ws-1")
        return views, created

    views, created = asyncio.run(drive())
    assert (views[0].usable, views[0].model_offered) == (True, False)
    assert views[0].profile.spec.secrets == {"model_key": "WORKSPACE_MODEL_KEY"}
    assert (created.id, created.version, created.spec.tools) == ("reviewer", 1, ["ask"])
    sent = client.create_profile.call_args.args[0]
    assert (sent.workspace_id, sent.profile_id) == ("ws-1", "reviewer")
    assert dict(sent.spec.secrets) == {"model_key": "WORKSPACE_MODEL_KEY"}
    assert client.update_profile.call_args.args[0].version == 1
    assert client.get_profile.call_args.args[0].stored is True
    assert not client.delete_profile.call_args.args[0].HasField("version")


def test_a_start_on_a_machine_sends_the_machine_and_the_mode_asked():
    client = AsyncMock()
    client.start.return_value = pb.StartResponse(
        session=pb.AgentSession(
            id="s-1", state="starting", owner="m", machine_id="m-1", direct=False
        )
    )
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        hosted = await sessions.start(workspace_id="ws-1", profile_id="fake")
        on_machine = await sessions.start(
            workspace_id="ws-1", profile_id="fake", machine_id="m-1", direct=True
        )
        return hosted, on_machine

    _, session = asyncio.run(drive())
    hosted, on_machine = (call.args[0] for call in client.start.call_args_list)
    assert not hosted.HasField("machine_id") and hosted.direct is False
    assert on_machine.machine_id == "m-1" and on_machine.direct is True
    # The session's real mode: jailed, though direct mode was asked.
    assert (session.machine_id, session.direct) == ("m-1", False)


def test_a_start_and_a_resume_send_the_credential_asked():
    client = AsyncMock()
    client.start.return_value = pb.StartResponse(
        session=pb.AgentSession(id="s-1", state="starting", owner="m")
    )
    client.get.return_value = pb.GetResponse(
        session=pb.AgentSession(id="s-1", state="idle", owner="m", credential="l-1")
    )
    client.resume.return_value = pb.ResumeResponse(state="starting")
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        await sessions.start(workspace_id="ws-1", profile_id="fake")
        await sessions.start(workspace_id="ws-1", profile_id="fake", credential="l-1")
        await sessions.resume("s-1")
        await sessions.resume("s-1", credential="organisation")
        return await sessions.get("s-1")

    session = asyncio.run(drive())
    default, named = (call.args[0] for call in client.start.call_args_list)
    assert not default.HasField("credential")
    assert named.credential == "l-1"
    plain, chosen = (call.args[0] for call in client.resume.call_args_list)
    assert not plain.HasField("credential")
    assert chosen.credential == "organisation"
    assert session.credential == "l-1"


def test_a_follow_that_fails_after_its_open_backs_off_then_gives_up():
    from naas_abi_sdk.services.errors import ProviderUnavailable

    owner = Owners([[RPCError("INTERNAL", "the store is down")]])

    async def drive():
        async for _ in _sessions(owner).follow("s-1", reconnect_seconds=0.5):
            pass

    with pytest.raises(ProviderUnavailable):
        asyncio.run(drive())
    # Backoff (0.05 s, doubled): a few opens, not one every 20 ms.
    assert 2 <= len(owner.opened) <= 8, len(owner.opened)


def test_an_event_resets_the_give_up_timer():
    owner = Owners(
        [
            [_frame(_event(1)), RPCError("INTERNAL", "dropped")],
            [_frame(_event(2)), RPCError("INTERNAL", "dropped")],
            [_frame(_event(3), end=True)],
        ]
    )
    events = asyncio.run(_all(_sessions(owner).follow("s-1", reconnect_seconds=0.01)))
    assert [e.seq for e in events] == [1, 2, 3]


@pytest.mark.parametrize(
    "frame",
    [
        b"\xff\xff not a frame",  # not a FollowFrame
        _frame(_event(5)),  # a gap: 1 comes after 0
        pb.FollowFrame(
            events=[pb.AgentSessionEvent(session_id="s-1", seq=1, data=b"[1]")]
        ).SerializeToString(),  # data that is not a JSON object
    ],
)
def test_a_frame_the_client_cannot_read_is_raised_not_retried(frame):
    from naas_abi_sdk.services.agent_session import FollowUnreadable

    owner = Owners([[frame]])
    with pytest.raises(FollowUnreadable):
        asyncio.run(_all(_sessions(owner).follow("s-1")))
    assert len(owner.opened) == 1


def test_two_failures_of_separate_outages_never_give_up():
    """Failures at 0, 40 and 75 s with reconnect_seconds=60: the engine answered
    between them (each transfer stayed up), so no outage lasted 60 s."""
    from naas_abi_sdk.services.agent_session import _GiveUp, _Outage

    now = [0.0]
    outage = _Outage(60, clock=lambda: now[0])
    assert outage.transfer_ended(got=0, up_seconds=0.1, failed=True) == 0.05
    for at, up in ((40.0, 39.9), (75.0, 35.0)):
        now[0] = at
        assert outage.transfer_ended(got=0, up_seconds=up, failed=True) == 0.05
    # One outage: opens that fail from 75 s on give up 60 s later.
    now[0] = 134.9
    assert outage.failed() == 0.1
    now[0] = 135.0
    with pytest.raises(_GiveUp):
        outage.failed()


def test_a_short_empty_end_is_a_failure_and_a_drain_after_events_is_not():
    from naas_abi_sdk.services.agent_session import _Outage

    outage = _Outage(60, clock=lambda: 0.0)
    assert outage.transfer_ended(got=0, up_seconds=0.01, failed=False) == 0.05
    assert outage.transfer_ended(got=0, up_seconds=0.01, failed=False) == 0.1
    assert outage.transfer_ended(got=3, up_seconds=0.01, failed=False) == 0.0
    assert outage.since is None


def test_a_follow_that_ends_empty_again_and_again_gives_up():
    from naas_abi_sdk.services.errors import ProviderUnavailable

    owner = Owners([[]])  # each transfer ends at once, with nothing

    async def drive():
        async for _ in _sessions(owner).follow("s-1", reconnect_seconds=0.5):
            pass

    with pytest.raises(ProviderUnavailable):
        asyncio.run(drive())
    assert 2 <= len(owner.opened) <= 8, len(owner.opened)


def test_the_events_before_an_unreadable_one_are_given_first():
    from naas_abi_sdk.services.agent_session import FollowUnreadable

    bad = pb.AgentSessionEvent(session_id="s-1", seq=3, data=b"[1]")
    owner = Owners([[_frame(_event(1), _event(2), bad)]])
    got = []

    async def drive():
        async for event in _sessions(owner).follow("s-1"):
            got.append(event.seq)

    with pytest.raises(FollowUnreadable):
        asyncio.run(drive())
    assert got == [1, 2]


def test_login_calls_send_their_values_and_read_metadata_only():
    client = AsyncMock()
    login = pb.Login(
        id="l-1",
        owner="alice",
        kind="claude_code_token",
        name="Work",
        state="ok",
        acknowledgement_version=1,
        key_id="0a1b2c3d",
        usage_available=True,
        reading=pb.UsageReading(
            windows=[pb.UsageWindow(name="five_hour", utilization=42.0)],
            extra_usage=False,
        ),
    )
    login.created_at.GetCurrentTime()
    login.reading.read_at.GetCurrentTime()
    order = pb.LoginOrder(kind="claude_code_token", entries=["organisation", "l-1"])
    client.list_logins.return_value = pb.ListLoginsResponse(
        logins=[login], orders=[order]
    )
    client.get_login.return_value = pb.GetLoginResponse(login=login)
    client.rename_login.return_value = pb.RenameLoginResponse(login=login)
    client.remove_login.return_value = pb.RemoveLoginResponse()
    client.set_login_order.return_value = pb.SetLoginOrderResponse(order=order)
    client.refresh_login_usage.return_value = pb.RefreshLoginUsageResponse(login=login)
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        listed = await sessions.list_logins(kind="claude_code_token")
        await sessions.get_login("l-1")
        await sessions.rename_login("l-1", "Home")
        await sessions.remove_login("l-1")
        ordered = await sessions.set_login_order(
            "claude_code_token", ["organisation", "l-1"]
        )
        refreshed = await sessions.refresh_login_usage("l-1")
        return listed, ordered, refreshed

    (logins, orders), ordered, refreshed = asyncio.run(drive())
    assert [(x.id, x.name, x.state, x.key_id) for x in logins] == [
        ("l-1", "Work", "ok", "0a1b2c3d")
    ]
    assert logins[0].reading.windows[0].name == "five_hour"
    assert logins[0].reading.windows[0].utilization == 42.0
    assert logins[0].reading.extra_usage is False and logins[0].usage_available is True
    assert [(o.kind, o.entries) for o in orders] == [
        ("claude_code_token", ["organisation", "l-1"])
    ]
    assert ordered.entries == ["organisation", "l-1"] and refreshed.id == "l-1"
    assert client.list_logins.call_args.args[0].kind == "claude_code_token"
    assert client.rename_login.call_args.args[0].name == "Home"
    assert list(client.set_login_order.call_args.args[0].entries) == [
        "organisation",
        "l-1",
    ]
    assert client.remove_login.call_args.args[0].login_id == "l-1"
    # No operation adds a login or takes a token.
    assert not any(
        hasattr(sessions, name) for name in ("add_login", "replace_token", "open_login")
    )


def test_sandbox_policy_calls_send_the_document_and_read_the_answers():
    client = AsyncMock()
    stored = pb.SandboxPolicyDocument(
        container="abi:nexus:organization/org-1/nexus:workspace/ws-1",
        allowed=[
            pb.AllowedHost(host="pypi.org", port=443, binaries=["/usr/bin/python3"])
        ],
        blocked=[pb.HostPattern(host="*.bad.example")],
        version=2,
    )
    client.get_sandbox_policy.return_value = pb.GetSandboxPolicyResponse(policy=stored)
    client.update_sandbox_policy.return_value = pb.UpdateSandboxPolicyResponse(
        policy=stored, sandboxes_updated=3, sandboxes_failed=1, sandboxes_pending=2
    )
    client.effective_sandbox_policy.return_value = pb.EffectiveSandboxPolicyResponse(
        effective=pb.EffectiveSandboxPolicy(
            container=stored.container,
            rules=[pb.SandboxPolicyRule(name="abi_git", host="forge.test", port=443)],
            inactive=[
                pb.InactiveSandboxPolicyRule(
                    rule=pb.SandboxPolicyRule(name="abi_egress_0", host="pypi.org"),
                    reason="blocked",
                    detail="Blocked by the workspace (pypi.org)",
                )
            ],
            hash="h",
        )
    )
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        got = await sessions.get_sandbox_policy()
        saved = await sessions.update_sandbox_policy(
            {
                "allowed": [{"host": "pypi.org"}],
                "blocked": [{"host": "x.test", "port": 22}],
            },
            if_version=1,
        )
        effective = await sessions.effective_sandbox_policy()
        return got, saved, effective

    got, saved, effective = asyncio.run(drive())
    assert (got.version, got.allowed[0].binaries) == (2, ["/usr/bin/python3"])
    assert got.blocked[0].port is None
    assert got.access_requests is None
    assert (
        saved.sandboxes_updated,
        saved.sandboxes_failed,
        saved.sandboxes_pending,
    ) == (3, 1, 2)
    assert saved.policy.container == stored.container
    sent = client.update_sandbox_policy.call_args.args[0]
    assert sent.if_version == 1
    assert sent.policy.blocked[0].port == 22
    assert sent.policy.allowed[0].host == "pypi.org"
    assert not sent.policy.HasField("access_requests")
    assert [r.name for r in effective.rules] == ["abi_git"]
    assert effective.inactive[0].reason == "blocked"


def test_the_direct_mode_switch_is_read_and_saved():
    client = AsyncMock()
    container = "abi:nexus:organization/org-1"
    client.direct_mode.return_value = pb.DirectModeResponse(organisation_allows=True)
    client.get_sandbox_policy.return_value = pb.GetSandboxPolicyResponse(
        policy=pb.SandboxPolicyDocument(container=container, direct_on_machines=True)
    )
    client.update_sandbox_policy.return_value = pb.UpdateSandboxPolicyResponse(
        policy=pb.SandboxPolicyDocument(container=container)
    )
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        allows = await sessions.direct_mode(workspace_id="ws-1")
        got = await sessions.get_sandbox_policy()
        await sessions.update_sandbox_policy({"direct_on_machines": True})
        return allows, got

    allows, got = asyncio.run(drive())
    assert allows is True
    assert client.direct_mode.call_args.args[0].workspace_id == "ws-1"
    assert got.direct_on_machines is True
    sent = client.update_sandbox_policy.call_args.args[0]
    assert sent.policy.direct_on_machines is True


def test_access_request_calls_send_the_answer_and_read_the_records():
    client = AsyncMock()
    record = pb.AccessRequestRecord(
        id="ar_1",
        session_id="s-1",
        sandbox_id="env-1",
        container="abi:nexus:organization/org-1/nexus:workspace/ws-1",
        host="pypi.org",
        port=443,
        binary="/usr/bin/curl",
        rule=pb.SandboxPolicyRule(name="allow_pypi_org_443", host="pypi.org", port=443),
        state="approved",
        scope="workspace",
        decided_by="user-1",
    )
    client.answer_access.return_value = pb.AnswerAccessResponse(request=record)
    client.list_access_requests.return_value = pb.ListAccessRequestsResponse(
        items=[record], cursor="next"
    )
    sessions = FACTORIES["agent_session"](client)

    async def drive():
        answered = await sessions.answer_access(
            "s-1", "ar_1", approve=True, scope="workspace"
        )
        page = await sessions.list_access_requests(state="approved", limit=10)
        return answered, page

    answered, page = asyncio.run(drive())
    assert (answered.state, answered.scope, answered.rule.host) == (
        "approved",
        "workspace",
        "pypi.org",
    )
    sent = client.answer_access.call_args.args[0]
    assert (sent.session_id, sent.request_id, sent.approve, sent.scope) == (
        "s-1",
        "ar_1",
        True,
        "workspace",
    )
    listed = client.list_access_requests.call_args.args[0]
    assert (listed.state, listed.limit, listed.HasField("cursor")) == (
        "approved",
        10,
        False,
    )
    assert [r.id for r in page.items] == ["ar_1"] and page.cursor == "next"


def test_a_session_s_open_requests_say_which_another_service_took():
    from naas_abi_sdk.services._codec import decode
    from naas_abi_sdk.services.models import RequestRef

    session = decode(
        pb.AgentSession(
            id="s1",
            open_requests=[
                pb.RequestRef(request_id="r1", kind="permission"),
                pb.RequestRef(request_id="r2", kind="question", taken=True),
            ],
        )
    )

    assert session.open_requests == [
        RequestRef("r1", "permission"),
        RequestRef("r2", "question", taken=True),
    ]


def test_a_stop_gives_the_session_as_it_is_then():
    """Its deadline is the one of a takeover: the engine gives the turn its time to end."""
    from naas_abi_sdk.services.agent_session import TERMINAL_CALL_SECONDS

    client = AsyncMock()
    client._transport.call.return_value = pb.StopResponse(
        session=pb.AgentSession(id="s-1", state="stopped", owner="m")
    )
    sessions = FACTORIES["agent_session"](client)

    session = asyncio.run(sessions.stop("s-1"))

    subject, request, response = client._transport.call.call_args.args
    assert subject == "abi.svc.agent_session.v1.stop" and response is pb.StopResponse
    assert request.session_id == "s-1"
    assert client._transport.call.call_args.kwargs == {"timeout": TERMINAL_CALL_SECONDS}
    assert (session.id, session.state) == ("s-1", "stopped")
