"""Generic tests every BriefRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    Brief,
    BriefStatus,
    RunChanged,
)

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)


def brief(task_id: int, at: datetime = T0, **changes) -> Brief:
    return dataclasses.replace(
        Brief(task_id, 10, "session-1", BriefStatus.WAITING, at), **changes
    )


class BriefRepositoryContract:
    async def test_briefs_keep_every_field(self, repository):
        sent = brief(
            12,
            session_id="session-3",
            status=BriefStatus.SENT,
            sent_at=T0 + timedelta(seconds=40),
        )
        failed = brief(
            12,
            T0 + timedelta(minutes=1),
            status=BriefStatus.FAILED,
            error="The agent is gone.",
        )
        sending = brief(
            12,
            T0 + timedelta(minutes=3),
            session_id="session-5",
            status=BriefStatus.SENDING,
        )

        for each in (sent, failed, sending):
            await repository.save(each)

        assert await repository.of_task(12) == [sent, failed, sending]

    async def test_each_agent_of_a_task_keeps_only_its_latest_brief(self, repository):
        await repository.save(brief(12, T0))
        await repository.save(brief(12, T0, session_id="session-9"))

        await repository.save(
            brief(
                12,
                T0 + timedelta(minutes=5),
                status=BriefStatus.SENT,
                sent_at=T0,
            )
        )

        assert await repository.of_task(12) == [
            brief(12, T0, session_id="session-9"),
            brief(12, T0 + timedelta(minutes=5), status=BriefStatus.SENT, sent_at=T0),
        ]
        assert await repository.of_task(7) == []

    async def test_waiting_briefs_of_a_project_oldest_first(self, repository):
        await repository.save(brief(12, T0 + timedelta(minutes=1)))
        await repository.save(brief(7, T0))
        await repository.save(brief(9, T0, status=BriefStatus.SENT, sent_at=T0))
        await repository.save(brief(3, T0, status=BriefStatus.FAILED, error="x"))
        await repository.save(brief(5, T0, status=BriefStatus.SENDING))
        await repository.save(brief(8, T0, project_id=20))

        assert [b.task_id for b in await repository.waiting(10)] == [7, 12]
        assert [b.task_id for b in await repository.waiting(20)] == [8]

    async def test_a_brief_no_longer_waits_once_sent(self, repository):
        await repository.save(brief(12))

        await repository.save(brief(12, status=BriefStatus.SENT, sent_at=T0))

        assert await repository.waiting(10) == []

    async def test_a_save_carries_its_new_version_and_a_stale_one_is_refused(
        self, repository
    ):
        saved = await repository.save(brief(12))
        sending = await repository.save(
            dataclasses.replace(saved, status=BriefStatus.SENDING)
        )

        assert saved.version > 0 and sending.version > saved.version
        with pytest.raises(RunChanged):
            await repository.save(dataclasses.replace(saved, status=BriefStatus.SENT))
        [kept] = await repository.of_task(12)
        assert (kept.status, kept.version) == (BriefStatus.SENDING, sending.version)

    async def test_briefs_being_sent_of_a_project(self, repository):
        await repository.save(brief(12, status=BriefStatus.SENDING))
        await repository.save(brief(7))
        await repository.save(brief(8, project_id=20, status=BriefStatus.SENDING))

        assert [b.task_id for b in await repository.sending(10)] == [12]
