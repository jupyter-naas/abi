"""Generic tests every RunRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    Caller,
    Origin,
    PlaceWait,
    Role,
    Run,
    RunChanged,
    RunEnd,
    RunStatus,
    StopDue,
    StopKind,
    Tell,
    TellKind,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.store.ops import new_op_id, op_document_id

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)


def run(
    id: str, task_id: int, at: datetime = T0, project_id: int = 3, **changes
) -> Run:
    base = Run(
        id,
        task_id,
        project_id,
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
    status=RunStatus.STOPPED,
    error="the session did not answer the last stop",
    origin=Origin.STARTED,
    session_id="5b1c0a4e-1111-4222-8333-944445555666",
    ended_at=T0 + timedelta(hours=1),
    end_reason="the task left In progress",
    base="main",
    base_remote="origin/main",
    asked_at=T0 + timedelta(minutes=30),
    reminded_at=T0 + timedelta(minutes=58),
    stop_due=StopDue(StopKind.BASE, "the base was refused", "in_progress|x"),
    secret_keys=("TEAM_ANTHROPIC", "BOT_TOKEN"),
    person="usr_ada",
    cloned=True,
)


class RunRepositoryContract:
    async def test_runs_keep_every_field(self, repository):
        saved = await repository.save(ENDED)

        assert saved == ENDED and saved.version > 0
        got = await repository.get("r1")
        assert got == ENDED and got.version == saved.version
        assert await repository.get("nope") is None

    async def test_a_run_that_waits_for_a_place_keeps_its_wait(self, repository):
        start = run("12:r1", 12, status=RunStatus.WAITING)
        start = dataclasses.replace(
            start,
            wait=PlaceWait(
                T0,
                "in_progress",
                entry=True,
                ahead=2,
                asker=Asker(("a", "b"), "sa_1", "coordinator", "login-1"),
                caller=Caller("sa_1", "coordinator"),
            ),
        )
        resume = dataclasses.replace(
            ENDED,
            id="12:r2",
            status=RunStatus.WAITING,
            wait=PlaceWait(
                T0 + timedelta(hours=2),
                "in_progress",
                entry=False,
                ahead=0,
                calling=True,
                tell=Tell(TellKind.BACK, "in_progress", "review", T0),
                end=RunEnd(
                    RunStatus.STOPPED,
                    ENDED.ended_at,
                    ENDED.end_reason,
                    ENDED.reminded_at,
                    ENDED.error,
                    ENDED.asked_at,
                    ENDED.person,
                ),
            ),
        )

        # The person themselves, whose start has no other limit, is not "not known" (`resume` has None).
        assert start.wait is not None
        alone = dataclasses.replace(
            start, id="12:r3", wait=dataclasses.replace(start.wait, caller=Caller())
        )

        for waiting in (start, resume, alone):
            saved = await repository.save(waiting)
            got = await repository.get(waiting.id)
            assert (got, got.wait) == (waiting, waiting.wait)
            assert (got.live, got.ahead) == (True, waiting.wait.ahead)
            await repository.save(
                dataclasses.replace(saved, status=RunStatus.RUNNING, wait=None)
            )
            assert (await repository.get(waiting.id)).wait is None

    async def test_a_run_of_a_stage_change_keeps_its_op_until_marked_real(
        self, repository
    ):
        op = new_op_id()
        run_id = op_document_id(12, 4, op, "run")
        in_flight = run(run_id, 12, op=op, task_version=4, real=False)

        saved = await repository.save(in_flight)
        marked = await repository.save(dataclasses.replace(saved, real=True))

        got = await repository.get(run_id)
        assert got == dataclasses.replace(in_flight, real=True)
        assert got.version == marked.version > saved.version

    async def test_saving_again_updates_every_field_but_its_identity(self, repository):
        saved = await repository.save(run("r1", 12))
        changed = dataclasses.replace(
            ENDED,
            preset=AgentPreset("codex"),
            role=Role.REVIEWS,
            column="perf",
            agent="perf",
            origin=Origin.LINKED,
            base="develop",
            version=saved.version,
        )

        await repository.save(changed)

        assert await repository.get("r1") == changed

    async def test_a_run_saved_since_it_was_read_is_refused(self, repository):
        first = await repository.save(run("r1", 12))
        await repository.save(dataclasses.replace(first, status=RunStatus.RUNNING))

        with pytest.raises(RunChanged):
            await repository.save(dataclasses.replace(first, status=RunStatus.FAILED))
        with pytest.raises(RunChanged):
            await repository.save(run("r1", 12))  # a new run whose id is taken
        assert (await repository.get("r1")).status is RunStatus.RUNNING

    async def test_a_session_comes_back_to_life_when_resumed(self, repository):
        saved = await repository.save(ENDED)
        resumed = dataclasses.replace(
            saved, status=RunStatus.RUNNING, ended_at=None, end_reason=None
        )

        await repository.save(resumed)

        assert await repository.get("r1") == resumed

    async def test_the_sessions_of_a_task_newest_first(self, repository):
        await repository.save(run("old", 12, T0))
        await repository.save(run("new", 12, T0 + timedelta(minutes=5)))
        await repository.save(run("other", 7, T0))
        await repository.save(run("elsewhere", 30, T0, project_id=4))

        assert [r.id for r in await repository.of_task(12)] == ["new", "old"]
        assert await repository.of_task(99) == []
        assert {r.id for r in await repository.of_tasks([12, 30, 99])} == {
            "new",
            "old",
            "elsewhere",
        }
        assert await repository.of_tasks([]) == []
        assert next(r.id for r in await repository.of_project(3)) == "new"
        assert {r.id for r in await repository.of_project(3)} == {"old", "new", "other"}
        assert [r.id for r in await repository.of_project(4)] == ["elsewhere"]

    async def test_the_runs_of_many_tasks_are_newest_first(self, repository):
        await repository.save(run("a", 12, T0))
        await repository.save(run("b", 7, T0 + timedelta(minutes=1)))
        await repository.save(run("c", 12, T0 + timedelta(minutes=2)))

        assert [r.id for r in await repository.of_tasks([7, 12])] == ["c", "b", "a"]

    async def test_live_sessions_of_a_project(self, repository):
        await repository.save(run("starting", 12))
        await repository.save(run("running", 12, status=RunStatus.RUNNING))
        await repository.save(run("needs-you", 7, status=RunStatus.NEEDS_YOU))
        await repository.save(
            run("other-project", 30, project_id=4, status=RunStatus.RUNNING)
        )
        for status in (RunStatus.FAILED, RunStatus.STOPPED, RunStatus.EXITED):
            await repository.save(run(status.value, 7, status=status))

        assert {r.id for r in await repository.live_of_project(3)} == {
            "starting",
            "running",
            "needs-you",
        }
        assert {r.id for r in await repository.live_of_project(4)} == {"other-project"}

    async def test_sessions_can_be_forgotten(self, repository):
        await repository.save(run("r1", 12))

        await repository.delete("r1")
        await repository.delete("r1")

        assert (await repository.get("r1"), await repository.of_task(12)) == (None, [])
