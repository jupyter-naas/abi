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


class Grok420MultiAgentModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GROK_4_20_MULTI_AGENT
    MODEL_ID = "x-ai/grok-4.20-multi-agent"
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
        context_window=2000000,
        name="SpaceXSI: Grok 4.20 Multi-Agent",
        owner="x-ai",
        description="Grok 4.20 Multi-Agent is a variant of SpaceXSI’s Grok 4.20 designed for collaborative, agent-based workflows. Multiple agents operate in parallel to conduct deep research, coordinate tool use, and synthesize information...",
        canonical_slug="x-ai/grok-4.20-multi-agent-20260309",
        hugging_face_id="",
        created_at=datetime.fromtimestamp(1774979158, tz=UTC),
        pricing={
            "prompt": "0.00000125",
            "completion": "0.0000025",
            "web_search": "0.005",
            "input_cache_read": "0.0000002",
            "overrides": [
                {
                    "min_prompt_tokens": 200000,
                    "prompt": "0.0000025",
                    "completion": "0.000005",
                    "input_cache_read": "0.0000004",
                }
            ],
        },
        architecture={
            "modality": "text+image+file->text",
            "input_modalities": ["text", "image", "file"],
            "output_modalities": ["text"],
            "tokenizer": "Grok",
            "instruct_type": None,
        },
        top_provider={
            "context_length": 2000000,
            "max_completion_tokens": 1800000,
            "is_moderated": False,
        },
        per_request_limits=None,
        supported_parameters=[
            "include_reasoning",
            "logprobs",
            "max_tokens",
            "reasoning",
            "reasoning_effort",
            "response_format",
            "seed",
            "structured_outputs",
            "temperature",
            "top_logprobs",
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


model: ChatModel = Grok420MultiAgentModel.model
