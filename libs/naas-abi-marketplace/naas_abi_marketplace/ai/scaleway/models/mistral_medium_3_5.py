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


class MistralMedium35Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.MISTRAL_MEDIUM_3_5
    MODEL_ID = "mistral-medium-3.5-128b"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Mistral Medium 3.5",
        owner="Mistral AI",
        description="Mistral Medium 3.5 (128B): text and image input, tool calling and structured output.",
        context_window=180000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = MistralMedium35Model.model
