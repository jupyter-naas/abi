"""Authenticated model lookup/inference boundary with bounded pull streams."""

from __future__ import annotations

import asyncio
import contextlib
import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from uuid import uuid4

from google.protobuf.message import DecodeError
from langchain_core.messages import AIMessage, AIMessageChunk
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    CallContext,
    current_call_context,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_auth import InvalidServiceTokenError, TokenVerifier
from naas_abi_core.engine.nats_identity import caller_context, for_request, refusal
from naas_abi_core.engine.nats_sessions import SessionHost, session_owner, until
from naas_abi_core.engine.nats_transfer import (
    TransferError,
    TransferHost,
    drain_shared,
    same_caller,
    stream_thread,
)
from naas_abi_core.models.Audio import (
    MAX_AUDIO_BYTES,
    MAX_SPEECH_CHARS,
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
)
from naas_abi_core.models.Model import ModelType
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.model_registry.fallback import ANSWERED_BY
from naas_abi_core.services.model_registry.model_errors import (
    MODEL_ACCESS_REFUSED,
    MODEL_CREDITS_EXHAUSTED,
    MODEL_ERROR,
    MODEL_ERROR_SENTENCES,
    MODEL_RATE_LIMITED,
    describe_model_error,
    model_error_code,
    provider_status,
)
from naas_abi_core.services.model_registry.ModelRegistryPort import (
    DefaultModelNotResolvedError,
    IModelRegistry,
    ModelNotFoundError,
    ProviderNotConfiguredError,
)
from naas_abi_proto.model_registry.v1 import model_registry_pb2 as pb
from naas_abi_sdk import overflow
from naas_abi_sdk.broker_flush import flush_to_broker
from naas_abi_sdk.messages import reply
from naas_abi_sdk.model_codec import (
    decode_json,
    decode_message,
    encode_json,
    encode_message,
)
from naas_abi_sdk.telemetry import internal_span, record_error, server_span

OPERATIONS = {
    "list_models": (pb.ListModelsRequest, pb.ListModelsResponse),
    "resolve": (pb.ResolveRequest, pb.ResolveResponse),
    "chat": (pb.ChatRequest, pb.ChatResponse),
    "embed": (pb.EmbedRequest, pb.EmbedResponse),
    "transcribe": (pb.TranscribeRequest, pb.TranscribeResponse),
    "speak": (pb.SpeakRequest, pb.SpeakResponse),
    "stream_open": (pb.StreamOpenRequest, pb.StreamOpenResponse),
    "stream_next": (pb.StreamNextRequest, pb.StreamNextResponse),
    "stream_close": (pb.StreamCloseRequest, pb.StreamCloseResponse),
}

# The kind of model each inference operation runs; any other is a chat.
_OPERATION_KINDS = {
    "embed": ModelType.EMBEDDING.value,
    "transcribe": ModelType.TRANSCRIPTION.value,
    "speak": ModelType.SPEECH.value,
}

# Audio has its own transfer sessions, apart from the chats' (iam_catalog.py). The
# API calls for every person who dictates or listens as itself, one caller, so a
# caller's share is most of them, not a quarter.
AUDIO_SESSIONS = 32
AUDIO_CALLER_SESSIONS = 24
# Above the audio: the rest of the request (reference, file name).
AUDIO_UPLOAD_BYTES = MAX_AUDIO_BYTES + 64 * 1024

_USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens")

# The most tokens a caller may ask one answer for.
MAX_TOKENS_LIMIT = 65_536


def _number(low: float, high: float):
    def check(value: Any) -> bool:
        return (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and math.isfinite(value)
            and low <= value <= high
        )

    return check


def _integer(low: int, high: int):
    def check(value: Any) -> bool:
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and low <= value <= high
        )

    return check


def _one_of(*types: type):
    def check(value: Any) -> bool:
        return isinstance(value, types)

    return check


