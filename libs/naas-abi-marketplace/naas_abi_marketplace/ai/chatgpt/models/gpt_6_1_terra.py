from langchain_openai import ChatOpenAI
from naas_abi_core.models.Model import (
    CanonicalModelId,
    ChatModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.chatgpt import ABIModule
from pydantic import SecretStr


class Gpt61TerraModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_6_1_TERRA
    MODEL_ID = "gpt-6.1-terra"
    PROVIDER = ModelProvider.OPENAI

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        model=ChatOpenAI(
            model=MODEL_ID,
            # Agents bind tools, and this model calls tools through the Responses
            # API; it also rejects `temperature` while it reasons.
            use_responses_api=True,
            api_key=SecretStr(ABIModule.get_instance().configuration.openai_api_key),
        ),
        context_window=1050000,
        name="GPT-6.1 Terra",
        owner="openai",
    )


model: ChatModel = Gpt61TerraModel.model
