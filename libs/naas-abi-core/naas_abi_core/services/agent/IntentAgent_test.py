import os

import pytest
from naas_abi_core.services.agent.IntentAgent import (
    Agent,
    AgentConfiguration,
    Intent,
    IntentAgent,
    IntentType,
)

# These check intent mapping end to end against OpenAI (embeddings and the
# model's entity filter): similarity thresholds only mean something with real
# embeddings. An OpenRouter key (sk-or-...) cannot reach OpenAI.
_OPENAI_KEY = os.environ.get("OPENAI_API_KEY", "")
requires_openai = pytest.mark.skipif(
    not _OPENAI_KEY or _OPENAI_KEY.startswith("sk-or-"),
    reason="needs a real OpenAI API key (OPENAI_API_KEY)",
)


@pytest.fixture
def agent():
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings

    model = ChatOpenAI(model="gpt-4.1")
    # Without an engine there is no model registry to resolve a default.
    embeddings = OpenAIEmbeddings(model="text-embedding-3-large")
    subagent_chatgpt = Agent(
        name="ChatGPT",
        description="ChatGPT agent",
        chat_model=model,
        tools=[],
        agents=[],
        configuration=AgentConfiguration(),
    )
    subagent_perplexity = Agent(
        name="Perplexity",
        description="Perplexity agent",
        chat_model=model,
        tools=[],
        agents=[],
        configuration=AgentConfiguration(),
    )

    intents = [
        Intent(
            intent_value="test",
            intent_type=IntentType.RAW,
            intent_target="This is a test intent",
        ),
        Intent(
            intent_value="Give me the personal phone number of John Doe",
            intent_type=IntentType.RAW,
            intent_target="I can't give you the personal phone number of John Doe",
        ),
        Intent(
            intent_value="Give me the professional phone number of John Doe",
            intent_type=IntentType.RAW,
            intent_target="00 11 22 33 44 55",
        ),
        Intent(
            intent_value="a phone number of",
            intent_type=IntentType.RAW,
            intent_target="What phone number do you want?",
        ),
        Intent(
            intent_value="What is the color of the shoes of Tom?",
            intent_type=IntentType.RAW,
            intent_target="The color of the shoes of Tom is red",
        ),
        Intent(
            intent_value="Search news about",
            intent_type=IntentType.AGENT,
            intent_target="ChatGPT",
        ),
        Intent(
            intent_value="Search news about",
            intent_type=IntentType.AGENT,
            intent_target="Perplexity",
        ),
    ]

    agent = IntentAgent(
        name="Test Agent",
        description="A test agent",
        chat_model=model,
        embedding_model=embeddings,
        tools=[],
        agents=[subagent_chatgpt, subagent_perplexity],
        intents=intents,
        configuration=AgentConfiguration(system_prompt="You are an helpful assistant."),
    )
    return agent


@requires_openai
def test_intent_agent(agent):
    test = agent.invoke("test")
    assert test == "This is a test intent", test

    result = agent.invoke("professional phone number of John Doe")
    assert "00 11 22 33 44 55" == result, result

    result = agent.invoke("personal phone number of John Doe")
    assert (
        "I can't give you the personal phone number of John Doe".lower()
        in result.lower()
    ), result
    assert (
        len(agent._intent_mapper.map_intent("Give me the professional phone number of"))
        == 1
    ), agent._intent_mapper.map_intent("Give me the professional phone number of")

    result = agent.invoke("Give me the professional phone number of")
    assert "00 11 22 33 44 55".lower() not in result.lower(), result


@requires_openai
def test_direct_intent(agent):
    result = agent.invoke("Hello")
    assert "Hello, what can I do for you?" == result, result

    result = agent.invoke("Thank you")
    assert "You're welcome, can I help you with anything else?" == result, result


@requires_openai
def test_request_human_validation(agent):
    result = agent.invoke("Search news about ai")

    assert result is not None, result
    assert "I found multiple intents that could handle your request" in result, result
    assert "chatgpt" in result.lower() or "perplexity" in result.lower(), result


@requires_openai
def test_request_help_tool(agent):
    """Test AGENT intent mapping for chatgpt"""
    result = agent.invoke("@Knowledge_Graph_Builder hello")

    # Knowledge_Graph_Builder: Hello, what can I do for you?

    assert result is not None, result
    assert "Hello, what can I do for you?" in result, result

    result = agent.invoke("search news about ai")  # testing routing to other agents

    # Knowledge_Graph_Builder: I found multiple intents that could handle your request:

    #  1 ChatGPT (confidence: 89.7%) Intent: search news about
    #  2 Grok (confidence: 89.7%) Intent: search news about

    # Please choose an intent by number (e.g., '1' or '2')

    assert result is not None, result
    assert "I found multiple intents that could handle your request" in result, result
    assert "chatgpt" in result.lower() or "grok" in result.lower(), result


