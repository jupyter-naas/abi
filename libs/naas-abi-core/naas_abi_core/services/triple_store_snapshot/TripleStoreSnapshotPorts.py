"""Triple store snapshots: the port of the codec, the values, the exceptions.

A snapshot is a folder of object storage, ``<prefix>/<id>/``: one file per named
graph, written by an ``ISnapshotCodec`` (N-Quads, gzip-compressed, today), and a
``manifest.json`` listing every graph with its IRI, triple count, sha256 and size.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from typing import Any, BinaryIO

from rdflib import URIRef
from rdflib.term import Node

Triple = tuple[Node, Node, Node]

MANIFEST_VERSION = 1

# Snapshot statuses, as the manifest and the list say them.
RUNNING = "running"
COMPLETE = "complete"
FAILED = "failed"
# A folder with files but no manifest: a run that stopped before writing one.
INCOMPLETE = "incomplete"


class Exceptions:
    class SnapshotNotFound(Exception):
        """No snapshot under that id."""

    class SnapshotNotComplete(Exception):
        """The snapshot did not finish (running, failed or incomplete): it is never restored."""

    class GraphNotInSnapshot(Exception):
        """The snapshot holds no such graph."""

    class InvalidSnapshotId(ValueError):
        """An id that is not one this service makes (it would name another path)."""

    class ChecksumMismatch(Exception):
        """A graph's file does not match the checksum of the manifest: nothing is restored."""

    class SnapshotCorrupted(Exception):
        """A graph's file reads fewer or more triples than its manifest says."""

    class SnapshotInProgress(Exception):
        """This service is already taking a snapshot or restoring one."""

    class SnapshotsUnsupported(NotImplementedError):
        """The triple store cannot list, clear or create a single named graph
        (the filesystem and object storage adapters keep no graph names)."""

    class Cancelled(Exception):
        """The run was cancelled between two graphs or two batches."""


class ISnapshotCodec(ABC):
    """How one graph's triples are written to a file and read back.

    Both directions stream: ``write`` takes the triples as they come and writes
    as it goes, ``read`` yields triples as it parses. Blank nodes keep their
    identity within one file (one graph) and nowhere else.
    """

    #: A name recorded in the manifest (``n-quads+gzip``).
    name: str
    #: The file extension of a graph's file (``.nq.gz``).
    extension: str

    @abstractmethod
    def write(self, graph: URIRef, triples: Iterable[Triple], sink: BinaryIO) -> int:
        """Write every triple of ``graph`` to ``sink``; return how many."""

    @abstractmethod
    def read(self, source: BinaryIO) -> Iterator[Triple]:
        """The triples of one graph's file, read incrementally from ``source``."""


@dataclass(frozen=True)
class SnapshotGraph:
    """One graph of a snapshot, as the manifest lists it."""

    iri: str
    file: str
    triples: int
    sha256: str
    size_bytes: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SnapshotGraph:
        return cls(
            iri=str(data["iri"]),
            file=str(data["file"]),
            triples=int(data["triples"]),
            sha256=str(data["sha256"]),
            size_bytes=int(data["size_bytes"]),
        )


@dataclass(frozen=True)
class SnapshotManifest:
    """``manifest.json``: what a snapshot holds, and whether it finished."""

    id: str
    status: str
    created_at: str
    codec: str
    finished_at: str | None = None
    graphs: tuple[SnapshotGraph, ...] = ()
    error: str | None = None
    version: int = MANIFEST_VERSION

    @property
    def triple_count(self) -> int:
        return sum(graph.triples for graph in self.graphs)

    @property
    def size_bytes(self) -> int:
        return sum(graph.size_bytes for graph in self.graphs)

    def graph(self, iri: str) -> SnapshotGraph:
        for graph in self.graphs:
            if graph.iri == iri:
                return graph
        raise Exceptions.GraphNotInSnapshot(f"Snapshot {self.id} holds no graph {iri}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "id": self.id,
            "status": self.status,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "codec": self.codec,
            "graph_count": len(self.graphs),
            "triple_count": self.triple_count,
            "size_bytes": self.size_bytes,
            "error": self.error,
            "graphs": [asdict(graph) for graph in self.graphs],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SnapshotManifest:
        return cls(
            id=str(data["id"]),
            status=str(data.get("status", COMPLETE)),
            created_at=str(data.get("created_at", "")),
            finished_at=data.get("finished_at"),
            codec=str(data.get("codec", "")),
            graphs=tuple(SnapshotGraph.from_dict(g) for g in data.get("graphs", ())),
            error=data.get("error"),
            version=int(data.get("version", MANIFEST_VERSION)),
        )


@dataclass(frozen=True)
class SnapshotSummary:
    """A snapshot in the list: its manifest, or ``incomplete`` without one."""

    id: str
    status: str
    created_at: str | None = None
    finished_at: str | None = None
    graph_count: int = 0
    triple_count: int = 0
    size_bytes: int = 0
    error: str | None = None
    graphs: tuple[SnapshotGraph, ...] = ()

    @classmethod
    def of(cls, manifest: SnapshotManifest) -> SnapshotSummary:
        return cls(
            id=manifest.id,
            status=manifest.status,
            created_at=manifest.created_at,
            finished_at=manifest.finished_at,
            graph_count=len(manifest.graphs),
            triple_count=manifest.triple_count,
            size_bytes=manifest.size_bytes,
            error=manifest.error,
            graphs=manifest.graphs,
        )


@dataclass(frozen=True)
class GraphRestore:
    iri: str
    triples: int
    batches: int


@dataclass(frozen=True)
class RestoreResult:
    snapshot_id: str
    graphs: tuple[GraphRestore, ...] = field(default_factory=tuple)

    @property
    def triple_count(self) -> int:
        return sum(graph.triples for graph in self.graphs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "graph_count": len(self.graphs),
            "triple_count": self.triple_count,
            "graphs": [asdict(graph) for graph in self.graphs],
        }
