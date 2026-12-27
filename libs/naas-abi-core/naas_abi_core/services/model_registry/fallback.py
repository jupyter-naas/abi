"""A model that is answered by another provider, or another model, when its own fails.

The registry hands these out in place of the provider's object when its routing says
so (``routing.py``): a caller invokes the model it asked for. A backup is called only
after a failure, so a call that succeeds costs what it did. What failed is set aside
for ``COOLDOWN_SECONDS``: the next calls go straight to what answers.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any, TypeVar

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableBinding
from pydantic import PrivateAttr

from naas_abi_core import logger
from naas_abi_core.models.Audio import (
    ModelBusyError,
    ModelProviderError,
    SpeechSynthesizer,
    SpokenAudio,
    Transcriber,
)
from naas_abi_core.models.Model import Model, ModelType, SpeechModel
from naas_abi_core.services.model_registry.model_errors import (
    MODEL_CREDITS_EXHAUSTED,
    MODEL_ERROR,
    causes,
    describe_model_error,
    model_error_code,
    provider_is_down,
    provider_status,
)

COOLDOWN_SECONDS = 60.0

# On an answer's ``response_metadata`` when it is not the asked model's own: the
# canonical ids asked and answering, and the provider.
ANSWERED_BY = "abi_answered_by"

# How the clients name a provider that could not be reached (no HTTP status), read by
# name: provider packages are not imported.
_UNREACHABLE = {
    "TimeoutError",
    "ConnectionError",
    "TransportError",
    "APIConnectionError",
    "HTTPClientError",
    "NoCredentialsError",
}
# What the engine or a module says of a model it serves.
_UNREACHABLE_CODES = {MODEL_ERROR, "DEADLINE_EXCEEDED", "UNAVAILABLE"}

T = TypeVar("T")
MessageT = TypeVar("MessageT", bound=BaseMessage)


def another_may_answer(exc: BaseException) -> bool:
    """Whether ``exc`` is the provider's trouble (credits, key, rate, outage, model
    withdrawn), not the request's: a request one model refuses is not tried again."""
    if isinstance(exc, ModelBusyError):
        return False
    if model_error_code(exc) != MODEL_ERROR:
        return True
    if provider_is_down(exc):
        return True
    status = provider_status(exc)
    if status is not None:
        return status in (404, 408) or status >= 500
    if isinstance(exc, ModelProviderError):
        return True
    if getattr(exc, "code", None) in _UNREACHABLE_CODES:
        return True
    return any(
        parent.__name__ in _UNREACHABLE
        for cause in causes(exc)
        for parent in type(cause).__mro__
    )


@dataclass(frozen=True)
class Candidate:
    canonical_id: str
    model: Model

    @property
    def live(self) -> Any:
        """The object that answers: LangChain's, or an audio port."""
        return self.model.model

    def __str__(self) -> str:
        return f"{self.canonical_id} at {self.model.provider}"


class Cooldowns:
    """What failed a moment ago, for every model of one registry."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until: dict[tuple[str | None, str], float] = {}

    def add(self, candidate: Candidate, exc: BaseException) -> None:
        # No credits, or a key refused, stops every model of the provider.
        account = (
            model_error_code(exc) == MODEL_CREDITS_EXHAUSTED
            or provider_status(exc) == 401
        )
        model = None if account else candidate.canonical_id
        key = (model, str(candidate.model.provider))
        self._until[key] = self._clock() + COOLDOWN_SECONDS

    def cooling(self, candidate: Candidate) -> bool:
        provider = str(candidate.model.provider)
        now = self._clock()
        return any(
            self._until.get((model, provider), 0.0) > now
            for model in (None, candidate.canonical_id)
        )


class _Call:
    """One call going through a route: which error stops it, which one it ends with."""

    def __init__(self, route: Route) -> None:
        self.route = route
        self.error: Exception | None = None

    def failed(self, candidate: Candidate, exc: Exception) -> None:
        """Note the failure; raise it when it is the request's own."""
        temporary = another_may_answer(exc)
        if not temporary and candidate is self.route.first:
            raise exc
        if temporary:
            self.route.cooldowns.add(candidate, exc)
        # The asked model's own error says more than a backup's.
        if self.error is None or candidate is self.route.first:
            self.error = exc
        logger.warning(f"Model {candidate} failed: {describe_model_error(exc)}")

    def answered(self, candidate: Candidate) -> None:
        if candidate is not self.route.first:
            logger.info(f"Model {self.route.first} answered by {candidate}")

    def exhausted(self) -> Exception:
        return self.error or RuntimeError(f"No model to answer for {self.route.first}")


