"""A model answered by another provider, or another model, when its own fails."""

import asyncio
from typing import Any

import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool

from naas_abi_core.models.Audio import (
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
    SpeechSynthesizer,
    SpokenAudio,
)
from naas_abi_core.models.Model import ChatModel, EmbeddingModel, ModelType, SpeechModel
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.model_registry import fallback
from naas_abi_core.services.model_registry.fallback import (
    ANSWERED_BY,
    another_may_answer,
)
from naas_abi_core.services.model_registry.ModelRegistryPort import (
    DefaultModelNotResolvedError,
)
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.model_registry.routing import ModelChoice


class Refused(Exception):
    def __init__(self, status: int) -> None:
        super().__init__("sk-secret")
        self.status_code = status


class Scripted(BaseChatModel):
    """Answers its name, or fails; ``after``: fails once so many chunks are out."""

    says: str
    error: Any = None
    after: int = 0
    streams: bool = True
    takes_tools: bool = True
    calls: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        if not self.takes_tools:
            raise NotImplementedError
        return self.bind(own_tools=(self.says, [t.name for t in tools]))

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        message = AIMessage(content=self.says)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls.append(kwargs)
        yield ChatGenerationChunk(message=AIMessageChunk(content=""))
        for index, letter in enumerate(self.says):
            if self.error and index >= self.after:
                raise self.error
            yield ChatGenerationChunk(message=AIMessageChunk(content=letter))

    def _should_stream(self, **kwargs):
        return self.streams and super()._should_stream(**kwargs)


SOL, SONNET = "gpt-6.2-sol", "claude-sonnet-5"
CHAIN = [
    ModelChoice(SOL, "openrouter"),
    ModelChoice(SOL, "openai"),
    ModelChoice(SONNET, "anthropic"),
]


def _chat(says: str, provider: str, **script: Any) -> ChatModel:
    model = Scripted(says=says, calls=[], **script)
    return ChatModel(model_id=says, provider=provider, model=model)


def _registry(router=None, openai=None, sonnet=None, **routing: Any):
    """``gpt-6.2-sol`` at two providers and Claude Sonnet, each failing as told."""
    routing = routing or {"default_chat_model": CHAIN}
    registry = ModelRegistryService(**routing)
    models: dict[str, Any] = {
        "openai": _chat("openai", "openai", error=openai),
        "router": _chat("router", "openrouter", error=router),
        "sonnet": _chat("sonnet", "anthropic", error=sonnet),
    }
    registry.register(SOL, models["openai"])
    registry.register(SOL, models["router"])
    registry.register(SONNET, models["sonnet"])
    return registry, {name: m.model.calls for name, m in models.items()}


def _ways(model: BaseChatModel) -> dict[str, Any]:
    """The four ways to call a chat model, each giving the whole message."""

    def stream():
        chunks = list(model.stream("hi"))
        return sum(chunks[1:], chunks[0])

    async def astream():
        chunks = [chunk async for chunk in model.astream("hi")]
        return sum(chunks[1:], chunks[0])

    return {
        "invoke": lambda: model.invoke("hi"),
        "stream": stream,
        "ainvoke": lambda: asyncio.run(model.ainvoke("hi")),
        "astream": lambda: asyncio.run(astream()),
    }


WAYS = ["invoke", "stream", "ainvoke", "astream"]


@pytest.mark.parametrize("way", WAYS)
def test_a_call_that_succeeds_calls_nothing_else(way):
    registry, calls = _registry()
    answer = _ways(registry.get_default_chat_model().model)[way]()

    assert answer.content == "router"
    assert ANSWERED_BY not in answer.response_metadata
    assert (len(calls["router"]), calls["openai"], calls["sonnet"]) == (1, [], [])


