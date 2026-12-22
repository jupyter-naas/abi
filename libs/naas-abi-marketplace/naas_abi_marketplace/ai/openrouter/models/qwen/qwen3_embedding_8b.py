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


class Qwen3Embedding8bModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.QWEN3_EMBEDDING_8B
    MODEL_ID = "qwen/qwen3-embedding-8b"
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
        dimensions=4096,
        query_template="Instruct: {task}\nQuery:{text}",
        name="Qwen: Qwen3 Embedding 8B",
        owner="qwen",
        description="The Qwen3 Embedding model series is the latest proprietary model of the Qwen family, specifically designed for text embedding and ranking tasks. This series inherits the exceptional multilingual capabilities, long-text...",
        canonical_slug="qwen/qwen3-embedding-8b",
        hugging_face_id="Qwen/Qwen3-Embedding-8B",
        created_at=datetime.fromtimestamp(1761680622, tz=UTC),
        pricing={"prompt": "0.00000001", "completion": "0"},
        architecture={
            "modality": "text->embeddings",
            "input_modalities": ["text"],
            "output_modalities": ["embeddings"],
            "tokenizer": "Other",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 32768,
            "max_completion_tokens": 0,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[],
        default_parameters={
            "temperature": None,
            "top_p": None,
            "frequency_penalty": None,
        },
    )


model: EmbeddingModel = Qwen3Embedding8bModel.model
