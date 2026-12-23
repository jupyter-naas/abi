import inspect
from types import SimpleNamespace

from naas_abi.agents import SlidesAgent as slides_agent_module
from naas_abi.agents.AbiAgent import AbiAgent
from naas_abi.agents.slides import DEFAULT_SLIDES_MODEL
from naas_abi.agents.SlidesAgent import SLIDES_GUIDELINES, SlidesAgent


def test_slides_agent_is_first_class() -> None:
    assert SlidesAgent.__name__ == "SlidesAgent"
    assert SlidesAgent.name == "Slides"
    assert SlidesAgent.recursion_limit == 160
    assert "model_id" in inspect.signature(SlidesAgent.New).parameters
    assert hasattr(SlidesAgent, "get_tools")
    assert hasattr(SlidesAgent, "get_chat_model_id")


def test_slides_agent_prompt_requires_research_then_write() -> None:
    prompt = SlidesAgent.system_prompt
    assert "web_search" in prompt
    assert "Research loop" in prompt
    assert "Plan, then write" in prompt
    assert "Do not re-read" in prompt
    assert "start writing immediately" not in prompt
    assert SLIDES_GUIDELINES in prompt


def test_slides_agent_prompt_is_about_the_layout_catalogue_and_values() -> None:
    """The agent writes slot values with operation tools, never HTML; a value too
    long is shortened or moved to a roomier layout, never shrunk."""
    prompt = SlidesAgent.system_prompt
    for tool in (
        "list_layouts",
        "add_slide",
        "set_slots",
        "change_layout",
        "read_deck",
    ):
        assert tool in prompt
    assert "never HTML or CSS" in prompt
    assert "shorten it or pick a roomier layout" in prompt
    assert "Never shrink the text" in prompt
    assert "tab_label" in prompt
    assert "cover-image" in prompt
    assert "resolve_person_portrait" in prompt and "save_image" in prompt
    assert "slide s4, slot body: 612 characters, capacity 480" in prompt
    for gone in (
        "write_slides_sections",
        "replace_in_slides_deck",
        "adapt_deck_images",
        "deck.html",
        "buildPptx",
        "data-layout",
    ):
        assert gone not in prompt, gone


def test_slides_agent_prompt_covers_creating_a_deck_from_the_main_chat() -> None:
    prompt = SlidesAgent.system_prompt
    assert "create_deck" in prompt
    assert "no deck is open" in prompt.lower()


def test_slides_agent_prompt_names_the_deck_after_its_topic() -> None:
    prompt = SlidesAgent.system_prompt
    lowered = prompt.lower()
    assert "same language as the brief" in lowered
    assert "untitled" in lowered
    assert "cover" in lowered


def test_slides_agent_default_model_is_the_policy_fallback() -> None:
    assert SlidesAgent.get_chat_model_id() == DEFAULT_SLIDES_MODEL
    assert SlidesAgent.get_chat_model_ids() == [DEFAULT_SLIDES_MODEL]


def test_slides_agent_owns_the_write_and_research_tools() -> None:
    names = {tool.name for tool in SlidesAgent.get_tools()}
    assert {
        "create_deck",
        "list_layouts",
        "add_slide",
        "set_slots",
        "change_layout",
        "move_slide",
        "duplicate_slide",
        "delete_slide",
        "read_deck",
        "read_slide",
        "validate_deck",
        "export_deck",
        "publish_deck",
        "resolve_person_portrait",
    } <= names
    assert not names & {
        "write_slides_deck",
        "write_slides_section",
        "write_slides_sections",
        "replace_in_slides_deck",
        "replace_slide_image",
        "adapt_deck_images",
    }
    assert "web_search" in names
    assert "web_fetch" in names
    source = inspect.getsource(SlidesAgent.get_tools)
    assert "naas_abi.tools.web_tools" in source or "slides_research_tools" in source
    assert "nexus_admin_tools" not in source


def test_slides_agent_has_no_module_create_agent() -> None:
    """ModuleAgentLoader binds create_agent over New. That pair recurses on boot."""
    assert not hasattr(slides_agent_module, "create_agent")