# What a caller may set on a chat, each with its check. Anything else (the
# provider's model, endpoint, headers, extra request bodies, the number of
# answers, ...) belongs to the registered model and is refused. Tool options are
# listed apart: they go to ``bind_tools``. ``ls_structured_output_format`` is
# LangChain's own marker of a structured-output call.
GENERATION_OPTIONS: dict[str, Any] = {
    "temperature": _number(0, 2),
    "top_p": _number(0, 1),
    "max_tokens": _integer(1, MAX_TOKENS_LIMIT),
    "seed": _integer(-(2**63), 2**63 - 1),
    "response_format": _one_of(dict),
    "ls_structured_output_format": _one_of(dict),
}
TOOL_OPTIONS: dict[str, Any] = {
    "tool_choice": _one_of(str, dict),
    "parallel_tool_calls": _one_of(bool),
    "strict": _one_of(bool),
    "ls_structured_output_format": _one_of(dict),
}


def checked_options(options: dict, allowed: dict[str, Any]) -> dict:
    """``options`` when every key is listed in ``allowed`` and its value passes
    that key's check; ``ValueError`` naming the first that does not."""
    for key, value in options.items():
        check = allowed.get(key)
        if check is None:
            raise ValueError(f"{key!r} is not a generation option")
        if value is not None and not check(value):
            raise ValueError(f"Invalid value for the generation option {key!r}")
    return options


SUBJECT_PREFIX = "abi.svc.model_registry.v1"


def _model_span(operation, canonical, wrapper, inputs):
    """INTERNAL span around one provider call: model identity and counts only,
    never messages, texts, options or credentials."""
    return internal_span(
        f"model {operation} {canonical}",
        {
            "abi.model.id": canonical,
            "abi.model.kind": _OPERATION_KINDS.get(operation, "chat"),
            "abi.model.provider": str(wrapper.provider),
            "abi.model.provider_model_id": wrapper.model_id,
            "abi.model.adapter": type(wrapper.model).__name__,
            "abi.model.inputs": inputs,
        },
    )


def _provider_error(exc: ModelProviderError) -> tuple[str, str]:
    """Code and message of a provider's failure. Its message is written to be shown
    (``ModelProviderError``), unlike any other exception's."""
    if isinstance(exc, ModelBusyError):
        return "RESOURCE_EXHAUSTED", str(exc)
    timed_out = isinstance(exc, ModelProviderTimeoutError)
    return "PROVIDER_TIMEOUT" if timed_out else "PROVIDER_ERROR", str(exc)


_PROVIDER_MESSAGES = {
    MODEL_CREDITS_EXHAUSTED: (
        "The model provider's account has not enough credits for this request"
    ),
    MODEL_ACCESS_REFUSED: "The model provider refused the API key, or none is set",
    MODEL_RATE_LIMITED: "The model is rate limited by its provider",
}


class ModelCallError(TransferError):
    """A provider call that failed, without the provider's own text."""


def _error_of(exc: Exception) -> tuple[str, str]:
    """The code and message a caller gets for ``exc``: the one mapping of one-shot
    requests, streams and transfers. Never a provider's text, which can include
    credentials or prompt contents."""
    if isinstance(exc, ModelCallError):
        return exc.code, str(exc)
    if isinstance(exc, ModelProviderError):
        return _provider_error(exc)
    if isinstance(exc, PermissionDeniedError):
        return "PERMISSION_DENIED", str(exc)
    if isinstance(
        exc,
        (ModelNotFoundError, ProviderNotConfiguredError, DefaultModelNotResolvedError),
    ):
        return "MODEL_NOT_FOUND", "Model or default is not configured"
    # Before the Python types: LangChain raises some provider answers as ValueError.
    status = provider_status(exc)
    code = model_error_code(exc)
    if status is None and code == MODEL_ERROR:
        if isinstance(exc, (ValueError, TypeError, DecodeError)):
            return "INVALID_ARGUMENT", "Invalid model request or provider options"
        if isinstance(exc, NotImplementedError):
            return "NOT_SUPPORTED", "Provider does not support this operation"
        if isinstance(exc, TimeoutError):
            return "DEADLINE_EXCEEDED", "Model request timed out; it was not replayed"
    generic = "Remote model inference failed"
    if status is not None:
        generic += f" (HTTP {status})"
    return code, _PROVIDER_MESSAGES.get(code, generic)


