"""The read model in Nexus's tables (migration 0077): ``knowledge_graphs``,
``ontology_catalog``, ``graph_stats``, ``graph_terms``. PostgreSQL in production, SQLite
for ``abi dev``; the engine is a callable, read at each call (the app's ``AsyncEngine``
is created at startup, and a job brings its own)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import (
    GraphStatsReadModel,
    GraphTermReadModel,
    KnowledgeGraphReadModel,
    OntologyCatalogReadModel,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    CLASS,
    GRAPH_SORTS,
    ONTOLOGY_SORTS,
    CatalogPage,
    CatalogQuery,
    GraphRecord,
    GraphStats,
    GraphTerm,
    IGraphCatalogReadModel,
    IGraphStatsReadModel,
    IGraphTermIndex,
    OntologyRecord,
    ReadModelQueryError,
    StatsKind,
    TermQuery,
    fit,
    storable_terms,
)
from naas_abi_core.services.iam.action_types import PERMISSION_NAMESPACE
from sqlalchemy import and_, case, delete, func, insert, literal, or_, select

_G = KnowledgeGraphReadModel.__table__
_O = OntologyCatalogReadModel.__table__
_S = GraphStatsReadModel.__table__
_T = GraphTermReadModel.__table__
# "2026-12-23…": no regular expression reads the same in SQLite and PostgreSQL.
_DATED = and_(_T.c.label.like("____-__-__%"), func.substr(_T.c.label, 1, 1).in_(list("0123456789")))
_PERMISSION = _T.c.iri.startswith(PERMISSION_NAMESPACE, autoescape=True)

# Rows per INSERT: SQLite allows 32766 bound parameters, a term row binds 8.
_CHUNK = 500

EngineGetter = Callable[[], Any]


def _naive(value: datetime | None) -> datetime | None:
    """Stored as naive UTC."""
    if value is None:
        return None
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _aware(value: Any) -> datetime | None:
    """Read back as aware UTC; SQLite may hand back a string."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _upsert(conn: Any, table: Any, values: dict[str, Any], keys: list[str]) -> Any:
    """``INSERT ... ON CONFLICT (keys) DO UPDATE`` in the connection's dialect."""
    if conn.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    statement = dialect_insert(table).values(**values)
    return statement.on_conflict_do_update(
        index_elements=keys,
        set_={k: statement.excluded[k] for k in values if k not in keys},
    )


def _upsert_many(conn: Any, table: Any, rows: list[dict[str, Any]], keys: list[str]) -> Any:
    """``_upsert`` for several rows of the same columns."""
    if conn.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    statement = dialect_insert(table).values(rows)
    return statement.on_conflict_do_update(
        index_elements=keys,
        set_={k: statement.excluded[k] for k in rows[0] if k not in keys},
    )


def _chunks(rows: list[dict[str, Any]]) -> Iterable[list[dict[str, Any]]]:
    for start in range(0, len(rows), _CHUNK):
        yield rows[start : start + _CHUNK]


def _page(query: CatalogQuery, statement: Any, key: Any, search_columns: list[Any]) -> Any:
    if query.subjects is not None:
        statement = statement.where(key.in_(sorted(query.subjects)) if query.subjects else False)
    needle = query.search.strip().lower()
    if needle:
        statement = statement.where(
            or_(*(func.lower(column).like(_like(needle), escape="\\") for column in search_columns))
        )
    return statement


def _ordered(column: Any, descending: bool) -> Any:
    return column.desc() if descending else column.asc()


def _check_page(query: CatalogQuery) -> None:
    if query.offset < 0 or (query.limit is not None and query.limit < 0):
        raise ReadModelQueryError("A page starts at 0 and holds 0 rows or more.")


# ── Catalog ────────────────────────────────────────────────────────────────────────


def _graph_values(record: GraphRecord) -> dict[str, Any]:
    return {
        "iri": record.iri,
        "label": fit(record.label),
        "description": record.description,
        "role": record.role or "unknown",
        "owner_workspace_id": record.owner_workspace_id,
        "creator": record.creator,
        "created_at": _naive(record.created_at),
        "updated_at": _naive(record.updated_at),
        "projected_at": _naive(datetime.now(UTC)),
    }


