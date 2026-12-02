"""Generic tests every agent-task link (the service-side AgentTaskServer and an agent session's AgentTaskClient) must pass.

Provide `server_link` and `client_factory` fixtures.
"""

import base64

import pytest

from naas_abi_core.services.work.board.domain.files import MAX_CHUNK
from naas_abi_core.services.work.board.domain.models import (
    InvalidTask,
    TaskNotFound,
    Unreachable,
)

# A whole chunk of a file, in base64, with the fields around it: the biggest reply `work task` gets.
CHUNK = {
    "id": 3,
    "offset": 0,
    "size": 25 * 1024 * 1024,
    "sha256": "f" * 64,
    "data": base64.b64encode(b"\xff" * MAX_CHUNK).decode(),
}
# And the biggest request: a whole chunk of a file an agent attaches.
UPLOAD_CHUNK = {
    "upload": "f" * 24,
    "file": 99,
    "offset": 24 * 1024 * 1024,
    "data": base64.b64encode(b"\xff" * MAX_CHUNK).decode(),
}


class FakeOps:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def handle(self, session_id, op, args):
        self.calls.append((session_id, op, args))
        if op == "move" and args.get("stage") == "done":
            raise InvalidTask(
                "Agents may only move their task one stage forward (only to review)."
            )
        if session_id == "s9":
            raise TaskNotFound("No task is linked to this agent.")
        if op == "file":
            return CHUNK
        if op == "upload_chunk":
            return {"received": len(base64.b64decode(args["data"]))}
        return {"id": 12, "title": "Fix login", "op": op}


class AgentTaskLinkContract:
    async def test_requests_reach_the_service_with_the_calling_session(
        self, server_link, client_factory
    ):
        ops = FakeOps()
        await server_link.serve_agent_tasks(ops)

        reply = await (await client_factory("s6")).request("show", {})

        assert reply == {"id": 12, "title": "Fix login", "op": "show"}
        assert ops.calls == [("s6", "show", {})]

    async def test_refusals_keep_their_kind_and_reason(
        self, server_link, client_factory
    ):
        await server_link.serve_agent_tasks(FakeOps())
        client, missing = await client_factory("s6"), await client_factory("s9")

        with pytest.raises(InvalidTask, match="one stage forward"):
            await client.request("move", {"stage": "done"})
        with pytest.raises(TaskNotFound, match="No task is linked"):
            await missing.request("show", {})

    async def test_without_the_service_the_request_is_unreachable(self, client_factory):
        with pytest.raises(Unreachable):
            await (await client_factory("s6")).request("show", {})

    async def test_a_whole_file_chunk_gets_through(self, server_link, client_factory):
        await server_link.serve_agent_tasks(FakeOps())

        reply = await (await client_factory("s6")).request(
            "file", {"id": 3, "offset": 0}
        )

        assert reply == CHUNK

    async def test_a_whole_chunk_of_a_file_an_agent_attaches_gets_through(
        self, server_link, client_factory
    ):
        ops = FakeOps()
        await server_link.serve_agent_tasks(ops)

        reply = await (await client_factory("s6")).request("upload_chunk", UPLOAD_CHUNK)

        assert reply == {"received": MAX_CHUNK}
        assert ops.calls == [("s6", "upload_chunk", UPLOAD_CHUNK)]
