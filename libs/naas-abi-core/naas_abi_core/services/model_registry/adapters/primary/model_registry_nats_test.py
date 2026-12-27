import asyncio
import io
from typing import Any
from unittest.mock import Mock

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.model_registry.adapters.primary.model_registry_nats import (
    ModelCallError,
    ModelRegistryNATS,
    _Stream,
)
from naas_abi_proto.model_registry.v1 import model_registry_pb2 as pb


def test_waiting_stream_wakes_on_producer_completion():
    async def scenario():
        primary = ModelRegistryNATS(Mock(), "test")
        stream = _Stream("caller")
        finished = asyncio.Event()

        async def producer():
            await finished.wait()

        stream.task = asyncio.create_task(producer())
        primary.streams["id"] = stream
        waiting = asyncio.create_task(
            primary._execute(
                "stream_next", pb.StreamNextRequest(stream_id="id"), "caller"
            )
        )
        await asyncio.sleep(0)
        assert not waiting.done()
        finished.set()
        assert (await asyncio.wait_for(waiting, 1)).done
        assert not stream.reading
        await primary._close("id")

    asyncio.run(scenario())


def test_a_stream_belongs_to_its_actor_and_the_user_it_acts_for():
    from naas_abi_core.engine.call_context import CallContext, service_account, user

    ada = CallContext(principal=service_account("api"), on_behalf_of=user("usr-ada"))
    bob = CallContext(principal=service_account("api"), on_behalf_of=user("usr-bob"))

    async def scenario():
        primary = ModelRegistryNATS(Mock(), "test")
        stream = _Stream("api", context=ada)
        stream.task = asyncio.create_task(asyncio.sleep(0))
        await stream.task
        primary.streams["id"] = stream
        for operation, request in (
            ("stream_next", pb.StreamNextRequest(stream_id="id")),
            ("stream_close", pb.StreamCloseRequest(stream_id="id")),
        ):
            with pytest.raises(PermissionError):
                await primary._execute(operation, request, "api", bob)
        assert "id" in primary.streams  # bob closed nothing
        read = await primary._execute(
            "stream_next", pb.StreamNextRequest(stream_id="id"), "api", ada
        )
        assert read.done
        await primary._execute(
            "stream_close", pb.StreamCloseRequest(stream_id="id"), "api", ada
        )
        assert "id" not in primary.streams

    asyncio.run(scenario())


def test_a_stream_open_at_the_handover_goes_on_until_it_ends():
    from unittest.mock import AsyncMock, MagicMock

    async def scenario():
        primary = ModelRegistryNATS(Mock(), "test")
        shared, owned = MagicMock(), MagicMock()
        shared.drain, owned.drain = AsyncMock(), AsyncMock()
        shared._conn = MagicMock(
            _send_unsubscribe=AsyncMock(), _flush_pending=AsyncMock(), flush=AsyncMock()
        )
        owned.unsubscribe = AsyncMock()
        primary.subscriptions = [shared, owned]
        primary.shared_subscriptions = [shared]
        stream = _Stream("caller")
        stream.task = asyncio.create_task(asyncio.Event().wait())
        primary.streams["id"] = stream

        await primary.stop_accepting()
        shared._conn._send_unsubscribe.assert_awaited_once_with(shared._id)
        shared.drain.assert_awaited_once()
        owned.drain.assert_not_awaited()
        assert primary.subscriptions == [owned]

        finishing = asyncio.create_task(primary.sessions_finished())
        await asyncio.sleep(0.2)
        assert not finishing.done()
        await primary._close("id")
        await asyncio.wait_for(finishing, 1)
        await primary.stop()
        owned.unsubscribe.assert_awaited_once()

    asyncio.run(scenario())


def test_provider_errors_are_sanitized_and_mapped():
    from unittest.mock import AsyncMock

    from naas_abi_core.services.model_registry.ModelRegistryPort import (
        ModelNotFoundError,
    )

    async def scenario():
        secret = TEST_TOKENS.verifier
        primary = ModelRegistryNATS(Mock(), secret)
        for error, code in [
            (RuntimeError("private provider details"), "MODEL_ERROR"),
            (ModelNotFoundError(), "MODEL_NOT_FOUND"),
            (NotImplementedError(), "NOT_SUPPORTED"),
            (ValueError(), "INVALID_ARGUMENT"),
            (TimeoutError(), "DEADLINE_EXCEEDED"),
        ]:
            primary._execute = AsyncMock(side_effect=error)
            msg = _message("chat", pb.ChatRequest(), {})
            await primary._handle("chat", msg)
            response = pb.ChatResponse.FromString(_published(msg))
            assert response.error.code == code
            assert "private provider details" not in response.error.message

    asyncio.run(scenario())


