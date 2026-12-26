"""What a graph is built from, as a digest. Building one takes seconds on a large install,
hashing its inputs milliseconds: a graph whose inputs are the same is neither built nor
written again."""

from __future__ import annotations

import datetime
import hashlib
from collections.abc import Iterable
from dataclasses import fields, replace
from functools import lru_cache
from pathlib import Path

from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import IdentitySnapshot
from naas_abi.ontologies.modules import NexusPlatformOntology


@lru_cache(maxsize=1)
def _builders() -> str:
    """The code that builds the graphs: a release that changes it builds them again."""
    here = sorted(p for p in Path(__file__).parent.glob("*.py") if not p.stem.endswith("_test"))
    return digest_of_files([*here, Path(str(NexusPlatformOntology.__file__))])


def digest_of_files(paths: Iterable[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def inputs_digest(snapshot: IdentitySnapshot, *others: object) -> str:
    """``snapshot``'s, whatever the order of its rows, and that of what else the graph is
    built from. When the configuration was applied is left out: each start says another."""
    if snapshot.platform is not None:
        snapshot = replace(
            snapshot, platform=replace(snapshot.platform, applied_at=datetime.datetime.min)
        )
    digest = hashlib.sha256(_builders().encode())
    for field in fields(snapshot):
        value = getattr(snapshot, field.name)
        said = sorted(map(repr, value)) if isinstance(value, list) else value
        digest.update(repr((field.name, said)).encode())
    digest.update(repr(others).encode())
    return digest.hexdigest()
