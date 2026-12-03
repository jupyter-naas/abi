"""Machines and enrol codes in this process's memory (tests, development)."""

from __future__ import annotations

import threading

from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.MachinePorts import (
    Machine,
    MachinePage,
    MachineState,
    MachineStore,
    StoredCodeNotFound,
    StoredEnrolCode,
    StoredMachineNotFound,
)


class MachineStoreInMemoryAdapter(MachineStore):
    def __init__(self) -> None:
        self._machines: dict[str, Machine] = {}
        self._codes: dict[str, StoredEnrolCode] = {}
        self._lock = threading.Lock()

    def create_code(self, code: StoredEnrolCode) -> StoredEnrolCode:
        with self._lock:
            if code.digest in self._codes:
                raise StoreConflict("This code exists")
            stored = self._codes[code.digest] = code.but(version=1)
            return stored

    def get_code(self, digest: str) -> StoredEnrolCode:
        with self._lock:
            code = self._codes.get(digest)
        if code is None:
            raise StoredCodeNotFound(digest[:8])
        return code

    def put_code(self, code: StoredEnrolCode) -> StoredEnrolCode:
        with self._lock:
            current = self._codes.get(code.digest)
            if current is None or current.version != code.version:
                raise StoreConflict("This code is at another version")
            stored = self._codes[code.digest] = code.but(version=code.version + 1)
            return stored

    def codes_of(self, owner: str) -> list[StoredEnrolCode]:
        with self._lock:
            return [c for c in self._codes.values() if c.owner == owner]

    def delete_code(self, code: StoredEnrolCode) -> None:
        with self._lock:
            current = self._codes.get(code.digest)
            if current is not None and current.version == code.version:
                del self._codes[code.digest]

    def create_machine(self, machine: Machine) -> Machine:
        with self._lock:
            if machine.id in self._machines:
                raise StoreConflict(f"Machine {machine.id} exists")
            stored = self._machines[machine.id] = machine.but(version=1, online=False)
            return stored

    def put_machine(self, machine: Machine) -> Machine:
        with self._lock:
            current = self._machines.get(machine.id)
            if current is None or current.version != machine.version:
                raise StoreConflict(f"Machine {machine.id} is at another version")
            stored = self._machines[machine.id] = machine.but(
                version=machine.version + 1, online=False
            )
            return stored

    def get_machine(self, machine_id: str) -> Machine:
        with self._lock:
            machine = self._machines.get(machine_id)
        if machine is None:
            raise StoredMachineNotFound(machine_id)
        return machine

    def find_by_token(self, subject_token: str) -> Machine | None:
        with self._lock:
            return next(
                (
                    m
                    for m in self._machines.values()
                    if m.subject_token == subject_token
                ),
                None,
            )

    def list_machines(
        self,
        *,
        owner: str | None = None,
        state: MachineState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> MachinePage:
        with self._lock:
            found = [
                m
                for m in self._machines.values()
                if (owner is None or m.owner == owner)
                and (state is None or m.state == state)
            ]
        found.sort(key=lambda m: (m.created_at, m.id), reverse=True)
        start = int(cursor) if cursor else 0
        end = start + max(1, limit)
        return MachinePage(
            items=found[start:end], cursor=str(end) if end < len(found) else None
        )
