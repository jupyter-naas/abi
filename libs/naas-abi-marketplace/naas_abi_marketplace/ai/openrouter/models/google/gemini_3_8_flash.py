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


class Gemini38FlashModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GEMINI_3_8_FLASH
    MODEL_ID = "google/gemini-3.8-flash"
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
        name="Google: Gemini 3.8 Flash",
        owner="google",
        description="Gemini 3.8 Flash is Google's most intelligent Flash model with significant gains from 3.7 Flash across software engineering, agentic tasks, and multi-step reasoning.",
        canonical_slug="google/gemini-3.8-flash-20260902",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1788362056, tz=UTC),
        pricing={
            "prompt": "0.000000825",
            "completion": "0.000004125",
            "image": "0.000000825",
            "audio": "0.000000825",
            "input_audio_cache": "0.0000000825",
            "web_search": "0.014",
            "internal_reasoning": "0.000004125",
            "input_cache_read": "0.0000000825",
            "input_cache_write": "0.0000000416666666666667",
        },
        architecture={
            "modality": "text+image+file+audio+video->text",
            "input_modalities": ["text", "image", "video", "file", "audio"],
            "output_modalities": ["text"],
            "tokenizer": "Gemini",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 1048576,
            "max_completion_tokens": 65536,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[
            "include_reasoning",
            "max_tokens",
            "reasoning",
            "reasoning_effort",
            "response_format",
            "seed",
            "stop",
            "structured_outputs",
            "temperature",
            "tool_choice",
            "tools",
            "top_p",
        ],
        default_parameters={},
    )


model: ChatModel = Gemini38FlashModel.model
