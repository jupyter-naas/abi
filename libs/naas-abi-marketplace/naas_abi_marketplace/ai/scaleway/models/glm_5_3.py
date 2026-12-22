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


class Glm53Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GLM_5_3
    MODEL_ID = "glm-5.3"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="GLM 5.3",
        owner="Z.ai",
        description="Z.ai GLM 5.3: text and code model with tool calling and structured output.",
        context_window=256000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = Glm53Model.model
