"""How a model expects a search query: the text a query is embedded as.

Some embedding models are trained with an instruction before each query, and none before
the documents. Qwen3-Embedding is one: a query reads ``Instruct: <task>\\nQuery:<text>``.
Without it, a query is embedded as a document would be, and a short query lands near the
short documents instead of near the passages that answer it. Only the query changes: the
stored vectors stay as they are (ADR ``20261202_vector_collection_embedding_model``).

A model is recognised by its name, whatever its provider prefix
(``qwen3-embedding-0.6b``, ``Qwen/Qwen3-Embedding-8B``, ``openrouter/qwen/...``).
"""

from __future__ import annotations

import re

# One task for every collection: retrieval, as the model card's default, without "web".
RETRIEVAL_TASK = "Given a search query, retrieve relevant passages that answer the query"

# (name pattern, template of the query); the first that matches.
QUERY_TEMPLATES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"qwen3-embedding", re.IGNORECASE), "Instruct: {task}\nQuery:{text}"),
)


def query_text(text: str, model_name: str) -> str:
    """``text`` as ``model_name`` expects a search query; the text itself for other models."""
    text = text.strip()
    if not text:
        return text
    for pattern, template in QUERY_TEMPLATES:
        if pattern.search(model_name):
            return template.format(task=RETRIEVAL_TASK, text=text)
    return text


__all__ = ["QUERY_TEMPLATES", "RETRIEVAL_TASK", "query_text"]
