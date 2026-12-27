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


class DeepSeekV41FlashModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.DEEPSEEK_V4_1_FLASH_1017
    MODEL_ID = "deepseek-v4.1-flash-1017"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="DeepSeek V4.1 Flash",
        owner="DeepSeek",
        description="DeepSeek V4.1 Flash: text, code and image input, tool calling and structured output.",
        context_window=256000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = DeepSeekV41FlashModel.model
