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


class DeepseekV41Flash1214Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.DEEPSEEK_V4_1_FLASH_1214
    MODEL_ID = "deepseek/deepseek-v4.1-flash-1214"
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
        name="DeepSeek: DeepSeek V4.1 Flash 1214",
        owner="deepseek",
        description="DeepSeek V4.1 Flash 1214 is DeepSeek’s December 14 update for coding agents and computer use. It can call tools in parallel, so an agent can gather results from independent tasks...",
        canonical_slug="deepseek/deepseek-v4.1-flash-20261214",
        hugging_face_id="deepseek-ai/DeepSeek-V4.1-Flash-1214",
        created_at=datetime.fromtimestamp(1797250980, tz=UTC),
        pricing={
            "prompt": "0.000000034",
            "completion": "0.00000046",
            "input_cache_read": "0.000000009",
        },
        architecture={
            "modality": "text+image->text",
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
            "tokenizer": "DeepSeek",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 1048576,
            "max_completion_tokens": 943718,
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
            "strict_tool_schemas",
            "structured_outputs",
            "temperature",
            "tool_choice",
            "tools",
            "top_k",
            "top_logprobs",
            "top_p",
        ],
        default_parameters={},
    )


model: ChatModel = DeepseekV41Flash1214Model.model
