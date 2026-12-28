"""The Slides agent builds a 10-slide deck with operation tools only (#2206).

A scripted chat model emits the tool calls a model would; they run through the real
``SlidesAgent`` graph, its real tools, the deck contract (schema, structure, render on
a sealed browser that measures clean) and git on disk. Two calls are refused on the
way, and the report each one gets back says exactly what to fix.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import MemorySaver
from naas_abi.agents.SlidesAgent import SlidesAgent, _NoopEmbeddings
from naas_abi.apps.nexus.slides.render_check import DEFAULT_CACHE
from naas_abi.tools import slides_tools as tools_module
from naas_abi.tools.slides_testing import LocalSlides
from naas_abi_core.services.agent.context import (
    agent_user_id,
    slides_active_slug,
    slides_research_required,
)
from naas_abi_core.services.agent.IntentAgent import (
    AgentConfiguration,
    AgentSharedState,
)


class _ScriptedChatModel(BaseChatModel):
    """Replays one AI message per model call; records the tool results it was shown."""

    script: list[AIMessage]
    calls: int = 0
    seen: list[ToolMessage] = []

    @property
    def _llm_type(self) -> str:
        return "scripted-slides-model"

    @property
    def _identifying_params(self) -> dict:
        return {}

    def bind_tools(self, tools: Any, **kwargs: Any) -> _ScriptedChatModel:
        del tools, kwargs
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        self.seen = [m for m in messages if isinstance(m, ToolMessage)]
        index = min(self.calls, len(self.script) - 1)
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=self.script[index])])


def _call(name: str, n: int, **args: Any) -> AIMessage:
    for key in ("slots",):
        if isinstance(args.get(key), dict):
            args[key] = json.dumps(args[key])
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": f"c{n}"}]
    )


def _script() -> list[AIMessage]:
    steps: list[tuple[str, dict[str, Any]]] = [
        ("create_deck", {"title": "Energy transition plan", "theme": None}),
        ("list_layouts", {}),
        (
            "add_slide",
            {
                "layout": "section",
                "after": None,
                "slots": {
                    "title": "Context",
                    "description": "Where the company stands.",
                },
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "one-column",
                "after": None,
                # Over the body's 543 characters: refused with the report.
                "slots": {"title": "Where we stand", "body": "Emissions rose. " * 40},
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "one-column",
                "after": None,
                "slots": {
                    "title": "Where we stand",
                    "body": "Emissions rose **4 %** last year.\n\n- plants\n- fleet",
                    "source": "[Annual report](https://example.org/report)",
                },
                "notes": "Keep it short.",
            },
        ),
        (
            "add_slide",
            {
                "layout": "section",
                "after": None,
                "slots": {"title": "Plan", "tab_label": "Plan"},
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "workflow",
                "after": None,
                "slots": {
                    "title": "Four steps to net zero",
                    "steps": [
                        {"label": "Measure", "text": "Every site, every month."},
                        {"label": "Cut", "text": "Plants first."},
                        {"label": "Switch", "text": "Electric fleet."},
                        {"label": "Offset", "text": "What is left."},
                    ],
                },
                "notes": None,
            },
        ),
        (
            # A section title longer than a tab, without a tab label: refused.
            "add_slide",
            {
                "layout": "section",
                "after": None,
                "slots": {"title": "Organization and governance"},
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "section",
                "after": None,
                "slots": {
                    "title": "Organization and governance",
                    "tab_label": "Governance",
                },
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "org-chart",
                "after": None,
                "slots": {
                    "title": "Who leads it",
                    "people": {
                        "name": "Ada Martin",
                        "role": "Sustainability lead",
                        "children": [
                            {"name": "Leo Chen", "role": "Plants"},
                            {"name": "Mia Rossi", "role": "Fleet"},
                        ],
                    },
                },
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "key-figures",
                "after": None,
                "slots": {
                    "title": "Targets",
                    "figure_1": "-40 %",
                    "label_1": "emissions by 2030",
                    "figure_2": "100 %",
                    "label_2": "electric fleet",
                    "figure_3": "2040",
                    "label_3": "net zero",
                },
                "notes": None,
            },
        ),
        (
            "add_slide",
            {
                "layout": "closing",
                "after": None,
                "slots": {"title": "Thank you", "message": "Questions welcome."},
                "notes": None,
            },
        ),
        (
            # The agenda lists the sections: the write path writes its entries.
            "add_slide",
            {
                "layout": "agenda",
                "after": "s1",
                "slots": {"title": "Agenda", "items": ["-", "-", "-"]},
                "notes": None,
            },
        ),
        ("validate_deck", {}),
    ]
    messages = [_call(name, n, **args) for n, (name, args) in enumerate(steps)]
    return [*messages, AIMessage(content="The deck has ten slides.")]


@pytest.fixture
def local(tmp_path):
    tools_module._forget_active_slugs()
    DEFAULT_CACHE.clear()
    session = LocalSlides(tmp_path)
    tokens = [
        (tools_module.slides_session, tools_module.bind_slides_session(session)),
        (agent_user_id, agent_user_id.set("user-1")),
        (slides_active_slug, slides_active_slug.set(None)),
        (slides_research_required, slides_research_required.set(False)),
    ]
    yield session
    for var, token in reversed(tokens):
        var.reset(token)
    tools_module._forget_active_slugs()
    DEFAULT_CACHE.clear()


def _agent(model: _ScriptedChatModel) -> SlidesAgent:
    tools = SlidesAgent.get_tools()
    return SlidesAgent(
        name=SlidesAgent.name,
        description=SlidesAgent.description,
        chat_model=model,
        tools=tools,
        agents=[],
        intents=[],
        memory=MemorySaver(),
        state=AgentSharedState(thread_id="slides-deck"),
        configuration=AgentConfiguration(system_prompt="You are under test."),
        embedding_model=_NoopEmbeddings(),
        enable_default_intents=False,
        enable_default_tools=False,
    )


def test_the_agent_builds_a_ten_slide_deck_with_operation_tools_only(local) -> None:
    model = _ScriptedChatModel(script=_script())
    events = list(
        _agent(model).stream_invoke("Prepare a deck on our energy transition plan")
    )

    used = [e["data"] for e in events if e["event"] == "tool_usage"]
    results = [json.loads(e["data"]) for e in events if e["event"] == "tool_response"]
    assert set(used) <= {
        "create_deck",
        "list_layouts",
        "add_slide",
        "validate_deck",
    }
    assert len(results) == 14

    # Every refusal carries the report: which slide, which slot, what to do.
    refused = [r for r in results if not r.get("ok")]
    assert [r["violations"] for r in refused] == [
        ["slide s3, slot body: 639 characters, capacity 543"],
        [
            (
                "slide s6, slot tab_label: the title (27 characters) does not fit its tab "
                "(14): give the section a shorter tab label (slot tab_label)"
            )
        ],
    ]
    assert all("Never shrink" in r["fix"] for r in refused)
    assert results[-1] == {
        "ok": True,
        "slug": "energy-transition-plan",
        "violations": [],
    }

    deck = local.document("energy-transition-plan")
    assert len(deck["slides"]) == 10
    layouts = [s["layout"] for s in deck["slides"]]
    assert layouts == [
        "cover",
        "agenda",
        "section",
        "one-column",
        "section",
        "workflow",
        "section",
        "org-chart",
        "key-figures",
        "closing",
    ]
    agenda = deck["slides"][1]["slots"]["items"]
    assert agenda == ["Context", "Plan", "Organization and governance"]
    # Values only: nothing of the deck is HTML, and no deck.html was stored.
    assert "<" not in json.dumps(deck)
    assert local.files("energy-transition-plan") == {"deck.json", "project.json"}
    # One commit per accepted write, none for a refused one.
    decks = local.workspace().decks()
    history = decks.history(decks.get("energy-transition-plan"), limit=50)
    assert len(history) == 1 + 10
