"""Local registration at bootstrap; all model reads and inference cross NATS."""

from naas_abi_core.engine import nats_runtime
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_naming import connection_name
from naas_abi_core.models.Audio import (
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
    SpeechSynthesizer,
    SpokenAudio,
    Transcriber,
)
from naas_abi_core.models.Model import (
    ChatModel,
    EmbeddingModel,
    ModelType,
    SpeechModel,
    TranscriptionModel,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.model_registry.ModelRegistryPort import ModelNotFoundError
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.model_registry.routing import ModelChoice, ModelRouting
from naas_abi_sdk.model_registry import ModelRegistryClient
from naas_abi_sdk.services.model_registry import ModelRegistryService as RemoteRegistry
from naas_abi_sdk.transport import RPCError, Transport


def _domain_error(exc: RPCError) -> Exception:
    """The serving engine's error (``model_registry_nats``) as the registry's own."""
    match exc.code:
        case "MODEL_NOT_FOUND":
            return ModelNotFoundError(str(exc))
        case "PERMISSION_DENIED":
            return PermissionDeniedError(message=str(exc))
        case "PROVIDER_ERROR":
            return ModelProviderError(exc.message)
        case "PROVIDER_TIMEOUT":
            return ModelProviderTimeoutError(exc.message)
    return exc


async def _with_domain_errors(coroutine):
    try:
        return await coroutine
    except RPCError as exc:
        error = _domain_error(exc)
        if error is exc:
            raise
        raise error from exc


async def _audio(coroutine):
    """An audio model fails as its port says, whatever failed on the way to it."""
    try:
        return await _with_domain_errors(coroutine)
    except TimeoutError as exc:
        raise ModelProviderTimeoutError("the model did not answer in time") from exc
    except RPCError as exc:
        if exc.code == "RESOURCE_EXHAUSTED":
            raise ModelBusyError("too many recordings and readings at once") from exc
        if exc.code == "DEADLINE_EXCEEDED":
            raise ModelProviderTimeoutError("the model did not answer in time") from exc
        raise ModelProviderError(f"the model could not be used ({exc.code})") from exc


class _RemoteTranscriber(Transcriber):
    def __init__(self, proxy):
        self.proxy = proxy

    async def atranscribe(
        self, audio, *, filename="recording.webm", media_type="application/octet-stream"
    ):
        return await _audio(
            self.proxy.atranscribe(audio, filename=filename, media_type=media_type)
        )


class _RemoteSpeechSynthesizer(SpeechSynthesizer):
    def __init__(self, proxy):
        self.proxy = proxy

    async def aspeak(self, text, *, voice=None, narration=False):
        spoken = await _audio(self.proxy.aspeak(text, voice=voice, narration=narration))
        return SpokenAudio(spoken.content, spoken.media_type)


class ModelRegistryNATSClient(ModelRegistryService):
    """Never wired with IAM: the serving engine's registry authorizes each call,
    as ``engine`` acting for the current call's user."""

    def __init__(
        self,
        owner: ModelRegistryService,
        url: str,
        credentials: TokenSource,
        identity: str = "engine",
    ):
        super().__init__()
        self.owner = owner
        self.transport = Transport(
            url,
            credentials.token,
            timeout=120,
            # The registry is a kernel service: engine and api carry the user
            # they act for in a delegation; any other identity calls as itself.
            delegate=credentials.token_for,
            name=connection_name(f"abi-{identity}:model_registry"),
        )
        self.remote = RemoteRegistry(ModelRegistryClient(self.transport))

    def _call(self, coroutine):
        return nats_runtime.run_coro(_with_domain_errors(coroutine), timeout=125)

    @staticmethod
    def _wrap(value):
        kwargs = {
            "model_id": value.model_id,
            "provider": value.provider,
            "model": value.model,
            "name": value.name,
            "description": value.description,
        }
        if value.model_type == "chat":
            return ChatModel(
                **kwargs, context_window=value.metadata.get("context_window")
            )
        if value.model_type == "transcription":
            return TranscriptionModel(
                **{**kwargs, "model": _RemoteTranscriber(value.model)}
            )
        if value.model_type == "speech":
            return SpeechModel(
                **{**kwargs, "model": _RemoteSpeechSynthesizer(value.model)},
                voices=value.metadata.get("voices"),
                default_voice=value.metadata.get("default_voice"),
            )
        return EmbeddingModel(
            **kwargs,
            dimensions=value.metadata.get("dimensions"),
            # How the model expects a query; an engine older than the field says none.
            query_template=value.metadata.get("query_template"),
            query_task=value.metadata.get("query_task"),
        )

    def register(self, canonical_id, model):
        self.owner.register(canonical_id, model)

    def register_chat_provider(self, provider, factory):
        self.owner.register_chat_provider(provider, factory)

    def register_embedding_provider(self, provider, factory):
        self.owner.register_embedding_provider(provider, factory)

    def register_transcription_provider(self, provider, factory):
        self.owner.register_transcription_provider(provider, factory)

    def register_speech_provider(self, provider, factory):
        self.owner.register_speech_provider(provider, factory)

    def register_model_substitute(self, substitute):
        """Asked where the models are served: a remote module's turn and a backup."""
        super().register_model_substitute(substitute)
        self.owner.register_model_substitute(substitute)

    def get(self, canonical_id, provider=None):
        return self._wrap(self._call(self.remote.get(canonical_id, provider)))

    def get_chat_model(self, canonical_id, provider=None):
        return self._wrap(
            self._call(self.remote.get_chat_model(canonical_id, provider))
        )

    def get_embedding_model(self, canonical_id, provider=None):
        return self._wrap(
            self._call(self.remote.get_embedding_model(canonical_id, provider))
        )

    def get_transcription_model(self, canonical_id, provider=None):
        return self._wrap(
            self._call(self.remote.get_transcription_model(canonical_id, provider))
        )

    def get_speech_model(self, canonical_id, provider=None):
        return self._wrap(
            self._call(self.remote.get_speech_model(canonical_id, provider))
        )

    def get_default_transcription_model(self):
        return self._wrap(self._call(self.remote.get_default_transcription_model()))

    def get_default_speech_model(self):
        return self._wrap(self._call(self.remote.get_default_speech_model()))

    def get_default_chat_model(self):
        return self._wrap(self._call(self.remote.get_default_chat_model()))

    def get_default_embedding_model(self):
        return self._wrap(self._call(self.remote.get_default_embedding_model()))

    def _default_ids(self):
        from naas_abi_proto.model_registry.v1 import model_registry_pb2 as pb

        return self._call(self.remote._client.list_models(pb.ListModelsRequest()))

    @property
    def default_chat_model_id(self):
        return self._default_ids().default_chat_model_id or None

    @property
    def default_embedding_model_id(self):
        return self._default_ids().default_embedding_model_id or None

    @property
    def default_transcription_model_id(self):
        return self._default_ids().default_transcription_model_id or None

    @property
    def default_speech_model_id(self):
        return self._default_ids().default_speech_model_id or None

    def routing(self):
        known = self._default_ids()
        # An engine older than the field names each default alone.
        defaults = {
            kind: getattr(known, f"default_{kind.value}_model_id") or None
            for kind in ModelType
        }
        for listed in known.defaults:
            if listed.kind in {kind.value for kind in ModelType}:
                defaults[ModelType(listed.kind)] = [
                    ModelChoice(choice.canonical_id, choice.provider or None)
                    for choice in listed.choices
                ]
        return ModelRouting.of(defaults, known.provider_order)

    def validate_defaults(self):
        self.owner.validate_defaults()

    def list_models(self):
        return [self._wrap(model) for model in self._call(self.remote.list_models())]

    def list_canonical_ids(self):
        return self._call(self.remote.list_canonical_ids())

    def list_registered_models(self):
        return [
            (model.canonical_id, self._wrap(model))
            for model in self._call(self.remote.list_models())
        ]

    def close(self):
        nats_runtime.run_coro(self.transport.close())
