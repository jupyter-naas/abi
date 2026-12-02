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
            self.frames = list(self.streams.pop(0))
            return response_type(id=f"{'a' * 32}:s", chunk_bytes=request.chunk_bytes)
        if operation in ("start", "close"):
            return response_type()
        if not self.frames:
            return response_type(done=True, sequence=request.sequence)
        return response_type(
            data=self.frames.pop(0), frame_end=True, sequence=request.sequence
        )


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
