from langchain_openai import ChatOpenAI
from naas_abi_core.models.Model import (
    CanonicalModelId,
    ChatModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.chatgpt import ABIModule
from pydantic import SecretStr


class Gpt5Model(ModelDefinition):
    """Shut down by OpenAI on 2026-12-11: use `gpt-6.2-sol` (`gpt_6_2_sol.py`) instead."""

    CANONICAL_ID = CanonicalModelId.GPT_5
    MODEL_ID = "gpt-5"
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


model: ChatModel = Gpt5Model.model