def _graph(row: Any) -> GraphRecord:
    return GraphRecord(
        iri=row.iri,
        label=row.label,
        role=row.role or "unknown",
        description=row.description,
        owner_workspace_id=row.owner_workspace_id,
        creator=row.creator,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _ontology_values(record: OntologyRecord) -> dict[str, Any]:
    return {
        "path": record.path,
        "iri": record.iri,
        "name": fit(record.name),
        "label": fit(record.label) if record.label is not None else None,
        "description": record.description,
        "source": record.source,
        "module_name": record.module_name,
        "module_key": record.module_key,
        "file_path": record.file_path,
        "workspace_id": record.workspace_id,
        "creator": record.creator,
        "license": fit(record.license) if record.license is not None else None,
        "contributors": json.dumps(list(record.contributors)),
        "imports": json.dumps(list(record.imports)),
        "date": record.date,
        "created_at": _naive(record.created_at),
        "updated_at": _naive(record.updated_at),
        "projected_at": _naive(datetime.now(UTC)),
    }


def _ontology(row: Any) -> OntologyRecord:
    return OntologyRecord(
        path=row.path,
        name=row.name,
        module_name=row.module_name or "",
        source=row.source or "module",
        module_key=row.module_key or "",
        iri=row.iri,
        label=row.label,
        description=row.description,
        file_path=row.file_path,
        workspace_id=row.workspace_id,
        creator=row.creator,
        license=row.license,
        contributors=tuple(json.loads(row.contributors or "[]")),
        imports=tuple(json.loads(row.imports or "[]")),
        date=row.date,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


class SqlGraphCatalog(IGraphCatalogReadModel):
    def __init__(self, engine: EngineGetter) -> None:
        self._engine = engine

    async def upsert_graph(self, record: GraphRecord) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(_upsert(conn, _G, _graph_values(record), ["iri"]))

    async def delete_graph(self, iri: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_G).where(_G.c.iri == iri))

    async def get_graph(self, iri: str) -> GraphRecord | None:
        async with self._engine().connect() as conn:
            row = (await conn.execute(select(_G).where(_G.c.iri == iri))).first()
        return _graph(row) if row is not None else None

    async def list_graphs(self, query: CatalogQuery) -> CatalogPage:
        sort = query.sort or "label"
        if sort not in GRAPH_SORTS:
            raise ReadModelQueryError(f"Unknown sort {sort!r}: one of {', '.join(GRAPH_SORTS)}.")
        _check_page(query)
        column = _G.c[sort]
        key = column if sort in ("updated_at", "created_at") else func.lower(column)
        statement = _page(query, select(_G), _G.c.iri, [_G.c.label, _G.c.iri])
        counted = _page(
            query, select(func.count()).select_from(_G), _G.c.iri, [_G.c.label, _G.c.iri]
        )
        statement = statement.order_by(
            _ordered(key, query.descending),
            _ordered(func.lower(_G.c.label), query.descending),
            _ordered(_G.c.iri, query.descending),
        ).offset(query.offset)
        if query.limit is not None:
            statement = statement.limit(query.limit)
        async with self._engine().connect() as conn:
            rows = (await conn.execute(statement)).all()
            total = int((await conn.execute(counted)).scalar_one())
        return CatalogPage(items=[_graph(row) for row in rows], total=total)

    async def replace_graphs(self, records: Iterable[GraphRecord]) -> None:
        values = [_graph_values(record) for record in records]
        async with self._engine().begin() as conn:
            await conn.execute(delete(_G))
            for chunk in _chunks(values):
                await conn.execute(insert(_G), chunk)

    async def upsert_ontology(self, record: OntologyRecord) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(_upsert(conn, _O, _ontology_values(record), ["path"]))

    async def delete_ontology(self, path: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_O).where(_O.c.path == path))

    async def get_ontology(self, path: str) -> OntologyRecord | None:
        async with self._engine().connect() as conn:
            row = (await conn.execute(select(_O).where(_O.c.path == path))).first()
        return _ontology(row) if row is not None else None

    async def list_ontologies(self, query: CatalogQuery) -> CatalogPage:
        sort = query.sort or "module_name"
        if sort not in ONTOLOGY_SORTS:
            raise ReadModelQueryError(f"Unknown sort {sort!r}: one of {', '.join(ONTOLOGY_SORTS)}.")
        _check_page(query)
        column = _O.c[sort]
        key = column if sort == "updated_at" else func.lower(column)
        searched = [_O.c.name, _O.c.path]
        statement = _page(query, select(_O), _O.c.path, searched)
        counted = _page(query, select(func.count()).select_from(_O), _O.c.path, searched)
        statement = statement.order_by(
            _ordered(key, query.descending),
            _ordered(func.lower(_O.c.module_name), query.descending),
            _ordered(func.lower(_O.c.name), query.descending),
            _ordered(_O.c.path, query.descending),
        ).offset(query.offset)
        if query.limit is not None:
            statement = statement.limit(query.limit)
        async with self._engine().connect() as conn:
            rows = (await conn.execute(statement)).all()
            total = int((await conn.execute(counted)).scalar_one())
        return CatalogPage(items=[_ontology(row) for row in rows], total=total)

    async def replace_ontologies(self, records: Iterable[OntologyRecord]) -> None:
        values = [_ontology_values(record) for record in records]
        async with self._engine().begin() as conn:
            await conn.execute(delete(_O))
            for chunk in _chunks(values):
                await conn.execute(insert(_O), chunk)


# ── Stats ──────────────────────────────────────────────────────────────────────────


