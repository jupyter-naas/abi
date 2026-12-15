"""`SecretScan` on the secret service: "which of these secret keys has its value in this text?" (`Secret.scan`). The
values never leave the secret service: the work service sends the texts (the lines a branch adds) and the keys of the
secrets given to the project's agents, and gets keys back.

**Who acts.** The scan runs as the caller of the work operation: `asyncio.to_thread` carries its `CallContext`, so the
person who moves or lands the task needs `secret:Scan` on those keys. A key the caller may not scan, and a key that is
gone, fail the scan the same way (`SecretsUnopened`, by key): nothing lands unchecked.

**Limits.** The secret service takes at most `MAX_SCAN_KEYS` keys and `MAX_SCAN_CHARACTERS` characters a call: the keys
go in batches, and the texts in pieces of `chunk` characters at most. A text longer than a piece is cut into pieces that
overlap by `overlap` characters, so a value cut in two is still found whole in one of them when it is no longer than
that."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator, Sequence
from typing import Protocol

from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError
from naas_abi_core.services.secret.Secret import MAX_SCAN_CHARACTERS, MAX_SCAN_KEYS
from naas_abi_core.services.work.runs.domain.models import SecretsUnopened

CHUNK = MAX_SCAN_CHARACTERS // 2
OVERLAP = 4096
PREFIX = "secret/"  # how the scan's error names the key it refused


class Scanning(Protocol):
    """The secret service, as the scan uses it: `Secret.scan`."""

    def scan(self, keys: Sequence[str], texts: Sequence[str]) -> tuple[str, ...]: ...


class SecretServiceScan:
    def __init__(
        self,
        secrets: Scanning,
        keys: Callable[[int, str | None], Awaitable[Sequence[str]]],
        chunk: int = CHUNK,
        overlap: int = OVERLAP,
    ) -> None:
        """`keys(project_id, branch)`: the keys of the secrets given to the agents of a project that worked on that
        branch (`RunSecretKeys`). Their keys are the names a finding gives."""
        if not 0 <= overlap < chunk <= MAX_SCAN_CHARACTERS:
            raise ValueError("A scan's pieces are longer than their overlap.")
        self._secrets = secrets
        self._keys = keys
        self._chunk = chunk
        self._overlap = overlap

    async def held(
        self, project_id: int, texts: Sequence[str], branch: str | None = None
    ) -> tuple[str, ...]:
        keys = tuple(dict.fromkeys(await self._keys(project_id, branch)))
        written = [text for text in texts if text]
        if not keys or not written:
            return ()
        found: set[str] = set()
        for batch in _batches(keys, MAX_SCAN_KEYS):
            for piece in self._pieces(written):
                try:
                    found.update(
                        await asyncio.to_thread(self._secrets.scan, batch, piece)
                    )
                except ResourceNotFoundError:
                    raise SecretsUnopened(await self._refused(batch)) from None
        return tuple(key for key in keys if key in found)

    async def _refused(self, keys: tuple[str, ...]) -> tuple[str, ...]:
        """The keys the caller may not scan, or that are gone: each refusal names one, so the others are asked again
        without it, over no text (no value is compared)."""
        refused: list[str] = []
        left = list(keys)
        while left:
            try:
                await asyncio.to_thread(self._secrets.scan, tuple(left), ())
                break
            except ResourceNotFoundError as refusal:
                key = str(refusal.resource).removeprefix(PREFIX)
                if key not in left:  # not one of ours: name them all rather than loop
                    return (*refused, *left)
                refused.append(key)
                left.remove(key)
        return tuple(refused) or keys

    def _pieces(self, texts: list[str]) -> Iterator[tuple[str, ...]]:
        """The texts in groups of at most `chunk` characters; a longer text in overlapping slices."""
        group: list[str] = []
        size = 0
        for text in texts:
            for part in _slices(text, self._chunk, self._overlap):
                if size + len(part) > self._chunk and group:
                    yield tuple(group)
                    group, size = [], 0
                group.append(part)
                size += len(part)
        if group:
            yield tuple(group)


def _batches(keys: tuple[str, ...], size: int) -> Iterator[tuple[str, ...]]:
    for start in range(0, len(keys), size):
        yield keys[start : start + size]


def _slices(text: str, chunk: int, overlap: int) -> Iterator[str]:
    if len(text) <= chunk:
        yield text
        return
    step = chunk - overlap
    for start in range(0, len(text) - overlap, step):
        yield text[start : start + chunk]
