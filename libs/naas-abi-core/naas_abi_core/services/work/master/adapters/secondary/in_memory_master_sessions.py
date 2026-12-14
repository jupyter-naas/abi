from naas_abi_core.services.work.master.domain.models import MasterKey, MasterSession


class InMemoryMasterSessions:
    def __init__(self, *sessions: MasterSession | None) -> None:
        self._sessions = {
            session.key: session for session in sessions if session is not None
        }

    async def get(self, key: MasterKey) -> MasterSession | None:
        return self._sessions.get(key)

    async def all(self) -> list[MasterSession]:
        return sorted(
            self._sessions.values(),
            key=lambda session: (not session.key.personal, session.key),
        )

    async def save(self, session: MasterSession) -> None:
        self._sessions[session.key] = session
