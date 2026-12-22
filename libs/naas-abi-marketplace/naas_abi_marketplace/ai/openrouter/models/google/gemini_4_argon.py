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


class Gemini4ArgonModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GEMINI_4_ARGON
    MODEL_ID = "google/gemini-4-argon"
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
        name="Google: Gemini 4 Argon",
        owner="google",
        description="Gemini 4 Argon is Google's flagship reasoning model, built for complex software engineering, deep mathematical and scientific problem solving, and autonomous multi-step agents. Google trained it to keep context across...",
        canonical_slug="google/gemini-4-argon-20261013",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1791907477, tz=UTC),
        pricing={
            "prompt": "0.000004",
            "completion": "0.00002",
            "image": "0.000004",
            "audio": "0.000004",
            "input_audio_cache": "0.0000002",
            "web_search": "0.014",
            "internal_reasoning": "0.00002",
            "input_cache_read": "0.0000002",
        },
        architecture={
            "modality": "text+image+file+audio+video->text",
            "input_modalities": ["audio", "file", "image", "text", "video"],
            "output_modalities": ["text"],
            "tokenizer": "Gemini",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 1048576,
            "max_completion_tokens": 943718,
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
        default_parameters={
            "temperature": None,
            "top_p": None,
            "top_k": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "repetition_penalty": None,
        },
    )


model: ChatModel = Gemini4ArgonModel.model
