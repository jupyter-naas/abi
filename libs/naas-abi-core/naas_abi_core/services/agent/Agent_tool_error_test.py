"""#904 Cn7: what a failed tool tells the model, and so the chat.

A tool's error reaches the model as a ToolMessage, which the API streams to the
browser. An error a tool raises to explain itself (a ``ToolException``, a bad
value) is kept, so the model can correct its call; any other exception (a
connection refused by an internal host, a driver error naming its database) is
named by its type only, its text stays in the server log.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import ToolException, tool
from langgraph.checkpoint.memory import MemorySaver
from naas_abi_core.services.agent.Agent import (
    Agent,
    AgentConfiguration,
    AgentSharedState,
    tool_error_message,
)
from naas_abi_core.utils.Logger import logger

INTERNAL = "postgres.internal.svc:5432"


@pytest.fixture
def logged():
    lines: list[str] = []
    sink = logger.add(lines.append, level="ERROR", format="{message}")
    yield lines
    logger.remove(sink)


class _ScriptedChatModel(BaseChatModel):
    script: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted-chat-model"

    @property
    def _identifying_params(self) -> dict:
        return {}

    def bind_tools(self, tools: Any, **kwargs: Any) -> _ScriptedChatModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        index = min(self.calls, len(self.script) - 1)
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=self.script[index])])


@tool
def read_records(table: str) -> str:
    """Read the records of a table.

    Args:
        table (str): The table.
    """
    raise httpx.ConnectError(f"[Errno 111] Connection refused: {INTERNAL}")


def test_an_infrastructure_error_is_named_by_its_type_only() -> None:
    message = tool_error_message(
        "read_records", httpx.ConnectError(f"refused: {INTERNAL}")
    )

    assert INTERNAL not in message
    assert "read_records" in message and "ConnectError" in message
    for exc in (
        OSError(f"[Errno 13] Permission denied: '/srv/{INTERNAL}'"),
        RuntimeError(INTERNAL),
    ):
        assert INTERNAL not in tool_error_message("t", exc)


def test_an_error_a_tool_raises_to_explain_itself_is_kept() -> None:
    message = tool_error_message(
        "read_records", ToolException("The table 'x' does not exist")
    )

    assert "The table 'x' does not exist" in message


def test_an_iam_refusal_is_kept() -> None:
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    message = tool_error_message(
        "read_records", PermissionDeniedError("may not read t")
    )

    assert "may not read t" in message


@pytest.mark.parametrize(
    "exc",
    [
        # Library errors that are ValueErrors, and carry addresses, credentials or bytes.
        pytest.param("invalid_url", id="requests-InvalidURL"),
        pytest.param("missing_schema", id="requests-MissingSchema"),
        pytest.param("unicode", id="UnicodeDecodeError"),
        pytest.param("plain", id="ValueError"),
    ],
)
def test_a_library_value_error_is_named_by_its_type_only(exc: str) -> None:
    import requests

    secret = "http://user:pw@10.0.0.5/x"
    error: Exception = {
        "invalid_url": requests.exceptions.InvalidURL(secret),
        "missing_schema": requests.exceptions.MissingSchema(secret),
        "unicode": UnicodeDecodeError("utf-8", secret.encode(), 0, 1, "bad"),
        "plain": ValueError(f"invalid dsn {secret}"),
    }[exc]

    message = tool_error_message("fetch", error)

    assert "10.0.0.5" not in message and "pw" not in message
    assert type(error).__name__ in message


def test_an_argument_validation_error_names_fields_not_values() -> None:
    """The model sent arguments the tool's schema refuses: it is told which field
    and why, never the values (which a ValidationError raised inside the tool,
    on a response it parsed, would hold)."""
    from pydantic import BaseModel, ValidationError

    class Args(BaseModel):
        table: str
        limit: int

    with pytest.raises(ValidationError) as raised:
        Args.model_validate({"limit": "postgres://user:pw@10.0.0.5/db"})

    message = tool_error_message("read_records", raised.value)

    assert "table" in message and "limit" in message
    assert "10.0.0.5" not in message and "pw@" not in message


def test_a_failed_tool_streams_no_internal_host(logged) -> None:
    agent = Agent(
        name="tool_error_agent",
        description="Calls a tool that fails",
        chat_model=_ScriptedChatModel(
            script=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "read_records", "args": {"table": "t"}, "id": "c-1"}
                    ],
                ),
                AIMessage(content="done"),
            ]
        ),
        tools=[read_records],
        agents=[],
        memory=MemorySaver(),
        state=AgentSharedState(thread_id="tool-error"),
        configuration=AgentConfiguration(system_prompt="You are under test."),
        enable_default_tools=False,
    )

    events = list(agent.stream_invoke("read t"))

    assert INTERNAL not in repr(events)
    assert INTERNAL in "".join(logged)
