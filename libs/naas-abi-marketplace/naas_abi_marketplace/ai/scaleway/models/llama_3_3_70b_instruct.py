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


class Llama3370BInstructModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.LLAMA_3_3_70B
    MODEL_ID = "llama-3.3-70b-instruct"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Llama 3.3 70B Instruct",
        owner="Meta",
        description="Meta Llama 3.3 70B Instruct: text model with tool calling.",
        context_window=100000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = Llama3370BInstructModel.model