class Route:
    """The model asked for and what may answer instead, read at each call: modules
    may register models after an agent was built."""

    def __init__(
        self,
        first: Candidate,
        backups: Callable[[], Iterable[Candidate]],
        cooldowns: Cooldowns,
        allowed: Callable[[Candidate], bool] = lambda candidate: True,
    ) -> None:
        self.first, self.cooldowns = first, cooldowns
        self._backups, self._allowed = backups, allowed

    def order(self) -> list[Candidate]:
        """Every candidate once, those that failed a moment ago last."""
        found = {id(self.first.model): self.first}
        for candidate in self._backups():
            found.setdefault(id(candidate.model), candidate)
        return sorted(found.values(), key=self.cooldowns.cooling)

    def _free(self, candidate: Candidate) -> bool:
        """Nothing to ask: the model the caller was authorized to use."""
        return candidate.canonical_id == self.first.canonical_id

    def candidates(self) -> Iterator[Candidate]:
        for candidate in self.order():
            if self._free(candidate) or self._allowed(candidate):
                yield candidate

    async def acandidates(self) -> AsyncIterator[Candidate]:
        for candidate in self.order():
            # The host's answer may wait on the loop that runs this call.
            if self._free(candidate) or await asyncio.to_thread(
                self._allowed, candidate
            ):
                yield candidate

    def run(self, call: Callable[[Candidate], T]) -> T:
        state = _Call(self)
        for candidate in self.candidates():
            try:
                result = call(candidate)
            except Exception as exc:  # noqa: BLE001 - sorted by ``failed``
                state.failed(candidate, exc)
                continue
            state.answered(candidate)
            return result
        raise state.exhausted()

    async def arun(self, call: Callable[[Candidate], Awaitable[T]]) -> T:
        state = _Call(self)
        async for candidate in self.acandidates():
            try:
                result = await call(candidate)
            except Exception as exc:  # noqa: BLE001 - sorted by ``failed``
                state.failed(candidate, exc)
                continue
            state.answered(candidate)
            return result
        raise state.exhausted()


_TOOLS = "_abi_fallback_tools"


class _Tools:
    """Tools given once, written by each provider its own way when it is called."""

    def __init__(self, tools: Any, kwargs: dict[str, Any]) -> None:
        self._tools, self._kwargs = list(tools), kwargs
        self._bound: dict[int, tuple[Any, dict[str, Any]]] = {}

    def of(self, candidate: Candidate) -> tuple[Any, dict[str, Any]]:
        """The candidate's model and the options its ``bind_tools`` gives a call."""
        key = id(candidate.model)
        if key not in self._bound:
            model = candidate.live.bind_tools(self._tools, **self._kwargs)
            options: dict[str, Any] = {}
            while isinstance(model, RunnableBinding):
                options = {**model.kwargs, **options}
                model = model.bound
            # For LangChain's tracing: ``BaseChatModel.invoke`` takes it out too.
            options.pop("ls_structured_output_format", None)
            self._bound[key] = (model, options)
        return self._bound[key]


