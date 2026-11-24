"""One bounded registry snapshot: CAS keeps graph validation and writes atomic.

The snapshot is sealed (``engine/nats_seal.py``): a module can make JetStream
write a revision of the registry's key (a pub ack aimed there). Such a revision
is read as the last sealed state this replica knows (empty in a process that
knew none), at its revision, so the next write replaces it.
"""

import time

from naas_abi_core import logger
from naas_abi_core.engine.nats_seal import seal, unseal
from naas_abi_core.services.discovery.discovery_ports import RevisionConflict
from nats.js.client import JetStreamContext
from nats.js.errors import KeyNotFoundError, KeyWrongLastSequenceError, NotFoundError
from nats.js.kv import KeyValue

KEY = "registry"
# A refused revision is logged at most once in this many seconds.
_WARN_EVERY_SECONDS = 60.0


class JetStreamRegistry:
    def __init__(
        self, js: JetStreamContext, bucket: KeyValue, name: str, *, seal_key: bytes
    ):
        """``seal_key``: ``nats_seal.engine_seal_key`` of the engine's login."""
        self.js, self.bucket, self.name = js, bucket, name
        self._seal_key, self._purpose = seal_key, f"{KEY}:{name}"
        # The newest sealed snapshot this replica read or wrote.
        self._last = b""
        self._warned_at = float("-inf")

    async def read(self) -> tuple[bytes, int]:
        try:
            # Reading through the stream leader avoids stale direct follower reads.
            entry = await self.js.get_msg(
                f"KV_{self.name}", subject=f"$KV.{self.name}.{KEY}", direct=False
            )
        except (KeyNotFoundError, NotFoundError):
            return b"", 0
        revision = entry.seq or 0
        data = unseal(self._seal_key, self._purpose, entry.data)
        if data is None:
            self._refused(revision)
            return self._last, revision
        self._last = data
        return data, revision

    async def compare_and_swap(self, data: bytes, revision: int) -> None:
        try:
            await self.bucket.update(
                KEY, seal(self._seal_key, self._purpose, data), last=revision
            )
        except KeyWrongLastSequenceError as exc:
            raise RevisionConflict() from exc
        self._last = data

    def _refused(self, revision: int) -> None:
        now = time.monotonic()
        if now - self._warned_at >= _WARN_EVERY_SECONDS:
            self._warned_at = now
            logger.warning(
                f"Discovery registry {self.name}: revision {revision} was not "
                "written by an engine (a JetStream answer aimed at its key, or "
                "an earlier release's snapshot); read as the last sealed state"
            )