def _stats(row: Any) -> GraphStats:
    return GraphStats(
        subject=row.subject,
        kind=row.kind,
        computed_at=_aware(row.computed_at) or datetime.now(UTC),
        triples=row.triples,
        instances=row.instances,
        classes=row.classes,
        predicates=row.predicates,
        labeled=row.labeled,
        data=json.loads(row.data or "{}"),
    )


class SqlGraphStats(IGraphStatsReadModel):
    def __init__(self, engine: EngineGetter) -> None:
        self._engine = engine

    async def write(self, stats: GraphStats) -> None:
        values = {
            "subject": stats.subject,
            "kind": stats.kind,
            "triples": stats.triples,
            "instances": stats.instances,
            "classes": stats.classes,
            "predicates": stats.predicates,
            "labeled": stats.labeled,
            "data": json.dumps(stats.data, default=str),
            "computed_at": _naive(stats.computed_at),
        }
        async with self._engine().begin() as conn:
            await conn.execute(_upsert(conn, _S, values, ["subject"]))

    async def read(self, subjects: Iterable[str]) -> dict[str, GraphStats]:
        wanted = sorted(set(subjects))
        if not wanted:
            return {}
        found: dict[str, GraphStats] = {}
        async with self._engine().connect() as conn:
            for start in range(0, len(wanted), _CHUNK):
                rows = await conn.execute(
                    select(_S).where(_S.c.subject.in_(wanted[start : start + _CHUNK]))
                )
                found.update({row.subject: _stats(row) for row in rows})
        return found

    async def computed_at(self, subject: str) -> datetime | None:
        async with self._engine().connect() as conn:
            value = (
                await conn.execute(select(_S.c.computed_at).where(_S.c.subject == subject))
            ).scalar_one_or_none()
        return _aware(value)

    async def delete(self, subject: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_S).where(_S.c.subject == subject))

    async def subjects(self, kind: StatsKind) -> set[str]:
        async with self._engine().connect() as conn:
            rows = await conn.execute(select(_S.c.subject).where(_S.c.kind == kind))
            return {row.subject for row in rows}


# ── Terms ──────────────────────────────────────────────────────────────────────────


def _term(row: Any) -> GraphTerm:
    return GraphTerm(
        graph=row.graph,
        iri=row.iri,
        kind=row.kind,
        label=row.label,
        type=row.type or "",
        type_label=row.type_label or "",
        instances=int(row.instances or 0),
    )


class SqlGraphTermIndex(IGraphTermIndex):
    def __init__(self, engine: EngineGetter) -> None:
        self._engine = engine

    async def index(self, graph: str, terms: Iterable[GraphTerm]) -> None:
        values = [
            {
                "graph": graph,
                "iri": term.iri,
                "kind": term.kind,
                "label": term.label,
                "type": term.type,
                "type_label": term.type_label,
                "instances": term.instances,
                "search": f"{term.label}\n{term.iri}".lower(),
            }
            for term in storable_terms(terms)
        ]
        async with self._engine().begin() as conn:
            await conn.execute(delete(_T).where(_T.c.graph == graph))
            # An upsert, not an insert: two counts of one graph may overlap (a rebuild and
            # a write), each deleting before the other inserted.
            for chunk in _chunks(values):
                await conn.execute(_upsert_many(conn, _T, chunk, ["graph", "iri", "kind"]))

    async def remove(self, graph: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_T).where(_T.c.graph == graph))

    async def search(self, query: TermQuery) -> list[GraphTerm]:
        if not query.graphs or query.limit <= 0:
            return []
        statement = select(_T).where(_T.c.graph.in_(sorted(query.graphs)))
        needle = query.text.strip().lower()
        if needle:
            statement = statement.where(_T.c.search.like(_like(needle), escape="\\"))
        if query.kinds:
            statement = statement.where(_T.c.kind.in_(sorted(query.kinds)))
        if query.types:
            types = sorted(query.types)
            statement = statement.where(or_(_T.c.type.in_(types), _T.c.iri.in_(types)))
        statement = (
            statement.order_by(
                case((_T.c.kind == literal(CLASS), 0), else_=1),
                # The names that are dates (instants) after the others, then IAM's permissions.
                case((_PERMISSION, 2), (_DATED, 1), else_=0),
                func.lower(_T.c.label),
                _T.c.iri,
                _T.c.graph,
            )
            .limit(query.limit)
            .offset(query.offset)
        )
        async with self._engine().connect() as conn:
            rows = (await conn.execute(statement)).all()
        return [_term(row) for row in rows]

    async def graphs(self) -> set[str]:
        async with self._engine().connect() as conn:
            rows = await conn.execute(select(_T.c.graph).distinct())
            return {row.graph for row in rows}


__all__ = ["SqlGraphCatalog", "SqlGraphStats", "SqlGraphTermIndex"]
