"""In-memory ModelRegistry service.

Lifecycle:

1. Engine constructs ``ModelRegistryService(default_chat_model=..., ...)``.
2. Each module, during ``on_load``, calls ``register(...)`` for every model it
   ships and (optionally) ``register_chat_provider`` /
   ``register_embedding_provider`` / ``register_transcription_provider`` /
   ``register_speech_provider`` for the providers it owns.
3. After all modules have loaded, the engine calls ``validate_defaults()`` —
   hard-fails if the configured defaults can't be resolved.

Authorization (``model_registry:*``): wired with IAM, resolving a
model needs ``Resolve`` and listing filters by ``ListModels``. Every chat
invocation of a model this registry hands out needs ``Chat`` in the context of
the call that invokes it: a callback on the model checks it. The NATS endpoint
asks ``authorize_use`` for ``Chat``, ``ChatStream``, ``Embed``, ``Transcribe`` or
``Speak`` before it runs a model. Registering models is boot work and is not checked.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple, TypeVar
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from naas_abi_core.models.Model import (
    CanonicalModelIdLike,
    ChatModel,
    EmbeddingModel,
    Model,
    ModelProviderLike,
    ModelType,
    SpeechModel,
    TranscriptionModel,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.listing import ResourceLister, named_lister
from naas_abi_core.services.model_registry.agent_models import (
    AGENT_ACTIONS,
    current_agent_models,
)
from naas_abi_core.services.model_registry.iam_catalog import CATALOG
from naas_abi_core.services.model_registry.ModelRegistryPort import (
    ChatProviderFactory,
    DefaultModelNotResolvedError,
    EmbeddingProviderFactory,
    IModelRegistry,
    ModelAction,
    ModelNotFoundError,
    ModelSubstitute,
    ProviderNotConfiguredError,
    SpeechProviderFactory,
    TranscriptionProviderFactory,
    UseAction,
)
from naas_abi_core.services.ServiceBase import ServiceBase

# Run metadata naming the model a caller was already authorized to use
# (``authorize_use``): its chat callback does not ask again. Remote callers
# never pass run configuration, so they cannot set it.
AUTHORIZED_METADATA_KEY = "abi_model_registry_authorized"

AnyModel = TypeVar("AnyModel", bound=Model)
AnyFactory = TypeVar("AnyFactory", bound=Callable[[str], Any])


class _Kind(NamedTuple):
    """One kind of model: its class, and its name in messages and settings."""

    model_class: type[Model]
    label: str
    article: str

    @property
    def config_key(self) -> str:
        return f"default_{self.label}_model"


_KINDS: dict[ModelType, _Kind] = {
    ModelType.CHAT: _Kind(ChatModel, "chat", "a"),
    ModelType.EMBEDDING: _Kind(EmbeddingModel, "embedding", "an"),
    ModelType.TRANSCRIPTION: _Kind(TranscriptionModel, "transcription", "a"),
    ModelType.SPEECH: _Kind(SpeechModel, "speech", "a"),
}


def _not_found(canonical_id: str):
    return lambda: ModelNotFoundError(f"Model {canonical_id!r} is not registered")


class _ChatGate(BaseCallbackHandler):
    """``model_registry:Chat`` on every invocation of a model, in the context
    of the call invoking it. Raised errors stop the invocation."""

    raise_error = True
    run_inline = True

    def __init__(self, registry: ModelRegistryService, canonical_id: str) -> None:
        self.registry, self.canonical_id = registry, canonical_id

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        metadata = kwargs.get("metadata") or {}
        if metadata.get(AUTHORIZED_METADATA_KEY) == self.canonical_id:
            return
        self.registry._require("Chat", self.canonical_id)


def _norm(value: CanonicalModelIdLike | ModelProviderLike | None) -> str | None:
    """Normalize an enum-or-string identifier to a plain string."""
    if value is None:
        return None
    return str(value)


class ModelRegistryService(ServiceBase, IModelRegistry):
    """In-memory registry. Thread-safety: registration is expected to happen
    during single-threaded module load; reads after load are safe."""

    def __init__(
        self,
        default_chat_model: str | None = None,
        default_embedding_model: str | None = None,
        default_transcription_model: str | None = None,
        default_speech_model: str | None = None,
    ) -> None:
        super().__init__()
        # The configured default of each kind, by canonical id.
        self._defaults: dict[ModelType, str | None] = {
            ModelType.CHAT: _norm(default_chat_model),
            ModelType.EMBEDDING: _norm(default_embedding_model),
            ModelType.TRANSCRIPTION: _norm(default_transcription_model),
            ModelType.SPEECH: _norm(default_speech_model),
        }

        # canonical_id -> { provider -> [Model, ...] }
        # Multiple entries per (canonical_id, provider) are allowed: the first
        # registered wins on lookup. Callers that need a specific variant can
        # import the model file directly and bypass the registry.
        self._models: dict[str, dict[str, list[Model]]] = {}
        self._chat_providers: dict[str, ChatProviderFactory] = {}
        self._embedding_providers: dict[str, EmbeddingProviderFactory] = {}
        self._transcription_providers: dict[str, TranscriptionProviderFactory] = {}
        self._speech_providers: dict[str, SpeechProviderFactory] = {}
        self._guard = ServiceGuard.of(CATALOG, self)
        # A host's choice of the chat model a container uses (``substitute_chat_model``).
        self._substitute: ModelSubstitute | None = None

    # ------------------------------------------------------------------ authorization

    def _require(self, action: str, canonical_id: str) -> None:
        if action in AGENT_ACTIONS and self._agent_allows(canonical_id):
            return
        self._guard.require(
            action, "model", canonical_id, not_found=_not_found(canonical_id)
        )

    def _agent_allows(self, canonical_id: str) -> bool:
        """Whether the agent whose turn this is owns the model and the caller may
        use that agent (``agent_models.py``): its own model is always allowed."""
        lent = current_agent_models()
        scopes = lent.owners.get(canonical_id) if lent is not None else None
        iam = self._guard.iam
        if not scopes or iam is None or lent is None:
            return False
        return any(iam.authorize(lent.action, scope).allowed for scope in scopes)

    def authorize_use(self, canonical_id: str, action: UseAction) -> dict[str, Any]:
        """Require ``action`` (``UseAction``) on the model for the current caller;
        the run configuration that tells the model's chat callback this invocation
        is already authorized."""
        self._require(action, canonical_id)
        return {"metadata": {AUTHORIZED_METADATA_KEY: canonical_id}}

    def _gated(self, canonical_id: str, model: ChatModel) -> ChatModel:
        """Attach the chat gate to the model, once per registry and model."""
        base = model.model
        if not hasattr(base, "callbacks"):
            return model
        callbacks = base.callbacks
        handlers = (
            callbacks
            if isinstance(callbacks, list)
            else getattr(callbacks, "handlers", None)
            if callbacks is not None
            else []
        )
        if handlers is None:
            return model
        if any(
            isinstance(h, _ChatGate)
            and h.registry is self
            and h.canonical_id == canonical_id
            for h in handlers
        ):
            return model
        gate = _ChatGate(self, canonical_id)
        if callbacks is None:
            base.callbacks = [gate]
        elif isinstance(callbacks, list):
            base.callbacks = [*callbacks, gate]
        else:
            callbacks.add_handler(gate, inherit=False)
        return model

    # ------------------------------------------------------------------ register

    def register(
        self,
        canonical_id: CanonicalModelIdLike,
        model: Model,
    ) -> None:
        cid = _norm(canonical_id)
        assert cid is not None
        provider = model.provider
        bucket = self._models.setdefault(cid, {})
        bucket.setdefault(provider, []).append(model)

    def register_chat_provider(
        self,
        provider: ModelProviderLike,
        factory: ChatProviderFactory,
    ) -> None:
        name = _norm(provider)
        assert name is not None
        self._chat_providers[name] = factory

    def register_embedding_provider(
        self,
        provider: ModelProviderLike,
        factory: EmbeddingProviderFactory,
    ) -> None:
        name = _norm(provider)
        assert name is not None
        self._embedding_providers[name] = factory

    def register_transcription_provider(
        self,
        provider: ModelProviderLike,
        factory: TranscriptionProviderFactory,
    ) -> None:
        name = _norm(provider)
        assert name is not None
        self._transcription_providers[name] = factory

    def register_speech_provider(
        self,
        provider: ModelProviderLike,
        factory: SpeechProviderFactory,
    ) -> None:
        name = _norm(provider)
        assert name is not None
        self._speech_providers[name] = factory

    def register_model_substitute(self, substitute: ModelSubstitute) -> None:
        self._substitute = substitute

    def substitute_chat_model(self, canonical_id: str, container: str | None) -> str:
        """The chat model a remote caller's request uses in ``container`` (its call
        context's): what the host's substitute says, else ``canonical_id``. The host
        may refuse (``PermissionDeniedError``). In-process turns are the host's to
        retarget: it holds their models."""
        if self._substitute is None:
            return canonical_id
        return self._substitute(container, canonical_id) or canonical_id

    # ------------------------------------------------------------------ lookup

    def _lookup_registered(
        self, canonical_id: str, provider: str | None
    ) -> Model | None:
        bucket = self._models.get(canonical_id)
        if not bucket:
            return None
        if provider is not None:
            entries = bucket.get(provider)
            if entries:
                return entries[0]
            # Provider pinned but not present — fall back to any other provider
            # that has this canonical id registered (first one wins).
            for other_entries in bucket.values():
                if other_entries:
                    return other_entries[0]
            return None
        for entries in bucket.values():
            if entries:
                return entries[0]
        return None

    def get(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> Model:
        cid = _norm(canonical_id)
        assert cid is not None
        self._require("Resolve", cid)
        return self._get(cid, _norm(provider))

    def _get(self, cid: str, prov: str | None) -> Model:
        if (
            prov is not None
            and prov not in self._chat_providers
            and prov not in self._embedding_providers
            and prov not in self._transcription_providers
            and prov not in self._speech_providers
            and prov
            not in {
                model.provider
                for bucket in self._models.values()
                for entries in bucket.values()
                for model in entries
            }
        ):
            raise ProviderNotConfiguredError(
                f"Provider {prov!r} has no registered models or factories"
            )

        hit = self._lookup_registered(cid, prov)
        if hit is not None:
            return self._gated(cid, hit) if isinstance(hit, ChatModel) else hit

        # Off-catalog: route through default provider's chat factory.
        # (``get`` without a model type defaults to chat.)
        return self._gated(cid, self._build_off_catalog_chat(cid, prov))

    def get_chat_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> ChatModel:
        cid = _norm(canonical_id)
        assert cid is not None
        self._require("Resolve", cid)
        return self._get_chat_model(cid, _norm(provider))

    def _get_chat_model(self, cid: str, prov: str | None) -> ChatModel:
        hit = self._registered_as(ChatModel, cid, prov)
        return self._gated(cid, hit or self._build_off_catalog_chat(cid, prov))

    def _registered_as(
        self, model_class: type[AnyModel], cid: str, prov: str | None
    ) -> AnyModel | None:
        """The registered model, None when there is none; ``ModelNotFoundError``
        when it is of another kind."""
        hit = self._lookup_registered(cid, prov)
        if hit is None or isinstance(hit, model_class):
            return hit
        name = model_class.__name__
        raise ModelNotFoundError(
            f"Registered model for canonical_id={cid!r} provider={hit.provider!r} "
            f"is not {'an' if name[0] in 'AEIOU' else 'a'} {name} "
            f"(got {type(hit).__name__})"
        )

    def get_embedding_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> EmbeddingModel:
        cid = _norm(canonical_id)
        assert cid is not None
        self._require("Resolve", cid)
        return self._get_embedding_model(cid, _norm(provider))

    def _get_embedding_model(self, cid: str, prov: str | None) -> EmbeddingModel:
        hit = self._registered_as(EmbeddingModel, cid, prov)
        return hit or self._build_off_catalog_embedding(cid, prov)

    def get_transcription_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> TranscriptionModel:
        cid = _norm(canonical_id)
        assert cid is not None
        self._require("Resolve", cid)
        return self._get_transcription_model(cid, _norm(provider))

    def _get_transcription_model(
        self, cid: str, prov: str | None
    ) -> TranscriptionModel:
        return self._registered_as(TranscriptionModel, cid, prov) or self._factory(
            self._transcription_providers, "transcription", cid, prov
        )(cid)

    def get_speech_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> SpeechModel:
        cid = _norm(canonical_id)
        assert cid is not None
        self._require("Resolve", cid)
        return self._get_speech_model(cid, _norm(provider))

    def _get_speech_model(self, cid: str, prov: str | None) -> SpeechModel:
        return self._registered_as(SpeechModel, cid, prov) or self._factory(
            self._speech_providers, "speech", cid, prov
        )(cid)

    def resolve_ref(
        self,
        canonical_id: str,
        *,
        kind: str = "",
        provider: str | None = None,
        model_id: str = "",
        action: ModelAction = "Resolve",
    ) -> tuple[Model, dict[str, Any] | None]:
        """A model reference as a remote caller names it, checked with the
        operation's own action: ``Resolve`` to describe it, a ``UseAction`` to use
        it. For a use, the run configuration to invoke the model with comes back too.

        ``model_id`` pins one registered variant (provider and provider id).
        """
        lookups: dict[str, Callable[[str, str | None], Model]] = {
            "": self._get,
            ModelType.CHAT.value: self._get_chat_model,
            ModelType.EMBEDDING.value: self._get_embedding_model,
            ModelType.TRANSCRIPTION.value: self._get_transcription_model,
            ModelType.SPEECH.value: self._get_speech_model,
        }
        if kind not in lookups:
            raise ValueError(
                "Model kind must be chat, embedding, transcription or speech"
            )
        config = (
            None if action == "Resolve" else self.authorize_use(canonical_id, action)
        )
        if action == "Resolve":
            self._require("Resolve", canonical_id)
        if model_id:
            for cid, candidate in self._entries():
                if (
                    cid == canonical_id
                    and candidate.provider == provider
                    and candidate.model_id == model_id
                ):
                    if kind and not isinstance(
                        candidate, _KINDS[ModelType(kind)].model_class
                    ):
                        raise ModelNotFoundError()
                    return self._gate_chat(canonical_id, candidate), config
        model = lookups[kind](canonical_id, provider or None)
        if model_id and (model.model_id != model_id or str(model.provider) != provider):
            raise ModelNotFoundError()
        return model, config

    def _gate_chat(self, canonical_id: str, model: Model) -> Model:
        return (
            self._gated(canonical_id, model) if isinstance(model, ChatModel) else model
        )

    # ------------------------------------------------------------------ off-catalog

    @staticmethod
    def _require_off_catalog_provider(
        canonical_id: str, requested_provider: str | None
    ) -> str:
        if requested_provider is None:
            raise ModelNotFoundError(
                f"Model {canonical_id!r} is not registered. To use it anyway, "
                f"pass provider= explicitly so the registry knows which provider "
                f"factory to route through."
            )
        return requested_provider

    def _factory(
        self,
        factories: dict[str, AnyFactory],
        label: str,
        canonical_id: str,
        requested_provider: str | None,
    ) -> AnyFactory:
        """The requested provider's constructor of this kind of model."""
        provider = self._require_off_catalog_provider(canonical_id, requested_provider)
        factory = factories.get(provider)
        if factory is None:
            raise ModelNotFoundError(
                f"Cannot construct off-catalog {label} model {canonical_id!r}: "
                f"provider {provider!r} has no registered {label} factory"
            )
        return factory

    def _build_off_catalog_chat(
        self, canonical_id: str, requested_provider: str | None
    ) -> ChatModel:
        base = self._factory(
            self._chat_providers, "chat", canonical_id, requested_provider
        )(canonical_id)
        return ChatModel(
            model_id=canonical_id, provider=str(requested_provider), model=base
        )

    def _build_off_catalog_embedding(
        self, canonical_id: str, requested_provider: str | None
    ) -> EmbeddingModel:
        embeddings = self._factory(
            self._embedding_providers, "embedding", canonical_id, requested_provider
        )(canonical_id)
        return EmbeddingModel(
            model_id=canonical_id, provider=str(requested_provider), model=embeddings
        )

    # ------------------------------------------------------------------ defaults

    @property
    def default_chat_model_id(self) -> str | None:
        return self._defaults[ModelType.CHAT]

    @property
    def default_embedding_model_id(self) -> str | None:
        return self._defaults[ModelType.EMBEDDING]

    @property
    def default_transcription_model_id(self) -> str | None:
        return self._defaults[ModelType.TRANSCRIPTION]

    @property
    def default_speech_model_id(self) -> str | None:
        return self._defaults[ModelType.SPEECH]

    def _default_id(self, model_type: ModelType) -> str:
        configured = self._defaults[model_type]
        if configured is None:
            kind = _KINDS[model_type]
            raise DefaultModelNotResolvedError(
                f"No default {kind.label} model configured "
                f"(set services.model_registry.{kind.config_key})"
            )
        return configured

    def get_default_chat_model(self) -> ChatModel:
        return self.get_chat_model(self._default_id(ModelType.CHAT))

    def get_default_embedding_model(self) -> EmbeddingModel:
        return self.get_embedding_model(self._default_id(ModelType.EMBEDDING))

    def get_default_transcription_model(self) -> TranscriptionModel:
        return self.get_transcription_model(self._default_id(ModelType.TRANSCRIPTION))

    def get_default_speech_model(self) -> SpeechModel:
        return self.get_speech_model(self._default_id(ModelType.SPEECH))

    def validate_defaults(self) -> None:
        """Resolve the configured defaults. Hard-fail on any unresolved id.

        A configured default must be registered — off-catalog construction is
        an explicit caller-side opt-in, never an implicit default."""
        errors = [
            self._build_unresolved_default_message(configured_id, model_type)
            for model_type, configured_id in self._defaults.items()
            if configured_id is not None
            and not self._has_registered(configured_id, model_type)
        ]
        if errors:
            raise DefaultModelNotResolvedError("\n\n".join(errors))

    def _build_unresolved_default_message(
        self, configured_id: str, model_type: ModelType
    ) -> str:
        kind = _KINDS[model_type]
        type_label, article, config_key = kind.label, kind.article, kind.config_key
        registered = sorted(self._registered_ids_for_type(model_type))
        registered_line = (
            ", ".join(repr(i) for i in registered) if registered else "(none)"
        )
        return (
            f"{config_key}={configured_id!r} is not registered as {article} {type_label} model.\n"
            f"  → set in your engine config under services.model_registry.{config_key}, "
            f"but no loaded module registered {article} {type_label} model with this id.\n"
            f"  → likely cause: the module that ships {configured_id!r} is not enabled "
            f"in your `modules:` config (or is declared as a `#soft` dependency that "
            f"hasn't been explicitly enabled). Add or enable that module, or change "
            f"{config_key} to one of the registered ids below.\n"
            f"  → currently registered {type_label} model ids: {registered_line}"
        )

    def _registered_ids_for_type(self, model_type: ModelType) -> set[str]:
        return {
            canonical_id
            for canonical_id, bucket in self._models.items()
            for entries in bucket.values()
            for m in entries
            if getattr(m, "model_type", None) == model_type
        }

    def _has_registered(self, canonical_id: str, model_type: ModelType) -> bool:
        bucket = self._models.get(canonical_id)
        if not bucket:
            return False
        return any(
            getattr(m, "model_type", None) == model_type
            for entries in bucket.values()
            for m in entries
        )

    # ------------------------------------------------------------------ introspection

    def list_models(self) -> list[Model]:
        return [model for _, model in self.list_registered_models()]

    def iam_listers(self) -> dict[tuple[str, str], ResourceLister]:
        """What IAM lists of this service for the policy builder: its models.
        Read unchecked: IAM filters it as the caller (``list_resources``)."""
        return {
            (CATALOG.service, "model"): named_lister(
                lambda query: list(self._models),
                lambda canonical_id: self._guard.name("model", canonical_id),
                str,
            )
        }

    def list_canonical_ids(self) -> list[str]:
        return self._guard.filter(
            "ListModels", "model", list(self._models.keys()), lambda cid: cid
        )

    def list_registered_models(self) -> list[tuple[str, Model]]:
        return self._guard.filter(
            "ListModels", "model", self._entries(), lambda entry: entry[0]
        )

    def _entries(self) -> list[tuple[str, Model]]:
        return [
            (cid, model)
            for cid, bucket in self._models.items()
            for entries in bucket.values()
            for model in entries
        ]
