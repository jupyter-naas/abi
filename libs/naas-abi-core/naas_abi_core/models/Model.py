from collections.abc import Mapping
from datetime import datetime
from enum import Enum, StrEnum
from string import Formatter
from typing import Annotated, Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from naas_abi_core.models.Audio import SpeechSynthesizer, Transcriber
from pydantic import Field

# The task a query template names when neither the model nor the caller gives one:
# retrieval, as Qwen3-Embedding's model card has it, without "web".
DEFAULT_QUERY_TASK = (
    "Given a search query, retrieve relevant passages that answer the query"
)

# The fields a query template may name.
QUERY_TEMPLATE_FIELDS = frozenset({"task", "text"})


def check_query_template(template: str | None) -> str | None:
    """``template`` when it names ``{text}`` and at most ``{task}`` besides;
    ``ValueError`` otherwise. None stays None."""
    if template is None:
        return None
    try:
        fields = {
            field for _, field, _, _ in Formatter().parse(template) if field is not None
        }
    except ValueError as exc:
        raise ValueError(f"Query template {template!r} is malformed: {exc}") from exc
    if "text" not in fields or not fields <= QUERY_TEMPLATE_FIELDS:
        raise ValueError(
            f"Query template {template!r} must name {{text}}, and may name {{task}}, "
            f"nothing else"
        )
    return template


class ModelType(Enum):
    CHAT = "chat"
    EMBEDDING = "embedding"
    TRANSCRIPTION = "transcription"
    SPEECH = "speech"