def test_new_loads_the_slides_model_and_keeps_write_tools(monkeypatch) -> None:
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, BaseMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    class _DummyChatModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "dummy-slides-model"

        @property
        def _identifying_params(self) -> dict:
            return {}

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager=None,
            **kwargs,
        ) -> ChatResult:
            del messages, stop, run_manager, kwargs
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content="ok"))]
            )

    dummy = _DummyChatModel()
    monkeypatch.setattr(
        "naas_abi.agents.SlidesAgent.load_slides_chat_model",
        lambda model_id: dummy,
    )
    monkeypatch.setattr(
        "naas_abi.agents.SlidesAgent.resolve_slides_llm_model",
        lambda incoming, slides_default=None: "anthropic/claude-sonnet-5",
    )
    monkeypatch.setattr(
        "naas_abi.agents.SlidesAgent.bind_slides_reasoning",
        lambda chat_model, model_id, force=False: chat_model,
    )

    agent = SlidesAgent.New(model_id="gpt-4.1-mini")
    names = {tool.name for tool in agent.tools}

    assert isinstance(agent, SlidesAgent)
    assert agent.name == "Slides"
    assert "create_deck" in names
    assert "web_search" in names


def test_abi_get_intents_include_slides_handoff() -> None:
    """A deck brief on Abi must resolve to Slides, not to Abi's own write tools."""
    slides = SimpleNamespace(
        name=SlidesAgent.name,
        description=SlidesAgent.description,
        intents=SlidesAgent.handoff_intents(),
    )
    intents = AbiAgent.get_intents(agents=[slides])
    slides_intents = [intent for intent in intents if intent.intent_target == "Slides"]
    values = " ".join(intent.intent_value.lower() for intent in slides_intents)

    assert slides_intents
    assert "create a presentation" in values
    assert "fais des slides" in values
    assert SlidesAgent.description in {intent.intent_value for intent in slides_intents}


def _openrouter_parameters(model_id: str) -> set[str]:
    """``supported_parameters`` of the OpenRouter registration of ``model_id`` (the
    catalogue OpenRouter publishes), read from its marketplace file without loading it."""
    import ast
    from pathlib import Path

    models = (
        Path(__file__).resolve().parents[3]
        / "naas-abi-marketplace"
        / "naas_abi_marketplace"
        / "ai"
        / "openrouter"
        / "models"
    )
    for path in models.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        ids = {
            node.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "MODEL_ID" for t in node.targets
            )
            and isinstance(node.value, ast.Constant)
        }
        if model_id not in ids:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "supported_parameters":
                return set(ast.literal_eval(node.value))
    raise AssertionError(f"no OpenRouter registration of {model_id}")


def test_the_configured_slides_models_take_strict_tool_schemas() -> None:
    """Model check (#2206): the models a slides turn runs on (``abi_slides_agent_model``,
    else ``abi_agent_model``: ABI's default, this repository's config, the policy's
    fallback) take tools with a strict JSON schema (OpenRouter: ``tools`` and
    ``structured_outputs``). The tool schemas are strict (``slides_tools_test``)."""
    import re
    from pathlib import Path

    from naas_abi import ABIModule

    configured = {DEFAULT_SLIDES_MODEL}
    defaults = ABIModule.Configuration.model_fields
    configured.add(str(defaults["abi_agent_model"].default))
    config = (Path(__file__).resolve().parents[4] / "config.yaml").read_text(
        encoding="utf-8"
    )
    configured |= set(
        re.findall(
            r'^\s*abi_(?:slides_)?agent_model:\s*"([^"]+)"', config, re.MULTILINE
        )
    )
    vendors = {"claude": "anthropic", "gpt": "openai"}
    for model_id in sorted(configured):
        routed = (
            model_id
            if "/" in model_id
            else f"{vendors[model_id.split('-')[0]]}/{model_id}"
        )
        assert {"tools", "structured_outputs"} <= _openrouter_parameters(routed), (
            model_id
        )
