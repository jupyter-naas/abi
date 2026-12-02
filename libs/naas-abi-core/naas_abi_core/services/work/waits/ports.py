"""Ports of the waits domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`."""

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.waits.domain.models import (
    Facts,
    History,
    On,
    ProjectPlace,
    TaskPlace,
    Uptime,
    Wait,
    WaitSpan,
    WorkSpan,
)


@runtime_checkable
class WaitFacts(Protocol):
    """The board and the agent sessions as they are now, as the wait rules read them."""

    async def facts(self) -> Facts: ...


@runtime_checkable
class WaitHistory(Protocol):
    """Wait spans, each task's working spans, and the API's runs, kept indefinitely. Times are aware; a store gives them
    back in UTC."""

    async def begin(self, at: datetime) -> Uptime | None:
        """Records a run of the API starting `at`, and gives the run before it (None for the first): it was alive until
        its `alive`."""
        ...

    async def alive(self, at: datetime) -> None:
        """The run begun last is alive at `at`."""
        ...

    async def open_waits(self) -> list[WaitSpan]:
        """The waits not closed, oldest first."""
        ...

    async def open(self, wait: Wait, at: datetime) -> None:
        """Opens `wait` at `at`, on `wait.on`. A wait already open under its id is left as it is."""
        ...

    async def close(self, wait_ids: Iterable[str], at: datetime) -> None:
        """Closes these open waits, and their hands, at `at`. Ids not open are left out."""
        ...

    async def hand_over(self, wait_id: str, on: On, at: datetime) -> None:
        """The open wait is on `on` from `at`: its current hand ends there. Nothing when it is on `on` already, or not
        open."""
        ...

    async def working(self) -> list[WorkSpan]:
        """The working spans not ended, one per task."""
        ...

    async def start_work(self, task: TaskPlace, at: datetime) -> None:
        """A task starts working: nothing when it works already."""
        ...

    async def stop_work(self, task_ids: Iterable[int], at: datetime) -> None: ...

    async def history(self, start: datetime, end: datetime) -> History:
        """The waits and working spans that overlap [start, end), open ones included, with every hand of those waits,
        and the runs of the API that overlap them: from the earliest of their starts (or `start`) to `end`, and the
        latest run, whatever its time."""
        ...


@runtime_checkable
class ProjectPlaces(Protocol):
    """The projects the viewer sees, with their names and workspaces'."""

    async def projects(self) -> list[ProjectPlace]: ...
