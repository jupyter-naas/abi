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


class ClaudeFable52Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.CLAUDE_FABLE_5_2
    MODEL_ID = "anthropic/claude-fable-5.2"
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
        context_window=1000000,
        name="Anthropic: Claude Fable 5.2",
        owner="anthropic",
        description="Claude Fable 5.2 is Anthropic's most capable model for the most demanding technical work, with gains over Fable 5.1 in coding, reasoning, and vision. In prerelease testing it completed otherwise-infeasible...",
        canonical_slug="anthropic/claude-fable-5.2-20261109",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1794253781, tz=UTC),
        pricing={
            "prompt": "0.000008",
            "completion": "0.00004",
            "web_search": "0.01",
            "input_cache_read": "0.0000002",
            "input_cache_write": "0.00001",
            "input_cache_write_1h": "0.000016",
        },
        architecture={
            "modality": "text+image+file->text",
            "input_modalities": ["text", "image", "file"],
            "output_modalities": ["text"],
            "tokenizer": "Claude",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 1000000,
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
            "stop",
            "structured_outputs",
            "tool_choice",
            "tools",
            "verbosity",
        ],
        default_parameters={},
    )


model: ChatModel = ClaudeFable52Model.model
