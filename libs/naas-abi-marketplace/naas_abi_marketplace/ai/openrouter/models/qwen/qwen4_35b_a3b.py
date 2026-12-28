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


class Qwen435bA3bModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.QWEN4_35B_A3B
    MODEL_ID = "qwen/qwen4-35b-a3b"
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
        name="Qwen: Qwen4 35B A3B",
        owner="qwen",
        description="Qwen4-35B-A3B is an open-weight multimodal model from Alibaba's Qwen team, built on the same architecture as Qwen4 Max. It is suited for coding, tool-driven agents, and long-running knowledge work, and...",
        canonical_slug="qwen/qwen4-35b-a3b-20261203",
        hugging_face_id="Qwen/Qwen4-35B-A3B",
        created_at=datetime.fromtimestamp(1796350868, tz=UTC),
        pricing={"prompt": "0.00000002", "completion": "0.00000015"},
        architecture={
            "modality": "text+image+video->text",
            "input_modalities": ["text", "image", "video"],
            "output_modalities": ["text"],
            "tokenizer": "Qwen",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 500000,
            "max_completion_tokens": 65536,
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
        default_parameters={"temperature": 1, "top_p": 0.95, "top_k": 20},
    )


model: ChatModel = Qwen435bA3bModel.model