def _request_error(exc: Exception) -> tuple[str, str]:
    """``_error_of``, logging a failure that no provider call has logged."""
    code, message = _error_of(exc)
    if code in MODEL_ERROR_SENTENCES and not isinstance(exc, ModelCallError):
        logger.error("Model request failed: {}", describe_model_error(exc))
    return code, message


@contextlib.contextmanager
def _provider_call(canonical: str, wrapper: Any, span: Any = None) -> Iterator[None]:
    """Around one provider call: a failure is logged once, described on ``span`` and
    raised again as ``ModelCallError``, all without the provider's text."""
    try:
        yield
    except (PermissionDeniedError, ModelNotFoundError):
        raise  # the registry's own refusal (its chat gate), not the provider's
    except asyncio.CancelledError as exc:
        # The only trace of a provider that hangs: a deadline cancels the call.
        logger.warning(
            "Model provider call stopped before its end (deadline, or closed by the "
            "caller): model={} provider={}",
            canonical,
            wrapper.provider,
        )
        # Cancelled between two tries, it carries the provider's error, which the
        # deadline's TimeoutError would take to the span.
        exc.__context__ = None
        raise
    except Exception as exc:  # noqa: BLE001 - sanitize provider failures
        code, message = _error_of(exc)
        status, kind = provider_status(exc), type(exc).__name__
        logger.error(
            "Model provider call failed: {} type={} status={} model={} provider={}",
            code,
            kind,
            status,
            canonical,
            wrapper.provider,
        )
        if span is not None:
            span.set_attribute("abi.model.error_type", kind)
            if status is not None:
                span.set_attribute("http.response.status_code", status)
        raise ModelCallError(code, message) from None


def _add_usage(total, usage):
    """Token counts the provider reported (LangChain sums them across chunks)."""
    for key in _USAGE_KEYS:
        if usage and key in usage:
            total[key] = total.get(key, 0) + usage[key]
    return total


def _record_backup(span, message):
    """Who answered, when it is not the model asked (``fallback.py``)."""
    answered = (message.response_metadata or {}).get(ANSWERED_BY)
    if span is not None and answered:
        span.set_attribute("abi.model.answered_by", answered["model"])
        span.set_attribute("abi.model.answered_by_provider", answered["provider"])


def _record_usage(span, usage):
    if span is not None:
        for key, value in _add_usage({}, usage).items():
            span.set_attribute(f"abi.model.usage.{key}", value)


def _acting_for_nobody(caller: str) -> CallContext:
    return CallContext(principal=service_account(caller)) if caller else ANONYMOUS


@dataclass
class _Stream:
    caller: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=16))
    task: Any = None
    error: Exception | None = None
    sequence: int = 0
    reading: bool = False
    touched: float = 0
    # Who opened it, user included: only the same caller may read or close it.
    # By default ``caller`` acting for nobody, as ``_execute`` assumes.
    context: CallContext | None = None

    def __post_init__(self) -> None:
        if self.context is None:
            self.context = _acting_for_nobody(self.caller)


