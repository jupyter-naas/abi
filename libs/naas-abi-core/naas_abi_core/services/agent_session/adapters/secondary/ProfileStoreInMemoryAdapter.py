"""Workspace profiles in this process's memory (tests, development)."""

from __future__ import annotations

import threading

from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.ProfilePorts import (
    MAX_PROFILES,
    AgentProfile,
    ProfileStore,
    StoredProfileNotFound,
)


class ProfileStoreInMemoryAdapter(ProfileStore):
    def __init__(self) -> None:
        self._profiles: dict[tuple[str, str], AgentProfile] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(profile: AgentProfile) -> tuple[str, str]:
        if not profile.workspace_id:
            raise ValueError("A stored profile belongs to a workspace")
        return profile.workspace_id, profile.id

    def create(self, profile: AgentProfile) -> AgentProfile:
        key = self._key(profile)
        with self._lock:
            if key in self._profiles:
                raise StoreConflict(f"Profile {profile.id} exists")
            stored = profile.but(version=1)
            self._profiles[key] = stored
            return stored

    def put(self, profile: AgentProfile) -> AgentProfile:
        key = self._key(profile)
        with self._lock:
            current = self._profiles.get(key)
            if current is None or current.version != profile.version:
                raise StoreConflict(f"Profile {profile.id} is at another version")
            stored = profile.but(version=profile.version + 1)
            self._profiles[key] = stored
            return stored

    def get(self, workspace_id: str, profile_id: str) -> AgentProfile:
        with self._lock:
            try:
                return self._profiles[(workspace_id, profile_id)]
            except KeyError:
                raise StoredProfileNotFound(profile_id) from None

    def delete(self, workspace_id: str, profile_id: str, version: int) -> None:
        with self._lock:
            current = self._profiles.get((workspace_id, profile_id))
            if current is None or current.version != version:
                raise StoreConflict(f"Profile {profile_id} is at another version")
            del self._profiles[(workspace_id, profile_id)]

    def list(self, workspace_id: str) -> list[AgentProfile]:
        with self._lock:
            found = [p for (w, _), p in self._profiles.items() if w == workspace_id]
        return sorted(found, key=lambda p: p.id)[:MAX_PROFILES]
