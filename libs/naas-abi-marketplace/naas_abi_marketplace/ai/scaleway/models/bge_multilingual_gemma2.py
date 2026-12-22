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


class BgeMultilingualGemma2Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.BGE_MULTILINGUAL_GEMMA2
    MODEL_ID = "bge-multilingual-gemma2"
    PROVIDER = ModelProvider.SCALEWAY

    model: EmbeddingModel = EmbeddingModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="BGE Multilingual Gemma2",
        owner="BAAI",
        dimensions=3584,
        model=OpenAIEmbeddings(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            # Scaleway takes text, not the token ids OpenAIEmbeddings sends by default.
            check_embedding_ctx_length=False,
        ),
    )


model: EmbeddingModel = BgeMultilingualGemma2Model.model