PRIVATE = "sk-private in the secret prompt"


class ProviderError(Exception):
    """An exception like the OpenAI and Anthropic clients'."""

    def __init__(self, status_code=None):
        super().__init__(PRIVATE)
        if status_code is not None:
            self.status_code = status_code


PROVIDER_FAILURES = [
    (401, "MODEL_ACCESS_REFUSED"),
    (402, "MODEL_CREDITS_EXHAUSTED"),
    (403, "MODEL_ACCESS_REFUSED"),
    (429, "MODEL_RATE_LIMITED"),
    (503, "MODEL_ERROR"),
    (None, "MODEL_ERROR"),
]


@pytest.fixture
def logged():
    from naas_abi_core import logger

    lines: list[str] = []
    # Loguru's own format: the traceback of a logged exception follows the message.
    sink = logger.add(lines.append, level="INFO", format="{message}")
    yield lines
    logger.remove(sink)


def _one_shot_error(primary):
    return _one_shot(primary, primary.verifier, {}).error


def _stream_error(primary):
    """A stream opened with ``stream_open``, read until its failure."""

    async def scenario():
        opened = await primary._execute(
            "stream_open", pb.StreamOpenRequest(chat=_chat_request()), "caller"
        )
        msg = _message(
            "stream_next", pb.StreamNextRequest(stream_id=opened.stream_id), {}
        )
        await primary._handle("stream_next", msg)
        await primary._close(opened.stream_id)
        return pb.StreamNextResponse.FromString(_published(msg)).error

    return asyncio.run(scenario())


def _transfer_error(primary, operation):
    """The error a transfer's caller reads: what ``TransferHost`` maps."""
    try:
        _frames(primary, operation, _chat_request())
    except Exception as exc:  # noqa: BLE001 - mapped as the host does
        code, message = primary.transfer._error(exc)
        return pb.ChatResponse(error={"code": code, "message": message}).error
    raise AssertionError("the provider did not fail")


@pytest.mark.parametrize(("status", "code"), PROVIDER_FAILURES)
@pytest.mark.parametrize(
    "call",
    [
        _one_shot_error,
        _stream_error,
        lambda primary: _transfer_error(primary, "chat"),
        lambda primary: _transfer_error(primary, "stream"),
    ],
    ids=["one-shot", "stream", "transferred chat", "transferred stream"],
)
def test_a_provider_failure_says_its_kind_and_never_its_text(
    logged, spans, call, status, code
):
    primary = _registry_primary(error=ProviderError(status))
    primary.verifier = primary.transfer.verifier = TEST_TOKENS.verifier

    error = call(primary)

    assert error.code == code
    assert ("(HTTP 503)" in error.message) is (status == 503)
    failures = [line for line in logged if "Model provider call failed" in line]
    assert len(failures) == 1
    for fact in ("ProviderError", f"status={status}", "model=gpt-x", "provider=openai"):
        assert fact in failures[0]
    recorded = [span.to_json() for span in spans.get_finished_spans()]
    for text in (error.message, *logged, *recorded):
        assert "sk-private" not in text and "secret prompt" not in text


def test_an_embedding_failure_is_reported_like_a_chats(logged, spans):
    from langchain_core.embeddings import DeterministicFakeEmbedding

    class Refused(DeterministicFakeEmbedding):
        def embed_documents(self, texts):
            raise ProviderError(402)

    request = pb.EmbedRequest(
        ref=pb.ModelRef(canonical_id="embed-x", kind="embedding"), texts=["alpha"]
    )
    with pytest.raises(ModelCallError) as failure:
        _frames(_registry_primary(embeddings=Refused(size=4)), "embed", request)

    assert failure.value.code == "MODEL_CREDITS_EXHAUSTED"
    (line,) = [line for line in logged if "Model provider call failed" in line]
    assert "status=402 model=embed-x provider=openai" in line
    (span,) = spans.get_finished_spans()
    assert span.attributes["abi.model.error_type"] == "ProviderError"
    assert span.attributes["http.response.status_code"] == 402
    assert "sk-private" not in span.to_json()


