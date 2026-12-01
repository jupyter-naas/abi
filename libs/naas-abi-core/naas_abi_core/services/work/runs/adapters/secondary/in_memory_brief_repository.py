import dataclasses
import itertools

from naas_abi_core.services.work.runs.domain.models import (
    Brief,
    BriefStatus,
    RunChanged,
)


def _order(brief: Brief) -> tuple:
    return (brief.requested_at, brief.task_id, brief.session_id)


class InMemoryBriefRepository:
    def __init__(self) -> None:
        self._briefs: dict[tuple[int, str], Brief] = {}
        self._versions = itertools.count(1)

    async def save(self, brief: Brief) -> Brief:
        key = (brief.task_id, brief.session_id)
        there = self._briefs.get(key)
        if brief.version and (there is None or there.version != brief.version):
            raise RunChanged("The brief was saved since it was read: read it again.")
        saved = dataclasses.replace(brief, version=next(self._versions))
        self._briefs[key] = saved
        return saved

    async def of_task(self, task_id: int) -> list[Brief]:
        return sorted(
            (b for b in self._briefs.values() if b.task_id == task_id), key=_order
        )

    async def waiting(self, project_id: int) -> list[Brief]:
        return sorted(
            (
                b
                for b in self._briefs.values()
                if b.project_id == project_id and b.status is BriefStatus.WAITING
            ),
            key=_order,
        )

    async def sending(self, project_id: int) -> list[Brief]:
        return sorted(
            (
                b
                for b in self._briefs.values()
                if b.project_id == project_id and b.status is BriefStatus.SENDING
            ),
            key=_order,
        )
