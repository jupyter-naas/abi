from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.model_registry.routing import DefaultLike, ModelChoice
from pydantic import BaseModel, ConfigDict


class ModelChoiceConfiguration(BaseModel):
    """A model at one provider."""

    model_config = ConfigDict(extra="forbid")

    model: str
    provider: str | None = None


ChoiceConfiguration = str | ModelChoiceConfiguration
# One model, or the default then its backups, in the order they are tried.
DefaultConfiguration = ChoiceConfiguration | list[ChoiceConfiguration] | None


def _choice(value: ChoiceConfiguration) -> str | ModelChoice:
    return value if isinstance(value, str) else ModelChoice(value.model, value.provider)


def _default(value: DefaultConfiguration) -> DefaultLike:
    if value is None or isinstance(value, (str, ModelChoiceConfiguration)):
        return None if value is None else _choice(value)
    return [_choice(item) for item in value]


class ModelRegistryServiceConfiguration(BaseModel):
    """Configuration for the in-memory ModelRegistry.

    Example::

      model_registry:
        default_chat_model: "gpt-5.1-mini"
        default_embedding_model: "text-embedding-3-small"
        default_transcription_model: "gpt-4o-transcribe"  # speech to text
        default_speech_model: "kokoro-82m"  # text to speech

    With backups, tried in order when a provider does not answer::

      model_registry:
        default_chat_model:
          - { model: "gpt-6.2-sol", provider: "openrouter" }
          - { model: "gpt-6.2-sol", provider: "openai" }
          - { model: "claude-sonnet-5", provider: "anthropic" }
        # Any other model several providers serve: who is asked, first to last.
        provider_order: ["openrouter", "openai"]
    """

    model_config = ConfigDict(extra="forbid")

    default_chat_model: DefaultConfiguration = None
    default_embedding_model: DefaultConfiguration = None
    default_transcription_model: DefaultConfiguration = None
    default_speech_model: DefaultConfiguration = None
    provider_order: list[str] = []

    def load(self) -> ModelRegistryService:
        return ModelRegistryService(
            default_chat_model=_default(self.default_chat_model),
            default_embedding_model=_default(self.default_embedding_model),
            default_transcription_model=_default(self.default_transcription_model),
            default_speech_model=_default(self.default_speech_model),
            provider_order=self.provider_order,
        )
