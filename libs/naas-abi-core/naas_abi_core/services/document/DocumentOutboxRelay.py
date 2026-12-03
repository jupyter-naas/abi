"""Sends the outbox's change events on the bus, in order per partition.

The relay runs in the engine that owns the storage adapter (it reads the
adapter's ``IDocumentOutbox``), as the engine. One relay per database is
active: it holds a lease document, renewed by compare-and-swap while it
works; another relay waits for the lease to expire.

For each partition it sends the events in ``seq`` order, then deletes them.
A failed send stops that partition, which is tried again after a backoff,
while the others go on. A crash between a send and its delete sends the
event again: delivery is at least once, and consumers must accept a repeat
(``seq`` tells them which events they have seen).
"""

from __future__ import annotations

import contextvars
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol

from naas_abi_core import logger
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentNotFound,
    IDocumentAdapter,
    IDocumentOutbox,
    Value,
    VersionConflict,
    outbox_route,
)

# The relay's own namespace: the core's namespaces are sealed to the engine.
LEASE_NAMESPACE = "naas_abi_core.services.document"
LEASE_COLLECTION = "outbox_relay"
LEASE_ID = "lease"
# Partitions read per page (a pass reads every page), and events read per
# partition per pass.
PARTITIONS_PER_PASS = 1000
EVENTS_PER_READ = 100


def lease_seconds_for(poll_interval: float) -> float:
    """A lease long enough for its relay to renew it between two polls:
    10 seconds, or three poll intervals when they are longer."""
    return max(10.0, 3 * poll_interval)


class OutboxBus(Protocol):
    """What the relay needs of the bus (``BusService`` or an ``IBusAdapter``)."""

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None: ...
    def enqueue(self, topic: str, routing_key: str, payload: bytes) -> None: ...


