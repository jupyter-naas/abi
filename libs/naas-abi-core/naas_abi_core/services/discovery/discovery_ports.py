from typing import Any, Protocol


class RevisionConflict(Exception):
    pass


class RegistryPort(Protocol):
    async def read(self) -> tuple[bytes, int]: ...

    async def compare_and_swap(self, data: bytes, revision: int) -> None: ...


class EventSinkPort(Protocol):
    """Where discovery records its domain events: the engine's ``EventService``
    (``emit``: stamped with the current call, appended as the engine, never
    raising). A blocking call: discovery makes it off its event loop."""

    def emit(self, event: Any) -> Any: ...
