"""Sandbox policy documents in the Document Service.

The namespace of the sessions (``naas_abi_core.services.agent_session``), used
as the service (``own_storage``). Collection ``sandbox_policies``: one
document per container, id = the container's path, written with
``if_version`` (compare-and-set; 0: create-only). Collection
``sandbox_policy_failures``: one create-only document per sandbox and policy
hash whose write failed, so a failure is recorded once; the reconcile run
deletes those of the sandboxes that are gone (``forget_failures``).
Collection ``sandbox_records``: one create-only mark per record of the
sandbox backend that ABI recorded (OpenShell's OCSF ``metadata.uid``), id =
the sha256 of the key, so a record that comes twice is recorded once; a mark
whose event was not written is removed (``unmark_record``); marks older than
a day are deleted by the receiver, at most once an hour, in a thread of its
own (``forget_records``).
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.sandbox_policy_codec import (
    document_from_data,
    document_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    SandboxPolicyDocument,
    SandboxPolicyStore,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

SANDBOX_POLICIES = "sandbox_policies"
FAILURES = "sandbox_policy_failures"
RECORDS = "sandbox_records"


class SandboxPolicyStoreDocumentAdapter(SandboxPolicyStore):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to the sessions' namespace; the engine binds it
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
                "The agent_session sandbox policy store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(CollectionSpec(name=SANDBOX_POLICIES))
            documents.ensure_collection(CollectionSpec(name=FAILURES))
            documents.ensure_collection(
                CollectionSpec(
                    name=RECORDS,
                    fields=(FieldSpec(name="at", type="datetime", indexed=True),),
                )
            )
            self._ensured = True
        return documents

    def get(self, container: str) -> SandboxPolicyDocument | None:
        try:
            document = self._store().get(SANDBOX_POLICIES, container)
        except DocumentNotFound:
            return None
        found = document_from_data(document.data, document.version)
        return found if found.container == container else None

    def put(self, document: SandboxPolicyDocument) -> SandboxPolicyDocument:
        try:
            stored = self._store().put(
                SANDBOX_POLICIES,
                document.container,
                document_to_data(document),
                if_version=document.version,
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(
                f"The sandbox policy of {document.container} is at another version"
            ) from exc
        return document.but(version=stored.version)

    def first_failure(self, sandbox_id: str, policy_hash: str, at: datetime) -> bool:
        try:
            self._store().put(
                FAILURES,
                f"{sandbox_id}@{policy_hash}",
                {"_schema": 1, "sandbox": sandbox_id, "hash": policy_hash, "at": at},
                if_version=0,
            )
        except VersionConflict:
            return False
        return True

    def forget_failures(self, live: set[str]) -> int:
        store = self._store()
        gone = [
            (document.id, document.version)
            for document in store.iterate(FAILURES)
            if document.data.get("sandbox") not in live
        ]
        forgotten = 0
        for id, version in gone:
            try:
                store.delete(FAILURES, id, if_version=version)
            except (DocumentNotFound, VersionConflict):
                continue  # forgotten meanwhile by another run
            forgotten += 1
        return forgotten

    def first_record(self, key: str, at: datetime) -> bool:
        try:
            self._store().put(
                RECORDS,
                hashlib.sha256(key.encode("utf-8")).hexdigest(),
                {"_schema": 1, "key": key[:300], "at": at},
                if_version=0,
            )
        except VersionConflict:
            return False
        return True

    def unmark_record(self, key: str) -> None:
        try:
            self._store().delete(
                RECORDS, hashlib.sha256(key.encode("utf-8")).hexdigest()
            )
        except DocumentNotFound:
            return

    def forget_records(self, before: datetime) -> int:
        store = self._store()
        forgotten = 0
        for document in store.iterate(RECORDS, where=[("at", "lt", before)]):
            try:
                store.delete(RECORDS, document.id, if_version=document.version)
            except (DocumentNotFound, VersionConflict):
                continue  # forgotten meanwhile by another run
            forgotten += 1
        return forgotten
