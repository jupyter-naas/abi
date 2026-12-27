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


class Gpt62CyberModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_6_2_CYBER
    MODEL_ID = "openai/gpt-6.2-cyber"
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
        name="OpenAI: GPT-6.2 Cyber",
        owner="openai",
        description="GPT-6.2 Cyber is a reasoning model from OpenAI for authorized security research. It can help maintainers review code, write patches, and verify that fixes address reported vulnerabilities. Access is limited...",
        canonical_slug="openai/gpt-6.2-cyber-20261221",
        hugging_face_id=None,
        created_at=datetime.fromtimestamp(1797888342, tz=UTC),
        pricing={
            "prompt": "0.00004",
            "completion": "0.0002",
            "input_cache_read": "0.000002",
            "input_cache_write": "0.00005",
            "overrides": [
                {
                    "min_prompt_tokens": 272000,
                    "prompt": "0.00008",
                    "completion": "0.0003",
                    "input_cache_read": "0.000004",
                    "input_cache_write": "0.0001",
                }
            ],
        },
        architecture={
            "modality": "text->text",
            "input_modalities": ["text"],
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
            "max_tokens",
            "reasoning",
            "response_format",
            "seed",
            "structured_outputs",
        ],
        default_parameters={},
    )


model: ChatModel = Gpt62CyberModel.model
