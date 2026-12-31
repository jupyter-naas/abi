"""The time of a tool call that the test agent says (``FAKE_ACP_TIMES``), for a load test."""

import asyncio
import json

import pytest
from fastmcp import FastMCP
from fastmcp.client import transports

from naas_abi_core.services.agent_session.testing import fake_acp_agent


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FastMCP("test")

    @server.tool
    async def slow() -> str:
        await asyncio.sleep(0.05)
        return "done"

    # The client then speaks to the server in memory: no port.
    monkeypatch.setattr(
        transports,
        "StreamableHttpTransport",
        lambda url, headers: transports.FastMCPTransport(server),
    )


def answer(name: str, **options: bool) -> dict:
    return json.loads(
        asyncio.run(fake_acp_agent._call_tool("http://test", {}, name, {}, **options))
    )


def test_a_call_says_its_time_when_asked(server: None) -> None:
    said = answer("slow", times=True)
    assert said["text"] == "done" and not said["is_error"]
    assert 50 <= said["ms"] < 5000


def test_a_failed_call_says_its_time_too(server: None) -> None:
    said = answer("missing", times=True)
    assert said["is_error"] and said["ms"] >= 0


def test_no_time_unless_asked(server: None) -> None:
    assert "ms" not in answer("slow")
