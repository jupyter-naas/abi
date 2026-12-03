"""A text query is embedded as its model expects a query: as the model registry declares
it (``query_template``), else, for a model it declares nothing for, by name (Qwen3-Embedding
models take a task instruction before it). ADR ``20261202_vector_collection_embedding_model``."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.vectors.query_instructions import (
    RETRIEVAL_TASK,
    query_text,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import QueryInstruction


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


# -- the model registry's declaration ---------------------------------------------------


def test_a_registry_model_with_a_template_formats_queries_with_it() -> None:
    declared = QueryInstruction(template="search_query: {text}")
    assert query_text(" IFRS 18 ", "acme-embed", declared) == "search_query: IFRS 18"


def test_a_registry_template_takes_its_task_else_the_retrieval_one() -> None:
    template = "Instruct: {task}\nQuery:{text}"
    assert (
        query_text("Ada", "acme-embed", QueryInstruction(template, task="Find the person"))
        == "Instruct: Find the person\nQuery:Ada"
    )
    assert (
        query_text("Ada", "acme-embed", QueryInstruction(template))
        == f"Instruct: {RETRIEVAL_TASK}\nQuery:Ada"
    )


def test_the_registry_s_template_wins_over_the_name_rule() -> None:
    declared = QueryInstruction(template="query: {text}")
    assert query_text("IFRS 18", "qwen3-embedding-0.6b", declared) == "query: IFRS 18"


def test_a_model_the_registry_declares_nothing_for_falls_back_to_its_name() -> None:
    assert query_text("IFRS 18", "Qwen/Qwen3-Embedding-8B", None) == (
        f"Instruct: {RETRIEVAL_TASK}\nQuery:IFRS 18"
    )
    assert query_text("IFRS 18", "acme-embed", None) == "IFRS 18"


def test_an_empty_query_stays_empty_whatever_the_template() -> None:
    assert query_text("  ", "acme-embed", QueryInstruction("query: {text}")) == ""