@pytest.mark.parametrize("way", WAYS)
def test_the_same_model_at_another_provider_answers_first(way):
    registry, calls = _registry(router=Refused(503))
    answer = _ways(registry.get_default_chat_model().model)[way]()

    assert answer.content == "openai"
    assert answer.response_metadata[ANSWERED_BY] == {
        "asked": SOL,
        "model": SOL,
        "provider": "openai",
    }
    assert calls["sonnet"] == []


@pytest.mark.parametrize("way", WAYS)
def test_then_another_model(way):
    registry, _ = _registry(router=Refused(402), openai=Refused(401))
    answer = _ways(registry.get_default_chat_model().model)[way]()

    assert answer.content == "sonnet"
    assert answer.response_metadata[ANSWERED_BY]["model"] == SONNET


@pytest.mark.parametrize("way", WAYS)
def test_when_nothing_answers_the_asked_models_error_is_raised(way):
    registry, _ = _registry(Refused(402), Refused(500), Refused(503))
    with pytest.raises(Refused) as raised:
        _ways(registry.get_default_chat_model().model)[way]()
    assert raised.value.status_code == 402


@pytest.mark.parametrize("way", WAYS)
def test_a_request_the_model_refuses_is_not_sent_elsewhere(way):
    registry, calls = _registry(router=Refused(400))
    with pytest.raises(Refused):
        _ways(registry.get_default_chat_model().model)[way]()
    assert calls["openai"] == calls["sonnet"] == []


@pytest.mark.parametrize("way", ["stream", "astream"])
def test_an_answer_that_has_begun_is_not_started_again(way):
    registry, calls = _registry(router=Refused(503))
    registry.get_chat_model(SOL).model._route.first.live.after = 2
    with pytest.raises(Refused):
        _ways(registry.get_default_chat_model().model)[way]()
    assert calls["openai"] == []


@pytest.mark.parametrize("way", ["stream", "astream"])
def test_a_backup_that_does_not_stream_gives_its_whole_answer(way):
    registry, _ = _registry(router=Refused(503))
    registry.get_chat_model(SOL, "openai").model._route.first.live.streams = False
    assert _ways(registry.get_default_chat_model().model)[way]().content == "openai"


def test_any_model_asked_is_backed_up_and_a_named_provider_is_asked_first():
    registry, _ = _registry(sonnet=Refused(429))
    # Not the default: its own providers, then the list.
    assert registry.get_chat_model(SONNET).model.invoke("hi").content == "router"
    assert registry.get_chat_model(SOL, "openai").model.invoke("hi").content == "openai"


def test_what_failed_is_set_aside_then_asked_again():
    registry, calls = _registry(router=Refused(503))
    now = [100.0]
    registry._cooldowns._clock = lambda: now[0]
    model = registry.get_default_chat_model().model

    for _ in range(3):
        assert model.invoke("hi").content == "openai"
    assert len(calls["router"]) == 1

    now[0] += fallback.COOLDOWN_SECONDS
    model.invoke("hi")
    assert len(calls["router"]) == 2


def test_what_was_set_aside_is_still_tried_when_nothing_else_answers():
    registry, calls = _registry(Refused(503), Refused(503), Refused(503))
    model = registry.get_default_chat_model().model
    for _ in range(2):
        with pytest.raises(Refused):
            model.invoke("hi")
    assert [len(c) for c in calls.values()] == [2, 2, 2]


def test_an_account_without_credits_sets_all_its_models_aside():
    registry, _ = _registry(router=Refused(402))
    other = _chat("other", "openrouter")
    registry.register(SONNET, other)
    registry.get_default_chat_model().model.invoke("hi")

    model = registry.get_chat_model(SONNET, "openrouter").model
    assert model.invoke("hi").content != "other"
    assert other.model.calls == []


def test_tools_are_written_for_the_model_that_answers():
    @tool
    def clock() -> str:
        """The time."""
        return "noon"

    registry, calls = _registry(router=Refused(503))
    bound = registry.get_default_chat_model().model.bind_tools([clock])
    assert bound.invoke("hi").content == "openai"
    assert calls["router"][0]["own_tools"] == ("router", ["clock"])
    assert calls["openai"][0]["own_tools"] == ("openai", ["clock"])