class DocumentOutboxRelay:
    def __init__(
        self,
        outbox: IDocumentOutbox,
        documents: IDocumentAdapter,
        bus: OutboxBus,
        *,
        poll_interval: float = 1.0,
        lease_seconds: float | None = None,
        max_backoff: float = 30.0,
        owner: str | None = None,
    ) -> None:
        if lease_seconds is None:
            lease_seconds = lease_seconds_for(poll_interval)
        if poll_interval <= 0 or lease_seconds <= 2 * poll_interval:
            raise ValueError(
                "poll_interval must be positive and lease_seconds more than twice it"
            )
        self._outbox = outbox
        self._documents = documents
        self._bus = bus
        self._poll_interval = poll_interval
        self._lease_seconds = lease_seconds
        self._max_backoff = max_backoff
        self.owner = owner or uuid.uuid4().hex
        self._lease_version: int | None = None
        self._lease_until = 0.0  # monotonic
        self._backoff: dict[tuple[str, str], tuple[float, float]] = {}
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._collection_ready = False

    # --- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Run in a thread, as the caller's identity (copied context)."""
        if self._thread is not None:
            return
        self._outbox.add_outbox_listener(self.wake)
        self._stopping.clear()
        context = contextvars.copy_context()
        self._thread = threading.Thread(
            target=context.run,
            args=(self._run,),
            name="document-outbox-relay",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the thread. The thread gives the lease up on its way out, so
        another relay takes over at once; a thread still in a send after
        ``timeout`` keeps the lease, which then expires, and never overlaps
        with the next relay."""
        thread, self._thread = self._thread, None
        self._stopping.set()
        self._wake.set()
        self._outbox.remove_outbox_listener(self.wake)
        if thread is None:
            self._release()
            return
        thread.join(timeout)
        if thread.is_alive():
            logger.warning(
                "Document outbox relay: still sending at stop; its lease will expire"
            )

    def wake(self) -> None:
        """A local batch with events committed: send them now."""
        self._wake.set()

    @property
    def holds_lease(self) -> bool:
        return self._lease_version is not None and time.monotonic() < self._lease_until

    def _run(self) -> None:
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                try:
                    more = self.run_once()
                except Exception as exc:  # noqa: BLE001 - the relay keeps running
                    logger.warning(f"Document outbox relay pass failed: {exc!r}")
                    more = False
                if not more:
                    self._wake.wait(self._poll_interval)
        finally:
            # Only once no send of this relay can still happen.
            self._release()

    # --- one pass ----------------------------------------------------------

    def run_once(self) -> bool:
        """Send what the outbox holds, if this relay holds the lease. True
        when a partition still has events (read again at once)."""
        more = False
        after: tuple[str, str] | None = None
        while True:
            # Pages by key: partitions in backoff never hide the others.
            partitions = self._outbox.outbox_partitions(PARTITIONS_PER_PASS, after)
            # An empty outbox needs no lease: an idle engine writes nothing.
            if not partitions or not self._renew():
                return more
            now = time.monotonic()
            for namespace, partition in partitions:
                if self._stopping.is_set() or not self._renew():
                    return False
                retry_at, _ = self._backoff.get((namespace, partition), (0.0, 0.0))
                if retry_at > now:
                    continue
                more |= self._send_partition(namespace, partition)
            if len(partitions) < PARTITIONS_PER_PASS:
                return more
            after = partitions[-1]

    def _send_partition(self, namespace: str, partition: str) -> bool:
        """Send a partition's oldest events in order, then delete them. Any
        failure (read, send or delete) puts this partition in backoff; the
        other partitions go on."""
        sent: int | None = None
        full = False
        try:
            events = self._outbox.outbox_events(namespace, partition, EVENTS_PER_READ)
            for event in events:
                if not self.holds_lease or self._stopping.is_set():
                    break
                topic, routing_key = outbox_route(namespace, partition, event.delivery)
                send = (
                    self._bus.enqueue
                    if event.delivery == "enqueue"
                    else self._bus.publish
                )
                send(topic, routing_key, event.envelope())
                sent = event.seq
            full = len(events) == EVENTS_PER_READ and sent == events[-1].seq
        except Exception as exc:  # noqa: BLE001 - this partition waits, the others go on
            self._fail(namespace, partition, "send", exc)
        else:
            self._backoff.pop((namespace, partition), None)
        if sent is None:
            return False
        try:
            self._outbox.delete_outbox_events(namespace, partition, sent)
        except Exception as exc:  # noqa: BLE001 - sent again later: at least once
            self._fail(namespace, partition, "delete", exc)
            return False
        return full

    def _fail(self, namespace: str, partition: str, step: str, exc: Exception) -> None:
        _, delay = self._backoff.get((namespace, partition), (0.0, 0.0))
        delay = min(self._max_backoff, max(self._poll_interval, delay * 2))
        self._backoff[(namespace, partition)] = (time.monotonic() + delay, delay)
        logger.warning(
            f"Document outbox relay: {step} failed for a partition of {namespace!r}, "
            f"retry in {delay:g}s: {exc!r}"
        )

    # --- lease -------------------------------------------------------------

    def _renew(self) -> bool:
        """Hold the lease: take it when it is free or expired, renew it when
        half of it is gone. False when another relay holds it."""
        now = time.monotonic()
        if self._lease_version is not None and now < self._lease_until - (
            self._lease_seconds / 2
        ):
            return True
        if not self._collection_ready:
            self._documents.ensure_collection(
                LEASE_NAMESPACE, CollectionSpec(name=LEASE_COLLECTION)
            )
            self._collection_ready = True
        wall = datetime.now(UTC)
        data: dict[str, Value] = {
            "owner": self.owner,
            "expires_at": wall + timedelta(seconds=self._lease_seconds),
        }
        try:
            current = self._documents.get(LEASE_NAMESPACE, LEASE_COLLECTION, LEASE_ID)
        except DocumentNotFound:
            version = 0
        else:
            expires_at = current.data.get("expires_at")
            mine = current.data.get("owner") == self.owner
            if not mine and isinstance(expires_at, datetime) and expires_at > wall:
                self._lease_version = None
                return False
            version = current.version
        try:
            written = self._documents.put(
                LEASE_NAMESPACE, LEASE_COLLECTION, LEASE_ID, data, version
            )
        except VersionConflict:
            self._lease_version = None
            return False
        self._lease_version = written.version
        # Counted from before the write: the lease never looks longer here
        # than in the document.
        self._lease_until = now + self._lease_seconds
        return True

    def _release(self) -> None:
        version, self._lease_version = self._lease_version, None
        if version is None:
            return
        try:
            self._documents.put(
                LEASE_NAMESPACE,
                LEASE_COLLECTION,
                LEASE_ID,
                {"owner": self.owner, "expires_at": datetime.now(UTC)},
                version,
            )
        except Exception as exc:  # noqa: BLE001 - it expires anyway
            logger.debug(f"Document outbox relay: lease not released: {exc!r}")
