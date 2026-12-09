from langchain_openai import ChatOpenAI
from naas_abi_core.models.Model import ChatModel, ModelDefinition, ModelProvider
from naas_abi_marketplace.ai.qwen import ABIModule
from pydantic import SecretStr


class Qwen4Model(ModelDefinition):
    """Qwen4 35B A3B (mixture of experts, 3B active) on an OpenAI-compatible
    endpoint: the module's ``api_base_url``, ``api_key`` and ``qwen_4_model_id``.

    The model thinks before it answers, and its thinking is paid from
    ``max_tokens``.
    """

    CANONICAL_ID = "qwen-4"
    PROVIDER = ModelProvider.QWEN

    _cfg = ABIModule.get_instance().configuration
    MODEL_ID = _cfg.qwen_4_model_id

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        name="Qwen 4 35B A3B",
        description="Qwen4 35B A3B served by an OpenAI-compatible endpoint.",
        context_window=200000,
        architecture={
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
        },
        model=ChatOpenAI(
            model=MODEL_ID,
            api_key=SecretStr(_cfg.api_key),
            base_url=_cfg.api_base_url,
            temperature=0,
            top_p=0.1,
            max_tokens=8016,
            timeout=120,
            max_retries=1,
            extra_body={"repetition_penalty": 1.1},
        ),
    )


# Back-compat for direct importers: ``from ... import model``.
model: ChatModel = Qwen4Model.model
