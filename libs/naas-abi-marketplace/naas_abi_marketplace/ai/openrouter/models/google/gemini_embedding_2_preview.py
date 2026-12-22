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


class GeminiEmbedding2PreviewModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GEMINI_EMBEDDING_2_PREVIEW
    MODEL_ID = "google/gemini-embedding-2-preview"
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
        name="Google: Gemini Embedding 2 Preview",
        owner="google",
        description="Gemini Embedding 2 Preview is Google's first multimodal embedding model. We currently support mapping text and images into a unified vector space for semantic search and retrieval-augmented generation (RAG). It...",
        canonical_slug="google/gemini-embedding-2-preview",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1776436465, tz=UTC),
        pricing={
            "prompt": "0.0000002",
            "completion": "0",
            "image": "0.00000045",
            "audio": "0.0000065",
        },
        architecture={
            "modality": "text+image+file+audio+video->embeddings",
            "input_modalities": ["text", "image", "file", "audio", "video"],
            "output_modalities": ["embeddings"],
            "tokenizer": "Gemini",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 8192,
            "max_completion_tokens": None,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[],
        default_parameters={
            "temperature": None,
            "top_p": None,
            "top_k": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "repetition_penalty": None,
        },
    )


model: EmbeddingModel = GeminiEmbedding2PreviewModel.model
