from langchain_openai import ChatOpenAI
from naas_abi_core.models.Model import (
    CanonicalModelId,
    ChatModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.scaleway import ABIModule
from pydantic import SecretStr

_cfg = ABIModule.get_instance().configuration


class Gemma426BA4BItModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GEMMA_4_26B_A4B_IT
    MODEL_ID = "gemma-4-26b-a4b-it"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Gemma 4 26B A4B",
        owner="Google",
        description="Google Gemma 4 26B mixture-of-experts: text and image input, tool calling.",
        context_window=256000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = Gemma426BA4BItModel.model