def _ready(candidate: Candidate, kwargs: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """The candidate's LangChain model, and the call's options in its own terms."""
    options = dict(kwargs)
    tools: _Tools | None = options.pop(_TOOLS, None)
    if tools is None:
        return candidate.live, options
    model, own = tools.of(candidate)
    return model, {**own, **options}


def _says_something(chunk: ChatGenerationChunk) -> bool:
    message = chunk.message
    return bool(
        message.content
        or getattr(message, "tool_call_chunks", None)
        or message.additional_kwargs
    )


def _whole(result: ChatResult) -> ChatGenerationChunk:
    """The answer of a model that does not stream, as its only chunk."""
    message = result.generations[0].message
    fields = message.model_dump(exclude={"type"})
    return ChatGenerationChunk(message=AIMessageChunk(**fields))


class FallbackChatModel(BaseChatModel):
    model_name: str = ""
    output_version: Any = None
    _route: Route = PrivateAttr()

    def __init__(self, route: Route) -> None:
        own = route.first.live
        fields: dict[str, Any] = {
            "model_name": route.first.model.model_id,
            "output_version": getattr(own, "output_version", None),
            # Backups are called below their callbacks: one call is reported once.
            "callbacks": own.callbacks,
            "tags": own.tags,
            "metadata": own.metadata,
            # Each candidate keeps its own answers: a backup's are not the asked model's.
            "cache": False,
        }
        super().__init__(**fields)
        self._route = route

    @property
    def _llm_type(self) -> str:
        return "abi-fallback-chat"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        first = self._route.first
        return {
            "canonical_id": first.canonical_id,
            "provider": str(first.model.provider),
            "model_id": first.model.model_id,
        }

    def bind_tools(self, tools: Any, *, tool_choice: Any = None, **kwargs: Any) -> Any:
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
        # A model that takes no tools says so here, as it does without backups.
        given = _Tools(tools, kwargs)
        given.of(self._route.first)
        return self.bind(**{_TOOLS: given})

    def _signed(self, message: MessageT, candidate: Candidate) -> MessageT:
        """``message``, saying who answered when it is not the model asked. A copy: the
        candidate may keep its own in a cache."""
        first = self._route.first
        if candidate is first:
            return message
        answered = {
            "asked": first.canonical_id,
            "model": candidate.canonical_id,
            "provider": str(candidate.model.provider),
        }
        metadata = {**(message.response_metadata or {}), ANSWERED_BY: answered}
        return message.model_copy(update={"response_metadata": metadata})

    def _signed_result(self, result: ChatResult, candidate: Candidate) -> ChatResult:
        first, *others = result.generations
        message = self._signed(first.message, candidate)
        signed = first.model_copy(update={"message": message})
        return result.model_copy(update={"generations": [signed, *others]})

    def _signed_chunk(
        self, chunk: ChatGenerationChunk, candidate: Candidate
    ) -> ChatGenerationChunk:
        message = self._signed(chunk.message, candidate)
        return chunk.model_copy(update={"message": message})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        def call(candidate: Candidate) -> ChatResult:
            model, options = _ready(candidate, kwargs)
            result = model._generate_with_cache(
                messages, stop=stop, run_manager=run_manager, **options
            )
            return self._signed_result(result, candidate)

        return self._route.run(call)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        async def call(candidate: Candidate) -> ChatResult:
            model, options = _ready(candidate, kwargs)
            result = await model._agenerate_with_cache(
                messages, stop=stop, run_manager=run_manager, **options
            )
            return self._signed_result(result, candidate)

        return await self._route.arun(call)

    # A stream may change model until its first words: after them, what the person
    # has read cannot be taken back.

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        state = _Call(self._route)
        for candidate in self._route.candidates():
            held: list[ChatGenerationChunk] = []
            started = False
            try:
                model, options = _ready(candidate, kwargs)
                if model._should_stream(async_api=False, **{**options, "stream": True}):
                    chunks = model._stream(
                        messages, stop=stop, run_manager=run_manager, **options
                    )
                else:
                    result = model._generate_with_cache(messages, stop=stop, **options)
                    chunks = iter([_whole(result)])
                for chunk in chunks:
                    if not started:
                        held.append(chunk)
                        if not _says_something(chunk):
                            continue
                        started = True
                        yield self._signed_chunk(held[0], candidate)
                        yield from held[1:]
                        continue
                    yield chunk
            except Exception as exc:
                if started:
                    raise
                state.failed(candidate, exc)
                continue
            if not started:
                yield from held
            state.answered(candidate)
            return
        raise state.exhausted()

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        state = _Call(self._route)
        async for candidate in self._route.acandidates():
            held: list[ChatGenerationChunk] = []
            started = False
            try:
                model, options = _ready(candidate, kwargs)
                if model._should_stream(async_api=True, **{**options, "stream": True}):
                    async for chunk in model._astream(
                        messages, stop=stop, run_manager=run_manager, **options
                    ):
                        if started:
                            yield chunk
                            continue
                        held.append(chunk)
                        if _says_something(chunk):
                            started = True
                            yield self._signed_chunk(held[0], candidate)
                            for later in held[1:]:
                                yield later
                else:
                    result = await model._agenerate_with_cache(
                        messages, stop=stop, **options
                    )
                    started = True
                    yield self._signed_chunk(_whole(result), candidate)
            except Exception as exc:
                if started:
                    raise
                state.failed(candidate, exc)
                continue
            if not started:
                for chunk in held:
                    yield chunk
            state.answered(candidate)
            return
        raise state.exhausted()


class FallbackEmbeddings(Embeddings):
    """The same model at another provider: its vectors are the same model's."""

    def __init__(self, route: Route) -> None:
        self._route = route
        # Callers that cache vectors name them after the model (``IntentMapper``).
        self.model_id = route.first.canonical_id

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._route.run(lambda c: c.live.embed_documents(texts))

    def embed_query(self, text: str) -> list[float]:
        return self._route.run(lambda c: c.live.embed_query(text))

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._route.arun(lambda c: c.live.aembed_documents(texts))

    async def aembed_query(self, text: str) -> list[float]:
        return await self._route.arun(lambda c: c.live.aembed_query(text))


class FallbackTranscriber(Transcriber):
    def __init__(self, route: Route) -> None:
        self._route = route

    async def atranscribe(
        self,
        audio: bytes,
        *,
        filename: str = "recording.webm",
        media_type: str = "application/octet-stream",
    ) -> str:
        return await self._route.arun(
            lambda c: c.live.atranscribe(
                audio, filename=filename, media_type=media_type
            )
        )


def voice_at(
    voice: str | None, asked: SpeechModel, answering: SpeechModel
) -> str | None:
    """``voice``, chosen for ``asked``, as ``answering`` has it: its voice for the same
    language, else its default. A voice of one model means nothing to another."""
    if (asked.provider, asked.model_id) == (answering.provider, answering.model_id):
        return voice
    if voice in answering.voices.values():
        return voice
    language = next((lang for lang, v in asked.voices.items() if v == voice), None)
    return answering.voices.get(language or "", answering.default_voice)


class FallbackSpeechSynthesizer(SpeechSynthesizer):
    def __init__(self, route: Route) -> None:
        self._route = route

    async def aspeak(
        self, text: str, *, voice: str | None = None, narration: bool = False
    ) -> SpokenAudio:
        asked: Any = self._route.first.model
        return await self._route.arun(
            lambda c: c.live.aspeak(
                text,
                voice=voice_at(voice, asked, c.model),  # type: ignore[arg-type]
                narration=narration,
            )
        )


WITH_FALLBACK: dict[ModelType, Callable[[Route], Any]] = {
    ModelType.CHAT: FallbackChatModel,
    ModelType.EMBEDDING: FallbackEmbeddings,
    ModelType.TRANSCRIPTION: FallbackTranscriber,
    ModelType.SPEECH: FallbackSpeechSynthesizer,
}
