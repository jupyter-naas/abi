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


class Qwen38Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.QWEN_3_8
    MODEL_ID = "qwen3.8-27b"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Qwen3.8 27B",
        owner="Qwen",
        description="Qwen3.8 27B: text, code and image input, tool calling and structured output.",
        context_window=256000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = Qwen38Model.model
