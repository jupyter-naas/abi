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


class Nemotron35Embed1bModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.NEMOTRON_3_5_EMBED_1B
    MODEL_ID = "nvidia/nemotron-3.5-embed-1b"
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
        name="NVIDIA: Nemotron 3.5 Embed 1B",
        owner="nvidia",
        description="Nemotron 3.5 Embed 1B is a multimodal embedding model from NVIDIA for multilingual retrieval over text and document page images (tables, charts, infographics). Queries are text and documents can be...",
        canonical_slug="nvidia/nemotron-3.5-embed-1b-20261021",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1792591670, tz=UTC),
        pricing={
            "prompt": "0.000000015",
            "completion": "0",
            "image_token": "0.000000035",
        },
        architecture={
            "modality": "text+image->embeddings",
            "input_modalities": ["text", "image"],
            "output_modalities": ["embeddings"],
            "tokenizer": "Other",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 32768,
            "max_completion_tokens": None,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[],
        default_parameters={},
    )


model: EmbeddingModel = Nemotron35Embed1bModel.model