class ModelRegistryNATS(SessionHost):
    def __init__(
        self,
        registry: IModelRegistry,
        verifier: TokenVerifier,
        *,
        stream_ttl: float = 30,
        deadline: float | None = None,
        transfer_options: dict | None = None,
        owner: str | None = None,
    ):
        """``owner``: the id in stream and transfer subjects; by default the
        engine's (``nats_sessions.owned_by``), else a new one."""
        if any(
            not math.isfinite(v) or v <= 0
            for v in (stream_ttl, deadline)
            if v is not None
        ):
            raise ValueError("Model deadlines must be finite and positive")
        self.registry, self.verifier = registry, verifier
        self.owner = session_owner(owner)
        self.stream_ttl, self.deadline = stream_ttl, deadline
        self.subscriptions: list[Any] = []
        # On the queue group: independent calls and opening a stream.
        self.shared_subscriptions: list[Any] = []
        self.tasks: set[asyncio.Task] = set()
        self.streams: dict[str, _Stream] = {}
        self.max_payload = 512 * 1024
        self._active = 0
        # Apart from ``_active``: recordings never take a chat's place.
        self._audio_active = 0
        options = {
            "max_upload_bytes": 16 * 1024 * 1024,
            "max_buffered_upload_bytes": 64 * 1024 * 1024,
            **(transfer_options or {}),
        }
        if (
            options["max_upload_bytes"] is None
            or options["max_buffered_upload_bytes"] is None
        ):
            raise ValueError("Model upload budgets must be finite")
        self.transfer = TransferHost(
            "abi.svc.model_registry.v1.transfer",
            verifier,
            self._transfer_frames,
            operations=("chat", "stream", "embed"),
            # The request is the upload; the registry authorizes it at start,
            # within the finite budgets above.
            uploads=("chat", "stream", "embed"),
            total_seconds=deadline,
            error_mapper=_request_error,
            owner=self.owner,
            **options,
        )
        self.audio = TransferHost(
            "abi.svc.model_registry.v1.audio",
            verifier,
            self._transfer_frames,
            operations=("transcribe", "speak"),
            # As above: the request is the upload, authorized at start.
            uploads=("transcribe", "speak"),
            total_seconds=deadline,
            error_mapper=_request_error,
            owner=self.owner,
            max_sessions=AUDIO_SESSIONS,
            max_caller_sessions=AUDIO_CALLER_SESSIONS,
            max_upload_bytes=AUDIO_UPLOAD_BYTES,
            # A caller's share is a quarter: four full recordings at once.
            max_buffered_upload_bytes=16 * AUDIO_UPLOAD_BYTES,
        )
        self._reaper: asyncio.Task | None = None

    async def start(self, nc) -> None:
        self.max_payload = min(nc.max_payload, self.max_payload)
        try:
            for operation in OPERATIONS:
                shared = operation not in {"stream_next", "stream_close"}
                self.subscriptions.append(
                    await nc.subscribe(
                        f"abi.svc.model_registry.v1.{operation}",
                        queue="abi.model_registry.owners" if shared else "",
                        cb=partial(self._dispatch, operation),
                    )
                )
                if shared:
                    self.shared_subscriptions.append(self.subscriptions[-1])
            for operation in ("stream_next", "stream_close"):
                self.subscriptions.append(
                    await nc.subscribe(
                        f"abi.svc.model_registry.v1.{self.owner}.{operation}",
                        cb=partial(self._dispatch, operation),
                    )
                )
            await flush_to_broker(nc)
            self._reaper = asyncio.create_task(self._expire())
            await self.transfer.start(nc)
            await self.audio.start(nc)
        except BaseException:
            await self.stop()
            raise

    async def stop_accepting(self) -> None:
        """Drain the queue group; this owner's streams and transfers go on."""
        await drain_shared(self.subscriptions, self.shared_subscriptions)
        await self.transfer.stop_accepting()
        await self.audio.stop_accepting()

    async def sessions_finished(self) -> None:
        """Calls already received and open streams end, then transfers."""
        await until(lambda: not self.tasks and not self.streams)
        await self.transfer.sessions_finished()
        await self.audio.sessions_finished()

    async def stop(self) -> None:
        await self.transfer.stop()
        await self.audio.stop()
        for sub in self.subscriptions:
            await sub.unsubscribe()
        self.subscriptions.clear()
        self.shared_subscriptions.clear()
        if self._reaper:
            self._reaper.cancel()
            await asyncio.gather(self._reaper, return_exceptions=True)
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for stream_id in list(self.streams):
            await self._close(stream_id)

    async def _expire(self):
        while True:
            await asyncio.sleep(min(1, self.stream_ttl))
            now = asyncio.get_running_loop().time()
            for stream_id, stream in list(self.streams.items()):
                if not stream.reading and now - stream.touched > self.stream_ttl:
                    await self._close(stream_id)

    async def _dispatch(self, operation, msg):
        if operation in {"stream_next", "stream_close"}:
            try:
                stream_id = OPERATIONS[operation][0].FromString(msg.data).stream_id
            except DecodeError:
                stream_id = ""
            if ":" in stream_id and stream_id.split(":", 1)[0] != self.owner:
                return
        if len(self.tasks) >= 64:
            response = OPERATIONS[operation][1]()
            response.error.code = "RESOURCE_EXHAUSTED"
            response.error.message = "Model request capacity reached"
            await reply(msg, response.SerializeToString())
            return
        task = asyncio.create_task(self._handle(operation, msg))
        self.tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            logger.error(
                "Model RPC delivery failed: {}", type(task.exception()).__name__
            )

    async def _handle(self, operation, msg):
        if operation in {"stream_next", "stream_close"}:
            # Chunks of an older stream: one span each would flood the trace.
            await self._serve(operation, msg)
            return
        subject = getattr(msg, "subject", "") or f"{SUBJECT_PREFIX}.{operation}"
        # One-shot calls continue the caller's trace, like micro services do.
        with server_span(subject, msg.headers):
            await self._serve(operation, msg)

    async def _serve(self, operation, msg):
        request_type, response_type = OPERATIONS[operation]
        response = response_type()
        try:
            context = caller_context(msg.headers, self.verifier)
            caller = context.principal.id
            # An overflow upload is above the broker limit, so above this cap too.
            if len(msg.data) > self.max_payload or overflow.REQUEST_HEADER in (
                msg.headers or {}
            ):
                raise ValueError("Model request exceeds 512 KiB limit")
            request = request_type.FromString(msg.data)
            timeout = min(
                self.deadline or float("inf"),
                max(0.001, request.context.timeout_ms / 1000),
            )
            context = for_request(context, request)
            with use_call_context(context):
                response = await asyncio.wait_for(
                    self._execute(operation, request, caller, context), timeout
                )
        except InvalidServiceTokenError as exc:
            response.error.code, response.error.message = (
                "UNAUTHENTICATED",
                refusal(exc, "Invalid service token"),
            )
        except PermissionDeniedError as exc:
            response.error.code, response.error.message = _request_error(exc)
        except PermissionError:
            response.error.code, response.error.message = (
                "PERMISSION_DENIED",
                "Stream belongs to another caller",
            )
        except KeyError:
            response.error.code, response.error.message = (
                "NOT_FOUND",
                "Model stream expired or closed",
            )
        except Exception as exc:  # noqa: BLE001 - sanitized at the RPC boundary
            response.error.code, response.error.message = _request_error(exc)
        payload = response.SerializeToString()
        if len(payload) > self.max_payload:
            response = response_type()
            response.error.code, response.error.message = (
                "PAYLOAD_TOO_LARGE",
                "Model response exceeds limit",
            )
            payload = response.SerializeToString()
        if response.error.code:
            record_error(response.error.code, response.error.message)
        if msg.reply:
            await reply(msg, payload)

    async def _substituted(self, ref):
        """``ref``, or the chat model the host gives the caller's container instead
        (``substitute_chat_model``): a module asks for its own model, the workspace it
        runs in may use another. The pinned provider and variant go with the model
        asked. Only a chat model."""
        if ref.kind not in ("", ModelType.CHAT.value):
            return ref
        canonical = ref.canonical_id
        if not canonical and ref.kind == "chat":
            canonical = self.registry.default_chat_model_id or ""
        if not canonical:
            return ref
        container = current_call_context().container
        found = await asyncio.to_thread(
            self.registry.substitute_chat_model, canonical, container
        )
        if not isinstance(found, str) or found == canonical:
            return ref
        return pb.ModelRef(canonical_id=found, kind=ref.kind)

    def _resolve(self, ref, action="Resolve"):
        """``(canonical id, model, run configuration)`` of a reference, checked
        in the domain service with this operation's ``action``."""
        if len(ref.canonical_id) > 512 or len(ref.provider) > 128:
            raise ValueError("Model identifier is too long")
        canonical = ref.canonical_id
        if not canonical:
            if ref.kind in {kind.value for kind in ModelType}:
                canonical = getattr(self.registry, f"default_{ref.kind}_model_id")
            if not canonical:
                raise DefaultModelNotResolvedError()
        model, config = self.registry.resolve_ref(
            canonical,
            kind=ref.kind,
            provider=ref.provider or None,
            model_id=ref.model_id,
            action=action,
        )
        return canonical, model, config

    def _descriptor(self, canonical, model):
        metadata = {
            key: getattr(model, key, None)
            for key in (
                "context_window",
                "dimensions",
                "query_template",
                "query_task",
                "voices",
                "default_voice",
                "pricing",
                "supported_parameters",
            )
        }
        return pb.ModelDescriptor(
            ref=pb.ModelRef(
                canonical_id=canonical,
                provider=str(model.provider),
                model_id=model.model_id,
                kind=model.model_type.value,
            ),
            model_id=model.model_id,
            name=model.name or "",
            description=model.description or "",
            metadata_json=encode_json(metadata),
        )

    async def _chat(self, request, action="Chat"):
        if request.ref.kind != "chat" or not request.messages:
            raise ValueError("Chat requires a chat reference and messages")
        messages = [decode_message(message) for message in request.messages]
        options = decode_json(request.options_json, {})
        tool_options = decode_json(request.tool_options_json, {})
        if not isinstance(options, dict) or not isinstance(tool_options, dict):
            raise TypeError("Model options must be JSON objects")
        # Only listed generation options reach the provider: the model, its
        # endpoint and credentials are the registered model's own.
        options = checked_options(options, GENERATION_OPTIONS)
        tool_options = checked_options(tool_options, TOOL_OPTIONS)
        ref = await self._substituted(request.ref)
        canonical, wrapper, config = await asyncio.to_thread(self._resolve, ref, action)
        model = wrapper.model
        if request.tools_json:
            tools = [decode_json(tool) for tool in request.tools_json]
            if any(not isinstance(tool, dict) for tool in tools):
                raise ValueError("Tools must be JSON definitions")
            model = model.bind_tools(tools, **tool_options)
        elif tool_options:
            raise ValueError("Tool options require tool definitions")
        options = {**options, "stop": list(request.stop) or None, "config": config}
        return canonical, wrapper, model, messages, options

    async def _transcribe(self, request):
        if request.ref.kind != ModelType.TRANSCRIPTION.value:
            raise ValueError("Transcription requires a transcription reference")
        audio = request.audio
        # One copy of the recording is held while the provider listens, not two.
        request.ClearField("audio")
        if not 1 <= len(audio) <= MAX_AUDIO_BYTES:
            raise ValueError("Transcription requires audio, up to 25 MiB")
        canonical, wrapper, _ = await asyncio.to_thread(
            self._resolve, request.ref, "Transcribe"
        )
        with (
            _model_span("transcribe", canonical, wrapper, 1) as span,
            _provider_call(canonical, wrapper, span),
        ):
            text = await wrapper.model.atranscribe(
                audio,
                filename=request.filename or "recording.webm",
                media_type=request.media_type or "application/octet-stream",
            )
        return pb.TranscribeResponse(text=text)

    async def _speak(self, request):
        if request.ref.kind != ModelType.SPEECH.value:
            raise ValueError("Speech requires a speech reference")
        if not 1 <= len(request.text) <= MAX_SPEECH_CHARS:
            raise ValueError("Speech requires 1 to 8192 characters")
        canonical, wrapper, _ = await asyncio.to_thread(
            self._resolve, request.ref, "Speak"
        )
        with (
            _model_span("speak", canonical, wrapper, 1) as span,
            _provider_call(canonical, wrapper, span),
        ):
            spoken = await wrapper.model.aspeak(
                request.text, voice=request.voice or None, narration=request.narration
            )
        return pb.SpeakResponse(audio=spoken.content, media_type=spoken.media_type)

    async def _produce(self, stream, canonical, wrapper, model, messages, options):
        iterator = model.astream(messages, **options)
        try:

            async def consume():
                with _provider_call(canonical, wrapper):
                    async for chunk in iterator:
                        if not isinstance(chunk, AIMessageChunk):
                            raise TypeError("Provider returned a non-AI chunk")
                        encoded = encode_message(chunk)
                        if encoded.ByteSize() > self.max_payload - 128:
                            raise ValueError("Model chunk exceeds payload limit")
                        await stream.queue.put(encoded)

            if self.deadline is None:
                await consume()
            else:
                await asyncio.wait_for(consume(), self.deadline)
        except Exception as exc:  # noqa: BLE001 - deliver stream failure to caller
            stream.error = exc
        finally:
            await iterator.aclose()

    async def _close(self, stream_id):
        stream = self.streams.pop(stream_id, None)
        if stream:
            stream.task.cancel()
            await asyncio.gather(stream.task, return_exceptions=True)

    async def _transfer_frames(self, operation, metadata, source):
        request_type = OPERATIONS["chat" if operation == "stream" else operation][0]
        request = request_type.FromString(
            await stream_thread(source.read) if source else b""
        )
        if operation != "stream":
            response = await self._execute(operation, request, "")
            yield response.SerializeToString()
            return
        canonical, wrapper, model, messages, options = await self._chat(
            request, "ChatStream"
        )
        with (
            _model_span("stream", canonical, wrapper, len(messages)) as span,
            _provider_call(canonical, wrapper, span),
        ):
            usage: dict[str, int] = {}
            iterator = model.astream(messages, **options)
            try:
                async for chunk in iterator:
                    if not isinstance(chunk, AIMessageChunk):
                        raise TypeError("Provider returned a non-AI chunk")
                    _add_usage(usage, chunk.usage_metadata)
                    _record_backup(span, chunk)
                    yield encode_message(chunk).SerializeToString()
            finally:
                await iterator.aclose()
                _record_usage(span, usage)

    @staticmethod
    def _owns(stream: _Stream, caller: str, context: CallContext) -> bool:
        """The same actor acting for the same user as the stream's opener."""
        return (
            stream.caller == caller
            and stream.context is not None
            and same_caller(stream.context, context)
        )

    async def _execute(self, operation, request, caller, context=None):
        """``context``: the verified caller; by default ``caller`` acting for nobody."""
        if context is None:
            context = _acting_for_nobody(caller)
        if operation == "list_models":
            entries = await asyncio.to_thread(self.registry.list_registered_models)
            routing = self.registry.routing()
            return pb.ListModelsResponse(
                models=[self._descriptor(cid, model) for cid, model in entries],
                default_chat_model_id=self.registry.default_chat_model_id or "",
                default_embedding_model_id=self.registry.default_embedding_model_id
                or "",
                default_transcription_model_id=(
                    self.registry.default_transcription_model_id or ""
                ),
                default_speech_model_id=self.registry.default_speech_model_id or "",
                defaults=[
                    pb.DefaultModels(
                        kind=kind.value,
                        choices=[
                            pb.ModelChoice(
                                canonical_id=choice.model,
                                provider=choice.provider or "",
                            )
                            for choice in choices
                        ],
                    )
                    for kind, choices in routing.defaults.items()
                    if choices
                ],
                provider_order=routing.provider_order,
            )
        if operation == "resolve":
            ref = await self._substituted(request.ref)
            cid, model, _ = await asyncio.to_thread(self._resolve, ref)
            return pb.ResolveResponse(model=self._descriptor(cid, model))
        if operation == "stream_close":
            stream = self.streams.get(request.stream_id)
            if stream and not self._owns(stream, caller, context):
                raise PermissionError()
            await self._close(request.stream_id)
            return pb.StreamCloseResponse()
        if operation == "stream_next":
            stream = self.streams[request.stream_id]
            if not self._owns(stream, caller, context):
                raise PermissionError()
            if stream.reading or request.sequence != stream.sequence:
                raise ValueError("Concurrent or out-of-order stream read")
            stream.reading = True
            stream.touched = asyncio.get_running_loop().time()
            try:
                if stream.queue.empty() and not stream.task.done():
                    waiting = asyncio.create_task(stream.queue.get())
                    try:
                        await asyncio.wait(
                            (waiting, stream.task), return_when=asyncio.FIRST_COMPLETED
                        )
                        if waiting.done():
                            chunk = waiting.result()
                            sequence = stream.sequence
                            stream.sequence += 1
                            return pb.StreamNextResponse(chunk=chunk, sequence=sequence)
                    finally:
                        waiting.cancel()
                        await asyncio.gather(waiting, return_exceptions=True)
                if stream.queue.empty():
                    if stream.error:
                        raise stream.error
                    return pb.StreamNextResponse(done=True, sequence=stream.sequence)
                chunk = stream.queue.get_nowait()
                response = pb.StreamNextResponse(chunk=chunk, sequence=stream.sequence)
                stream.sequence += 1
                return response
            finally:
                stream.reading = False
                stream.touched = asyncio.get_running_loop().time()
        if operation in {"transcribe", "speak"}:
            if self._audio_active >= AUDIO_SESSIONS:
                raise ModelBusyError("too many recordings and readings at once")
            self._audio_active += 1
            try:
                if operation == "transcribe":
                    return await self._transcribe(request)
                return await self._speak(request)
            finally:
                self._audio_active -= 1
        if self._active + len(self.streams) >= 32:
            raise ValueError("Model inference capacity reached")
        self._active += 1
        try:
            if operation == "embed":
                if (
                    request.ref.kind != "embedding"
                    or not 1 <= len(request.texts) <= 1024
                    or (request.query and len(request.texts) != 1)
                ):
                    raise ValueError("Embedding requires 1..1024 texts (one for query)")
                canonical, wrapper, _ = await asyncio.to_thread(
                    self._resolve, request.ref, "Embed"
                )
                with (
                    _model_span(
                        "embed", canonical, wrapper, len(request.texts)
                    ) as span,
                    _provider_call(canonical, wrapper, span),
                ):
                    vectors = (
                        [await wrapper.model.aembed_query(request.texts[0])]
                        if request.query
                        else await wrapper.model.aembed_documents(list(request.texts))
                    )
                if len(vectors) != len(request.texts) or any(
                    not math.isfinite(v) for vector in vectors for v in vector
                ):
                    raise ValueError("Provider returned invalid embeddings")
                return pb.EmbedResponse(
                    vectors=[pb.Vector(values=vector) for vector in vectors]
                )
            canonical, wrapper, model, messages, options = await self._chat(
                request.chat if operation == "stream_open" else request,
                "ChatStream" if operation == "stream_open" else "Chat",
            )
            if operation == "chat":
                with (
                    _model_span("chat", canonical, wrapper, len(messages)) as span,
                    _provider_call(canonical, wrapper, span),
                ):
                    message = await model.ainvoke(messages, **options)
                    _record_usage(span, getattr(message, "usage_metadata", None))
                    _record_backup(span, message)
                if not isinstance(message, AIMessage):
                    raise TypeError("Provider returned a non-AI message")
                return pb.ChatResponse(message=encode_message(message))
            stream_id = f"{self.owner}:{uuid4().hex}"
            stream = _Stream(
                caller, touched=asyncio.get_running_loop().time(), context=context
            )
            self.streams[stream_id] = stream
            stream.task = asyncio.create_task(
                self._produce(stream, canonical, wrapper, model, messages, options)
            )

            def finished(task):
                if not task.cancelled() and task.exception():
                    stream.error = task.exception()

            stream.task.add_done_callback(finished)
            return pb.StreamOpenResponse(stream_id=stream_id)
        finally:
            self._active -= 1
