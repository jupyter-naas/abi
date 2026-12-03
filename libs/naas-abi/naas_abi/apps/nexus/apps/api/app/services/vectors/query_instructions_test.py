"""A text query is embedded as its model expects a query: Qwen3-Embedding models take a
task instruction before it (ADR ``20261202_vector_collection_embedding_model``)."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.vectors.query_instructions import (
    RETRIEVAL_TASK,
    query_text,
)


@pytest.mark.parametrize(
    "model",
    ["qwen3-embedding-0.6b", "Qwen/Qwen3-Embedding-8B", "openrouter/qwen/qwen3-embedding-4b"],
)
def test_a_qwen3_embedding_query_takes_the_retrieval_instruction(model: str) -> None:
    assert query_text("IFRS 18", model) == f"Instruct: {RETRIEVAL_TASK}\nQuery:IFRS 18"


@pytest.mark.parametrize(
    "model", ["hash-v1", "text-embedding-3-small", "qwen2.5-7b", "nomic-embed-text"]
)
def test_another_model_embeds_the_text_as_it_is(model: str) -> None:
    assert query_text("IFRS 18", model) == "IFRS 18"


def test_the_query_is_trimmed_and_an_empty_one_stays_empty() -> None:
    assert query_text("  IFRS 18 \n", "qwen3-embedding-0.6b").endswith("Query:IFRS 18")
    assert query_text("   ", "qwen3-embedding-0.6b") == ""
