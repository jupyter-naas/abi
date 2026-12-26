from langchain_openai import ChatOpenAI
from naas_abi_core.models.Model import (
    CanonicalModelId,
    ChatModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.chatgpt import ABIModule
from pydantic import SecretStr


class O3MiniModel(ModelDefinition):
    """Shut down by OpenAI on 2026-10-23: use `gpt-6.2-sol` (`gpt_6_2_sol.py`) instead."""

    CANONICAL_ID = CanonicalModelId.O3_MINI
    MODEL_ID = "o3-mini"
    PROVIDER = ModelProvider.OPENAI

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        model=ChatOpenAI(
            model=MODEL_ID,
            temperature=0,
            api_key=SecretStr(ABIModule.get_instance().configuration.openai_api_key),
        ),
    )


model: ChatModel = O3MiniModel.model
