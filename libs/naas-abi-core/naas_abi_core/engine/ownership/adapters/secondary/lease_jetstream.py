"""The engine lease as one key of a JetStream KV bucket (``ABI_ENGINE``/``owner``).

Each value the engine writes carries a seal (``engine/nats_seal.py``): a module
can make JetStream write a revision of the key (a pub ack aimed there), which
reads as unsealed and names no holder.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict

from naas_abi_core.engine.nats_seal import seal_text, sealed_text
from naas_abi_core.engine.ownership.ownership_ports import (
    UNKNOWN_HOLDER,
    EngineLeasePort,
    Holder,
    LeaseConflict,
    LeaseRecord,
    LeaseTaken,
)
from nats.aio.client import Client as NATSClient
from nats.errors import TimeoutError as NATSTimeoutError
from nats.js.api import KeyValueConfig
from nats.js.errors import (
    BadRequestError,
    BucketNotFoundError,
    KeyNotFoundError,
    KeyWrongLastSequenceError,
)
from nats.js.kv import KeyValue

DEFAULT_BUCKET = "ABI_ENGINE"
KEY = "owner"
_DELETES = ("DEL", "PURGE")
SEAL_FIELD = "seal"
# JetStream's "wrong last sequence": nats-py maps it for update, not for delete.
_WRONG_LAST_SEQUENCE = 10071


def _wrong_revision(exc: Exception) -> bool:
    return isinstance(exc, KeyWrongLastSequenceError) or (
        isinstance(exc, BadRequestError) and exc.err_code == _WRONG_LAST_SEQUENCE
    )


def _canonical(holder: Holder) -> bytes:
    return json.dumps(asdict(holder), sort_keys=True).encode()


def _encode(holder: Holder, key: bytes, purpose: str) -> bytes:
    # The holder's fields, readable by engines of earlier releases, and its seal.
    fields = {**asdict(holder), SEAL_FIELD: seal_text(key, purpose, _canonical(holder))}
    return json.dumps(fields, sort_keys=True).encode()


def _fields(data: bytes | None) -> dict:
    try:
        fields = json.loads(data or b"")
    except (ValueError, UnicodeDecodeError):
        fields = {}
    return fields if isinstance(fields, dict) else {}


def _decode(fields: dict) -> Holder:
    """A value this release did not write still names a holder, just an unknown one."""

    def text(name: str) -> str:
        value = fields.get(name, "")
        return value if isinstance(value, str) else ""

    pid = fields.get("pid", 0)
    return Holder(
        instance_id=text("instance_id"),
        host=text("host"),
        pid=pid if isinstance(pid, int) else 0,
        version=text("version"),
        rollout_id=text("rollout_id"),
        started_at=text("started_at"),
    )


_HOLDER_FIELDS = frozenset(Holder.__dataclass_fields__)


def _earlier_release(fields: dict) -> bool:
    """Whether ``fields`` are a holder as the release before seals wrote it:
    every field of ``Holder`` with its type, an instance id, nothing else (no
    ``seal``). What a module can aim at the key never is: a pub ack
    (``{"stream", "seq"}``) or an empty acknowledgement, and a fetched message
    is stored under its own subject, not the key's."""
    if set(fields) != _HOLDER_FIELDS:
        return False
    pid = fields["pid"]
    texts = (fields[name] for name in _HOLDER_FIELDS if name != "pid")
    return (
        isinstance(pid, int)
        and not isinstance(pid, bool)
        and all(isinstance(value, str) for value in texts)
        and bool(fields["instance_id"])
    )


class JetStreamLease(EngineLeasePort):
    def __init__(self, bucket: KeyValue, *, seal_key: bytes, name: str, key: str = KEY):
        """``seal_key``: ``nats_seal.engine_seal_key`` of the engine's login;
        ``name``: the bucket's, which the seal names with the key."""
        self.bucket, self.key = bucket, key
        self._seal_key, self._purpose = seal_key, f"lease:{name}:{key}"

    @classmethod
    async def open(
        cls, nc: NATSClient, bucket: str = DEFAULT_BUCKET, *, seal_key: bytes
    ) -> JetStreamLease:
        """The lease on ``bucket``, creating the bucket on first use."""
        js = nc.jetstream()
        try:
            kv = await js.key_value(bucket)
        except BucketNotFoundError:
            kv = await js.create_key_value(KeyValueConfig(bucket=bucket, history=1))
        return cls(kv, seal_key=seal_key, name=bucket)

    def _encode(self, holder: Holder) -> bytes:
        return _encode(holder, self._seal_key, self._purpose)

    def _record(self, entry: KeyValue.Entry) -> LeaseRecord | None:
        if entry.operation in _DELETES:
            return None
        fields = _fields(entry.value)
        holder = _decode(fields)
        mac = fields.get(SEAL_FIELD)
        if sealed_text(self._seal_key, self._purpose, _canonical(holder), mac):
            return LeaseRecord(holder, entry.revision or 0)
        if _earlier_release(fields):
            # An engine of the release before seals, still serving during a
            # rolling upgrade: a live writer, as it always was.
            return LeaseRecord(holder, entry.revision or 0)
        # No engine wrote it (a JetStream answer aimed here, or a value sealed
        # with another key): it names nobody.
        return LeaseRecord(UNKNOWN_HOLDER, entry.revision or 0, sealed=False)

    async def read(self) -> LeaseRecord | None:
        try:
            entry = await self.bucket.get(self.key)
        except KeyNotFoundError:  # KeyDeletedError included
            return None
        return self._record(entry)

    async def create(self, holder: Holder) -> int:
        try:
            return await self.bucket.create(self.key, self._encode(holder))
        except (KeyWrongLastSequenceError, BadRequestError) as exc:
            if not _wrong_revision(exc):
                raise
            raise LeaseTaken() from exc

    async def update(self, holder: Holder, revision: int) -> int:
        try:
            return await self.bucket.update(
                self.key, self._encode(holder), last=revision
            )
        except (KeyWrongLastSequenceError, BadRequestError) as exc:
            if not _wrong_revision(exc):
                raise
            raise LeaseConflict() from exc

    async def delete(self, revision: int) -> None:
        try:
            await self.bucket.delete(self.key, last=revision)
        except (KeyWrongLastSequenceError, BadRequestError) as exc:
            if not _wrong_revision(exc):
                raise
            raise LeaseConflict() from exc

    async def wait_for_change(
        self, revision: int, timeout: float
    ) -> LeaseRecord | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        watcher = await self.bucket.watch(self.key)
        try:
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return await self.read()
                try:
                    entry = await watcher.updates(timeout=remaining)
                except (TimeoutError, NATSTimeoutError):
                    return await self.read()
                if entry is None:  # the current value has been delivered
                    continue
                record = self._record(entry)
                if (record.revision if record is not None else 0) != revision:
                    return record
        finally:
            await watcher.stop()
