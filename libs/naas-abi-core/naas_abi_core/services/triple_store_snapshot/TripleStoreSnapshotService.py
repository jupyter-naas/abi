"""Snapshots of the triple store to object storage, and their restore.

The domain over three ports: the triple store (``export``, ``insert``,
``clear_graph``, ``create_graph``, ``list_graphs``), object storage (the files
and the manifest) and a codec. It never sees an adapter, so it works the same
over every triple store and every object storage.

A snapshot is ``<prefix>/<id>/`` (``id`` the UTC time, ``20261202T020000Z``):
one file per named graph, system graphs included (a person's own graph is not,
``triple_store.iam_catalog.is_user_graph``), then ``manifest.json``. The
manifest is written first as ``running``, last as ``complete`` (or ``failed``
with the error), so a run that stops halfway leaves a snapshot that is never
restored and that retention removes.

Everything streams: a graph is read from ``export`` and encoded into a spooled
temporary file (memory up to ``spool_bytes``, disk beyond), uploaded with
``put_object_stream``; a restore reads the file with ``get_object_stream`` and
inserts in batches of ``batch_size`` triples. Triples with blank nodes are the
exception: a store gives fresh blank nodes to each insert, so the triples that
share a blank node go in the same insert. They are kept aside while a graph
loads, grouped by the blank nodes they share, and inserted last, whole groups
per batch.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from typing import BinaryIO

from naas_abi_core import logger
from naas_abi_core.services.object_storage.ObjectStoragePort import (
    Exceptions as ObjectStorageExceptions,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import (
    IObjectStorageDomain,
)
from naas_abi_core.services.triple_store.iam_catalog import is_user_graph
from naas_abi_core.services.triple_store.TripleStorePorts import (
    Exceptions as TripleStoreExceptions,
)
from naas_abi_core.services.triple_store.TripleStorePorts import ITripleStoreService
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotPorts import (
    COMPLETE,
    FAILED,
    INCOMPLETE,
    RUNNING,
    Exceptions,
    GraphRestore,
    ISnapshotCodec,
    RestoreResult,
    SnapshotGraph,
    SnapshotManifest,
    SnapshotSummary,
    Triple,
)
from rdflib import BNode, Graph, URIRef

DEFAULT_PREFIX = "triple_store/snapshots"
DEFAULT_BATCH_SIZE = 10_000
DEFAULT_SPOOL_BYTES = 8 * 1024 * 1024
MANIFEST = "manifest.json"
_ID = re.compile(r"\d{8}T\d{6}Z(?:-\d{1,3})?")
_SLUG = re.compile(r"[^A-Za-z0-9_-]+")
_READ_CHUNK = 1024 * 1024
_ERROR_CHARS = 500

Progress = Callable[[str], None]
CancelCheck = Callable[[], bool]


def graph_file_name(iri: str, extension: str) -> str:
    """A graph's file: a readable slug of its IRI's end, then a hash of the whole
    IRI (two IRIs never share a file; any length fits a key)."""
    tail = iri.rstrip("/#").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    slug = _SLUG.sub("-", tail).strip("-")[:60] or "graph"
    digest = hashlib.sha256(iri.encode("utf-8")).hexdigest()[:16]
    return f"{slug}-{digest}{extension}"


class _Digest:
    """A writable stream that hashes and counts what it passes on."""

    def __init__(self, target: BinaryIO) -> None:
        self.target = target
        self.sha256 = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self.sha256.update(data)
        self.size += len(data)
        return self.target.write(data)

    def flush(self) -> None:
        self.target.flush()

    def writable(self) -> bool:
        return True


class _BlankNodeGroups:
    """Triples with blank nodes, grouped so that two triples sharing a blank node
    are in one group (union-find over the blank nodes)."""

    def __init__(self) -> None:
        self.parent: dict[BNode, BNode] = {}
        self.triples: list[tuple[BNode, Triple]] = []

    def __len__(self) -> int:
        return len(self.triples)

    def _find(self, node: BNode) -> BNode:
        root = self.parent.setdefault(node, node)
        while root != self.parent[root]:
            root = self.parent[root]
        while node != root:
            self.parent[node], node = root, self.parent[node]
        return root

    def add(self, triple: Triple) -> None:
        nodes = [term for term in triple if isinstance(term, BNode)]
        first = self._find(nodes[0])
        for other in nodes[1:]:
            root = self._find(other)
            if root != first:
                self.parent[root] = first
        self.triples.append((nodes[0], triple))

    def batches(self, size: int) -> Iterator[list[Triple]]:
        """Whole groups per batch, up to ``size`` triples (a larger group alone)."""
        groups: dict[BNode, list[Triple]] = {}
        for node, triple in self.triples:
            groups.setdefault(self._find(node), []).append(triple)
        batch: list[Triple] = []
        for group in groups.values():
            if batch and len(batch) + len(group) > size:
                yield batch
                batch = []
            batch.extend(group)
        if batch:
            yield batch


class TripleStoreSnapshotService:
    def __init__(
        self,
        triple_store: ITripleStoreService,
        object_storage: IObjectStorageDomain,
        codec: ISnapshotCodec,
        *,
        prefix: str = DEFAULT_PREFIX,
        batch_size: int = DEFAULT_BATCH_SIZE,
        spool_bytes: int = DEFAULT_SPOOL_BYTES,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        self.triple_store = triple_store
        self.object_storage = object_storage
        self.codec = codec
        self.prefix = prefix.strip("/")
        self.batch_size = batch_size
        self.spool_bytes = spool_bytes
        self._clock = clock
        # One snapshot or restore at a time in this process.
        self._busy = threading.Lock()

    # --- capability ---------------------------------------------------------------

    def supported(self) -> bool:
        """Whether the triple store can list, clear and create one named graph."""
        return bool(getattr(self.triple_store, "supports_graph_management", True))

    def require_supported(self) -> None:
        if not self.supported():
            raise Exceptions.SnapshotsUnsupported(
                "This triple store keeps no named graphs it can list or clear one "
                "by one: snapshots need a store with named graphs (Oxigraph, "
                "Apache Jena, Neptune)."
            )

    # --- reading ------------------------------------------------------------------

    def _folder(self, snapshot_id: str) -> str:
        if not _ID.fullmatch(snapshot_id):
            raise Exceptions.InvalidSnapshotId(f"Not a snapshot id: {snapshot_id!r}")
        return f"{self.prefix}/{snapshot_id}"

    def _ids(self) -> list[str]:
        try:
            entries = self.object_storage.list_objects(self.prefix)
        except ObjectStorageExceptions.ObjectNotFound:
            return []
        ids = {entry.rstrip("/").rsplit("/", 1)[-1] for entry in entries}
        return sorted((i for i in ids if _ID.fullmatch(i)), reverse=True)

    def _read_manifest(self, snapshot_id: str) -> SnapshotManifest | None:
        try:
            raw = self.object_storage.get_object(self._folder(snapshot_id), MANIFEST)
        except ObjectStorageExceptions.ObjectNotFound:
            return None
        return SnapshotManifest.from_dict(json.loads(raw))

    def _files(self, snapshot_id: str) -> list[str]:
        try:
            return self.object_storage.list_objects_recursive(self._folder(snapshot_id))
        except ObjectStorageExceptions.ObjectNotFound:
            return []

    def list_snapshots(self) -> list[SnapshotSummary]:
        """Every snapshot, newest first. A folder without a manifest is
        ``incomplete``; an empty one (left by a delete) is not listed."""
        found: list[SnapshotSummary] = []
        for snapshot_id in self._ids():
            manifest = self._read_manifest(snapshot_id)
            if manifest is not None:
                found.append(SnapshotSummary.of(manifest))
            elif self._files(snapshot_id):
                found.append(SnapshotSummary(id=snapshot_id, status=INCOMPLETE))
        return found

    def get_manifest(self, snapshot_id: str) -> SnapshotManifest:
        manifest = self._read_manifest(snapshot_id)
        if manifest is None:
            raise Exceptions.SnapshotNotFound(f"No snapshot {snapshot_id}")
        return manifest

    # --- taking one ---------------------------------------------------------------

    def _new_id(self) -> str:
        base = self._clock().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        taken = set(self._ids())
        if base not in taken:
            return base
        for n in range(1, 1000):
            candidate = f"{base}-{n}"
            if candidate not in taken:
                return candidate
        raise Exceptions.SnapshotInProgress(f"Too many snapshots at {base}")

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()

    def _write_manifest(self, manifest: SnapshotManifest) -> None:
        self.object_storage.put_object(
            self._folder(manifest.id),
            MANIFEST,
            json.dumps(manifest.to_dict(), indent=2).encode("utf-8"),
        )

    def _acquire(self) -> None:
        if not self._busy.acquire(blocking=False):
            raise Exceptions.SnapshotInProgress(
                "A snapshot or a restore is already running"
            )

    def take_snapshot(
        self,
        *,
        progress: Progress | None = None,
        cancelled: CancelCheck | None = None,
    ) -> SnapshotManifest:
        """Write every named graph, then the manifest. Raises what stopped it,
        after recording it in the manifest (``failed``)."""
        self.require_supported()
        self._acquire()
        try:
            return self._take(progress or (lambda _: None), cancelled)
        finally:
            self._busy.release()

    def _take(
        self, progress: Progress, cancelled: CancelCheck | None
    ) -> SnapshotManifest:
        manifest = SnapshotManifest(
            id=self._new_id(),
            status=RUNNING,
            created_at=self._now(),
            codec=self.codec.name,
        )
        self._write_manifest(manifest)
        folder = self._folder(manifest.id)
        written: list[SnapshotGraph] = []
        try:
            # A person's graph is theirs alone: no copy of it where others read files.
            # Nexus derives it again.
            graphs = sorted(
                iri
                for iri in {str(g) for g in self.triple_store.list_graphs()}
                if not is_user_graph(iri)
            )
            for iri in graphs:
                if cancelled is not None and cancelled():
                    raise Exceptions.Cancelled("Cancelled")
                entry = self._write_graph(folder, iri)
                written.append(entry)
                progress(f"{iri}: {entry.triples} triples, {entry.size_bytes} bytes")
        except Exception as exc:
            failed = SnapshotManifest(
                id=manifest.id,
                status=FAILED,
                created_at=manifest.created_at,
                finished_at=self._now(),
                codec=manifest.codec,
                graphs=tuple(written),
                error=(str(exc) or type(exc).__name__)[:_ERROR_CHARS],
            )
            try:
                self._write_manifest(failed)
            except Exception:  # noqa: BLE001 - the original error is the one to report
                logger.exception("Could not record the failed snapshot %s", manifest.id)
            raise
        done = SnapshotManifest(
            id=manifest.id,
            status=COMPLETE,
            created_at=manifest.created_at,
            finished_at=self._now(),
            codec=manifest.codec,
            graphs=tuple(written),
        )
        self._write_manifest(done)
        return done

    def _write_graph(self, folder: str, iri: str) -> SnapshotGraph:
        name = graph_file_name(iri, self.codec.extension)
        with tempfile.SpooledTemporaryFile(max_size=self.spool_bytes) as spool:
            digest = _Digest(spool)  # type: ignore[arg-type]
            with self.triple_store.export(URIRef(iri)) as triples:
                count = self.codec.write(URIRef(iri), triples, digest)  # type: ignore[arg-type]
            spool.seek(0)
            self.object_storage.put_object_stream(folder, name, spool)  # type: ignore[arg-type]
        return SnapshotGraph(
            iri=iri,
            file=name,
            triples=count,
            sha256=digest.sha256.hexdigest(),
            size_bytes=digest.size,
        )

    # --- restoring ----------------------------------------------------------------

    def plan_restore(
        self, snapshot_id: str, graph: str | None = None
    ) -> SnapshotManifest:
        """What a restore would load, checked before anything changes: the store
        can clear one graph, the snapshot is complete, it holds ``graph``.
        Returns the manifest narrowed to the graphs to restore."""
        self.require_supported()
        manifest = self.get_manifest(snapshot_id)
        if manifest.status != COMPLETE:
            raise Exceptions.SnapshotNotComplete(
                f"Snapshot {snapshot_id} is {manifest.status}: only a complete one restores"
            )
        if graph is None:
            return manifest
        entry = manifest.graph(graph)
        return SnapshotManifest(
            id=manifest.id,
            status=manifest.status,
            created_at=manifest.created_at,
            finished_at=manifest.finished_at,
            codec=manifest.codec,
            graphs=(entry,),
        )

    def restore(
        self,
        snapshot_id: str,
        graph: str | None = None,
        *,
        progress: Progress | None = None,
        cancelled: CancelCheck | None = None,
    ) -> RestoreResult:
        """Restore ``graph`` from the snapshot, or every graph it holds (``None``).

        Every file to load is checked against its checksum first; then each graph
        is cleared (created when the store no longer has it) and reloaded in
        batches. Graphs the snapshot does not hold are left as they are."""
        plan = self.plan_restore(snapshot_id, graph)
        self._acquire()
        try:
            report = progress or (lambda _: None)
            folder = self._folder(plan.id)
            for entry in plan.graphs:
                self._verify(folder, entry)
            report(f"Checked {len(plan.graphs)} file(s) against the manifest")
            existing = {str(g) for g in self.triple_store.list_graphs()}
            restored: list[GraphRestore] = []
            for entry in plan.graphs:
                if cancelled is not None and cancelled():
                    raise Exceptions.Cancelled("Cancelled")
                done = self._restore_graph(
                    folder, entry, entry.iri in existing, cancelled
                )
                restored.append(done)
                report(
                    f"{entry.iri}: {done.triples} triples in {done.batches} batch(es)"
                )
            return RestoreResult(snapshot_id=plan.id, graphs=tuple(restored))
        finally:
            self._busy.release()

    def _verify(self, folder: str, entry: SnapshotGraph) -> None:
        sha256 = hashlib.sha256()
        size = 0
        with self.object_storage.get_object_stream(folder, entry.file) as stream:
            while chunk := stream.read(_READ_CHUNK):
                sha256.update(chunk)
                size += len(chunk)
        if sha256.hexdigest() != entry.sha256 or size != entry.size_bytes:
            raise Exceptions.ChecksumMismatch(
                f"{entry.file} ({entry.iri}) does not match its checksum"
            )

    def _restore_graph(
        self,
        folder: str,
        entry: SnapshotGraph,
        exists: bool,
        cancelled: CancelCheck | None,
    ) -> GraphRestore:
        graph_name = URIRef(entry.iri)
        if exists:
            self.triple_store.clear_graph(graph_name)
        else:
            try:
                self.triple_store.create_graph(graph_name)
            except TripleStoreExceptions.GraphAlreadyExistsError:
                # An empty graph, which list_graphs (reading triples) does not show.
                self.triple_store.clear_graph(graph_name)
        loaded = 0
        batches = 0
        blank = _BlankNodeGroups()
        with self.object_storage.get_object_stream(folder, entry.file) as stream:
            for batch in self._batches(self.codec.read(stream), blank):
                if cancelled is not None and cancelled():
                    raise Exceptions.Cancelled("Cancelled")
                self._insert(batch, graph_name)
                loaded += len(batch)
                batches += 1
        for batch in blank.batches(self.batch_size):
            self._insert(batch, graph_name)
            loaded += len(batch)
            batches += 1
        if loaded != entry.triples:
            raise Exceptions.SnapshotCorrupted(
                f"{entry.file} ({entry.iri}) holds {loaded} triples, "
                f"its manifest says {entry.triples}"
            )
        return GraphRestore(iri=entry.iri, triples=loaded, batches=batches)

    def _batches(
        self, triples: Iterable[Triple], blank: _BlankNodeGroups
    ) -> Iterator[list[Triple]]:
        batch: list[Triple] = []
        for triple in triples:
            if any(isinstance(term, BNode) for term in triple):
                blank.add(triple)
                continue
            batch.append(triple)
            if len(batch) >= self.batch_size:
                yield batch
                batch = []
        if batch:
            yield batch

    def _insert(self, batch: list[Triple], graph_name: URIRef) -> None:
        graph = Graph()
        for triple in batch:
            graph.add(triple)
        self.triple_store.insert(graph, graph_name)

    # --- retention ----------------------------------------------------------------

    def apply_retention(self, keep: int) -> list[str]:
        """Keep the ``keep`` newest complete snapshots; delete every snapshot older
        than the oldest of them (failed and unfinished ones included). Newer
        unfinished ones (a run in progress) are left alone. Returns the deleted ids."""
        if keep < 1:
            raise ValueError("keep must be at least 1")
        snapshots = self.list_snapshots()  # newest first
        complete = [s for s in snapshots if s.status == COMPLETE]
        if len(complete) <= keep:
            return []
        oldest_kept = complete[keep - 1].id
        deleted: list[str] = []
        for snapshot in snapshots:
            if snapshot.id < oldest_kept:
                self.delete_snapshot(snapshot.id)
                deleted.append(snapshot.id)
        return deleted

    def delete_snapshot(self, snapshot_id: str) -> None:
        folder = self._folder(snapshot_id)
        files = self._files(snapshot_id)
        # The manifest last: a snapshot half deleted is incomplete, never complete.
        files.sort(key=lambda path: path.rsplit("/", 1)[-1] == MANIFEST)
        for path in files:
            parent, _, name = path.rpartition("/")
            self.object_storage.delete_object(parent or folder, name)
