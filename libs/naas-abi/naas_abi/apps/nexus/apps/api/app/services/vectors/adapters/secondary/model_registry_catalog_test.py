"""How the model registry says a model expects a search query (``query_instruction_of``),
read by Vectors' semantic search next to its ``Embedder``."""

from __future__ import annotations

from langchain_core.embeddings import DeterministicFakeEmbedding
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.model_registry_catalog import (  # noqa: E501
    query_instruction_from_registry,
    query_instruction_of,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import QueryInstruction
from naas_abi_core.models.Model import EmbeddingModel
from naas_abi_core.services.model_registry.ModelRegistryService import ModelRegistryService

TEMPLATE = "Instruct: {task}\nQuery:{text}"


def _embedding(model_id: str, provider: str = "local", **kwargs) -> EmbeddingModel:
    return EmbeddingModel(
        model_id=model_id,
        provider=provider,
        model=DeterministicFakeEmbedding(size=3),
        dimensions=3,
        **kwargs,
    )


def _registry() -> ModelRegistryService:
    registry = ModelRegistryService()
    registry.register("acme-embed-instructed", _embedding("acme-a", query_template=TEMPLATE))
    registry.register(
        "acme-embed-tasked",
        _embedding("acme-t", query_template=TEMPLATE, query_task="Find the person"),
    )
    registry.register("acme-embed-plain", _embedding("acme-p"))
    # Registered without a template: the registry declares nothing, the name rule applies.
    registry.register("qwen3-embedding-0.6b", _embedding("qwen3-embedding-0.6b"))
    return registry


def test_a_registry_model_with_a_template_declares_it() -> None:
    registry = _registry()
    assert query_instruction_of(registry, "acme-embed-instructed") == QueryInstruction(TEMPLATE)
    assert query_instruction_of(registry, "acme-embed-tasked") == QueryInstruction(
        TEMPLATE, task="Find the person"
    )


def test_a_model_without_a_template_or_not_registered_declares_nothing() -> None:
    registry = _registry()
    assert query_instruction_of(registry, "acme-embed-plain") is None
    assert query_instruction_of(registry, "qwen3-embedding-0.6b") is None
    assert query_instruction_of(registry, "Qwen/Qwen3-Embedding-8B") is None


def test_a_variant_of_the_model_that_declares_a_template_is_found() -> None:
    registry = ModelRegistryService()
    registry.register("acme-embed", _embedding("acme-embed-v1", "acme"))
    registry.register("acme-embed", _embedding("acme-embed-v2", "demo", query_template=TEMPLATE))
    assert query_instruction_of(registry, "acme-embed") == QueryInstruction(TEMPLATE)


def test_without_an_engine_the_registry_declares_nothing() -> None:
    assert query_instruction_from_registry("acme-embed-instructed") is None