@pytest.mark.parametrize(
    ("status", "code"), [(None, "MODEL_ERROR"), (401, "MODEL_ACCESS_REFUSED")]
)
def test_a_failure_before_the_provider_call_is_logged_too(logged, status, code):
    """Building an off-catalog model fails: no provider call has logged it."""
    primary = _registry_primary()
    primary.verifier = TEST_TOKENS.verifier

    def broken(ref, action="Resolve"):
        raise ProviderError(status)

    primary._resolve = broken

    assert _one_shot_error(primary).code == code
    (line,) = [line for line in logged if "Model request failed" in line]
    assert code in line and "sk-private" not in line


def test_a_call_cut_between_two_tries_does_not_carry_the_providers_error(logged):
    class Retrying(UsageModel):
        async def _agenerate(self, *args, **kwargs):
            try:
                raise ProviderError(503)
            except ProviderError:
                await asyncio.Event().wait()

    async def scenario():
        primary = _registry_primary(model=Retrying())
        call = asyncio.create_task(primary._execute("chat", _chat_request(), "caller"))
        await asyncio.wait_for(call, 0.05)

    with pytest.raises(TimeoutError) as failure:
        asyncio.run(scenario())

    import traceback

    assert "sk-private" not in "".join(traceback.format_exception(failure.value))
    assert not any("sk-private" in line for line in logged)


def test_a_provider_value_error_or_key_error_is_not_the_callers_text(logged, spans):
    """Python errors a provider client raises itself: same codes as before for a bad
    value, never "stream expired" for a KeyError, and no text either."""
    for error, code in [
        (ValueError(PRIVATE), "INVALID_ARGUMENT"),
        (ValueError({"message": PRIVATE, "code": 402}), "MODEL_CREDITS_EXHAUSTED"),
        (KeyError(PRIVATE), "MODEL_ERROR"),
        (TimeoutError(PRIVATE), "DEADLINE_EXCEEDED"),
    ]:
        primary = _registry_primary(error=error)
        primary.verifier = TEST_TOKENS.verifier
        assert _one_shot_error(primary).code == code
    recorded = [span.to_json() for span in spans.get_finished_spans()]
    assert not any("sk-private" in text for text in (*logged, *recorded))


def test_a_provider_that_hangs_past_the_deadline_is_logged(logged):
    class Hanging(UsageModel):
        async def _agenerate(self, *args, **kwargs):
            await asyncio.Event().wait()

    primary = _registry_primary(model=Hanging())
    primary.verifier = TEST_TOKENS.verifier
    primary.deadline = 0.05

    assert _one_shot_error(primary).code == "DEADLINE_EXCEEDED"
    (line,) = [line for line in logged if "stopped before its end" in line]
    assert "model=gpt-x provider=openai" in line


def test_a_refusal_of_the_registry_is_not_a_provider_failure(logged):
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    denied = PermissionDeniedError("model_registry:Chat", "model/gpt-x")
    primary = _registry_primary(error=denied)
    primary.verifier = TEST_TOKENS.verifier

    error = _one_shot_error(primary)

    assert (error.code, error.message) == ("PERMISSION_DENIED", str(denied))
    assert not any("Model provider call failed" in line for line in logged)


def test_model_upload_budgets_apply_without_engine_configuration():
    import pytest

    primary = ModelRegistryNATS(Mock(), "test")
    assert primary.transfer.max_upload_bytes == 16 * 1024 * 1024
    assert primary.transfer.max_buffered_upload_bytes == 64 * 1024 * 1024
    with pytest.raises(ValueError, match="finite"):
        ModelRegistryNATS(Mock(), "test", transfer_options={"max_upload_bytes": None})


@pytest.fixture
def spans(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from naas_abi_sdk import telemetry
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_tracer", lambda: provider.get_tracer("test"))
    return exporter


class UsageModel(BaseChatModel):
    """Reports token usage like real providers; can fail like one."""

    error: Any = None

    @property
    def _llm_type(self) -> str:
        return "usage-test"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.error is not None:
            raise self.error
        usage = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
        message = AIMessage(content="answer text", usage_metadata=usage)
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.error is not None:
            raise self.error
        for content, output in (("ans", 1), ("wer", 2)):
            usage = {
                "input_tokens": 7 if content == "ans" else 0,
                "output_tokens": output,
                "total_tokens": output + (7 if content == "ans" else 0),
            }
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=content, usage_metadata=usage)
            )