def test_a_model_that_takes_no_tools_says_so_when_they_are_bound():
    registry, _ = _registry()
    model = registry.get_default_chat_model().model
    model._route.first.live.takes_tools = False
    with pytest.raises(NotImplementedError):
        model.bind_tools([])


def test_a_model_the_container_does_not_use_never_answers():
    registry, calls = _registry(Refused(503), Refused(503))
    registry.register_model_substitute(lambda container, cid: SOL)
    with pytest.raises(Refused):
        registry.get_default_chat_model().model.invoke("hi")

    def refuse(container, cid):
        raise PermissionDeniedError(message="no")

    registry.register_model_substitute(refuse)
    with pytest.raises(Refused):
        asyncio.run(registry.get_default_chat_model().model.ainvoke("hi"))
    assert calls["sonnet"] == []


def test_modules_loaded_after_the_model_was_handed_out_count():
    registry = ModelRegistryService(default_chat_model=CHAIN)
    registry.register(SOL, _chat("router", "openrouter", error=Refused(503)))
    model = registry.get_chat_model(SOL).model
    registry.register(SONNET, _chat("sonnet", "anthropic"))
    assert model.invoke("hi").content == "sonnet"


def test_without_a_list_nor_an_order_nothing_changes():
    registry, calls = _registry(
        openai=Refused(503), default_chat_model=SONNET, default_embedding_model=None
    )
    handed = registry.get_chat_model(SOL)
    assert isinstance(handed.model, Scripted)
    with pytest.raises(Refused):
        handed.model.invoke("hi")
    assert calls["router"] == calls["sonnet"] == []


def test_the_provider_order_says_who_is_asked_and_who_backs_up():
    registry, _ = _registry(provider_order=["openrouter", "openai"])
    assert registry.get_chat_model(SOL).provider == "openrouter"
    registry, _ = _registry(
        router=Refused(503), provider_order=["openrouter", "openai"]
    )
    assert registry.get_chat_model(SOL).model.invoke("hi").content == "openai"
    # A provider left out of the order is never a backup.
    registry, calls = _registry(router=Refused(503), provider_order=["openrouter"])
    with pytest.raises(Refused):
        registry.get_chat_model(SOL).model.invoke("hi")
    assert calls["openai"] == []


def test_one_default_at_one_provider_is_asked_there_without_backup():
    registry, _ = _registry(default_chat_model=ModelChoice(SOL, "openrouter"))
    assert registry.get_default_chat_model().provider == "openrouter"
    assert isinstance(registry.get_default_chat_model().model, Scripted)


@pytest.mark.parametrize(
    ("choices", "order", "says"),
    [
        ([SONNET, ModelChoice(SONNET, "openai")], [], "for that provider"),
        ([SONNET, "gpt-9"], [], "'gpt-9' is not registered as a chat model"),
        (SONNET, ["openrouteur"], "provider_order names 'openrouteur'"),
    ],
)
def test_a_backup_that_does_not_exist_stops_the_start(choices, order, says):
    registry, _ = _registry(default_chat_model=choices, provider_order=order)
    with pytest.raises(DefaultModelNotResolvedError, match=says):
        registry.validate_defaults()


def test_a_list_that_resolves_starts():
    registry, _ = _registry(default_chat_model=CHAIN, provider_order=["openai"])
    registry.validate_defaults()
    assert registry.default_chat_model_id == SOL


class _Vectors(Embeddings):
    def __init__(self, value: float, error: Exception | None = None) -> None:
        self.value, self.error = value, error

    def embed_documents(self, texts):
        if self.error:
            raise self.error
        return [[self.value] for _ in texts]

    def embed_query(self, text):
        return self.embed_documents([text])[0]


def _vectors(provider: str, model: _Vectors, dimensions: int = 1) -> EmbeddingModel:
    return EmbeddingModel(
        model_id=provider, provider=provider, model=model, dimensions=dimensions
    )


