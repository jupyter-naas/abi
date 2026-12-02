"""Machines and enrol codes in the Document Service.

Namespace ``naas_abi_core.services.agent_session`` (the sessions' own), used as
the service (``own_storage``):

- ``machines``: one document per machine, id ``<machine id>``; written with
  ``if_version``. Indexes ``owner``, ``state``, ``created_at`` and
  ``subject_token`` (a heartbeat finds its machine by it).
- ``machine_codes``: one document per open enrol code, id the SHA-256 of the
  code (never the code), with its owner and expiry. A use is one write at its
  version, so a code enrols one machine at most.
"""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.machine_codec import (
    code_from_data,
    code_to_data,
    machine_from_data,
    machine_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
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
from naas_abi_core.services.document.DocumentPort import (
    MAX_PAGE_SIZE,
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    Predicate,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

MACHINES = "machines"
CODES = "machine_codes"


class MachineStoreDocumentAdapter(MachineStore):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to this adapter's namespace; the engine binds it
        through ``wire_services`` instead."""
        self._documents = documents
        self._ensured = False

    def wire_services(self, services: Any) -> None:
        self._documents = own_storage(services.document.for_namespace(NAMESPACE))
        self._ensured = False

    def _store(self) -> DocumentService:
        documents = self._documents
        if documents is None:
            raise RuntimeError(
                "The agent_session machine store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(
                CollectionSpec(
                    name=MACHINES,
                    fields=(
                        FieldSpec(name="owner", type="string", indexed=True),
                        FieldSpec(name="state", type="string", indexed=True),
                        FieldSpec(name="created_at", type="datetime", indexed=True),
                        FieldSpec(name="subject_token", type="string", indexed=True),
                    ),
                )
            )
            documents.ensure_collection(
                CollectionSpec(
                    name=CODES,
                    fields=(FieldSpec(name="owner", type="string", indexed=True),),
                )
            )
            self._ensured = True
        return documents

    # -- codes ----------------------------------------------------------------------

    def create_code(self, code: StoredEnrolCode) -> StoredEnrolCode:
        try:
            stored = self._store().put(
                CODES, code.digest, code_to_data(code), if_version=0
            )
        except VersionConflict as exc:
            raise StoreConflict("This code exists") from exc
        return code.but(version=stored.version)

    def get_code(self, digest: str) -> StoredEnrolCode:
        try:
            document = self._store().get(CODES, digest)
        except DocumentNotFound:
            raise StoredCodeNotFound(digest[:8]) from None
        return code_from_data(digest, document.data, document.version)

    def put_code(self, code: StoredEnrolCode) -> StoredEnrolCode:
        if code.version < 1:
            raise StoreConflict("This code was never stored")
        try:
            stored = self._store().put(
                CODES, code.digest, code_to_data(code), if_version=code.version
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict("This code is at another version") from exc
        return code.but(version=stored.version)

    def codes_of(self, owner: str) -> list[StoredEnrolCode]:
        return [
            code_from_data(d.id, d.data, d.version)
            for d in self._store().iterate(CODES, where=[("owner", "eq", owner)])
        ]

    def delete_code(self, code: StoredEnrolCode) -> None:
        try:
            self._store().delete(CODES, code.digest, if_version=code.version)
        except (VersionConflict, DocumentNotFound):
            pass  # used or deleted by another call: nothing to do

    # -- machines -------------------------------------------------------------------

    def create_machine(self, machine: Machine) -> Machine:
        try:
            stored = self._store().put(
                MACHINES, machine.id, machine_to_data(machine), if_version=0
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Machine {machine.id} exists") from exc
        return machine.but(version=stored.version)

    def put_machine(self, machine: Machine) -> Machine:
        if machine.version < 1:
            raise StoreConflict(f"Machine {machine.id} was never stored")
        try:
            stored = self._store().put(
                MACHINES,
                machine.id,
                machine_to_data(machine),
                if_version=machine.version,
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(f"Machine {machine.id} is at another version") from exc
        return machine.but(version=stored.version)

    def get_machine(self, machine_id: str) -> Machine:
        try:
            document = self._store().get(MACHINES, machine_id)
        except (DocumentNotFound, ValueError):
            raise StoredMachineNotFound(machine_id) from None
        return machine_from_data(document.data, document.version)

    def find_by_token(self, subject_token: str) -> Machine | None:
        document = self._store().find_one(
            MACHINES, where=[("subject_token", "eq", subject_token)]
        )
        if document is None:
            return None
        return machine_from_data(document.data, document.version)

    def list_machines(
        self,
        *,
        owner: str | None = None,
        state: MachineState | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> MachinePage:
        where: list[Predicate] = []
        if owner is not None:
            where.append(("owner", "eq", owner))
        if state is not None:
            where.append(("state", "eq", state.value))
        page = self._store().find(
            MACHINES,
            where=where,
            order_by=("created_at", "desc"),
            limit=max(1, min(limit, MAX_PAGE_SIZE)),
            cursor=cursor,
        )
        return MachinePage(
            items=[machine_from_data(d.data, d.version) for d in page.items],
            cursor=page.cursor,
        )
