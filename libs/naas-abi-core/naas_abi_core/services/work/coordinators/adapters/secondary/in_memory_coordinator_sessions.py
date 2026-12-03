from naas_abi_core.services.work.coordinators.domain.models import (
    ChatKey,
    CoordinatorKey,
    CoordinatorSession,
)


class InMemoryCoordinatorSessions:
    def __init__(self, *sessions: CoordinatorSession) -> None:
        self._sessions = {s.chat: s for s in sessions}

    async def get(
        self, key: CoordinatorKey, thread: int | None = None
    ) -> CoordinatorSession | None:
        return self._sessions.get(ChatKey(key, thread))

    async def all(self) -> list[CoordinatorSession]:
        return sorted(
            self._sessions.values(), key=lambda s: (s.key.order, s.thread_id or 0)
        )

    async def save(self, session: CoordinatorSession) -> None:
        self._sessions[session.chat] = session
