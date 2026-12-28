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


class PplxEmbedV2Context06bModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.PPLX_EMBED_V2_CONTEXT_0_6B
    MODEL_ID = "perplexity/pplx-embed-v2-context-0.6b"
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
        name="Perplexity: Embed V2 Context 0.6B",
        owner="perplexity",
        description="pplx-embed-v2-context-0.6b is a compact multimodal contextual embedding model from Perplexity for retrieval over text, images, and visual documents. It is the cost-efficient sibling of [pplx-embed-v2-context-9b](https://openrouter.ai/perplexity/pplx-embed-v2-context-9b) and is suited for high-volume...",
        canonical_slug="perplexity/pplx-embed-v2-context-0.6b-20261120",
        hugging_face_id="perplexity-ai/pplx-embed-v2-context-0.6b",
        created_at=datetime.fromtimestamp(1795210496, tz=UTC),
        pricing={"prompt": "0.00000002", "completion": "0", "image_token": "0.0000004"},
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


model: EmbeddingModel = PplxEmbedV2Context06bModel.model
