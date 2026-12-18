"""An embedding model declares how it expects a search query (``query_template``)."""

from __future__ import annotations

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from naas_abi_core.models.Model import DEFAULT_QUERY_TASK, EmbeddingModel

QWEN3_TEMPLATE = "Instruct: {task}\nQuery:{text}"


def _model(**kwargs) -> EmbeddingModel:
    return EmbeddingModel(
        model_id="acme-embed",
        provider="acme",
        model=DeterministicFakeEmbedding(size=4),
        **kwargs,
    )


def test_a_model_without_a_template_takes_the_query_as_it_is() -> None:
    model = _model()
    assert model.query_template is None
    assert model.query_task is None
    assert model.query_text("IFRS 18") == "IFRS 18"


def test_a_template_formats_the_query_with_the_default_retrieval_task() -> None:
    model = _model(query_template=QWEN3_TEMPLATE)
    assert (
        model.query_text("IFRS 18") == f"Instruct: {DEFAULT_QUERY_TASK}\nQuery:IFRS 18"
    )
    assert DEFAULT_QUERY_TASK == (
        "Given a search query, retrieve relevant passages that answer the query"
    )


def test_the_model_s_task_and_then_the_caller_s_replace_the_default() -> None:
    model = _model(query_template=QWEN3_TEMPLATE, query_task="Find the person")
    assert model.query_text("Ada") == "Instruct: Find the person\nQuery:Ada"
    assert (
        model.query_text("Ada", task="Find the skill")
        == "Instruct: Find the skill\nQuery:Ada"
    )


def test_a_template_may_leave_the_task_out_and_braces_in_the_query_stay() -> None:
    model = _model(query_template="search_query: {text}")
    assert model.query_text("a {b} c") == "search_query: a {b} c"


@pytest.mark.parametrize(
    "template", ["Instruct: {task}", "Query: {query}", "Query: {text", "{0} {text}"]
)
def test_a_template_without_text_or_with_another_field_is_refused(
    template: str,
) -> None:
    with pytest.raises(ValueError):
        _model(query_template=template)
