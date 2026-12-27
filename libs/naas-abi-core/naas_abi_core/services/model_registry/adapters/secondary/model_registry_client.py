"""Local registration at bootstrap; all model reads and inference cross NATS."""

from naas_abi_core.engine import nats_runtime
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_naming import connection_name
from naas_abi_core.models.Audio import (
    ModelProviderError,
    ModelProviderTimeoutError,
    SpeechSynthesizer,
    SpokenAudio,
    Transcriber,
)
from naas_abi_core.models.Model import (
    ChatModel,
    EmbeddingModel,
    SpeechModel,
    TranscriptionModel,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.model_registry.ModelRegistryPort import ModelNotFoundError
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_sdk.model_registry import ModelRegistryClient
from naas_abi_sdk.services.model_registry import ModelRegistryService as RemoteRegistry
from naas_abi_sdk.transport import RPCError, Transport

# A provider's failure as the serving engine names it (``model_registry_nats``).
_PROVIDER_ERRORS = {
    "PROVIDER_ERROR": ModelProviderError,
    "PROVIDER_TIMEOUT": ModelProviderTimeoutError,
}


async def _provider_errors(coroutine):
    try:
        return await coroutine
    except RPCError as exc:
        error = _PROVIDER_ERRORS.get(exc.code)
        if error is not None:
            raise error(exc.message) from exc
        if exc.code == "PERMISSION_DENIED":
            raise PermissionDeniedError(message=str(exc)) from exc
        raise


class _RemoteTranscriber(Transcriber):
    def __init__(self, proxy):
        self.proxy = proxy

    async def atranscribe(
        self, audio, *, filename="recording.webm", media_type="application/octet-stream"
    ):
        return await _provider_errors(
            self.proxy.atranscribe(audio, filename=filename, media_type=media_type)
        )


class _RemoteSpeechSynthesizer(SpeechSynthesizer):
    def __init__(self, proxy):
        self.proxy = proxy

    async def aspeak(self, text, *, voice=None, narration=False):
        spoken = await _provider_errors(
            self.proxy.aspeak(text, voice=voice, narration=narration)
        )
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
        try:
            return nats_runtime.run_coro(coroutine, timeout=125)
        except RPCError as exc:
            if exc.code == "MODEL_NOT_FOUND":
                raise ModelNotFoundError(str(exc)) from exc
            if exc.code == "PERMISSION_DENIED":
                raise PermissionDeniedError(message=str(exc)) from exc
            raise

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
