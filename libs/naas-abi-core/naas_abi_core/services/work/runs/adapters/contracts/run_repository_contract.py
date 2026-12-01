"""Generic tests every RunRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.runs.domain.models import Origin, Role, Run, RunStatus
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)


def run(id: str, task_id: int, at: datetime = T0, **changes) -> Run:
    base = Run(
        id,
        task_id,
        Role.BUILDS,
        AgentPreset("claude", "opus", "high"),
        RunStatus.STARTING,
        at,
        "in_progress",
        "build",
    )
    return dataclasses.replace(base, **changes)


ENDED = run(
    "r1",
    12,
    branch="work/12-x",
    worktree="/sandbox/web",
    status=RunStatus.STOPPED,
    error="the session did not answer the last stop",
    origin=Origin.STARTED,
    session_id="5b1c0a4e-1111-4222-8333-944445555666",
    folder="/sandbox/web",
    ended_at=T0 + timedelta(hours=1),
    end_reason="the task left In progress",
    base="main",
    base_remote="origin/main",
    asked_at=T0 + timedelta(minutes=30),
    reminded_at=T0 + timedelta(minutes=58),
)


class RunRepositoryContract:
    async def test_runs_keep_every_field(self, repository):
        await repository.save(ENDED)

        assert await repository.get("r1") == ENDED
        assert await repository.get("nope") is None

    async def test_saving_again_updates_every_field_but_its_identity(self, repository):
        await repository.save(run("r1", 12))
        changed = dataclasses.replace(
            ENDED,
            preset=AgentPreset("codex"),
            role=Role.REVIEWS,
            column="perf",
            agent="perf",
            origin=Origin.LINKED,
            base="develop",
        )

        await repository.save(changed)

        assert await repository.get("r1") == changed

    async def test_a_session_comes_back_to_life_when_resumed(self, repository):
        await repository.save(ENDED)
        resumed = dataclasses.replace(
            ENDED, status=RunStatus.RUNNING, ended_at=None, end_reason=None
        )

        await repository.save(resumed)

        assert await repository.get("r1") == resumed

    async def test_the_sessions_of_a_task_newest_first(self, repository):
        await repository.save(run("old", 12, T0))
        await repository.save(run("new", 12, T0 + timedelta(minutes=5)))
        await repository.save(run("other", 7, T0))

        assert [r.id for r in await repository.of_task(12)] == ["new", "old"]
        assert await repository.of_task(99) == []
        assert {r.id for r in await repository.all()} == {"old", "new", "other"}
        assert {r.id for r in await repository.listed()} == {"old", "new", "other"}

    async def test_live_sessions(self, repository):
        await repository.save(run("starting", 12))
        await repository.save(run("running", 12, status=RunStatus.RUNNING))
        await repository.save(run("needs-you", 7, status=RunStatus.NEEDS_YOU))
        for status in (RunStatus.FAILED, RunStatus.STOPPED, RunStatus.EXITED):
            await repository.save(run(status.value, 7, status=status))

        assert {r.id for r in await repository.live()} == {
            "starting",
            "running",
            "needs-you",
        }

    async def test_sessions_can_be_forgotten(self, repository):
        await repository.save(run("r1", 12))

        await repository.delete("r1")
        await repository.delete("r1")

        assert (await repository.get("r1"), await repository.of_task(12)) == (None, [])