class ModelProvider(StrEnum):
    """Well-known providers. Registry calls accept either this enum or a raw string."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    BEDROCK = "bedrock"
    OLLAMA = "ollama"
    MISTRAL = "mistral"
    META = "meta"
    XAI = "xai"
    PERPLEXITY = "perplexity"
    OPENROUTER = "openrouter"
    ALIBABA = "alibaba"
    QWEN = "qwen"
    SCALEWAY = "scaleway"


class CanonicalModelId(StrEnum):
    """Well-known canonical model identifiers used by ABI across providers.

    The registry accepts this enum or any raw string; modules contribute the
    actual (canonical_id, provider, provider_model_id) mappings at load time.
    """

    # Chat — Anthropic family
    CLAUDE_FABLE_5_1 = "claude-fable-5-1"
    CLAUDE_OPUS_5_5 = "claude-opus-5-5"
    CLAUDE_OPUS_4_7 = "claude-opus-4.7"
    CLAUDE_OPUS_4_1 = "claude-opus-4.1"
    CLAUDE_OPUS_4 = "claude-opus-4"
    CLAUDE_SONNET_5_5 = "claude-sonnet-5-5"
    CLAUDE_SONNET_5 = "claude-sonnet-5"
    CLAUDE_SONNET_4_6 = "claude-sonnet-4.6"
    CLAUDE_SONNET_4_5 = "claude-sonnet-4.5"
    CLAUDE_SONNET_4 = "claude-sonnet-4"
    CLAUDE_SONNET_3_7 = "claude-sonnet-3.7"
    CLAUDE_HAIKU_5_5 = "claude-haiku-5-5"
    CLAUDE_HAIKU_4_5 = "claude-haiku-4.5"
    CLAUDE_HAIKU_3_5 = "claude-haiku-3.5"

    # Chat — Meta family
    LLAMA_3_3_70B = "llama-3.3-70b"

    # Embedding — Nomic family
    NOMIC_EMBED_TEXT = "nomic-embed-text"

    # Embedding — BAAI family
    BGE_MULTILINGUAL_GEMMA2 = "bge-multilingual-gemma2"

    # Chat — Amazon family
    NOVA_PRO = "nova-pro"

    # Embedding — Amazon family
    TITAN_EMBED_TEXT_V2 = "titan-embed-text-v2"

    # Embedding — OpenAI family
    TEXT_EMBEDDING_3_LARGE = "text-embedding-3-large"
    TEXT_EMBEDDING_3_SMALL = "text-embedding-3-small"
    TEXT_EMBEDDING_ADA_002 = "text-embedding-ada-002"

    # Chat — OpenAI family
    GPT_5 = "gpt-5"
    GPT_5_MINI = "gpt-5-mini"
    GPT_5_NANO = "gpt-5-nano"
    GPT_5_1 = "gpt-5.1"
    GPT_5_1_MINI = "gpt-5.1-mini"
    GPT_5_5 = "gpt-5.5"
    GPT_5_6_SOL = "gpt-5.6-sol"
    GPT_5_3_CODEX = "gpt-5.3-codex"
    GPT_5_2 = "gpt-5.2"
    GPT_4_1 = "gpt-4.1"
    GPT_4_1_MINI = "gpt-4.1-mini"
    GPT_4O = "gpt-4o"
    O3_MINI = "o3-mini"
    O3_DEEP_RESEARCH = "o3-deep-research"
    O4_MINI_DEEP_RESEARCH = "o4-mini-deep-research"

    # Chat — Google family
    GEMINI_3_1_PRO_PREVIEW = "gemini-3.1-pro-preview"
    GEMINI_2_5_FLASH = "gemini-2.5-flash"
    GEMINI_2_5_PRO = "gemini-2.5-pro"
    GEMMA_3_27B_IT = "gemma-3-27b-it"
    GEMMA_4_26B_A4B_IT = "gemma-4-26b-a4b-it"
    GEMMA_4_31B_IT = "gemma-4-31b-it"

    # Chat — xAI family
    GROK_4_1_FAST = "grok-4.1-fast"
    GROK_4 = "grok-4"

    # Chat — DeepSeek family
    DEEPSEEK_V3_2 = "deepseek-v3.2"

    # Chat — Z.ai family
    GLM_5_3 = "glm-5.3"

    # Chat — Mistral family
    MISTRAL_LARGE_2512 = "mistral-large-2512"
    MISTRAL_LARGE_2407 = "mistral-large-2407"
    MISTRAL_LARGE = "mistral-large"
    MISTRAL_MEDIUM_3 = "mistral-medium-3"
    MISTRAL_MEDIUM_3_1 = "mistral-medium-3.1"
    MISTRAL_MEDIUM_3_5 = "mistral-medium-3-5"
    MISTRAL_SMALL_24B_INSTRUCT_2501 = "mistral-small-24b-instruct-2501"
    MISTRAL_SMALL_2603 = "mistral-small-2603"
    MISTRAL_SMALL_3_1_24B_INSTRUCT = "mistral-small-3.1-24b-instruct"
    MISTRAL_SMALL_3_2_24B_INSTRUCT = "mistral-small-3.2-24b-instruct"
    MISTRAL_NEMO = "mistral-nemo"
    MISTRAL_SABA = "mistral-saba"
    MINISTRAL_3B_2512 = "ministral-3b-2512"
    MINISTRAL_8B_2512 = "ministral-8b-2512"
    MINISTRAL_14B_2512 = "ministral-14b-2512"
    MIXTRAL_8X22B_INSTRUCT = "mixtral-8x22b-instruct"
    CODESTRAL_2508 = "codestral-2508"
    DEVSTRAL_2512 = "devstral-2512"
    VOXTRAL_SMALL_24B_2507 = "voxtral-small-24b-2507"

    # Chat — Perplexity family
    SONAR_PRO_SEARCH = "sonar-pro-search"

    # Chat — OpenAI open-weights
    GPT_OSS_120B = "gpt-oss-120b"
    GPT_OSS_120B_FREE = "gpt-oss-120b:free"
    GPT_OSS_20B = "gpt-oss-20b"
    GPT_OSS_20B_FREE = "gpt-oss-20b:free"
    GPT_OSS_SAFEGUARD_20B = "gpt-oss-safeguard-20b"

    # Chat - Qwen family
    QWEN_3_8 = "qwen-3.8"
    QWEN_3_6 = "qwen-3.6"
    QWEN_2_5_3B = "qwen-2.5-3b"
    QWEN_3_5_397B_A17B = "qwen-3.5-397b-a17b"
    QWEN_3_235B_A22B_INSTRUCT_2507 = "qwen-3-235b-a22b-instruct-2507"

    # Chat — Anthropic (extended family)
    CLAUDE_FABLE_5 = "claude-fable-5"
    CLAUDE_OPUS_4_5 = "claude-opus-4.5"
    CLAUDE_OPUS_4_6 = "claude-opus-4.6"
    CLAUDE_OPUS_4_6_FAST = "claude-opus-4.6-fast"
    CLAUDE_OPUS_4_7_FAST = "claude-opus-4.7-fast"
    CLAUDE_OPUS_4_8 = "claude-opus-4.8"
    CLAUDE_OPUS_4_8_FAST = "claude-opus-4.8-fast"
    CLAUDE_3_5_HAIKU = "claude-3.5-haiku"
    CLAUDE_3_HAIKU = "claude-3-haiku"

    # Chat — OpenAI (extended family)
    GPT_CHAT_LATEST = "gpt-chat-latest"
    GPT_5_PRO = "gpt-5-pro"
    GPT_5_CODEX = "gpt-5-codex"
    GPT_5_CHAT = "gpt-5-chat"
    GPT_5_IMAGE = "gpt-5-image"
    GPT_5_IMAGE_MINI = "gpt-5-image-mini"
    GPT_5_5_PRO = "gpt-5.5-pro"
    GPT_5_4 = "gpt-5.4"
    GPT_5_4_PRO = "gpt-5.4-pro"
    GPT_5_4_MINI = "gpt-5.4-mini"
    GPT_5_4_NANO = "gpt-5.4-nano"
    GPT_5_4_IMAGE_2 = "gpt-5.4-image-2"
    GPT_5_3_CHAT = "gpt-5.3-chat"
    GPT_5_2_PRO = "gpt-5.2-pro"
    GPT_5_2_CHAT = "gpt-5.2-chat"
    GPT_5_2_CODEX = "gpt-5.2-codex"
    GPT_5_1_CHAT = "gpt-5.1-chat"
    GPT_5_1_CODEX = "gpt-5.1-codex"
    GPT_5_1_CODEX_MAX = "gpt-5.1-codex-max"
    GPT_5_1_CODEX_MINI = "gpt-5.1-codex-mini"
    GPT_4_1_NANO = "gpt-4.1-nano"
    GPT_4_TURBO = "gpt-4-turbo"
    GPT_4_TURBO_PREVIEW = "gpt-4-turbo-preview"
    GPT_4 = "gpt-4"
    GPT_4O_2024_11_20 = "gpt-4o-2024-11-20"
    GPT_4O_2024_08_06 = "gpt-4o-2024-08-06"
    GPT_4O_2024_05_13 = "gpt-4o-2024-05-13"
    GPT_4O_MINI = "gpt-4o-mini"
    GPT_4O_MINI_2024_07_18 = "gpt-4o-mini-2024-07-18"
    GPT_4O_SEARCH_PREVIEW = "gpt-4o-search-preview"
    GPT_4O_MINI_SEARCH_PREVIEW = "gpt-4o-mini-search-preview"
    GPT_AUDIO = "gpt-audio"
    GPT_AUDIO_MINI = "gpt-audio-mini"
    GPT_3_5_TURBO = "gpt-3.5-turbo"
    GPT_3_5_TURBO_0613 = "gpt-3.5-turbo-0613"
    GPT_3_5_TURBO_16K = "gpt-3.5-turbo-16k"
    GPT_3_5_TURBO_INSTRUCT = "gpt-3.5-turbo-instruct"
    O1 = "o1"
    O1_PRO = "o1-pro"
    O3 = "o3"
    O3_PRO = "o3-pro"
    O3_MINI_HIGH = "o3-mini-high"
    O4_MINI = "o4-mini"
    O4_MINI_HIGH = "o4-mini-high"

    # Chat — Nvidia family
    NEMOTRON_3_5_CONTENT_SAFETY_FREE = "nemotron-3.5-content-safety:free"
    NEMOTRON_3_ULTRA_550B_A55B = "nemotron-3-ultra-550b-a55b"
    NEMOTRON_3_ULTRA_550B_A55B_FREE = "nemotron-3-ultra-550b-a55b:free"
    NEMOTRON_3_SUPER_120B_A12B = "nemotron-3-super-120b-a12b"
    NEMOTRON_3_SUPER_120B_A12B_FREE = "nemotron-3-super-120b-a12b:free"
    NEMOTRON_3_NANO_30B_A3B = "nemotron-3-nano-30b-a3b"
    NEMOTRON_3_NANO_30B_A3B_FREE = "nemotron-3-nano-30b-a3b:free"
    NEMOTRON_3_NANO_OMNI_30B_A3B_REASONING_FREE = (
        "nemotron-3-nano-omni-30b-a3b-reasoning:free"
    )
    NEMOTRON_NANO_9B_V2 = "nemotron-nano-9b-v2"
    NEMOTRON_NANO_9B_V2_FREE = "nemotron-nano-9b-v2:free"
    NEMOTRON_NANO_12B_V2_VL_FREE = "nemotron-nano-12b-v2-vl:free"
    LLAMA_3_3_NEMOTRON_SUPER_49B_V1_5 = "llama-3.3-nemotron-super-49b-v1.5"

    # Chat — Anthropic family (OpenRouter catalog, 2026-12)
    CLAUDE_OPUS_5_6 = "claude-opus-5.6"
    CLAUDE_SONNET_5_6 = "claude-sonnet-5.6"
    CLAUDE_FABLE_5_2 = "claude-fable-5.2"
    CLAUDE_MYTHOS_5_2 = "claude-mythos-5.2"
    CLAUDE_MYTHOS_5 = "claude-mythos-5"
    CLAUDE_MYTHOS_5_1 = "claude-mythos-5.1"
    CLAUDE_OPUS_5 = "claude-opus-5"

    # Chat — OpenAI family (OpenRouter catalog, 2026-12)
    GPT_6_2_CYBER = "gpt-6.2-cyber"
    GPT_6_3_ASTRA = "gpt-6.3-astra"
    GPT_6_2_ASTRA_PRO = "gpt-6.2-astra-pro"
    GPT_6_2_ASTRA = "gpt-6.2-astra"
    GPT_6_2_SOL_PRO = "gpt-6.2-sol-pro"
    GPT_6_2_SOL = "gpt-6.2-sol"
    GPT_5_6_CYBER = "gpt-5.6-cyber"
    GPT_6_1_TERRA_PRO = "gpt-6.1-terra-pro"
    GPT_6_1_TERRA = "gpt-6.1-terra"
    GPT_6_1_SOL_PRO = "gpt-6.1-sol-pro"
    GPT_6_1_SOL = "gpt-6.1-sol"
    GPT_6_LUNA_PRO = "gpt-6-luna-pro"
    GPT_6_LUNA = "gpt-6-luna"
    GPT_6_SOL_PRO = "gpt-6-sol-pro"
    GPT_6_SOL = "gpt-6-sol"
    GPT_6_ASTRA = "gpt-6-astra"
    GPT_6_ASTRA_PRO = "gpt-6-astra-pro"
    GPT_5_6_LUNA_PRO = "gpt-5.6-luna-pro"
    GPT_5_6_LUNA = "gpt-5.6-luna"
    GPT_5_6_TERRA_PRO = "gpt-5.6-terra-pro"
    GPT_5_6_TERRA = "gpt-5.6-terra"
    GPT_5_6_SOL_PRO = "gpt-5.6-sol-pro"

    # Chat — Google family (OpenRouter catalog, 2026-12)
    GEMINI_HELIUM = "gemini-helium"
    GEMINI_4_NEON = "gemini-4-neon"
    GEMINI_4_HYDROGEN = "gemini-4-hydrogen"
    GEMINI_4_CARBON = "gemini-4-carbon"
    GEMINI_4_ARGON = "gemini-4-argon"
    GEMINI_3_8_FLASH = "gemini-3.8-flash"
    GEMINI_3_7_FLASH = "gemini-3.7-flash"
    GEMINI_3_6_FLASH = "gemini-3.6-flash"
    GEMINI_3_5_FLASH_LITE = "gemini-3.5-flash-lite"
    GEMINI_3_5_FLASH = "gemini-3.5-flash"
    GEMINI_3_1_FLASH_LITE = "gemini-3.1-flash-lite"

    # Embedding — Google family (OpenRouter catalog, 2026-12)
    GEMINI_EMBEDDING_2 = "gemini-embedding-2"
    GEMINI_EMBEDDING_2_PREVIEW = "gemini-embedding-2-preview"

    # Chat — Mistral family (OpenRouter catalog, 2026-12)
    MISTRAL_5_FLASH = "mistral-5-flash"
    MISTRAL_5_NANO = "mistral-5-nano"
    PIXTRAL_LARGE_2502 = "pixtral-large-2502"
    MISTRAL_LARGE_4_0 = "mistral-large-4-0"

    # Chat — Nvidia family (OpenRouter catalog, 2026-12)
    NEMOTRON_3_5_SUPER_VL = "nemotron-3.5-super-vl"
    NEMOTRON_3_5_SUPER_VL_FREE = "nemotron-3.5-super-vl:free"
    NEMOTRON_3_5_LIGHTNING = "nemotron-3.5-lightning"
    NEMOTRON_3_5_LIGHTNING_FREE = "nemotron-3.5-lightning:free"
    SWITCHYARD = "switchyard"

    # Embedding — Nvidia family (OpenRouter catalog, 2026-12)
    NEMOTRON_3_5_EMBED_1B = "nemotron-3.5-embed-1b"
    NEMOTRON_3_5_EMBED_1B_FREE = "nemotron-3.5-embed-1b:free"
    NEMOTRON_3_5_EMBED_8B_FREE = "nemotron-3.5-embed-8b:free"

    # Chat — DeepSeek family (OpenRouter catalog, 2026-12)
    DEEPSEEK_V4_1_FLASH_1214 = "deepseek-v4.1-flash-1214"
    DEEPSEEK_V4_1_FLASH_1017 = "deepseek-v4.1-flash-1017"
    DEEPSEEK_V4_1_FLASH = "deepseek-v4.1-flash"
    DEEPSEEK_V4_FLASH_VISION_EXP = "deepseek-v4-flash-vision-exp"
    DEEPSEEK_V4_PRO_0813 = "deepseek-v4-pro-0813"
    DEEPSEEK_V4_FLASH_0731 = "deepseek-v4-flash-0731"
    DEEPSEEK_V4_PRO = "deepseek-v4-pro"
    DEEPSEEK_V4_FLASH = "deepseek-v4-flash"

    # Chat — xAI family (OpenRouter catalog, 2026-12)
    GROK_4_7 = "grok-4.7"
    GROK_4_6 = "grok-4.6"
    GROK_4_5 = "grok-4.5"
    GROK_4_3 = "grok-4.3"
    GROK_4_20_MULTI_AGENT = "grok-4.20-multi-agent"
    GROK_4_20 = "grok-4.20"

    # Embedding — Perplexity family (OpenRouter catalog, 2026-12)
    PPLX_EMBED_V2_CONTEXT_0_6B = "pplx-embed-v2-context-0.6b"
    PPLX_EMBED_V2_CONTEXT_9B = "pplx-embed-v2-context-9b"
    PPLX_EMBED_V1_4B = "pplx-embed-v1-4b"
    PPLX_EMBED_V1_0_6B = "pplx-embed-v1-0.6b"

    # Chat — Qwen family (OpenRouter catalog, 2026-12)
    QWEN4_MAX = "qwen4-max"
    QWEN4_35B_A3B = "qwen4-35b-a3b"

    # Embedding — Qwen family (OpenRouter catalog, 2026-12)
    QWEN3_EMBEDDING_4B = "qwen3-embedding-4b"
    QWEN3_EMBEDDING_8B = "qwen3-embedding-8b"
    QWEN3_EMBEDDING_0_6B = "qwen3-embedding-0.6b"

    # Transcription (speech to text) — OpenAI family
    GPT_4O_TRANSCRIBE = "gpt-4o-transcribe"
    GPT_4O_MINI_TRANSCRIBE = "gpt-4o-mini-transcribe"

    # Speech (text to speech)
    KOKORO_82M = "kokoro-82m"
    MAI_VOICE_2 = "mai-voice-2"
    MAI_VOICE_2_FLASH = "mai-voice-2-flash"
    TTS_1 = "tts-1"
    GPT_4O_MINI_TTS = "gpt-4o-mini-tts"


# Type aliases for registry call sites — accept enum or raw string.
CanonicalModelIdLike = CanonicalModelId | str
ModelProviderLike = ModelProvider | str


class ModelDefinition:
    """Declarative marker for files under ``<module>/models/``.

    Each model file under a module's ``models/`` directory should define
    exactly one subclass of ``ModelDefinition`` whose body sets:

    * ``CANONICAL_ID`` — a :class:`CanonicalModelId` or raw string.
    * ``model`` — a :class:`Model` instance: :class:`ChatModel`,
      :class:`EmbeddingModel`, :class:`TranscriptionModel` or
      :class:`SpeechModel`.

    ``MODEL_ID`` and ``PROVIDER`` are not required by the loader (the
    ``provider`` and provider-specific ``model_id`` live on the ``Model``
    instance itself), but defining them as class attributes is the
    idiomatic shape — they make the file self-documenting and let the
    ``model`` assignment reference them locally.

    Example::

        class GptFourOneMini(ModelDefinition):
            CANONICAL_ID = CanonicalModelId.GPT_4_1_MINI
            MODEL_ID = "gpt-4.1-mini"
            PROVIDER = ModelProvider.OPENAI

            model: ChatModel = ChatModel(
                model_id=MODEL_ID,
                provider=PROVIDER,
                model=ChatOpenAI(model=MODEL_ID, ...),
            )

    An embedding model that expects an instruction before each search query
    declares it on its :class:`EmbeddingModel` (``query_template``, and
    ``query_task`` to replace :data:`DEFAULT_QUERY_TASK`); a caller that embeds a
    query reads it there (``EmbeddingModel.query_text``)::

        model: EmbeddingModel = EmbeddingModel(
            model_id="qwen3-embedding-0.6b",
            provider="local",
            model=...,
            dimensions=1024,
            query_template="Instruct: {task}\\nQuery:{text}",
        )

    The :class:`ModuleModelLoader` finds every ``ModelDefinition`` subclass
    defined in the module's ``models/`` directory and calls
    ``registry.register(CANONICAL_ID, model)`` for each one.
    """

    CANONICAL_ID: CanonicalModelIdLike
    model: "Model"


class Model:
    model_type: ModelType  # set by each kind
    model_id: Annotated[str, Field(description="Provider-specific model identifier")]
    provider: Annotated[
        str,
        Field(
            description="The provider of the model (e.g. 'openai', 'anthropic', 'openrouter', 'aws bedrock', etc.)"
        ),
    ]
    model: Annotated[
        BaseChatModel, Field(description="The base model chat from Langchain")
    ]
    name: Annotated[
        str | None,
        Field(
            description="Display name of the model (e.g. 'GPT-4.1', 'Claude Sonnet 4.5', 'Grok 4', 'Mistral Large', 'Gemini 2.5 Flash', etc.)"
        ),
    ]
    owner: Annotated[str | None, Field(description="The owner/creator of the model")]
    description: Annotated[
        str | None,
        Field(
            description="The description of the model (e.g. 'GPT-4.1 is OpenAI's most advanced model with superior performance across text, code, and reasoning tasks.', 'Claude Sonnet 4.5 is Anthropic's most advanced Sonnet model to date, optimized for real-world agents and coding workflows.', 'Grok 4 is xAI's latest multimodal model with SOTA cost-efficiency and a 2M token context window. It comes in two flavors: non-reasoning and reasoning. Read more about the model on xAI's [news post](http://x.ai/news/grok-4-fast). Reasoning can be enabled using the `reasoning` `enabled` parameter in the API. [Learn more in our docs](https://openrouter.ai/docs/use-cases/reasoning-tokens#controlling-reasoning-tokens)', 'Mistral Large is Mistral's latest large model with superior performance across text, code, and reasoning tasks.', 'Gemini 2.5 Flash is Google's latest multimodal model with superior performance across text, code, and reasoning tasks.', etc.)"
        ),
    ]
    image: Annotated[str | None, Field(description="The image of the model")]
    created_at: Annotated[
        datetime | None, Field(description="The date and time the model was created")
    ]
    canonical_slug: Annotated[
        str | None, Field(description="Canonical slug for the model")
    ]
    hugging_face_id: Annotated[
        str | None, Field(description="Hugging Face model identifier, if applicable")
    ]
    pricing: Annotated[
        dict | None, Field(description="Pricing information for the model")
    ]
    architecture: Annotated[
        dict | None, Field(description="Model architecture information")
    ]
    top_provider: Annotated[
        dict | None,
        Field(description="Information about the top provider for this model"),
    ]
    per_request_limits: Annotated[
        dict | None, Field(description="Per-request token limits")
    ]
    supported_parameters: Annotated[
        list | None, Field(description="List of supported parameters for this model")
    ]
    default_parameters: Annotated[
        dict | None, Field(description="Default parameters for this model")
    ]

    def __init__(
        self,
        model_id: str,
        provider: str,
        model: BaseChatModel,
        name: str | None = None,
        owner: str | None = None,
        description: str | None = None,
        image: str | None = None,
        created_at: datetime | None = None,
        canonical_slug: str | None = None,
        hugging_face_id: str | None = None,
        pricing: dict | None = None,
        architecture: dict | None = None,
        top_provider: dict | None = None,
        per_request_limits: dict | None = None,
        supported_parameters: list | None = None,
        default_parameters: dict | None = None,
    ):
        self.model_id = model_id
        self.provider = provider
        self.model = model
        self.name = name
        self.owner = owner
        self.description = description
        self.image = image
        self.created_at = created_at
        self.canonical_slug = canonical_slug
        self.hugging_face_id = hugging_face_id
        self.pricing = pricing
        self.architecture = architecture
        self.top_provider = top_provider
        self.per_request_limits = per_request_limits
        self.supported_parameters = supported_parameters
        self.default_parameters = default_parameters


class ChatModel(Model):
    model: BaseChatModel
    context_window: Annotated[
        int | None, Field(description="Maximum context length in tokens")
    ]
    model_type: ModelType = ModelType.CHAT

    def __init__(
        self,
        model_id: str,
        provider: str,
        model: BaseChatModel,
        context_window: int | None = None,
        name: str | None = None,
        owner: str | None = None,
        description: str | None = None,
        image: str | None = None,
        created_at: datetime | None = None,
        canonical_slug: str | None = None,
        hugging_face_id: str | None = None,
        pricing: dict | None = None,
        architecture: dict | None = None,
        top_provider: dict | None = None,
        per_request_limits: dict | None = None,
        supported_parameters: list | None = None,
        default_parameters: dict | None = None,
    ):
        super().__init__(
            model_id=model_id,
            provider=provider,
            model=model,
            name=name,
            owner=owner,
            description=description,
            image=image,
            created_at=created_at,
            canonical_slug=canonical_slug,
            hugging_face_id=hugging_face_id,
            pricing=pricing,
            architecture=architecture,
            top_provider=top_provider,
            per_request_limits=per_request_limits,
            supported_parameters=supported_parameters,
            default_parameters=default_parameters,
        )
        self.model_type = ModelType.CHAT
        self.context_window = context_window


class EmbeddingModel(Model):
    """Embedding model — wraps a LangChain ``Embeddings`` implementation."""

    model: Embeddings  # type: ignore[assignment]
    dimensions: Annotated[
        int | None,
        Field(description="Output embedding dimensionality, if known"),
    ]
    query_template: Annotated[
        str | None,
        Field(
            description="How the model expects a search query, with {text} and "
            "optionally {task} (e.g. 'Instruct: {task}\\nQuery:{text}' for "
            "Qwen3-Embedding). None: a query is embedded as it is, as a document."
        ),
    ]
    query_task: Annotated[
        str | None,
        Field(description="The {task} of the query template; None: DEFAULT_QUERY_TASK"),
    ]
    model_type: ModelType = ModelType.EMBEDDING

    def __init__(
        self,
        model_id: str,
        provider: str,
        model: Embeddings,
        dimensions: int | None = None,
        name: str | None = None,
        owner: str | None = None,
        description: str | None = None,
        image: str | None = None,
        created_at: datetime | None = None,
        canonical_slug: str | None = None,
        hugging_face_id: str | None = None,
        pricing: dict | None = None,
        architecture: dict | None = None,
        top_provider: dict | None = None,
        per_request_limits: dict | None = None,
        supported_parameters: list | None = None,
        default_parameters: dict | None = None,
        query_template: str | None = None,
        query_task: str | None = None,
    ):
        # Bypass parent's typed-as-BaseChatModel attribute assignment by
        # initializing fields directly — Embeddings is not a BaseChatModel.
        self.model_id = model_id
        self.provider = provider
        self.model = model  # type: ignore[assignment]
        self.name = name
        self.owner = owner
        self.description = description
        self.image = image
        self.created_at = created_at
        self.canonical_slug = canonical_slug
        self.hugging_face_id = hugging_face_id
        self.pricing = pricing
        self.architecture = architecture
        self.top_provider = top_provider
        self.per_request_limits = per_request_limits
        self.supported_parameters = supported_parameters
        self.default_parameters = default_parameters
        self.dimensions = dimensions
        self.query_template = check_query_template(query_template)
        self.query_task = query_task
        self.model_type = ModelType.EMBEDDING

    def query_text(self, text: str, task: str | None = None) -> str:
        """``text`` as this model expects a search query: through its
        ``query_template`` with ``task`` (else the model's ``query_task``, else
        ``DEFAULT_QUERY_TASK``); the text as it is without a template. Documents
        are embedded as they are: only queries take the template."""
        if not self.query_template:
            return text
        return self.query_template.format(
            task=task or self.query_task or DEFAULT_QUERY_TASK, text=text
        )


class TranscriptionModel(Model):
    """Speech to text — wraps a ``Transcriber``."""

    model: Transcriber  # type: ignore[assignment]
    model_type: ModelType = ModelType.TRANSCRIPTION

    def __init__(
        self, model_id: str, provider: str, model: Transcriber, **details: Any
    ):
        """``details``: the descriptive fields of :class:`Model`."""
        super().__init__(model_id, provider, model, **details)  # type: ignore[arg-type]
        self.model_type = ModelType.TRANSCRIPTION


class SpeechModel(Model):
    """Text to speech — wraps a ``SpeechSynthesizer``, with the voices it has."""

    model: SpeechSynthesizer  # type: ignore[assignment]
    voices: Annotated[
        dict[str, str],
        Field(description="The voice to use per language (ISO 639-1 code)"),
    ]
    default_voice: Annotated[
        str | None,
        Field(description="The voice of any other language, if the model needs one"),
    ]
    model_type: ModelType = ModelType.SPEECH

    def __init__(
        self,
        model_id: str,
        provider: str,
        model: SpeechSynthesizer,
        voices: Mapping[str, str] | None = None,
        default_voice: str | None = None,
        **details: Any,
    ):
        """``details``: the descriptive fields of :class:`Model`."""
        super().__init__(model_id, provider, model, **details)  # type: ignore[arg-type]
        self.voices = dict(voices or {})
        self.default_voice = default_voice
        self.model_type = ModelType.SPEECH