REJECTED = RuntimeError("provider rejected key sk-private")


def _registry_primary(error=None, model=None, embeddings=None):
    from langchain_core.embeddings import DeterministicFakeEmbedding
    from naas_abi_core.models.Model import ChatModel, EmbeddingModel

    models = {
        "gpt-x": ChatModel(
            model_id="gpt-x-2026",
            provider="openai",
            model=model or UsageModel(error=error),
        ),
        "embed-x": EmbeddingModel(
            model_id="embed-x-v2",
            provider="openai",
            model=embeddings or DeterministicFakeEmbedding(size=4),
        ),
    }
    primary = ModelRegistryNATS(Mock(), "test")
    primary._resolve = lambda ref, action="Resolve": (
        ref.canonical_id,
        models[ref.canonical_id],
        None,
    )
    return primary


def _frames(primary, operation, request):
    async def collect():
        source = io.BytesIO(request.SerializeToString())
        return [f async for f in primary._transfer_frames(operation, b"", source)]

    return asyncio.run(collect())


def _chat_request():
    from langchain_core.messages import HumanMessage
    from naas_abi_sdk.model_codec import encode_message

    return pb.ChatRequest(
        ref=pb.ModelRef(canonical_id="gpt-x", kind="chat"),
        messages=[encode_message(HumanMessage("secret prompt"))],
    )


def _assert_no_content(span):
    for value in span.attributes.values():
        assert not any(
            word in str(value) for word in ("secret prompt", "answer", "alpha")
        )


@pytest.mark.parametrize("operation", ["chat", "stream"])
def test_a_transferred_chat_runs_in_a_model_span_without_content(spans, operation):
    from opentelemetry.trace import SpanKind

    assert _frames(_registry_primary(), operation, _chat_request())

    (span,) = spans.get_finished_spans()
    assert span.name == f"model {operation} gpt-x" and span.kind is SpanKind.INTERNAL
    assert span.attributes["abi.model.id"] == "gpt-x"
    assert span.attributes["abi.model.kind"] == "chat"
    assert span.attributes["abi.model.provider"] == "openai"
    assert span.attributes["abi.model.provider_model_id"] == "gpt-x-2026"
    assert span.attributes["abi.model.adapter"] == "UsageModel"
    assert span.attributes["abi.model.inputs"] == 1
    assert span.attributes["abi.model.usage.input_tokens"] == 7
    assert span.attributes["abi.model.usage.output_tokens"] == 3
    assert span.attributes["abi.model.usage.total_tokens"] == 10
    _assert_no_content(span)


def test_a_transferred_embedding_runs_in_a_model_span_without_content(spans):
    request = pb.EmbedRequest(
        ref=pb.ModelRef(canonical_id="embed-x", kind="embedding"),
        texts=["alpha", "beta"],
    )
    assert _frames(_registry_primary(), "embed", request)

    (span,) = spans.get_finished_spans()
    assert span.name == "model embed embed-x"
    assert span.attributes["abi.model.kind"] == "embedding"
    assert span.attributes["abi.model.provider_model_id"] == "embed-x-v2"
    assert span.attributes["abi.model.adapter"] == "DeterministicFakeEmbedding"
    assert span.attributes["abi.model.inputs"] == 2
    assert "abi.model.usage.input_tokens" not in span.attributes
    _assert_no_content(span)


def test_a_failing_model_call_fails_its_span_without_the_providers_text(spans):
    from opentelemetry.trace import StatusCode

    with pytest.raises(ModelCallError, match="Remote model inference failed"):
        _frames(_registry_primary(error=REJECTED), "chat", _chat_request())

    (span,) = spans.get_finished_spans()
    assert span.name == "model chat gpt-x"
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["abi.model.error_type"] == "RuntimeError"
    assert "http.response.status_code" not in span.attributes
    assert "sk-private" not in span.to_json()


