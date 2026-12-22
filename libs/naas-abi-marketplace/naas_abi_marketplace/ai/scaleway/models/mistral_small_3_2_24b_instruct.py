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


class MistralSmall3224BInstructModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.MISTRAL_SMALL_3_2_24B_INSTRUCT
    MODEL_ID = "mistral-small-3.2-24b-instruct-2506"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Mistral Small 3.2 24B Instruct",
        owner="Mistral AI",
        description="Mistral Small 3.2 (24B): text and image input, tool calling and structured output.",
        context_window=128000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = MistralSmall3224BInstructModel.model
