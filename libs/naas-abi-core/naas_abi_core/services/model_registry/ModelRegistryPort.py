"""Ports and types for the ModelRegistry service.

The registry holds two kinds of entries, contributed by modules at load time:

* **Models** — concrete (canonical_id, provider, provider_model_id, Model)
  records describing a model the engine can hand back to callers.
* **Provider factories** — generic ``(provider_model_id) -> BaseChatModel``
  (or ``Embeddings``) constructors used to instantiate *off-catalog* models
  (canonical ids not registered with the registry).

Lookups: ``get(canonical_id)`` returns a registered Model when one matches.
For off-catalog ids (not registered), the caller must pass ``provider=`` so
the registry knows which provider's factory to route through.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel

from naas_abi_core.models.Model import (
    CanonicalModelIdLike,
    ChatModel,
    EmbeddingModel,
    Model,
    ModelProviderLike,
    SpeechModel,
    TranscriptionModel,
)
from naas_abi_core.services.model_registry.routing import ModelRouting

# What a caller does with a model (the model_registry catalog's actions).
UseAction = Literal["Chat", "ChatStream", "Embed", "Transcribe", "Speak"]
ModelAction = Literal["Resolve", "Chat", "ChatStream", "Embed", "Transcribe", "Speak"]

ChatProviderFactory = Callable[[str], BaseChatModel]
EmbeddingProviderFactory = Callable[[str], Embeddings]
# The whole model, not only what it wraps: a speech model comes with its voices.
TranscriptionProviderFactory = Callable[[str], TranscriptionModel]
SpeechProviderFactory = Callable[[str], SpeechModel]


# A host's answer to "which chat model does this container use instead of this one":
# ``(container, canonical_id) -> canonical_id`` (``register_model_substitute``).
ModelSubstitute = Callable[[str | None, str], str]


class ModelNotFoundError(Exception):
    """Raised when a canonical id has no registered entry and no off-catalog
    construction is possible (no default provider factory available)."""


class ProviderNotConfiguredError(Exception):
    """Raised when a caller pins a lookup to a provider that has not registered
    any model or provider factory."""


class DefaultModelNotResolvedError(Exception):
    """Raised at startup when a configured default model cannot be resolved
    against the registry after all modules have loaded."""


class IModelRegistry:
    """Registry of models contributed by modules.

    Modules call ``register`` (one call per model) and optionally
    ``register_chat_provider`` / ``register_embedding_provider`` (one call per
    provider) to enable off-catalog lookups.
    """

    # ------------------------------------------------------------------ register

    def register(
        self,
        canonical_id: CanonicalModelIdLike,
        model: Model,
    ) -> None:
        """Register a model under a canonical id. The model carries its
        provider name and provider-specific id; both are read from ``model``.

        Raises ``ValueError`` if a model with the same (canonical_id, provider)
        pair is already registered.
        """
        raise NotImplementedError

    def register_chat_provider(
        self,
        provider: ModelProviderLike,
        factory: ChatProviderFactory,
    ) -> None:
        """Register a generic chat-model constructor for a provider — used to
        build off-catalog models against that provider."""
        raise NotImplementedError

    def register_embedding_provider(
        self,
        provider: ModelProviderLike,
        factory: EmbeddingProviderFactory,
    ) -> None:
        """Register a generic embedding-model constructor for a provider."""
        raise NotImplementedError

    def register_transcription_provider(
        self,
        provider: ModelProviderLike,
        factory: TranscriptionProviderFactory,
    ) -> None:
        """Register a generic speech-to-text constructor for a provider."""
        raise NotImplementedError

    def register_speech_provider(
        self,
        provider: ModelProviderLike,
        factory: SpeechProviderFactory,
    ) -> None:
        """Register a generic text-to-speech constructor for a provider."""
        raise NotImplementedError

    def register_model_substitute(self, substitute: ModelSubstitute) -> None:
        """Let a host say which chat model a container uses instead of the one asked
        (``substitute(container, canonical_id) -> canonical_id``, or raise
        ``PermissionDeniedError`` to refuse it there). One substitute; a later
        registration replaces it. Core does not know why (Nexus: a workspace's
        offer)."""
        raise NotImplementedError

    def substitute_chat_model(self, canonical_id: str, container: str | None) -> str:
        """The chat model used for ``canonical_id`` in ``container``: itself without a
        substitute. Never for an embedding model."""
        raise NotImplementedError

    # ------------------------------------------------------------------ lookup

    def get(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> Model:
        """Return a Model for ``canonical_id``.

        - With ``provider``: returns the exact registered entry for
          ``(canonical_id, provider)`` if present; otherwise, if any other
          provider has a registered entry for ``canonical_id``, returns that
          (fallback); otherwise, if ``provider`` has a registered chat
          factory, builds an off-catalog model on the fly. Raises
          ``ModelNotFoundError`` if none of those apply.
        - Without ``provider``: returns the first registered entry for
          ``canonical_id`` if any exists. Raises ``ModelNotFoundError`` if the
          canonical id is unregistered — off-catalog lookups require an
          explicit ``provider=`` so the registry knows which factory to use.
        """
        raise NotImplementedError

    def get_chat_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> ChatModel:
        """Like ``get`` but constrained to ``ChatModel``. Off-catalog lookups
        require an explicit ``provider=`` and use that provider's chat factory."""
        raise NotImplementedError

    def get_embedding_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> EmbeddingModel:
        """Like ``get`` but constrained to ``EmbeddingModel``. Off-catalog
        lookups require an explicit ``provider=`` and use that provider's
        embedding factory."""
        raise NotImplementedError

    def get_transcription_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> TranscriptionModel:
        """Like ``get`` but constrained to ``TranscriptionModel``."""
        raise NotImplementedError

    def get_speech_model(
        self,
        canonical_id: CanonicalModelIdLike,
        provider: ModelProviderLike | None = None,
    ) -> SpeechModel:
        """Like ``get`` but constrained to ``SpeechModel``."""
        raise NotImplementedError

    # ------------------------------------------------------------------ defaults

    @property
    def default_chat_model_id(self) -> str | None:
        """Return the canonical id configured as the engine default chat model.

        Unlike ``get_default_chat_model`` this never builds the live model and
        never raises: it exposes the raw configured canonical id (or ``None``
        when no default is configured), which callers can use for display or to
        cross-reference the model catalog."""
        raise NotImplementedError

    @property
    def default_embedding_model_id(self) -> str | None:
        """Return the canonical id configured as the engine default embedding
        model, or ``None`` when no default is configured. Never raises."""
        raise NotImplementedError

    @property
    def default_transcription_model_id(self) -> str | None:
        """The canonical id configured as the engine default speech-to-text model,
        or ``None``. Never raises."""
        raise NotImplementedError

    @property
    def default_speech_model_id(self) -> str | None:
        """The canonical id configured as the engine default text-to-speech model,
        or ``None``. Never raises."""
        raise NotImplementedError

    def routing(self) -> ModelRouting:
        """The configured defaults of each kind with their backups, and the order
        providers are asked in. Never raises."""
        raise NotImplementedError

    def get_default_chat_model(self) -> ChatModel:
        """Return the chat model configured as the engine default.

        Raises ``DefaultModelNotResolvedError`` if no default is configured or
        the configured canonical id cannot be resolved."""
        raise NotImplementedError

    def get_default_embedding_model(self) -> EmbeddingModel:
        """Return the embedding model configured as the engine default.

        Raises ``DefaultModelNotResolvedError`` if no default is configured or
        the configured canonical id cannot be resolved."""
        raise NotImplementedError

    def get_default_transcription_model(self) -> TranscriptionModel:
        """Return the speech-to-text model configured as the engine default.

        Raises ``DefaultModelNotResolvedError`` if none is configured."""
        raise NotImplementedError

    def get_default_speech_model(self) -> SpeechModel:
        """Return the text-to-speech model configured as the engine default.

        Raises ``DefaultModelNotResolvedError`` if none is configured."""
        raise NotImplementedError

    def validate_defaults(self) -> None:
        """Validate that configured defaults are resolvable after all modules
        have loaded. Called by the engine at startup. Hard-fails with
        ``DefaultModelNotResolvedError`` if any configured default is unresolved."""
        raise NotImplementedError

    # ------------------------------------------------------------------ introspection

    def list_models(self) -> list[Model]:
        """Return all registered models (any provider, any canonical id)."""
        raise NotImplementedError

    def list_canonical_ids(self) -> list[str]:
        """Return all canonical ids with at least one registered model."""
        raise NotImplementedError

    def list_registered_models(self) -> list[tuple[str, Model]]:
        """Return catalog entries with their canonical identifiers."""
        raise NotImplementedError

    # ------------------------------------------------------------------ authorization

    def authorize_use(self, canonical_id: str, action: UseAction) -> dict[str, Any]:
        """Require ``model_registry:<action>`` (``UseAction``) on the model for
        the current caller. Returns the run configuration to invoke a chat model
        with, marking it authorized."""
        raise NotImplementedError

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
        operation's action; for a use, the run configuration to invoke it with."""
        raise NotImplementedError
