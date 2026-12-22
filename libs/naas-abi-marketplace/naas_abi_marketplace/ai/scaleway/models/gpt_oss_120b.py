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


class GptOss120BModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_OSS_120B
    MODEL_ID = "gpt-oss-120b"
    PROVIDER = ModelProvider.SCALEWAY

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="gpt-oss 120B",
        owner="OpenAI",
        description="OpenAI open-weight reasoning model. Scaleway serves its tool calls on the Responses API only, not on Chat Completions.",
        context_window=128000,
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.scaleway_api_key),
            base_url=_cfg.base_url,
            temperature=0,
        ),
    )


model: ChatModel = GptOss120BModel.model
