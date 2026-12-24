"""The version history of a workspace's ontologies (#2200), over the ``OntologyVersions``
port: what ``OntologyService`` calls around each write, and the history's reads.

- **One save at a time per ontology.** ``writing`` holds the ontology's lock while a write
  reads the content, works out its change and saves it, so two saves in this process apply
  one after the other. Across processes the version number is the claim: the second save
  of number *n* is refused (``OntologyChangedError``) before it writes anything.
- **Saved against what was read.** A write that names the version it was made from
  (``base_version``) is refused when another version came since: nobody overwrites a change
  they have not seen.
- **First version.** Creating or importing records version 1, the whole content. An ontology
  that predates the history gets version 1 (``baseline``) at its first read or write: its
  content then, by its creator, at its last change.
- **A version holds what changed**; every ``CHECKPOINT_EVERY``-th the whole content. A save
  that finds the content's size not the one the history says (changed outside Nexus, a
  triple store restored from a snapshot) is a checkpoint too, so every version rebuilds to
  what was saved.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
    OntologyChangedError,
    OntologyVersionNotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    MAX_PAGE,
    RETIRED_HISTORY_DAYS,
    NewVersion,
    OntologyVersionData,
    VersionComparison,
    compare,
    is_checkpoint,
    rebuild,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyVersions
from naas_abi_core import logger
from naas_abi_core.engine.call_context import call_subject
from rdflib import Graph


def utc_now() -> datetime:
    """Now, naive UTC: how the history's dates are kept."""
    return datetime.now(UTC).replace(tzinfo=None)


def _utc(when: datetime) -> datetime:
    """A registry date (naive, the server's local time) as naive UTC."""
    if when.tzinfo is None:
        when = when.astimezone()
    return when.astimezone(UTC).replace(tzinfo=None)


def _first(entry: CreatedOntologyData, content: Graph, action: str, when: datetime) -> NewVersion:
    """Version 1 of ``entry``: its whole ``content``, by its creator."""
    return NewVersion(
        number=1,
        author_id=entry.creator,
        created_at=_utc(when),
        action=action,
        triples=len(content),
        removed=Graph(),
        added=content,
        checkpoint=True,
    )


def _author() -> str | None:
    try:
        return call_subject()
    except Exception:  # noqa: BLE001 - a call with no context records no author
        return None


