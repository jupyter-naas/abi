"""`Runs` until the `agent_session` service's client binds it: every start and resume is refused with a clear error,
and the stage engine records it on the run. No session exists, so there is nothing to prompt, cancel or stop."""

from contextlib import AbstractContextManager, nullcontext

from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    Recipient,
    SessionFailed,
    SessionFailure,
    SessionStart,
    SessionStarted,
    SessionState,
)

NOT_AVAILABLE = "agent sessions are not available"


class RefusingRuns:
    async def start(self, spec: SessionStart) -> SessionStarted:
        raise SessionFailed(NOT_AVAILABLE)

    async def recipient(self, spec: SessionStart) -> Recipient:
        """No session starts, so none gets a secret."""
        return Recipient(None, ())

    async def asker(self, workspace_id: str, project_id: int) -> Asker | None:
        return None

    def follows(self, session_id: str) -> AbstractContextManager[None]:
        return nullcontext()

    async def resume(
        self,
        session_id: str,
        prompt: str,
        task_id: int | None = None,
        effort: str | None = None,
        asker: Asker | None = None,
        ask_right: bool = False,
    ) -> SessionStarted:
        raise SessionFailed(NOT_AVAILABLE)

    async def prompt(self, session_id: str, text: str) -> None:
        raise SessionFailed(NOT_AVAILABLE)

    async def cancel(self, session_id: str) -> None:
        raise SessionFailed(NOT_AVAILABLE)

    async def stop(self, session_id: str) -> None:
        """A session this adapter never started is not running: nothing to stop."""

    async def close(self, session_id: str) -> bool:
        """A session this adapter never started is not running: nothing to close."""
        return False

    async def state(self, session_id: str) -> SessionState | None:
        return None

    async def taken(self, session_id: str) -> bool:
        return False

    async def failure(self, session_id: str) -> SessionFailure | None:
        return None
