"""Generate OpenRouter provider modules and model files from templates.

Templates are loaded from the ``templates/`` subdirectory:

* ``templates/module_init.py.template`` — rendered once per provider to
  produce ``naas_abi_marketplace/ai/<module_name>/__init__.py``
* ``templates/model.py.template`` — rendered once per model to produce
  ``naas_abi_marketplace/ai/openrouter/models/<provider>/<model>.py``

Placeholder syntax: ``{{variable_name}}`` (only ``\\w+`` inside the braces).
This avoids conflicts with the ``{{ secret.X }}`` YAML/Jinja2 notation that
appears in generated docstrings.

Run::

    python libs/naas-abi-marketplace/naas_abi_marketplace/ai/openrouter/workflows/GenerateProviderModels.py

Options::

    --storage-dir   override the datastore root (default: auto-detected)
    --models-dir    override the models output dir (default: auto-detected)
    --ai-dir        override the ai/ output dir (default: auto-detected)
    --only-modules  only regenerate provider __init__.py files
    --only-models   only regenerate model files
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Directory paths
# ---------------------------------------------------------------------------

_THIS_FILE = Path(__file__).resolve()
_TEMPLATES_DIR = _THIS_FILE.parent / "templates"
_OPENROUTER_DIR = _THIS_FILE.parent.parent
_MODELS_DIR = _OPENROUTER_DIR / "models"
_AI_DIR = _OPENROUTER_DIR.parent
_STORAGE_DIR = Path("/home/florentlvr/axi-ai/storage/datastore/openrouter/models")

# ---------------------------------------------------------------------------
# Provider metadata
# storage_key: directory name under datastore (None = no models to generate)
# models_subdir: subdirectory name under openrouter/models/ (None = skip)
# ---------------------------------------------------------------------------

PROVIDERS: list[dict] = [
    {
        "module_name": "azure",
        "storage_key": None,
        "models_subdir": None,
        "name": "Azure",
        "description": "Microsoft Azure's cloud platform for deploying AI models and cognitive services.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/azure.png",
        "tags": ["microsoft", "azure", "cloud"],
        "slug": "azure",
        "privacy_policy_url": "https://www.microsoft.com/en-us/privacy/privacystatement",
        "terms_of_service_url": "https://www.microsoft.com/en-us/legal/terms-of-use?oneroute=true",
        "status_page_url": "https://status.azure.com/",
        "headquarters": "US",
        "datacenters": None,
    },
    {
        "module_name": "openai",
        "storage_key": "openai",
        "models_subdir": "openai",
        "name": "OpenAI",
        "description": "OpenAI's API for GPT models, embeddings, and image generation capabilities.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/openai.png",
        "tags": ["openai", "gpt", "language model"],
        "slug": "openai",
        "privacy_policy_url": "https://openai.com/policies/privacy-policy/",
        "terms_of_service_url": "https://openai.com/policies/row-terms-of-use/",
        "status_page_url": "https://status.openai.com/",
        "headquarters": "US",
        "datacenters": None,
    },
    {
        "module_name": "anthropic",
        "storage_key": "anthropic",
        "models_subdir": "anthropic",
        "name": "Anthropic",
        "description": "Anthropic's AI safety company providing Claude models for safe and beneficial AI.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/claude.png",
        "tags": ["anthropic", "claude", "language model"],
        "slug": "anthropic",
        "privacy_policy_url": "https://www.anthropic.com/legal/privacy",
        "terms_of_service_url": "https://www.anthropic.com/legal/commercial-terms",
        "status_page_url": "https://status.anthropic.com/",
        "headquarters": "US",
        "datacenters": None,
    },
    {
        "module_name": "nvidia",
        "storage_key": "nvidia",
        "models_subdir": "nvidia",
        "name": "Nvidia",
        "description": "NVIDIA NIM for deploying optimized AI models on NVIDIA accelerated infrastructure.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/nvidia.png",
        "tags": ["nvidia", "nim", "foundation models"],
        "slug": "nvidia",
        "privacy_policy_url": "https://www.nvidia.com/en-us/about-nvidia/privacy-policy/",
        "terms_of_service_url": "https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf",
        "status_page_url": None,
        "headquarters": "US",
        "datacenters": ["US"],
    },
    {
        "module_name": "cloudflare",
        "storage_key": None,
        "models_subdir": None,
        "name": "Cloudflare",
        "description": "Cloudflare Workers AI for running foundation models at the edge with low latency.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/cloudflare.png",
        "tags": ["cloudflare", "workers ai", "edge"],
        "slug": "cloudflare",
        "privacy_policy_url": "https://developers.cloudflare.com/workers-ai/privacy",
        "terms_of_service_url": "https://www.cloudflare.com/service-specific-terms-developer-platform/#developer-platform-terms",
        "status_page_url": "https://www.cloudflarestatus.com/",
        "headquarters": "US",
        "datacenters": None,
    },
    {
        "module_name": "amazon_bedrock",
        "storage_key": None,
        "models_subdir": None,
        "name": "Amazon Bedrock",
        "description": "Amazon Bedrock managed service for foundation models through a unified AWS API.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/bedrock.png",
        "tags": ["aws", "bedrock", "foundation models"],
        "slug": "amazon-bedrock",
        "privacy_policy_url": "https://aws.amazon.com/privacy",
        "terms_of_service_url": "https://aws.amazon.com/service-terms/",
        "status_page_url": "https://health.aws.amazon.com/health/status",
        "headquarters": "US",
        "datacenters": None,
    },
    {
        "module_name": "mistral",
        "storage_key": "mistralai",
        "models_subdir": "mistral",
        "name": "Mistral",
        "description": "Mistral's flagship model with enhanced code generation, mathematics, and reasoning capabilities.",
        "logo_url": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/mistral.png",
        "tags": ["mistral", "code", "language model"],
        "slug": "mistral",
        "privacy_policy_url": "https://mistral.ai/terms/#privacy-policy",
        "terms_of_service_url": "https://mistral.ai/terms/#terms-of-use",
        "status_page_url": "https://status.mistral.ai/",
        "headquarters": "FR",
        "datacenters": None,
    },
]

# ---------------------------------------------------------------------------
# CanonicalModelId mapping: short model ID → enum member name
# ---------------------------------------------------------------------------

CANONICAL_MAP: dict[str, str] = {
    # Anthropic
    "claude-sonnet-4.6": "CLAUDE_SONNET_4_6",
    "claude-sonnet-4.5": "CLAUDE_SONNET_4_5",
    "claude-sonnet-3.7": "CLAUDE_SONNET_3_7",
    "claude-opus-4.7": "CLAUDE_OPUS_4_7",
    "claude-opus-4.1": "CLAUDE_OPUS_4_1",
    "claude-haiku-4.5": "CLAUDE_HAIKU_4_5",
    "claude-haiku-3.5": "CLAUDE_HAIKU_3_5",
    "claude-fable-5": "CLAUDE_FABLE_5",
    "claude-opus-4.5": "CLAUDE_OPUS_4_5",
    "claude-opus-4.6": "CLAUDE_OPUS_4_6",
    "claude-opus-4.8": "CLAUDE_OPUS_4_8",
    # OpenAI — embeddings
    "text-embedding-3-large": "TEXT_EMBEDDING_3_LARGE",
    "text-embedding-3-small": "TEXT_EMBEDDING_3_SMALL",
    "text-embedding-ada-002": "TEXT_EMBEDDING_ADA_002",
    # OpenAI — chat
    "gpt-5": "GPT_5",
    "gpt-5-mini": "GPT_5_MINI",
    "gpt-5-nano": "GPT_5_NANO",
    "gpt-5.1": "GPT_5_1",
    "gpt-5.1-mini": "GPT_5_1_MINI",
    "gpt-5.1-codex": "GPT_5_1_CODEX",
    "gpt-5.1-codex-max": "GPT_5_1_CODEX_MAX",
    "gpt-5.1-codex-mini": "GPT_5_1_CODEX_MINI",
    "gpt-5.2": "GPT_5_2",
    "gpt-5.2-pro": "GPT_5_2_PRO",
    "gpt-5.2-chat": "GPT_5_2_CHAT",
    "gpt-5.2-codex": "GPT_5_2_CODEX",
    "gpt-5.3-codex": "GPT_5_3_CODEX",
    "gpt-5.4": "GPT_5_4",
    "gpt-5.4-pro": "GPT_5_4_PRO",
    "gpt-5.4-mini": "GPT_5_4_MINI",
    "gpt-5.4-nano": "GPT_5_4_NANO",
    "gpt-5.4-image-2": "GPT_5_4_IMAGE_2",
    "gpt-5.5": "GPT_5_5",
    "gpt-5.5-pro": "GPT_5_5_PRO",
    "gpt-4.1": "GPT_4_1",
    "gpt-4.1-mini": "GPT_4_1_MINI",
    "gpt-4.1-nano": "GPT_4_1_NANO",
    "gpt-4o": "GPT_4O",
    "gpt-4o-2024-11-20": "GPT_4O_2024_11_20",
    "gpt-4o-2024-08-06": "GPT_4O_2024_08_06",
    "gpt-4o-2024-05-13": "GPT_4O_2024_05_13",
    "gpt-4o-mini": "GPT_4O_MINI",
    "gpt-4o-mini-2024-07-18": "GPT_4O_MINI_2024_07_18",
    "gpt-audio": "GPT_AUDIO",
    "gpt-audio-mini": "GPT_AUDIO_MINI",
    "gpt-chat-latest": "GPT_CHAT_LATEST",
    "gpt-oss-120b": "GPT_OSS_120B",
    "gpt-oss-20b": "GPT_OSS_20B",
    "gpt-oss-safeguard-20b": "GPT_OSS_SAFEGUARD_20B",
    # Nvidia
    "nemotron-3-ultra-550b-a55b": "NEMOTRON_3_ULTRA_550B_A55B",
    "nemotron-3-ultra-550b-a55b:free": "NEMOTRON_3_ULTRA_550B_A55B_FREE",
    "nemotron-3-super-120b-a12b": "NEMOTRON_3_SUPER_120B_A12B",
    "nemotron-3-nano-30b-a3b": "NEMOTRON_3_NANO_30B_A3B",
    "nemotron-3-nano-omni-30b-a3b-reasoning:free": "NEMOTRON_3_NANO_OMNI_30B_A3B_REASONING_FREE",
    # Mistral
    "mistral-large-2512": "MISTRAL_LARGE_2512",
    "mistral-medium-3-5": "MISTRAL_MEDIUM_3_5",
    "mistral-small-24b-instruct-2501": "MISTRAL_SMALL_24B_INSTRUCT_2501",
    "mistral-small-2603": "MISTRAL_SMALL_2603",
    "mistral-small-3.1-24b-instruct": "MISTRAL_SMALL_3_1_24B_INSTRUCT",
    "mistral-small-3.2-24b-instruct": "MISTRAL_SMALL_3_2_24B_INSTRUCT",
    "mistral-nemo": "MISTRAL_NEMO",
    "ministral-3b-2512": "MINISTRAL_3B_2512",
    "ministral-8b-2512": "MINISTRAL_8B_2512",
    "ministral-14b-2512": "MINISTRAL_14B_2512",
    "codestral-2508": "CODESTRAL_2508",
    "voxtral-small-24b-2507": "VOXTRAL_SMALL_24B_2507",
    # Anthropic (2026-12)
    "claude-opus-5.6": "CLAUDE_OPUS_5_6",
    "claude-sonnet-5.6": "CLAUDE_SONNET_5_6",
    "claude-fable-5.2": "CLAUDE_FABLE_5_2",
    "claude-mythos-5.2": "CLAUDE_MYTHOS_5_2",
    "claude-mythos-5": "CLAUDE_MYTHOS_5",
    "claude-mythos-5.1": "CLAUDE_MYTHOS_5_1",
    "claude-haiku-5.5": "CLAUDE_HAIKU_5_5",
    "claude-sonnet-5.5": "CLAUDE_SONNET_5_5",
    "claude-opus-5.5": "CLAUDE_OPUS_5_5",
    "claude-fable-5.1": "CLAUDE_FABLE_5_1",
    "claude-opus-5": "CLAUDE_OPUS_5",
    "claude-sonnet-5": "CLAUDE_SONNET_5",
    # OpenAI (2026-12)
    "gpt-6.2-cyber": "GPT_6_2_CYBER",
    "gpt-6.3-astra": "GPT_6_3_ASTRA",
    "gpt-6.2-astra-pro": "GPT_6_2_ASTRA_PRO",
    "gpt-6.2-astra": "GPT_6_2_ASTRA",
    "gpt-6.2-sol-pro": "GPT_6_2_SOL_PRO",
    "gpt-6.2-sol": "GPT_6_2_SOL",
    "gpt-5.6-cyber": "GPT_5_6_CYBER",
    "gpt-6.1-terra-pro": "GPT_6_1_TERRA_PRO",
    "gpt-6.1-terra": "GPT_6_1_TERRA",
    "gpt-6.1-sol-pro": "GPT_6_1_SOL_PRO",
    "gpt-6.1-sol": "GPT_6_1_SOL",
    "gpt-6-luna-pro": "GPT_6_LUNA_PRO",
    "gpt-6-luna": "GPT_6_LUNA",
    "gpt-6-sol-pro": "GPT_6_SOL_PRO",
    "gpt-6-sol": "GPT_6_SOL",
    "gpt-6-astra": "GPT_6_ASTRA",
    "gpt-6-astra-pro": "GPT_6_ASTRA_PRO",
    "gpt-5.6-luna-pro": "GPT_5_6_LUNA_PRO",
    "gpt-5.6-luna": "GPT_5_6_LUNA",
    "gpt-5.6-terra-pro": "GPT_5_6_TERRA_PRO",
    "gpt-5.6-terra": "GPT_5_6_TERRA",
    "gpt-5.6-sol-pro": "GPT_5_6_SOL_PRO",
    "gpt-5.6-sol": "GPT_5_6_SOL",
    # Google (2026-12)
    "gemini-helium": "GEMINI_HELIUM",
    "gemini-4-neon": "GEMINI_4_NEON",
    "gemini-4-hydrogen": "GEMINI_4_HYDROGEN",
    "gemini-4-carbon": "GEMINI_4_CARBON",
    "gemini-4-argon": "GEMINI_4_ARGON",
    "gemini-3.8-flash": "GEMINI_3_8_FLASH",
    "gemini-3.7-flash": "GEMINI_3_7_FLASH",
    "gemini-3.6-flash": "GEMINI_3_6_FLASH",
    "gemini-3.5-flash-lite": "GEMINI_3_5_FLASH_LITE",
    "gemini-3.5-flash": "GEMINI_3_5_FLASH",
    "gemini-3.1-flash-lite": "GEMINI_3_1_FLASH_LITE",
    "gemini-embedding-2": "GEMINI_EMBEDDING_2",
    "gemini-embedding-2-preview": "GEMINI_EMBEDDING_2_PREVIEW",
    # Mistral (2026-12)
    "mistral-5-flash": "MISTRAL_5_FLASH",
    "mistral-5-nano": "MISTRAL_5_NANO",
    "pixtral-large-2502": "PIXTRAL_LARGE_2502",
    "mistral-large-4-0": "MISTRAL_LARGE_4_0",
    # Nvidia (2026-12)
    "nemotron-3.5-super-vl": "NEMOTRON_3_5_SUPER_VL",
    "nemotron-3.5-super-vl:free": "NEMOTRON_3_5_SUPER_VL_FREE",
    "nemotron-3.5-lightning": "NEMOTRON_3_5_LIGHTNING",
    "nemotron-3.5-lightning:free": "NEMOTRON_3_5_LIGHTNING_FREE",
    "switchyard": "SWITCHYARD",
    "nemotron-3.5-embed-1b": "NEMOTRON_3_5_EMBED_1B",
    "nemotron-3.5-embed-1b:free": "NEMOTRON_3_5_EMBED_1B_FREE",
    "nemotron-3.5-embed-8b:free": "NEMOTRON_3_5_EMBED_8B_FREE",
    # DeepSeek (2026-12)
    "deepseek-v4.1-flash-1214": "DEEPSEEK_V4_1_FLASH_1214",
    "deepseek-v4.1-flash-1017": "DEEPSEEK_V4_1_FLASH_1017",
    "deepseek-v4.1-flash": "DEEPSEEK_V4_1_FLASH",
    "deepseek-v4-flash-vision-exp": "DEEPSEEK_V4_FLASH_VISION_EXP",
    "deepseek-v4-pro-0813": "DEEPSEEK_V4_PRO_0813",
    "deepseek-v4-flash-0731": "DEEPSEEK_V4_FLASH_0731",
    "deepseek-v4-pro": "DEEPSEEK_V4_PRO",
    "deepseek-v4-flash": "DEEPSEEK_V4_FLASH",
    # xAI (2026-12)
    "grok-4.7": "GROK_4_7",
    "grok-4.6": "GROK_4_6",
    "grok-4.5": "GROK_4_5",
    "grok-4.3": "GROK_4_3",
    "grok-4.20-multi-agent": "GROK_4_20_MULTI_AGENT",
    "grok-4.20": "GROK_4_20",
    # Perplexity (2026-12)
    "pplx-embed-v2-context-0.6b": "PPLX_EMBED_V2_CONTEXT_0_6B",
    "pplx-embed-v2-context-9b": "PPLX_EMBED_V2_CONTEXT_9B",
    "pplx-embed-v1-4b": "PPLX_EMBED_V1_4B",
    "pplx-embed-v1-0.6b": "PPLX_EMBED_V1_0_6B",
    # Qwen (2026-12)
    "qwen4-max": "QWEN4_MAX",
    "qwen4-35b-a3b": "QWEN4_35B_A3B",
    "qwen3-embedding-4b": "QWEN3_EMBEDDING_4B",
    "qwen3-embedding-8b": "QWEN3_EMBEDDING_8B",
    "qwen3-embedding-0.6b": "QWEN3_EMBEDDING_0_6B",
}

# ---------------------------------------------------------------------------
# Template engine
# Placeholder syntax: {{variable_name}} where variable_name matches \w+
# Leaves {{ secret.X }} and similar Jinja2/YAML expressions untouched.
# ---------------------------------------------------------------------------

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def _render(template: str, variables: dict) -> str:
    def _replace(match: re.Match) -> str:
        key = match.group(1)
        return str(variables[key]) if key in variables else match.group(0)

    return _PLACEHOLDER.sub(_replace, template)


# ---------------------------------------------------------------------------
# Model file helpers
# ---------------------------------------------------------------------------


def _to_filename(model_id: str) -> str:
    short = model_id.split("/", 1)[1] if "/" in model_id else model_id
    name = re.sub(r"[^a-z0-9]", "_", short.lower())
    return re.sub(r"_+", "_", name).strip("_")


def _to_classname(model_id: str) -> str:
    short = model_id.split("/", 1)[1] if "/" in model_id else model_id
    return (
        "".join(p.capitalize() for p in re.split(r"[^a-zA-Z0-9]", short) if p) + "Model"
    )


def _is_embedding(model: dict) -> bool:
    arch = model.get("architecture") or {}
    return (
        "embed" in model.get("id", "").lower()
        or "embed" in arch.get("modality", "").lower()
    )


def _canonical_expr(model_id: str) -> str:
    short = model_id.split("/", 1)[1] if "/" in model_id else model_id
    member = CANONICAL_MAP.get(short)
    return f"CanonicalModelId.{member}" if member else f'"{short}"'


def _py_str(value: str | None) -> str:
    if value is None:
        return "None"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _model_vars(model: dict, owner: str) -> dict:
    mid = model["id"]
    embed = _is_embedding(model)
    lc_import = "OpenAIEmbeddings" if embed else "ChatOpenAI"
    model_type = "EmbeddingModel" if embed else "ChatModel"

    if embed:
        lc_model_expr = (
            "OpenAIEmbeddings(\n"
            "            model=MODEL_ID,\n"
            "            api_key=SecretStr(ABIModule.get_instance().configuration.openrouter_api_key),\n"
            "            base_url=OPENROUTER_BASE_URL,\n"
            "        )"
        )
        context_line = ""
    else:
        lc_model_expr = (
            "ChatOpenAI(\n"
            "            model=MODEL_ID,\n"
            "            temperature=0,\n"
            "            timeout=120,\n"
            "            max_retries=3,\n"
            "            api_key=SecretStr(ABIModule.get_instance().configuration.openrouter_api_key),\n"
            "            base_url=OPENROUTER_BASE_URL,\n"
            "        )"
        )
        context_line = f"\n        context_window={model.get('context_length')},"

    created_ts = model.get("created")
    return {
        "lc_import": lc_import,
        "model_type": model_type,
        "class_name": _to_classname(mid),
        "canonical": _canonical_expr(mid),
        "model_id": mid,
        "lc_model_expr": lc_model_expr,
        "context_line": context_line,
        "name": _py_str(model.get("name")),
        "owner": _py_str(owner),
        "description": _py_str(model.get("description")),
        "canonical_slug": _py_str(model.get("canonical_slug")),
        "hugging_face_id": _py_str(model.get("hugging_face_id")),
        "created_at": f"datetime.fromtimestamp({created_ts}, tz=UTC)"
        if created_ts
        else "None",
        "pricing": repr(model.get("pricing")),
        "architecture": repr(model.get("architecture")),
        "top_provider": repr(model.get("top_provider")),
        "per_request_limits": repr(model.get("per_request_limits")),
        "supported_parameters": repr(model.get("supported_parameters")),
        "default_parameters": repr(model.get("default_parameters")),
    }


# ---------------------------------------------------------------------------
# Module init helpers
# ---------------------------------------------------------------------------


def _module_vars(p: dict) -> dict:
    module_name = p["module_name"]
    return {
        "module_name": module_name,
        "MODULE_NAME": module_name.upper(),
        "name": p["name"],
        "description": p["description"],
        "logo_url": p["logo_url"],
        "tags_repr": repr(p["tags"]),
        "slug": p["slug"],
        "privacy_policy_url": p["privacy_policy_url"],
        "terms_of_service_url": p["terms_of_service_url"],
        "status_page_url_repr": repr(p["status_page_url"]),
        "headquarters": p["headquarters"],
        "datacenters_repr": repr(p["datacenters"]),
    }


# ---------------------------------------------------------------------------
# Generation functions
# ---------------------------------------------------------------------------


def generate_provider_modules(
    ai_dir: Path = _AI_DIR,
    templates_dir: Path = _TEMPLATES_DIR,
) -> int:
    """Render module_init.py.template for every provider and write
    ``ai/<module_name>/__init__.py``. Returns count of files written."""
    template_path = templates_dir / "module_init.py.template"
    template = template_path.read_text()
    written = 0
    for p in PROVIDERS:
        module_dir = ai_dir / p["module_name"]
        module_dir.mkdir(parents=True, exist_ok=True)
        content = _render(template, _module_vars(p))
        (module_dir / "__init__.py").write_text(content)
        print(f"[module] {p['module_name']}/__init__.py")
        written += 1
    return written


def generate_provider_models(
    storage_dir: Path = _STORAGE_DIR,
    models_dir: Path = _MODELS_DIR,
    templates_dir: Path = _TEMPLATES_DIR,
) -> int:
    """Render model.py.template for every model in every provider that has
    storage data. Returns count of model files written."""
    template_path = templates_dir / "model.py.template"
    template = template_path.read_text()
    written = 0
    for p in PROVIDERS:
        if not p.get("storage_key") or not p.get("models_subdir"):
            continue
        json_path = storage_dir / p["storage_key"] / "models.json"
        if not json_path.exists():
            print(f"[SKIP] {p['storage_key']}: {json_path} not found", file=sys.stderr)
            continue
        with open(json_path) as fh:
            models: list[dict] = json.load(fh)

        provider_dir = models_dir / p["models_subdir"]
        provider_dir.mkdir(parents=True, exist_ok=True)
        init = provider_dir / "__init__.py"
        if not init.exists():
            init.write_text(f'"""OpenRouter models — {p["storage_key"]} provider."""\n')

        for model in models:
            fname = _to_filename(model["id"]) + ".py"
            content = _render(template, _model_vars(model, p["storage_key"]))
            (provider_dir / fname).write_text(content)
            written += 1

        print(f"[models] {p['models_subdir']}: {len(models)} files")
    return written


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="GenerateProviderModels", description=__doc__)
    p.add_argument("--storage-dir", type=Path, default=_STORAGE_DIR)
    p.add_argument("--models-dir", type=Path, default=_MODELS_DIR)
    p.add_argument("--ai-dir", type=Path, default=_AI_DIR)
    p.add_argument("--only-modules", action="store_true")
    p.add_argument("--only-models", action="store_true")
    return p


if __name__ == "__main__":
    args = _parser().parse_args()
    total = 0
    if not args.only_models:
        total += generate_provider_modules(ai_dir=args.ai_dir)
    if not args.only_modules:
        total += generate_provider_models(
            storage_dir=args.storage_dir,
            models_dir=args.models_dir,
        )
    print(f"\nDone — {total} files written.")