def test_embeddings_come_from_the_same_model_only():
    registry = ModelRegistryService(provider_order=["openrouter", "openai"])
    registry.register("e", _vectors("openrouter", _Vectors(1.0, Refused(503))))
    registry.register("e", _vectors("openai", _Vectors(2.0)))
    model = registry.get_embedding_model("e").model
    assert model.embed_query("a") == [2.0]
    assert asyncio.run(model.aembed_documents(["a", "b"])) == [[2.0], [2.0]]


def test_cached_vectors_of_two_embedding_models_are_kept_apart():
    from naas_abi_core.services.agent.beta.IntentMapper import IntentMapper

    registry = ModelRegistryService(provider_order=["openai"])
    keys = set()
    for name in ("a", "b"):
        registry.register(name, _vectors("openai", _Vectors(1.0)))
        mapper = IntentMapper.__new__(IntentMapper)
        mapper._embedding_model = registry.get_embedding_model(name).model
        keys.add(mapper._embedding_cache_namespace())
    assert len(keys) == 2


def test_the_same_embedding_model_at_another_size_is_no_backup():
    registry = ModelRegistryService(provider_order=["openrouter", "openai"])
    registry.register("e", _vectors("openrouter", _Vectors(1.0, Refused(503))))
    registry.register("e", _vectors("openai", _Vectors(2.0), dimensions=2))
    with pytest.raises(Refused):
        registry.get_embedding_model("e").model.embed_query("a")


def test_two_embedding_models_cannot_back_each_other_up():
    with pytest.raises(ValueError, match="cannot be compared"):
        ModelRegistryService(default_embedding_model=["a", "b"])


class _Voice(SpeechSynthesizer):
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.voices: list[str | None] = []

    async def aspeak(self, text, *, voice=None, narration=False):
        self.voices.append(voice)
        if self.error:
            raise self.error
        return SpokenAudio(b"mp3", "audio/mpeg")


def test_a_backup_reads_with_its_own_voice_for_the_language():
    registry = ModelRegistryService(default_speech_model=["a", "b"])
    failing, reading = _Voice(ModelProviderError("down", status_code=503)), _Voice()
    for name, voice, voices in (
        ("a", failing, {"fr": "a-fr", "en": "a-en"}),
        ("b", reading, {"fr": "b-fr"}),
    ):
        registry.register(
            name,
            SpeechModel(name, name, voice, voices=voices, default_voice=f"{name}-0"),
        )
    speak = registry.get_default_speech_model().model.aspeak
    for voice in ("a-fr", "a-en", "a-0"):
        asyncio.run(speak("bonjour", voice=voice))
    assert reading.voices == ["b-fr", "b-0", "b-0"]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        *((Refused(status), True) for status in (401, 402, 403, 404, 408, 429, 500)),
        *((Refused(status), False) for status in (400, 413, 422)),
        (TimeoutError(), True),
        (ConnectionRefusedError(), True),
        (ModelProviderTimeoutError("late"), True),
        (ModelProviderError("unreachable"), True),
        (ModelProviderError("no", status_code=400), False),
        (ModelBusyError("full"), False),
        (ValueError("a bug"), False),
    ],
)
def test_only_the_providers_trouble_is_sent_elsewhere(error, expected):
    assert another_may_answer(error) is expected


def test_a_call_is_reported_once_and_the_log_holds_no_provider_text(caplog):
    from langchain_core.callbacks import BaseCallbackHandler

    from naas_abi_core import logger

    class Count(BaseCallbackHandler):
        starts = 0

        def on_chat_model_start(self, *args, **kwargs):
            self.starts += 1

    count, lines = Count(), []
    sink = logger.add(lines.append)
    try:
        registry, _ = _registry(router=Refused(503))
        registry.get_default_chat_model().model.invoke(
            [HumanMessage("hi")], config={"callbacks": [count]}
        )
    finally:
        logger.remove(sink)
    assert count.starts == 1
    assert "openrouter" in "".join(lines) and "sk-secret" not in "".join(lines)


