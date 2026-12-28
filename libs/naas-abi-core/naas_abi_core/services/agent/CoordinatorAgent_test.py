"""The agent recommender's routing, with replies in the shapes chat models send."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from naas_abi_core.services.agent.Agent import Agent, AgentConfiguration
from naas_abi_core.services.agent.CoordinatorAgent import CoordinatorAgent


class _ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self


def _chat_completions_reply(args: dict[str, Any]) -> AIMessage:
    """`ChatOpenAI` on Chat Completions: the raw call nests under `function`."""
    return AIMessage(
        content="",
        tool_calls=[{"name": "select_best_agent", "args": args, "id": "call_1"}],
        additional_kwargs={
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "select_best_agent",
                        "arguments": json.dumps(args),
                    },
                }
            ]
        },
    )


def _standard_reply(args: dict[str, Any]) -> AIMessage:
    """`ChatOpenAI` on the Responses API, and other providers: no raw call."""
    return AIMessage(
        content=[],
        tool_calls=[{"name": "select_best_agent", "args": args, "id": "call_1"}],
    )


def _coordinator(reply: AIMessage) -> CoordinatorAgent:
    weather = Agent(
        name="Weather",
        description="Gives the weather forecast of a city",
        chat_model=_ScriptedModel(responses=[AIMessage(content="Sunny in Paris")]),
        tools=[],
        agents=[],
        configuration=AgentConfiguration(),
    )
    return CoordinatorAgent(
        name="Coordinator",
        description="Delegates to agents",
        chat_model=_ScriptedModel(responses=[reply]),
        embedding_model=DeterministicFakeEmbedding(size=8),
        agents=[weather],
        intents=[],
        enable_default_intents=False,
        configuration=AgentConfiguration(),
    )


def _recommend(reply: AIMessage) -> str:
    command = _coordinator(reply).agent_recommender(
        {
            "messages": [HumanMessage(content="Will it rain in Paris?")],
            "system_prompt": "",
            "current_active_agent": None,
            "supervisor_agent": None,
            "intent_mapping": {"intents": []},
        }
    )
    return str(command.goto)


@pytest.mark.parametrize("reply", [_chat_completions_reply, _standard_reply])
def test_recommender_routes_to_the_agent_the_model_selects(
    reply: Callable[[dict[str, Any]], AIMessage],
) -> None:
    assert _recommend(reply({"agent_name": "Weather", "confidence": 0.95})) == "Weather"


@pytest.mark.parametrize(
    "args",
    [
        {"agent_name": "Weather", "confidence": 0.5},
        {"agent_name": "Unknown", "confidence": 0.95},
        {"agent_name": "", "confidence": 0.0},
    ],
)
def test_recommender_refuses_a_weak_or_unknown_selection(args: dict[str, Any]) -> None:
    assert _recommend(_standard_reply(args)) == "coordinator_refusal"


def test_recommender_refuses_a_reply_without_a_tool_call() -> None:
    assert _recommend(AIMessage(content="Weather")) == "coordinator_refusal"


def test_recommender_does_not_log_the_text_of_a_provider_failure() -> None:
    from naas_abi_core.utils.Logger import logger

    class _Refused(_ScriptedModel):
        def _generate(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("sk-private")

    coordinator = _coordinator(AIMessage(content="unused"))
    coordinator._chat_model = _Refused(responses=[AIMessage(content="unused")])
    logged: list[str] = []
    sink = logger.add(logged.append, level="INFO", format="{message}")
    try:
        command = coordinator.agent_recommender(
            {
                "messages": [HumanMessage(content="Will it rain in Paris?")],
                "system_prompt": "",
                "current_active_agent": None,
                "supervisor_agent": None,
                "intent_mapping": {"intents": []},
            }
        )
    finally:
        logger.remove(sink)

    assert command.goto == "coordinator_refusal"
    text = "".join(logged)
    assert "Agent recommender LLM call failed: RuntimeError" in text
    assert "sk-private" not in text


def test_coordinator_answers_through_the_selected_agent() -> None:
    reply = _chat_completions_reply({"agent_name": "Weather", "confidence": 0.95})

    assert _coordinator(reply).invoke("Will it rain in Paris?") == "Sunny in Paris"