def _message(operation, request, headers):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    request.context.timeout_ms = 5000
    return SimpleNamespace(
        subject=f"abi.svc.model_registry.v1.{operation}",
        data=request.SerializeToString(),
        headers={"Nats-Auth-Token": TEST_TOKENS.token("caller"), **headers},
        reply="_INBOX.reply.1",
        respond=AsyncMock(),
        _client=SimpleNamespace(max_payload=1024 * 1024, publish=AsyncMock()),
    )


def _published(msg):
    return msg._client.publish.call_args.args[1]


def _one_shot(primary, secret, headers):
    msg = _message("chat", _chat_request(), headers)
    asyncio.run(primary._handle("chat", msg))
    return pb.ChatResponse.FromString(_published(msg))


def _caller_headers():
    from opentelemetry import trace
    from opentelemetry.propagate import inject
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    parent = SpanContext(
        trace_id=0x1234, span_id=0x5678, is_remote=True, trace_flags=TraceFlags(1)
    )
    headers: dict[str, str] = {}
    inject(headers, context=trace.set_span_in_context(NonRecordingSpan(parent)))
    return headers


def test_a_one_shot_model_call_continues_the_callers_trace(spans):
    from opentelemetry.trace import SpanKind

    secret = TEST_TOKENS.verifier
    primary = _registry_primary()
    primary.verifier = secret

    assert not _one_shot(primary, secret, _caller_headers()).HasField("error")

    by_name = {span.name: span for span in spans.get_finished_spans()}
    server = next(s for s in by_name.values() if s.kind is SpanKind.SERVER)
    model = by_name["model chat gpt-x"]
    assert server.context.trace_id == model.context.trace_id == 0x1234
    assert model.parent.span_id == server.context.span_id


