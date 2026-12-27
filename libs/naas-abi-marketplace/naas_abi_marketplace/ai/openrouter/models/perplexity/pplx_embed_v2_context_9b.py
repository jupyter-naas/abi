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


class PplxEmbedV2Context9bModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.PPLX_EMBED_V2_CONTEXT_9B
    MODEL_ID = "perplexity/pplx-embed-v2-context-9b"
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
        name="Perplexity: Embed V2 Context 9B",
        owner="perplexity",
        description="pplx-embed-v2-context-9b is a multimodal contextual embedding model from Perplexity for retrieval over text, images, and visual documents. It is the larger of the two v2 context models and is suited...",
        canonical_slug="perplexity/pplx-embed-v2-context-9b-20261120",
        hugging_face_id="perplexity-ai/pplx-embed-v2-context-9b",
        created_at=datetime.fromtimestamp(1795210495, tz=UTC),
        pricing={
            "prompt": "0.00000012",
            "completion": "0",
            "image_token": "0.00000042",
        },
        architecture={
            "modality": "text+image->embeddings",
            "input_modalities": ["text", "image"],
            "output_modalities": ["embeddings"],
            "tokenizer": "Other",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 32000,
            "max_completion_tokens": None,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[],
        default_parameters={},
    )


model: EmbeddingModel = PplxEmbedV2Context9bModel.model
