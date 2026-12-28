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


class PplxEmbedV14bModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.PPLX_EMBED_V1_4B
    MODEL_ID = "perplexity/pplx-embed-v1-4b"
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
        name="Perplexity: Embed V1 4B",
        owner="perplexity",
        description="pplx-embed-v1 -4B is one of Perplexity's state-of-the-art text embedding models built for real-world, web-scale retrieval. pplx-embed-v1 is optimized for standard dense text retrieval with the 4B parameter model maximizing retrieval...",
        canonical_slug="perplexity/pplx-embed-v1-4B",
        hugging_face_id="perplexity-ai/pplx-embed-v1-4b",
        created_at=datetime.fromtimestamp(1773625372, tz=UTC),
        pricing={"prompt": "0.00000003", "completion": "0"},
        architecture={
            "modality": "text->embeddings",
            "input_modalities": ["text"],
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
        default_parameters={
            "temperature": None,
            "top_p": None,
            "top_k": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "repetition_penalty": None,
        },
    )


model: EmbeddingModel = PplxEmbedV14bModel.model
