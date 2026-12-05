"""Workspace profiles in the Document Service.

The namespace of the sessions (``naas_abi_core.services.agent_session``), used
as the service (``own_storage``). Collection ``profiles``: one document per
workspace profile, id ``<workspace id>:<profile id>``, written with
``if_version`` (compare-and-set); index ``workspace_id``.
"""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.profile_codec import (
    agent_profile_from_data,
    agent_profile_to_data,
    profile_id_of,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.ProfilePorts import (
    MAX_PROFILES,
    AgentProfile,
    ProfileStore,
    StoredProfileNotFound,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

PROFILES = "profiles"


class ProfileStoreDocumentAdapter(ProfileStore):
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
                "The agent_session profile store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(
                CollectionSpec(
                    name=PROFILES,
                    fields=(
                        FieldSpec(name="workspace_id", type="string", indexed=True),
                    ),
                )
            )
            self._ensured = True
        return documents

    @staticmethod
    def _id(profile: AgentProfile) -> str:
        if not profile.workspace_id:
            raise ValueError("A stored profile belongs to a workspace")
        return profile_id_of(profile.workspace_id, profile.id)

    def create(self, profile: AgentProfile) -> AgentProfile:
        try:
            stored = self._store().put(
                PROFILES,
                self._id(profile),
                agent_profile_to_data(profile),
                if_version=0,
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Profile {profile.id} exists") from exc
        return profile.but(version=stored.version)

    def put(self, profile: AgentProfile) -> AgentProfile:
        if profile.version < 1:
            raise StoreConflict(f"Profile {profile.id} was never stored")
        try:
            stored = self._store().put(
                PROFILES,
                self._id(profile),
                agent_profile_to_data(profile),
                if_version=profile.version,
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(f"Profile {profile.id} is at another version") from exc
        return profile.but(version=stored.version)

    def get(self, workspace_id: str, profile_id: str) -> AgentProfile:
        try:
            document = self._store().get(
                PROFILES, profile_id_of(workspace_id, profile_id)
            )
        except DocumentNotFound:
            raise StoredProfileNotFound(profile_id) from None
        profile = agent_profile_from_data(document.data, document.version)
        if profile.workspace_id != workspace_id or profile.id != profile_id:
            raise StoredProfileNotFound(profile_id)
        return profile

    def delete(self, workspace_id: str, profile_id: str, version: int) -> None:
        try:
            self._store().delete(
                PROFILES, profile_id_of(workspace_id, profile_id), if_version=version
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(f"Profile {profile_id} is at another version") from exc

    def list(self, workspace_id: str) -> list[AgentProfile]:
        page = self._store().find(
            PROFILES,
            where=[("workspace_id", "eq", workspace_id)],
            limit=MAX_PROFILES,
        )
        found = [agent_profile_from_data(d.data, d.version) for d in page.items]
        return sorted(
            (p for p in found if p.workspace_id == workspace_id), key=lambda p: p.id
        )
