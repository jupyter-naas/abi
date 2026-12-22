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


class Gpt63AstraModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_6_3_ASTRA
    MODEL_ID = "openai/gpt-6.3-astra"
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
        name="OpenAI: GPT-6.3 Astra",
        owner="openai",
        description="GPT-6.3 Astra is the flagship model in the GPT-6.3 series from OpenAI, built for the hardest work. It is suited for agentic coding, frontend and physical engineering, and professional work,...",
        canonical_slug="openai/gpt-6.3-astra-20261211",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1796996550, tz=UTC),
        pricing={
            "prompt": "0.000008",
            "completion": "0.00004",
            "web_search": "0.01",
            "input_cache_read": "0.0000004",
            "input_cache_write": "0.00001",
            "overrides": [
                {
                    "min_prompt_tokens": 272000,
                    "prompt": "0.000016",
                    "completion": "0.00006",
                    "input_cache_read": "0.0000008",
                    "input_cache_write": "0.00002",
                }
            ],
        },
        architecture={
            "modality": "text+image+file+audio->text",
            "input_modalities": ["file", "image", "text", "audio"],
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
        default_parameters={},
    )


model: ChatModel = Gpt63AstraModel.model