def test_a_failed_one_shot_call_marks_its_server_span(spans):
    from opentelemetry.trace import SpanKind, StatusCode

    secret = TEST_TOKENS.verifier
    primary = _registry_primary(error=REJECTED)
    primary.verifier = secret

    assert _one_shot(primary, secret, _caller_headers()).error.code == "MODEL_ERROR"

    (server,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert server.status.status_code is StatusCode.ERROR
    assert "MODEL_ERROR" in server.status.description
    assert "sk-private" not in server.status.description


class RecordingModel(BaseChatModel):
    """Records what reaches the provider: invocation kwargs and tool binding."""

    seen: list[dict] = []

    @property
    def _llm_type(self) -> str:
        return "recording-test"

    def bind_tools(self, tools, **kwargs):
        self.seen.append({"bind_tools": kwargs})
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(kwargs)
        return ChatResult(generations=[ChatGeneration(message=AIMessage("ok"))])


def _recording_primary():
    from naas_abi_core.models.Model import ChatModel

    model = RecordingModel(seen=[])
    primary = ModelRegistryNATS(Mock(), "test")
    primary._resolve = lambda ref, action="Resolve": (
        ref.canonical_id,
        ChatModel(model_id="cheap-2026", provider="openai", model=model),
        None,
    )
    return primary, model


def _chat(primary, options=None, tool_options=None, tools=False):
    from naas_abi_sdk.model_codec import encode_json

    request = _chat_request()
    request.options_json = encode_json(options or {})
    request.tool_options_json = encode_json(tool_options or {})
    if tools:
        request.tools_json.append(
            encode_json({"type": "function", "function": {"name": "add"}})
        )
    return asyncio.run(primary._execute("chat", request, "caller"))


@pytest.mark.parametrize(
    "options",
    [
        {"model": "premium-2026"},
        {"n": 8},
        {"base_url": "http://127.0.0.1:9"},
        {"extra_body": {"model": "premium-2026"}},
        {"extra_headers": {"X-Other": "1"}},
        {"extra_query": {"a": "b"}},
        {"timeout": 9999},
        {"stop": ["x"]},
        {"config": {}},
        {"_private": 1},
        {"max_tokens": 10**7},
        {"temperature": "hot"},
        {"top_p": 2},
        {"seed": True},
    ],
)
def test_chat_options_keep_to_listed_generation_options(options):
    primary, model = _recording_primary()

    with pytest.raises(ValueError):
        _chat(primary, options)

    assert model.seen == []


@pytest.mark.parametrize(
    "tool_options",
    [{"model": "premium-2026"}, {"n": 8}, {"extra_body": {}}, {"tool_choice": 3}],
)
def test_tool_options_keep_to_listed_tool_options(tool_options):
    primary, model = _recording_primary()

    with pytest.raises(ValueError):
        _chat(primary, tool_options=tool_options, tools=True)

    assert model.seen == []


def test_listed_generation_and_tool_options_reach_the_provider():
    primary, model = _recording_primary()
    options = {
        "temperature": 0.2,
        "top_p": 0.9,
        "max_tokens": 256,
        "seed": 7,
        "response_format": {"type": "json_object"},
    }
    tool_options = {"tool_choice": "add", "parallel_tool_calls": False, "strict": True}

    _chat(primary, options, tool_options, tools=True)

    bound, invoked = model.seen
    assert bound == {"bind_tools": tool_options}
    assert {key: invoked[key] for key in options} == options
    assert "model" not in invoked and "n" not in invoked


# -- a host's substitute (a workspace's models) -----------------------------------------


def _substituting_primary(substitute):
    """A primary over a real registry holding two chat models, with ``substitute``."""
    from naas_abi_core.models.Model import ChatModel
    from naas_abi_core.services.model_registry.ModelRegistryService import (
        ModelRegistryService,
    )

    registry = ModelRegistryService()
    for cid, model_id in (("gpt-x", "gpt-x-2026"), ("qwen-3.8", "qwen-3.8-int4")):
        registry.register(
            cid, ChatModel(model_id=model_id, provider="openai", model=UsageModel())
        )
    registry.register_model_substitute(substitute)
    primary = ModelRegistryNATS(registry, "test")
    resolved: list[str] = []

    def resolve(ref, action="Resolve"):
        resolved.append(ref.canonical_id)
        model = registry._get_chat_model(ref.canonical_id, ref.provider or None)
        if ref.model_id and model.model_id != ref.model_id:
            raise AssertionError("a pinned variant of another model")
        return ref.canonical_id, model, None

    primary._resolve = resolve
    return primary, resolved


def _in(container):
    from dataclasses import replace

    from naas_abi_core.engine.call_context import current_call_context, use_call_context

    return use_call_context(replace(current_call_context(), container=container))


def test_a_remote_chat_uses_the_model_its_container_is_given():
    """The module's own model is swapped, pinned provider and variant dropped, before
    the registry resolves it: the descriptor names the substitute."""
    primary, resolved = _substituting_primary(
        lambda container, cid: "qwen-3.8" if container == "ws-a" else cid
    )
    request = _chat_request()
    request.ref.provider, request.ref.model_id = "openai", "gpt-x-2026"
    with _in("ws-a"):
        asyncio.run(primary._execute("chat", request, "caller"))
    with _in("ws-b"):
        asyncio.run(primary._execute("chat", _chat_request(), "caller"))
    assert resolved == ["qwen-3.8", "gpt-x"]


def test_a_remote_resolve_names_the_substitute():
    primary, _resolved = _substituting_primary(lambda container, cid: "qwen-3.8")
    with _in("ws-a"):
        response = asyncio.run(
            primary._execute(
                "resolve",
                pb.ResolveRequest(ref=pb.ModelRef(canonical_id="gpt-x", kind="chat")),
                "caller",
            )
        )
    assert response.model.ref.canonical_id == "qwen-3.8"


def test_an_embedding_is_never_substituted():
    primary, _resolved = _substituting_primary(lambda container, cid: "qwen-3.8")
    request = pb.EmbedRequest(
        ref=pb.ModelRef(canonical_id="embed-x", kind="embedding"), texts=["a"]
    )
    ref = asyncio.run(primary._substituted(request.ref))
    assert ref.canonical_id == "embed-x"


def test_a_described_embedding_model_carries_its_query_template():
    import json

    from langchain_core.embeddings import DeterministicFakeEmbedding
    from naas_abi_core.models.Model import EmbeddingModel

    model = EmbeddingModel(
        model_id="qwen3-embedding-0.6b",
        provider="local",
        model=DeterministicFakeEmbedding(size=4),
        dimensions=4,
        query_template="Instruct: {task}\nQuery:{text}",
        query_task="Find the person",
    )
    descriptor = ModelRegistryNATS(Mock(), "test")._descriptor(
        "qwen3-embedding-0.6b", model
    )
    metadata = json.loads(descriptor.metadata_json)
    assert metadata["dimensions"] == 4
    assert metadata["query_template"] == "Instruct: {task}\nQuery:{text}"
    assert metadata["query_task"] == "Find the person"
