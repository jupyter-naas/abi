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


class Gpt56LunaProModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_5_6_LUNA_PRO
    MODEL_ID = "openai/gpt-5.6-luna-pro"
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
        context_window=1050000,
        name="OpenAI: GPT-5.6 Luna Pro",
        owner="openai",
        description="GPT-5.6 Luna Pro is the same underlying model as [GPT-5.6 Luna](https://openrouter.ai/openai/gpt-5.6-luna), served with `reasoning.mode` set to `pro` for higher-quality responses on complex tasks. **Cost note:** pro mode spends far more...",
        canonical_slug="openai/gpt-5.6-luna-pro-20260709",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1783590867, tz=UTC),
        pricing={
            "prompt": "0.0000002",
            "completion": "0.0000012",
            "web_search": "0.01",
            "input_cache_read": "0.00000002",
            "input_cache_write": "0.00000025",
            "overrides": [
                {
                    "min_prompt_tokens": 272000,
                    "prompt": "0.0000004",
                    "completion": "0.0000018",
                    "input_cache_read": "0.00000004",
                    "input_cache_write": "0.0000005",
                }
            ],
        },
        architecture={
            "modality": "text+image+file->text",
            "input_modalities": ["file", "image", "text"],
            "output_modalities": ["text"],
            "tokenizer": "GPT",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 1050000,
            "max_completion_tokens": 128000,
            "is_moderated": True,
        },
        per_request_limits=None,
        supported_parameters=[
            "include_reasoning",
            "max_completion_tokens",
            "max_tokens",
            "reasoning",
            "reasoning_effort",
            "response_format",
            "seed",
            "structured_outputs",
            "tool_choice",
            "tools",
            "verbosity",
        ],
        default_parameters={
            "temperature": None,
            "top_p": None,
            "top_k": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "repetition_penalty": None,
        },
    )


model: ChatModel = Gpt56LunaProModel.model
