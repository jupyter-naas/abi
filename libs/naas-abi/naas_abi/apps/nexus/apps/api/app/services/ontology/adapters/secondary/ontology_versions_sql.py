"""The version history of a workspace's ontologies in Nexus's database (#2200, migration
0089): ``ontology_histories`` (one live per IRI) and ``ontology_versions``.

A version's triples are gzip N-Triples, blank nodes written as ``_BNODE`` IRIs so that a
blank node keeps its label from one version to the next (an N-Triples parser gives each
``_:label`` a fresh node). Nexus's database is what the platform's backup dumps, so the
history is restored with it.
"""

from __future__ import annotations

import gzip
import uuid
from collections.abc import Callable
from datetime import datetime
from hashlib import sha256
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import (
    OntologyHistoryModel,
    OntologyVersionModel,
    UserModel,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyChangedError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    NewVersion,
    OntologyVersionData,
    VersionContent,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyVersions
from rdflib import BNode, Graph, URIRef
from rdflib.term import Node
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

_H = OntologyHistoryModel.__table__
_V = OntologyVersionModel.__table__
_U = UserModel.__table__
# A blank node in a stored version, by its label (never written to the triple store).
_BNODE = "urn:x-nexus-ontology-version:bnode:"
# The columns a listing reads: never the content.
_LISTED = [c for c in _V.c if c.name not in ("removed", "added")]


def _key(iri: str) -> str:
    return sha256(iri.encode("utf-8")).hexdigest()


def _naive(value: Any) -> datetime:
    """Rows are naive UTC; SQLite may hand them back as strings."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=None) if value.tzinfo else value


def _out(node: Node) -> Node:
    return URIRef(_BNODE + str(node)) if isinstance(node, BNode) else node


def _in(node: Node) -> Node:
    if isinstance(node, URIRef) and str(node).startswith(_BNODE):
        return BNode(str(node)[len(_BNODE) :])
    return node


def encode(graph: Graph) -> bytes:
    """``graph`` as stored: gzip N-Triples, blank nodes by label."""
    out = Graph()
    for s, p, o in graph:
        out.add((_out(s), p, _out(o)))
    text = out.serialize(format="nt") if len(out) else ""
    return gzip.compress(text.encode("utf-8"))


def decode(data: bytes | None) -> Graph:
    graph = Graph()
    if not data:
        return graph
    text = gzip.decompress(data).decode("utf-8")
    if not text.strip():
        return graph
    parsed = Graph().parse(data=text, format="nt")
    for s, p, o in parsed:
        graph.add((_in(s), p, _in(o)))
    return graph


def _version(row: Any) -> OntologyVersionData:
    return OntologyVersionData(
        id=row.id,
        number=row.number,
        author_id=row.author_id,
        created_at=_naive(row.created_at),
        action=row.action,
        subject=row.subject,
        subject_label=row.subject_label or "",
        restored_from=row.restored_from,
        triples=row.triples,
        removed_count=row.removed_count,
        added_count=row.added_count,
        checkpoint=bool(row.checkpoint),
        author_name=getattr(row, "author_name", None) or "",
    )


class SqlOntologyVersions(OntologyVersions):
    def __init__(self, engine: Callable[[], Any]) -> None:
        # A callable: the app's AsyncEngine is created at startup.
        self._engine = engine

    @staticmethod
    def _live(iri: str):
        return select(_H.c.id).where(_H.c.iri_key == _key(iri), _H.c.deleted_at.is_(None))

    def _listing(self, iri: str):
        author_name = func.coalesce(_U.c.name, _U.c.email).label("author_name")
        return (
            select(*_LISTED, author_name)
            .select_from(_V.outerjoin(_U, _U.c.id == _V.c.author_id))
            .where(_V.c.history_id == self._live(iri).scalar_subquery())
        )

    async def head(self, iri: str) -> OntologyVersionData | None:
        query = self._listing(iri).order_by(_V.c.number.desc()).limit(1)
        async with self._engine().connect() as conn:
            row = (await conn.execute(query)).first()
        return _version(row) if row is not None else None

    async def page(
        self, iri: str, *, before: int | None = None, limit: int = 50
    ) -> tuple[list[OntologyVersionData], int]:
        query = self._listing(iri)
        if before is not None:
            query = query.where(_V.c.number < before)
        query = query.order_by(_V.c.number.desc()).limit(limit)
        total = (
            select(func.count())
            .select_from(_V)
            .where(_V.c.history_id == self._live(iri).scalar_subquery())
        )
        async with self._engine().connect() as conn:
            rows = (await conn.execute(query)).all()
            count = (await conn.execute(total)).scalar() or 0
        return [_version(row) for row in rows], int(count)

    async def get(self, iri: str, version_id: str) -> OntologyVersionData | None:
        query = self._listing(iri).where(_V.c.id == version_id)
        async with self._engine().connect() as conn:
            row = (await conn.execute(query)).first()
        return _version(row) if row is not None else None

    async def contents(self, iri: str, number: int) -> list[VersionContent]:
        history = self._live(iri).scalar_subquery()
        start = (
            select(func.max(_V.c.number))
            .where(_V.c.history_id == history, _V.c.checkpoint.is_(True), _V.c.number <= number)
            .scalar_subquery()
        )
        query = (
            select(_V.c.number, _V.c.checkpoint, _V.c.removed, _V.c.added)
            .where(_V.c.history_id == history, _V.c.number >= start, _V.c.number <= number)
            .order_by(_V.c.number)
        )
        async with self._engine().connect() as conn:
            rows = (await conn.execute(query)).all()
        return [
            VersionContent(row.number, bool(row.checkpoint), decode(row.removed), decode(row.added))
            for row in rows
        ]

    async def append(self, iri: str, workspace_id: str, version: NewVersion) -> OntologyVersionData:
        values = {
            "id": str(uuid.uuid4()),
            "number": version.number,
            "author_id": version.author_id,
            "created_at": version.created_at,
            "action": version.action,
            "subject": version.subject,
            "subject_label": (version.subject_label or "")[:500],
            "restored_from": version.restored_from,
            "triples": version.triples,
            "removed_count": 0 if version.checkpoint else len(version.removed),
            "added_count": len(version.added),
            "checkpoint": version.checkpoint,
            "removed": None if version.checkpoint else encode(version.removed),
            "added": encode(version.added),
        }
        try:
            async with self._engine().begin() as conn:
                history = (await conn.execute(self._live(iri))).scalar()
                if history is None:
                    if version.number != 1:
                        raise OntologyChangedError(f"{iri} has no history to add to.")
                    history = str(uuid.uuid4())
                    await conn.execute(
                        insert(_H).values(
                            id=history,
                            ontology_iri=iri,
                            iri_key=_key(iri),
                            workspace_id=workspace_id,
                            created_at=version.created_at,
                        )
                    )
                await conn.execute(insert(_V).values(history_id=history, **values))
        except IntegrityError as exc:
            raise OntologyChangedError(
                f"Version {version.number} of {iri} was saved by someone else first."
            ) from exc
        return OntologyVersionData(
            id=values["id"],
            number=version.number,
            author_id=version.author_id,
            created_at=version.created_at,
            action=version.action,
            subject=version.subject,
            subject_label=values["subject_label"],
            restored_from=version.restored_from,
            triples=version.triples,
            removed_count=values["removed_count"],
            added_count=values["added_count"],
            checkpoint=version.checkpoint,
        )

    async def discard(self, iri: str, version_id: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(
                delete(_V).where(
                    _V.c.id == version_id, _V.c.history_id == self._live(iri).scalar_subquery()
                )
            )
            # A history whose first version is taken back is no history.
            await conn.execute(
                delete(_H).where(
                    _H.c.iri_key == _key(iri),
                    _H.c.deleted_at.is_(None),
                    ~select(_V.c.id).where(_V.c.history_id == _H.c.id).exists(),
                )
            )

    async def retire(self, iri: str, when: datetime) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(
                update(_H)
                .where(_H.c.iri_key == _key(iri), _H.c.deleted_at.is_(None))
                .values(deleted_at=when)
            )

    async def purge(self, before: datetime) -> int:
        expired = select(_H.c.id).where(_H.c.deleted_at.is_not(None), _H.c.deleted_at < before)
        async with self._engine().begin() as conn:
            ids = list((await conn.execute(expired)).scalars())
            if not ids:
                return 0
            # Not left to the foreign key: SQLite does not cascade unless told to.
            await conn.execute(delete(_V).where(_V.c.history_id.in_(ids)))
            await conn.execute(delete(_H).where(_H.c.id.in_(ids)))
        return len(ids)


__all__ = ["SqlOntologyVersions", "decode", "encode"]