class OntologyHistory:
    """The history of the ontologies whose content ``read`` gives (``OntologyGraphs.graph``)."""

    def __init__(self, versions: OntologyVersions, read: Callable[[str], Awaitable[Graph]]):
        self._versions = versions
        self._read = read
        self._locks: dict[str, asyncio.Lock] = {}

    # ── Around a write ─────────────────────────────────────────────────────────────────

    @asynccontextmanager
    async def writing(
        self, ontology: CreatedOntologyData, base_version: int | None = None
    ) -> AsyncIterator[None]:
        """Hold ``ontology`` for one save; ``OntologyChangedError`` when ``base_version`` is
        no longer its latest version."""
        async with self._lock(ontology.iri):
            head = await self._head(ontology)
            if base_version is not None and head.number != base_version:
                raise OntologyChangedError(
                    f"{ontology.label} changed since you opened it (version {head.number}, "
                    f"you had version {base_version}): reload it to see the change, then save again."
                )
            yield

    async def record(
        self,
        ontology: CreatedOntologyData,
        before: Graph,
        removed: Graph,
        added: Graph,
        *,
        action: str,
        subject: str | None = None,
        label: str = "",
        restored_from: int | None = None,
    ) -> OntologyVersionData:
        """Record the change of ``before`` (the content read) by ``removed`` and ``added``,
        which ``removed`` and ``added`` are exactly (nothing to remove that is not there,
        nothing to add that is). The caller writes the content next, and ``discard``s the
        version if that fails."""
        head = await self._head(ontology)
        number = head.number + 1
        triples = len(before) - len(removed) + len(added)
        drifted = head.triples != len(before)
        checkpoint = is_checkpoint(number) or drifted
        if drifted:
            logger.warning(
                f"Ontology {ontology.iri} changed outside Nexus since version {head.number}: "
                f"version {number} holds its whole content"
            )
        if checkpoint:
            after = Graph()
            after += before
            after -= removed
            after += added
            removed, added = Graph(), after
        return await self._versions.append(
            ontology.iri,
            ontology.workspace_id,
            NewVersion(
                number=number,
                author_id=_author(),
                created_at=utc_now(),
                action=action,
                triples=triples,
                removed=removed,
                added=added,
                checkpoint=checkpoint,
                subject=subject,
                subject_label=label,
                restored_from=restored_from,
            ),
        )

    async def discard(self, ontology: CreatedOntologyData, version: OntologyVersionData) -> None:
        await self._versions.discard(ontology.iri, version.id)

    async def first(self, entry: CreatedOntologyData, content: Graph, action: str) -> None:
        """Version 1 of an ontology just made (``created``) or imported (``imported``). A
        failure is logged: its first read or save records it then (``baseline``)."""
        try:
            await self._versions.append(
                entry.iri, entry.workspace_id, _first(entry, content, action, entry.created)
            )
        except Exception:  # noqa: BLE001 - the baseline records it later
            logger.exception(f"Version 1 of ontology {entry.iri} was not recorded")

    async def retire(self, ontology: CreatedOntologyData) -> None:
        """``ontology`` was deleted: its history is kept ``RETIRED_HISTORY_DAYS`` days, read
        by nobody, then purged (with every other one past that)."""
        now = utc_now()
        await self._versions.retire(ontology.iri, now)
        await self.purge(now)

    async def purge(self, now: datetime | None = None) -> int:
        """Delete the histories of ontologies deleted ``RETIRED_HISTORY_DAYS`` days ago."""
        limit = (now or utc_now()) - timedelta(days=RETIRED_HISTORY_DAYS)
        return await self._versions.purge(limit)

    async def _head(self, ontology: CreatedOntologyData) -> OntologyVersionData:
        """The latest version of ``ontology``; its first (``baseline``: its content now)
        when it has none yet."""
        head = await self._versions.head(ontology.iri)
        if head is not None:
            return head
        content = await self._read(ontology.iri)
        try:
            return await self._versions.append(
                ontology.iri,
                ontology.workspace_id,
                _first(ontology, content, "baseline", ontology.updated or ontology.created),
            )
        except OntologyChangedError:
            # Another process recorded it first.
            head = await self._versions.head(ontology.iri)
            if head is None:
                raise
            return head

    # ── Reads ─────────────────────────────────────────────────────────────────────────

    def _lock(self, iri: str) -> asyncio.Lock:
        return self._locks.get(iri) or self._locks.setdefault(iri, asyncio.Lock())

    async def head(self, ontology: CreatedOntologyData) -> OntologyVersionData:
        """Held like a save: a version still being written (and maybe taken back) is not read."""
        async with self._lock(ontology.iri):
            return await self._head(ontology)

    async def page(
        self, ontology: CreatedOntologyData, *, before: int | None = None, limit: int = 50
    ) -> tuple[list[OntologyVersionData], int]:
        """Versions newest first, below ``before``; and how many in all."""
        await self.head(ontology)
        limit = max(1, min(limit, MAX_PAGE))
        return await self._versions.page(ontology.iri, before=before, limit=limit)

    async def version(self, ontology: CreatedOntologyData, version_id: str) -> OntologyVersionData:
        found = await self._versions.get(ontology.iri, version_id)
        if found is None:
            raise OntologyVersionNotFoundError(f"{ontology.label} has no version {version_id}.")
        return found

    async def content(self, ontology: CreatedOntologyData, version: OntologyVersionData) -> Graph:
        """The content of ``version``, as it was saved."""
        return await asyncio.to_thread(
            rebuild, await self._versions.contents(ontology.iri, version.number)
        )

    async def previous(
        self, ontology: CreatedOntologyData, version: OntologyVersionData
    ) -> OntologyVersionData | None:
        found, _total = await self._versions.page(ontology.iri, before=version.number, limit=1)
        return found[0] if found else None

    async def compare(
        self, ontology: CreatedOntologyData, target_id: str, base_id: str | None = None
    ) -> VersionComparison:
        """What changed from ``base_id`` (default: the version before) to ``target_id``."""
        target = await self.version(ontology, target_id)
        base = (
            await self.version(ontology, base_id)
            if base_id
            else await self.previous(ontology, target)
        )
        before = await self.content(ontology, base) if base is not None else None
        after = await self.content(ontology, target)
        return await asyncio.to_thread(compare, before, after, base, target)


__all__ = ["OntologyHistory", "utc_now"]
