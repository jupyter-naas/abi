"""Sandboxes and their policies in this process's memory (tests).

``add`` makes a sandbox; ``conflicts`` makes the next writes of one lose their
compare-and-set (as when an approval changes the sandbox meanwhile);
``failing`` makes every write of one fail; ``identities`` are the names
under which the backend's records name ABI's own calls."""

from __future__ import annotations

import threading
from dataclasses import replace

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ComposedSandboxPolicy,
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

    def add(
        self,
        sandbox_id: str,
        placement: Placement,
        *,
        owner: str = "",
        policy_hash: str = "",
        backend_id: str = "",
    ) -> LiveSandbox:
        sandbox = LiveSandbox(
            id=sandbox_id,
            placement=placement,
            owner=owner,
            policy_hash=policy_hash,
            resource_version=1,
            backend_id=backend_id,
        )
        with self._lock:
            self.sandboxes[sandbox_id] = sandbox
        return sandbox

    def remove(self, sandbox_id: str) -> None:
        with self._lock:
            self.sandboxes.pop(sandbox_id, None)

    def base(self) -> PolicyBase:
        return self._base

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
                resource_version=current.resource_version + 1,
            )
            self.sandboxes[sandbox.id] = written
            self.policies[sandbox.id] = policy
            self.writes.append((sandbox.id, policy.hash))
            return written

    def bind_source(self, source: SandboxPolicySource) -> None:
        self.source = source

    def gateway_identities(self) -> tuple[str, ...]:
        return self.identities