def test_the_answer_order_is_the_one_calls_follow():
    registry, _ = _registry(Refused(503), Refused(503))
    serving = {SOL: ["openai", "openrouter"], SONNET: ["anthropic"]}
    assert registry.routing().answers(ModelType.CHAT, SOL, serving) == CHAIN
    route = registry.get_chat_model(SOL).model._route
    assert [
        ModelChoice(c.canonical_id, c.model.provider) for c in route.order()
    ] == CHAIN


def test_structured_output_goes_through_the_provider_s_own_way():
    """``with_structured_output`` gives ``bind_tools`` an option for tracing only."""
    from langchain_core.tools import tool as as_tool

    class Strict(Scripted):
        def bind_tools(self, tools, **kwargs):
            return self.bind(**kwargs)

    @as_tool
    def answer(text: str) -> str:
        """Answer."""
        return text

    registry = ModelRegistryService(default_chat_model=[SOL, SONNET])
    strict = Strict(says="ok", calls=[])
    registry.register(SOL, ChatModel(SOL, "openai", strict))
    model = registry.get_default_chat_model().model
    bound = model.bind_tools([answer], ls_structured_output_format={"schema": {}})
    assert bound.invoke("hi").content == "ok"
    assert strict.calls == [{}]


def test_tools_are_bound_once_per_model():
    class Counting(Scripted):
        bound: list = []

        def bind_tools(self, tools, **kwargs):
            self.bound.append(1)
            return super().bind_tools(tools, **kwargs)

    registry = ModelRegistryService(default_chat_model=[SOL, SONNET])
    counting = Counting(says="ok", calls=[], bound=[])
    registry.register(SOL, ChatModel(SOL, "openai", counting))
    model = registry.get_default_chat_model().model.bind_tools([])
    for _ in range(3):
        model.invoke("hi")
    assert len(counting.bound) == 1


def test_an_answer_kept_in_a_cache_does_not_say_it_was_a_backup():
    from langchain_core.caches import InMemoryCache

    registry, _ = _registry(Refused(503), Refused(503))
    sonnet = registry.get_chat_model(SONNET).model._route.first.live
    sonnet.cache = InMemoryCache()
    first = registry.get_default_chat_model().model.invoke("hi")
    assert first.response_metadata[ANSWERED_BY]["model"] == SONNET
    assert ANSWERED_BY not in sonnet.invoke("hi").response_metadata


def test_a_host_that_cannot_say_leaves_the_backup_out():
    registry, _ = _registry(Refused(503), Refused(503))

    def unreadable(container, cid):
        raise TimeoutError

    registry.register_model_substitute(unreadable)
    with pytest.raises(Refused):
        registry.get_default_chat_model().model.invoke("hi")


def test_an_empty_list_of_defaults_is_refused():
    with pytest.raises(ValueError, match="at least"):
        ModelRegistryService(default_chat_model=[])


def _named(status: int | None = None, **attributes: Any) -> Exception:
    exc = Exception(attributes.pop("text", "sk-secret"))
    exc.__dict__.update(attributes)
    if status is not None:
        exc.__dict__["status_code"] = status
    return exc


@pytest.mark.parametrize(
    "exc",
    [
        # Anthropic: no credits, overloaded in the middle of a 200.
        _named(400, text="Your credit balance is too low to access the API."),
        _named(200, body={"type": "error", "error": {"type": "overloaded_error"}}),
        # OpenAI, inside a stream.
        _named(code="server_error"),
        _named(code="rate_limit_exceeded"),
        # Bedrock, inside a stream.
        _named(
            response={
                "Error": {"Code": "throttlingException"},
                "ResponseMetadata": {"HTTPStatusCode": 400},
            }
        ),
    ],
)
def test_a_failure_only_its_name_tells_moves_on(exc):
    assert another_may_answer(exc)
