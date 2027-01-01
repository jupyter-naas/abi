"""Sandboxes and their policies in this process's memory (tests).

``add`` makes a sandbox; ``conflicts`` makes the next writes of one lose their
compare-and-set (as when an approval changes the sandbox meanwhile);
``failing`` makes every write of one fail; ``identities`` are the names
under which the backend's records name ABI's own calls.

Drafts: ``propose`` is a denied connection of a sandbox (a pending chunk and
a draft update on its watches); ``answers`` records each approval and
rejection; an approval moves the sandbox's version, as the gateway's does.
``cut_watches`` makes the open watches of a sandbox fail (a dropped
stream)."""

from __future__ import annotations

import itertools
import threading
from collections.abc import Iterator, Sequence
from dataclasses import replace

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ComposedSandboxPolicy,
    DraftChunk,
    DraftNotPending,
    LiveSandbox,
    Placement,
    PolicyBase,
    PolicyWriteConflict,
    SandboxPolicySource,
    SandboxPolicyWriter,
    holds,
)


class SandboxPolicyWriterInMemoryAdapter(SandboxPolicyWriter):
    def __init__(
        self, base: PolicyBase | None = None, identities: tuple[str, ...] = ()
    ) -> None:
        self._base = base or PolicyBase()
        self.identities = identities
        # How many times the sandboxes were listed (the receiver's cache).
        self.listings = 0
        self.sandboxes: dict[str, LiveSandbox] = {}
        # sandbox id -> the policy written last
        self.policies: dict[str, ComposedSandboxPolicy] = {}
        # (sandbox id, policy hash) of each write, in order
        self.writes: list[tuple[str, str]] = []
        # sandbox id -> how many of its next writes lose their compare-and-set
        self.conflicts: dict[str, int] = {}
        self.failing: set[str] = set()
        self.source: SandboxPolicySource | None = None
        self._lock = threading.Lock()
        # sandbox id -> its draft chunks, in order
        self.chunks: dict[str, list[DraftChunk]] = {}
        # ("approve" | "reject", sandbox id, chunk id) of each answer, in order
        self.answers: list[tuple[str, str, str]] = []
        # sandbox id -> the cursors of its draft updates, in order
        self._updates: dict[str, list[str]] = {}
        # sandbox id -> its watches' generation: a cut moves it
        self._generation: dict[str, int] = {}
        self._cursors = itertools.count(1)
        self._changed = threading.Condition(self._lock)
        self.watching = 0

    def add(
        self,
        sandbox_id: str,
        placement: Placement,
        *,
        owner: str = "",
        policy_hash: str = "",
        backend_id: str = "",
        repositories: tuple[str, ...] = (),
    ) -> LiveSandbox:
        sandbox = LiveSandbox(
            id=sandbox_id,
            placement=placement,
            owner=owner,
            policy_hash=policy_hash,
            resource_version=1,
            backend_id=backend_id,
            repositories=repositories,
        )
        with self._lock:
            self.sandboxes[sandbox_id] = sandbox
        return sandbox

    def remove(self, sandbox_id: str) -> None:
        with self._lock:
            self.sandboxes.pop(sandbox_id, None)
            self._changed.notify_all()

    # -- drafts (tests) -----------------------------------------------------------

    def propose(
        self,
        sandbox_id: str,
        host: str,
        *,
        port: int = 443,
        binary: str = "/usr/bin/curl",
        protocol: str = "rest",
        access: str = "read-write",
        chunk_id: str = "",
        update: bool = True,
        too_wide: str = "",
    ) -> DraftChunk:
        """A connection the sandbox denied: a pending chunk, and (``update``) a
        draft update on its watches. ``too_wide``: the chunk's rule asks for
        more than this connection (why)."""
        with self._lock:
            chunks = self.chunks.setdefault(sandbox_id, [])
            chunk = DraftChunk(
                id=chunk_id or f"chunk-{len(chunks) + 1}",
                host=host,
                port=port,
                binary=binary,
                protocol=protocol,
                access="full" if protocol == "tcp" else access,
                rule_name=f"allow_{host}_{port}",
                binaries=(binary,),
                review_token=f"token-{sandbox_id}-{len(chunks) + 1}",
                hit_count=1,
                too_wide=too_wide,
            )
            chunks.append(chunk)
            if update:
                self._updates.setdefault(sandbox_id, []).append(
                    str(next(self._cursors))
                )
                self._changed.notify_all()
            return chunk

    def notify_update(self, sandbox_id: str) -> None:
        """A draft update with no new chunk (the gateway counts another hit of
        a pending one)."""
        with self._lock:
            self._updates.setdefault(sandbox_id, []).append(str(next(self._cursors)))
            self._changed.notify_all()

    def cut_watches(self, sandbox_id: str) -> None:
        """The open watches of the sandbox fail, as a dropped stream does."""
        with self._lock:
            self._generation[sandbox_id] = self._generation.get(sandbox_id, 0) + 1
            self._changed.notify_all()

    def chunk(self, sandbox_id: str, chunk_id: str) -> DraftChunk | None:
        with self._lock:
            return next(
                (c for c in self.chunks.get(sandbox_id, []) if c.id == chunk_id), None
            )

    def _answer(self, sandbox_id: str, chunk_id: str, status: str) -> DraftChunk:
        """Mark a pending chunk (the caller holds the lock)."""
        chunks = self.chunks.get(sandbox_id, [])
        for index, chunk in enumerate(chunks):
            if chunk.id == chunk_id:
                if chunk.status != "pending" or sandbox_id not in self.sandboxes:
                    raise DraftNotPending(f"Chunk {chunk_id} is {chunk.status}")
                chunks[index] = replace(chunk, status=status)
                return chunk
        raise DraftNotPending(f"No chunk {chunk_id} in {sandbox_id}")

    def base(self, repositories: Sequence[str] = ()) -> PolicyBase:
        """The base given, its git rules with ``repositories``."""
        return replace(
            self._base,
            rules=tuple(
                replace(rule, repositories=tuple(repositories))
                if rule.access == "git"
                else rule
                for rule in self._base.rules
            ),
        )

    def live_sandboxes(self, container: str | None) -> list[LiveSandbox]:
        with self._lock:
            self.listings += 1
            return sorted(
                (s for s in self.sandboxes.values() if holds(container, s.placement)),
                key=lambda s: s.id,
            )

    def sandbox(self, sandbox_id: str) -> LiveSandbox | None:
        with self._lock:
            return self.sandboxes.get(sandbox_id)

    def write(self, sandbox: LiveSandbox, policy: ComposedSandboxPolicy) -> LiveSandbox:
        with self._lock:
            if sandbox.id in self.failing:
                raise RuntimeError(f"The gateway refused the policy of {sandbox.id}")
            current = self.sandboxes.get(sandbox.id)
            if current is None:
                raise PolicyWriteConflict(f"Sandbox {sandbox.id} is gone")
            if self.conflicts.get(sandbox.id, 0) > 0:
                # Another writer changed it meanwhile.
                self.conflicts[sandbox.id] -= 1
                self.sandboxes[sandbox.id] = replace(
                    current, resource_version=current.resource_version + 1
                )
                raise PolicyWriteConflict(f"Sandbox {sandbox.id} changed")
            if sandbox.resource_version != current.resource_version:
                raise PolicyWriteConflict(f"Sandbox {sandbox.id} changed")
            written = replace(
                current,
                policy_hash=policy.hash,
                repositories=sandbox.repositories,
                resource_version=current.resource_version + 1,
            )
            self.sandboxes[sandbox.id] = written
            self.policies[sandbox.id] = policy
            self.writes.append((sandbox.id, policy.hash))
            return written

    def bind_source(self, source: SandboxPolicySource) -> None:
        self.source = source

    # -- drafts -------------------------------------------------------------------

    def drafts(self, sandbox_id: str) -> list[DraftChunk]:
        with self._lock:
            if sandbox_id not in self.sandboxes:
                return []
            return [c for c in self.chunks.get(sandbox_id, []) if c.status == "pending"]

    def approve_draft(self, sandbox_id: str, chunk: DraftChunk) -> None:
        with self._lock:
            held = next(
                (c for c in self.chunks.get(sandbox_id, []) if c.id == chunk.id), None
            )
            if held is not None and held.review_token != chunk.review_token:
                raise DraftNotPending(f"Chunk {chunk.id}: the review token is stale")
            self._answer(sandbox_id, chunk.id, "approved")
            current = self.sandboxes[sandbox_id]
            # The gateway adds the rule: the sandbox's version moves.
            self.sandboxes[sandbox_id] = replace(
                current, resource_version=current.resource_version + 1
            )
            self.answers.append(("approve", sandbox_id, chunk.id))

    def reject_draft(self, sandbox_id: str, chunk_id: str, reason: str) -> None:
        with self._lock:
            self._answer(sandbox_id, chunk_id, "rejected")
            self.answers.append(("reject", sandbox_id, chunk_id))

    def watch_drafts(self, sandbox_id: str, after_cursor: str = "") -> _Watch:
        with self._lock:
            updates = self._updates.setdefault(sandbox_id, [])
            if after_cursor and after_cursor in updates:
                start = updates.index(after_cursor) + 1
            elif after_cursor:
                start = 0
            else:
                start = len(updates)  # from now
            return _Watch(self, sandbox_id, start, self._generation.get(sandbox_id, 0))

    def gateway_identities(self) -> tuple[str, ...]:
        return self.identities


class _Watch:
    """A watch of one sandbox's draft updates, in memory."""

    def __init__(
        self,
        writer: SandboxPolicyWriterInMemoryAdapter,
        sandbox_id: str,
        start: int,
        generation: int,
    ) -> None:
        self._writer, self._sandbox_id = writer, sandbox_id
        self._next, self._generation = start, generation
        self._closed = False
        self.cursor = ""

    def __iter__(self) -> Iterator[str]:
        writer = self._writer
        with writer._changed:
            writer.watching += 1
        try:
            while True:
                with writer._changed:
                    while True:
                        if self._closed or self._sandbox_id not in writer.sandboxes:
                            return
                        if (
                            writer._generation.get(self._sandbox_id, 0)
                            != self._generation
                        ):
                            raise ConnectionError("The draft stream dropped")
                        updates = writer._updates.get(self._sandbox_id, [])
                        if self._next < len(updates):
                            self.cursor = updates[self._next]
                            self._next += 1
                            break
                        writer._changed.wait(1.0)
                yield self.cursor
        finally:
            with writer._changed:
                writer.watching -= 1

    def close(self) -> None:
        with self._writer._changed:
            self._closed = True
            self._writer._changed.notify_all()
