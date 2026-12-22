from datetime import UTC, datetime

from langchain_openai import OpenAIEmbeddings
from naas_abi_core.models.Model import (
    CanonicalModelId,
    EmbeddingModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.openrouter import ABIModule
from pydantic import SecretStr

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class Qwen3Embedding06bModel(ModelDefinition):
    """No OpenRouter provider has served this model since 2026-04-16:
    calls fail until one does. ``qwen3-embedding-4b`` and ``-8b`` are served.
    """

    CANONICAL_ID = CanonicalModelId.QWEN3_EMBEDDING_0_6B
    MODEL_ID = "qwen/qwen3-embedding-0.6b"
    PROVIDER = ModelProvider.OPENROUTER

    model: EmbeddingModel = EmbeddingModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        model=OpenAIEmbeddings(
            model=MODEL_ID,
            api_key=SecretStr(
                ABIModule.get_instance().configuration.openrouter_api_key
            ),
            base_url=OPENROUTER_BASE_URL,
            check_embedding_ctx_length=False,
        ),
        dimensions=1024,
        query_template="Instruct: {task}\nQuery:{text}",
        name="Qwen: Qwen3 Embedding 0.6B",
        owner="qwen",
        description="The Qwen3 Embedding model series is the latest proprietary model of the Qwen family, specifically designed for text embedding and ranking tasks. This series inherits the exceptional multilingual capabilities, long-text...",
        canonical_slug="qwen/qwen3-embedding-0.6b",
        hugging_face_id="Qwen/Qwen3-Embedding-0.6B",
        created_at=datetime.fromtimestamp(1762346520, tz=UTC),
        pricing=None,
        architecture={
            "modality": "text->embeddings",
            "input_modalities": ["text"],
            "output_modalities": ["embeddings"],
            "tokenizer": "Qwen3",
            "instruct_type": None,
        },
        top_provider=None,
        per_request_limits=None,
        supported_parameters=None,
        default_parameters=None,
    )


model: EmbeddingModel = Qwen3Embedding06bModel.model