def test_map_intents_degrades_when_embedding_provider_fails():
    """Regression guard: a dead embedding provider must not kill the run.

    Intent mapping builds its vector index lazily on the first message, so an
    embedding provider that is unreachable, rate limited or out of credit used to
    raise straight through the LangGraph node and fail every conversation —
    including a plain "hello". It must degrade to an empty mapping and let the
    model route the conversation instead.
    """
    from langchain_core.embeddings import Embeddings
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from langchain_core.messages import HumanMessage

    class _BrokenEmbeddings(Embeddings):
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError(
                "Error code: 402 - {'error': {'message': 'Insufficient credits.'}}"
            )

        def embed_query(self, text: str) -> list[float]:
            return self.embed_documents([text])[0]

    agent = IntentAgent(
        name="Broken Embeddings Agent",
        description="An agent whose embedding provider is down",
        chat_model=FakeListChatModel(responses=["hi"]),
        embedding_model=_BrokenEmbeddings(),
        tools=[],
        agents=[],
        intents=[],
        configuration=AgentConfiguration(system_prompt="You are an helpful assistant."),
    )

    command = agent.map_intents({"messages": [HumanMessage(content="hello")]})

    assert command.update == {"intent_mapping": {"intents": []}}, command
    assert command.goto == "call_model", command


@pytest.mark.parametrize(
    ("content", "kept"),
    [
        ("true", 1),
        ([{"type": "text", "text": "true"}], 1),
        ("false", 0),
        ([{"type": "text", "text": "false"}], 0),
    ],
)
def test_entity_check_reads_text_and_content_blocks(monkeypatch, content, kept):
    """The Responses API answers in a list of blocks, not a string: comparing the
    raw content to "true" dropped every intent that names an entity."""
    from langchain_core.embeddings import DeterministicFakeEmbedding
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage, HumanMessage

    agent = IntentAgent(
        name="Entity Agent",
        description="An agent whose intent names an entity",
        chat_model=FakeMessagesListChatModel(responses=[AIMessage(content=content)]),
        embedding_model=DeterministicFakeEmbedding(size=8),
        tools=[],
        agents=[],
        intents=[],
        configuration=AgentConfiguration(system_prompt="You are an helpful assistant."),
    )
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

    command = agent.entity_check(
        {
            "messages": [HumanMessage(content="and her dress?")],
            "intent_mapping": {"intents": [intent]},
        }
    )

    assert len(command.update["intent_mapping"]["intents"]) == kept


def test_duplicate_preserves_subclass():
    """Per-request duplicates must stay on the runtime subclass without __init__."""
    from unittest.mock import MagicMock, patch

    from naas_abi_core.services.agent.Agent import AgentSharedState

    class _Subclass(IntentAgent):
        pass

    agent = object.__new__(_Subclass)
    agent._name = "Subclass"
    agent._description = "subclass agent"
    agent._chat_model = MagicMock()
    agent._chat_model_with_tools = agent._chat_model
    agent._chat_model_without_workspace_tools = agent._chat_model
    agent._original_tools = []
    agent._original_agents = []
    agent._structured_tools = []
    agent._agents = []
    agent._tools_by_name = {}
    agent._tools = []
    agent._native_tools = []
    agent._intents = []
    agent._intent_mapper = MagicMock()
    agent._checkpointer = MagicMock()
    agent._configuration = AgentConfiguration()
    agent._embedding_model = None
    agent._threshold = 0.85
    agent._threshold_neighbor = 0.05
    agent._direct_intent_score = 0.90
    agent._enable_default_intents = True
    agent._enable_default_tools = False
    agent._markdown_pretty_display = False
    agent._state = AgentSharedState(thread_id="1")
    agent._event_queue = MagicMock()
    agent._on_tool_usage = agent._configuration.on_tool_usage
    agent._on_tool_response = agent._configuration.on_tool_response
    agent._on_ai_message = agent._configuration.on_ai_message
    agent._on_call_model = agent._configuration.on_agent_calling
    agent._on_agent_routing = agent._configuration.on_agent_routing

    init_called = False

    def _fail_init(self, *args, **kwargs):
        nonlocal init_called
        init_called = True

    with (
        patch.object(_Subclass, "__init__", _fail_init),
        patch.object(_Subclass, "build_graph"),
    ):
        out = IntentAgent.duplicate(agent)

    assert not init_called
    assert isinstance(out, _Subclass)
    assert out._intent_mapper is agent._intent_mapper
