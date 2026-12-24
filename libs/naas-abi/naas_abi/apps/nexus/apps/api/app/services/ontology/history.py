"""The version history of a workspace's ontologies (#2200), over the ``OntologyVersions``
port: what ``OntologyService`` calls around each write, and the history's reads.

- **One save at a time per ontology, across API processes.** ``writing`` holds the
  ontology's slot of the coordination (``coordination.slots``: the engine's key-value store,
  Redis in production; one process's memory before the lifespan starts it) while a write
  reads the content, works out its change and saves it, so two saves apply one after the
  other whichever process takes them. The slot is renewed while it is held and lapses on its
  own when a process dies. The version number is a claim too: a second save of number *n*
  is refused (``OntologyChangedError``) before it writes anything.
- **The version a save leaves.** ``saved_version`` is the version this call's last save of
  an ontology made (or found, when nothing changed): what the caller names next, never a
  version someone else saved after it.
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
- **Who is told.** Each version saved is announced (``announce``) to the ontology's
  workspace, so the pages open on it show it without asking again.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import utc_now
from naas_abi.apps.nexus.apps.api.app.services.coordination import runtime as coordination
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import Lease, SlotsPort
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

# How long a save's slot is held without renewal, and renewed every third of it.
HOLD_SECONDS = 60
# How long a save waits for another one's slot before it is refused, and how often it asks.
WAIT_SECONDS = 30.0
_POLL_SECONDS = 0.05

# The version this call's last save of an ontology left it at: (IRI, number).
_SAVED: ContextVar[tuple[str, int] | None] = ContextVar("ontology_saved_version", default=None)

Announce = Callable[[CreatedOntologyData, OntologyVersionData], Awaitable[None]]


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

    def __init__(
        self,
        versions: OntologyVersions,
        read: Callable[[str], Awaitable[Graph]],
        *,
        announce: Announce | None = None,
        slots: Callable[[], SlotsPort] = coordination.slots,
    ):
        self._versions = versions
        self._read = read
        self._announce = announce
        # Read at each save: the lifespan moves the coordination onto the shared store.
        self._slots = slots

    # ── Around a write ─────────────────────────────────────────────────────────────────

    @asynccontextmanager
    async def writing(
        self, ontology: CreatedOntologyData, base_version: int | None = None
    ) -> AsyncIterator[None]:
        """Hold ``ontology`` for one save; ``OntologyChangedError`` when ``base_version`` is
        no longer its latest version, or another save holds it past ``WAIT_SECONDS``."""
        async with self._held(ontology):
            head = await self._head(ontology)
            if base_version is not None and head.number != base_version:
                raise OntologyChangedError(
                    f"{ontology.label} changed since you opened it (version {head.number}, "
                    f"you had version {base_version}): reload it to see the change, then save again."
                )
            _SAVED.set((ontology.iri, head.number))
            yield

    @asynccontextmanager
    async def _held(self, ontology: CreatedOntologyData) -> AsyncIterator[None]:
        """The ontology's slot of the coordination, renewed until the block ends."""
        slots = self._slots()
        pool = f"ontology.save/{sha256(ontology.iri.encode('utf-8')).hexdigest()}"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WAIT_SECONDS
        lease: Lease | None = None
        while lease is None:
            try:
                lease = await asyncio.to_thread(slots.acquire, pool, 1, HOLD_SECONDS)
            except Exception as exc:  # noqa: BLE001 - the version number still guards
                # The store unreachable: saved unheld, as before the coordination; a second
                # save of the same number is still refused (409).
                logger.warning(f"Ontology {ontology.iri}: saved without its slot: {exc!r}")
                break
            if lease is None:
                if loop.time() >= deadline:
                    raise OntologyChangedError(
                        f"{ontology.label} is being saved by someone else: try again in a moment."
                    )
                await asyncio.sleep(_POLL_SECONDS)
        if lease is None:
            yield
            return
        renewing = asyncio.create_task(self._renew(slots, lease))
        try:
            yield
        finally:
            renewing.cancel()
            with suppress(asyncio.CancelledError):
                await renewing
            try:
                await asyncio.to_thread(slots.release, lease)
            except Exception as exc:  # noqa: BLE001 - the slot lapses on its own
                logger.warning(
                    f"Ontology {ontology.iri}: its save slot was not given back: {exc!r}"
                )

    @staticmethod
    async def _renew(slots: SlotsPort, lease: Lease) -> None:
        while True:
            await asyncio.sleep(HOLD_SECONDS / 3)
            try:
                await asyncio.to_thread(slots.renew, lease, HOLD_SECONDS)
            except Exception as exc:  # noqa: BLE001 - the next renewal tries again
                logger.warning(f"Ontology save slot {lease.pool} not renewed: {exc!r}")

    @staticmethod
    def saved_version(ontology: CreatedOntologyData) -> int | None:
        """The version this call's last save of ``ontology`` left it at (None: none yet)."""
        saved = _SAVED.get()
        return saved[1] if saved is not None and saved[0] == ontology.iri else None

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
        version = await self._versions.append(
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
        _SAVED.set((ontology.iri, version.number))
        return version

    async def discard(self, ontology: CreatedOntologyData, version: OntologyVersionData) -> None:
        await self._versions.discard(ontology.iri, version.id)
        _SAVED.set((ontology.iri, version.number - 1))

    async def saved(self, ontology: CreatedOntologyData, version: OntologyVersionData) -> None:
        """``version`` is written: whoever reads the ontology is told, by whom (its listed
        row names its author); a failure is logged."""
        if self._announce is None:
            return
        try:
            listed = await self._versions.numbered(ontology.iri, version.number)
            await self._announce(ontology, listed or version)
        except Exception as exc:  # noqa: BLE001 - telling never undoes a save
            logger.warning(f"Version {version.number} of {ontology.iri} was not announced: {exc!r}")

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

    async def latest(self, iris: list[str]) -> dict[str, int]:
        """The latest version number of each of ``iris`` that has a history."""
        return await self._versions.latest(iris) if iris else {}

    async def head(self, ontology: CreatedOntologyData) -> OntologyVersionData:
        """Not held: a save's version may show a moment before its content is written (and
        rarely be taken back, when the write fails). A save from it is then refused (409),
        never lost."""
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
        return await self._versions.numbered(ontology.iri, version.number - 1)

    async def compare(
        self, ontology: CreatedOntologyData, target_id: str, base_id: str | None = None
    ) -> VersionComparison:
        """What changed from ``base_id`` (default: the version before) to ``target_id``. A
        base rebuilt from the same checkpoint as the target is read with it, once."""
        target = await self.version(ontology, target_id)
        base = (
            await self.version(ontology, base_id)
            if base_id
            else await self.previous(ontology, target)
        )
        rows = await self._versions.contents(ontology.iri, target.number)
        shared = base is not None and bool(rows) and rows[0].number <= base.number < target.number
        older = (
            await self._versions.contents(ontology.iri, base.number)
            if base is not None and not shared
            else None
        )

        def compared() -> VersionComparison:
            if base is None:
                before = None
            elif shared:
                before = rebuild([row for row in rows if row.number <= base.number])
            else:
                before = rebuild(older or [])
            return compare(before, rebuild(rows), base, target)

        return await asyncio.to_thread(compared)


__all__ = ["Announce", "OntologyHistory", "utc_now"]
