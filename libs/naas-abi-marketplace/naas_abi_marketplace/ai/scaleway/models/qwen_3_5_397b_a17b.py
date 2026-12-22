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


class Qwen35397BA17BModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.QWEN_3_5_397B_A17B
    MODEL_ID = "qwen3.5-397b-a17b"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Qwen3.5 397B A17B",
        owner="Qwen",
        description="Qwen3.5 397B mixture-of-experts: text, code, image and video input, tool calling.",
        context_window=250000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = Qwen35397BA17BModel.model
