from datetime import UTC, datetime

from langchain_openai import ChatOpenAI
from naas_abi_core.models.Model import (
    CanonicalModelId,
    ChatModel,
    ModelDefinition,
    ModelProvider,
)
from naas_abi_marketplace.ai.openrouter import ABIModule
from pydantic import SecretStr

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class DeepseekV4ProModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.DEEPSEEK_V4_PRO
    MODEL_ID = "deepseek/deepseek-v4-pro"
    PROVIDER = ModelProvider.OPENROUTER

    model: ChatModel = ChatModel(
        model_id=MODEL_ID,
        provider=PROVIDER,
        model=ChatOpenAI(
            model=MODEL_ID,
            temperature=0,
            timeout=120,
            max_retries=3,
            api_key=SecretStr(
                ABIModule.get_instance().configuration.openrouter_api_key
            ),
            base_url=OPENROUTER_BASE_URL,
        ),
        context_window=1048576,
        name="DeepSeek: DeepSeek V4 Pro 0423",
        owner="deepseek",
        description="DeepSeek V4 Pro is a large-scale Mixture-of-Experts model from DeepSeek with 1.6T total parameters and 49B activated parameters, supporting a 1M-token context window. It is designed for advanced reasoning, coding,...",
        canonical_slug="deepseek/deepseek-v4-pro-20260423",
        hugging_face_id="deepseek-ai/DeepSeek-V4-Pro",
        created_at=datetime.fromtimestamp(1777000679, tz=UTC),
        pricing={
            "prompt": "0.000000888188",
            "completion": "0.0000015082",
            "input_cache_read": "0.0000002",
        },
        architecture={
            "modality": "text->text",
            "input_modalities": ["text"],
            "output_modalities": ["text"],
            "tokenizer": "DeepSeek",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 1048576,
            "max_completion_tokens": 393216,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[
            "frequency_penalty",
            "include_reasoning",
            "logit_bias",
            "logprobs",
            "max_completion_tokens",
            "max_tokens",
            "min_p",
            "parallel_tool_calls",
            "presence_penalty",
            "reasoning",
            "reasoning_effort",
            "repetition_penalty",
            "response_format",
            "seed",
            "stop",
            "structured_outputs",
            "temperature",
            "tool_choice",
            "tools",
            "top_k",
            "top_logprobs",
            "top_p",
        ],
        default_parameters={"temperature": 1, "top_p": 1},
    )


model: ChatModel = DeepseekV4ProModel.model
