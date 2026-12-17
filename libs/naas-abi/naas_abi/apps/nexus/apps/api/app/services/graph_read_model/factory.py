"""Wires the graph read model: its store chosen in config (``graph_read_model``: ``sql``,
Nexus's tables, by default; ``memory`` for local development and tests), its sources
given at startup (``registry_bootstrap``).

``get_graph_read_model()`` is the API process's service, on the app's database engine.
A job brings its own engine (``build_graph_read_model(..., engine=...)``): a loop's
connections are not another's."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    IGraphCatalogReadModel,
    IGraphStatsReadModel,
    IGraphTermIndex,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.service import (
    GraphReadModelService,
)

ADAPTERS = ("sql", "memory")

_service: GraphReadModelService | None = None


def read_model_adapters(
    kind: str, engine: Callable[[], Any] | None = None
) -> tuple[IGraphCatalogReadModel, IGraphStatsReadModel, IGraphTermIndex]:
    """The three stores of ``kind`` (``sql`` on ``engine``, the app's by default)."""
    if kind == "memory":
        from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.secondary.memory import (  # noqa: E501
            InMemoryGraphCatalog,
            InMemoryGraphStats,
            InMemoryGraphTermIndex,
        )

        return InMemoryGraphCatalog(), InMemoryGraphStats(), InMemoryGraphTermIndex()
    if kind == "sql":
        from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.secondary.sql import (  # noqa: E501
            SqlGraphCatalog,
            SqlGraphStats,
            SqlGraphTermIndex,
        )

        if engine is None:
            from naas_abi.apps.nexus.apps.api.app.core import database

            # Read when called: the engine of the database in use, not the one at import.
            def engine() -> Any:
                return database.async_engine

        return SqlGraphCatalog(engine), SqlGraphStats(engine), SqlGraphTermIndex(engine)
    raise ValueError(f"graph_read_model: {kind!r} is not one of {', '.join(ADAPTERS)}")


def configured_kind() -> str:
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    return getattr(settings, "graph_read_model", "sql") or "sql"


def build_graph_read_model(
    kind: str | None = None, engine: Callable[[], Any] | None = None
) -> GraphReadModelService:
    catalog, stats, terms = read_model_adapters(kind or configured_kind(), engine)
    return GraphReadModelService(catalog, stats, terms)


def get_graph_read_model() -> GraphReadModelService:
    """The API process's read model, built on first use."""
    global _service
    if _service is None:
        _service = build_graph_read_model()
    return _service


def set_graph_read_model(service: GraphReadModelService | None) -> None:
    """Use ``service`` as the process's read model (tests, startup)."""
    global _service
    _service = service


__all__ = [
    "ADAPTERS",
    "build_graph_read_model",
    "configured_kind",
    "get_graph_read_model",
    "read_model_adapters",
    "set_graph_read_model",
]
