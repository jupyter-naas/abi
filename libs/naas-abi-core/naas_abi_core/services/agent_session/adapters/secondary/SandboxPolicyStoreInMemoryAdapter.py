"""Sandbox policy documents in this process's memory (tests, development)."""

from __future__ import annotations

import threading
from datetime import datetime

from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    SandboxPolicyDocument,
    SandboxPolicyStore,
)


class SandboxPolicyStoreInMemoryAdapter(SandboxPolicyStore):
    def __init__(self) -> None:
        self._documents: dict[str, SandboxPolicyDocument] = {}
        self._failures: set[tuple[str, str]] = set()
        self._records: dict[str, datetime] = {}
        self._lock = threading.Lock()

    def get(self, container: str) -> SandboxPolicyDocument | None:
        with self._lock:
            return self._documents.get(container)

    def put(self, document: SandboxPolicyDocument) -> SandboxPolicyDocument:
        with self._lock:
            current = self._documents.get(document.container)
            version = current.version if current is not None else 0
            if document.version != version:
                raise StoreConflict(
                    f"The sandbox policy of {document.container} is at another version"
                )
            stored = document.but(version=version + 1)
            self._documents[document.container] = stored
            return stored

    def first_failure(self, sandbox_id: str, policy_hash: str, at: datetime) -> bool:
        with self._lock:
            if (sandbox_id, policy_hash) in self._failures:
                return False
            self._failures.add((sandbox_id, policy_hash))
            return True

    def forget_failures(self, live: set[str]) -> int:
        with self._lock:
            gone = {f for f in self._failures if f[0] not in live}
            self._failures -= gone
            return len(gone)

    def first_record(self, key: str, at: datetime) -> bool:
        with self._lock:
            if key in self._records:
                return False
            self._records[key] = at
            return True

    def unmark_record(self, key: str) -> None:
        with self._lock:
            self._records.pop(key, None)

    def forget_records(self, before: datetime) -> int:
        with self._lock:
            old = [key for key, at in self._records.items() if at < before]
            for key in old:
                del self._records[key]
            return len(old)
