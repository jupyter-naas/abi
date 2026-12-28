"""The Responses API answers in a list of content blocks, not a string: the
entity check and the Markdown pass read the text of both."""

import asyncio

import pytest

pytest.importorskip("langgraph.graph")

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage

from naas_abi_sdk.agents.intent_agent import IntentAgent
from naas_abi_sdk.agents.intents import Intent, IntentType


def _agent(content) -> IntentAgent:
    return IntentAgent(
        name="entity_agent",
        description="An agent whose intent names an entity",
        chat_model=FakeMessagesListChatModel(responses=[AIMessage(content=content)]),
        embedding_model=DeterministicFakeEmbedding(size=8),
        intents=[],
    )


@pytest.mark.parametrize(
    ("content", "kept"),
    [
        ("true", 1),
        ([{"type": "text", "text": "true"}], 1),
        ([{"type": "text", "text": "false"}], 0),
    ],
)
def test_entity_check_reads_text_and_content_blocks(monkeypatch, content, kept):
    agent = _agent(content)
    monkeypatch.setattr(
        agent, "_extract_entities", lambda text: ["lucie"] if "Lucie" in text else []
    )
    intent = {
        "intent": Intent(
            intent_value="What is the color of the dress of Lucie?",
            intent_type=IntentType.RAW,
            intent_target="Blue",
        )
    }
    command = asyncio.run(
        agent.entity_check(
            {
                "messages": [HumanMessage(content="and her dress?")],
                "intent_mapping": {"intents": [intent]},
            }
        )
    )
    assert len(command.update["intent_mapping"]["intents"]) == kept


def test_markdown_pass_reads_content_blocks():
    agent = _agent([{"type": "text", "text": "**formatted**"}])
    response = asyncio.run(agent._pretty_display_markdown(AIMessage(content="raw")))
    assert response.content == "**formatted**"
