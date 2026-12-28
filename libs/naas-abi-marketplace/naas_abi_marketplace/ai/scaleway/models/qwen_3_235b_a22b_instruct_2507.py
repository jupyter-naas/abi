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


class Qwen3235BA22BInstruct2507Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.QWEN_3_235B_A22B_INSTRUCT_2507
    MODEL_ID = "qwen3-235b-a22b-instruct-2507"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Qwen3 235B A22B Instruct 2507",
        owner="Qwen",
        description="Qwen3 235B mixture-of-experts instruct model: text, tool calling and structured output.",
        context_window=250000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = Qwen3235BA22BInstruct2507Model.model
