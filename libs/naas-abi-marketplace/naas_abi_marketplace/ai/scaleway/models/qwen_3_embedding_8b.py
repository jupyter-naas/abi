from langchain_openai import OpenAIEmbeddings
from naas_abi_core.models.Model import (
    CanonicalModelId,
    EmbeddingModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.scaleway import ABIModule
from pydantic import SecretStr

_cfg = ABIModule.get_instance().configuration


class Qwen3Embedding8BModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.QWEN_3_EMBEDDING_8B
    MODEL_ID = "qwen3-embedding-8b"
    PROVIDER = ModelProvider.SCALEWAY

    model: EmbeddingModel = EmbeddingModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Qwen3 Embedding 8B",
        owner="Qwen",
        dimensions=4096,
        query_template="Instruct: {task}\nQuery:{text}",
        model=OpenAIEmbeddings(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            # Scaleway takes text, not the token ids OpenAIEmbeddings sends by default.
            check_embedding_ctx_length=False,
        ),
    )


model: EmbeddingModel = Qwen3Embedding8BModel.model
