"""Generic tests every `Runs` adapter must pass: the agent sessions the stage engine starts. Subclass and provide a
`runs` fixture: the adapter, on a service where sessions start and take prompts, and whose projects name a repository.
`StartContract` is what a start reports of the clone; its `without_repository` fixture is an adapter whose projects name
none."""

import dataclasses
from typing import Any

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionFailed,
    SessionStart,
    SessionState,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset


def spec(run_id: str = "r1", **changes: Any) -> SessionStart:
    base = SessionStart(
        run_id=run_id,
        workspace_id="acme",
        project_id=10,
        task_id=12,
        agent="build",
        phase=Phase.BUILD,
        preset=AgentPreset("claude"),
        label="12 Fix the login",
        brief="Build the task.",
        branch="work/12-fix-the-login",
        base="main",
    )
    return dataclasses.replace(base, **changes)


FAMILY = "work/7-big-job"


class StartContract:
    """What a start reports of the branch it cut: what the landing of a task reads (`Run.base`, `Run.cloned`)."""

    async def test_a_build_records_the_base_it_was_cut_from(self, runs):
        started = await runs.start(spec(base_remote="origin/main"))

        assert started.cloned
        assert (started.base, started.base_remote, started.family_base) == (
            "main",
            "origin/main",
            None,
        )

    async def test_a_subtask_s_build_records_its_family_branch_as_its_base(self, runs):
        """Where it lands. The family branch has no remote branch that it is behind of: the forge makes it."""
        started = await runs.start(spec(family=FAMILY, base_remote="origin/main"))

        assert started.cloned
        assert (started.base, started.base_remote, started.family_base) == (
            FAMILY,
            None,
            "main",
        )

    async def test_a_subtask_s_build_with_no_base_records_its_family_branch(self, runs):
        started = await runs.start(spec(family=FAMILY, base=None))

        assert (started.cloned, started.base, started.family_base) == (
            True,
            FAMILY,
            None,
        )

    async def test_a_build_on_a_new_branch_records_what_it_is_made_from(self, runs):
        started = await runs.start(
            spec(base="12-new", new_branch=True, new_from="develop")
        )

        assert (started.base, started.made_from) == ("12-new", "develop")

    async def test_with_no_repository_a_build_records_no_base_and_no_clone(
        self, without_repository
    ):
        for asked in (spec("r1"), spec("r2", family=FAMILY)):
            started = await without_repository.start(asked)

            assert not started.cloned
            assert (started.base, started.base_remote, started.family_base) == (
                None,
                None,
                None,
            )

    async def test_whether_a_start_would_clone_is_told_before_it(
        self, runs, without_repository
    ):
        assert (await runs.recipient(spec())).clones
        assert not (await runs.recipient(spec(branch=None, base=None))).clones
        assert not (await without_repository.recipient(spec())).clones


class RunsContract(StartContract):
    async def test_a_started_session_runs_its_brief(self, runs):
        started = await runs.start(spec())

        assert started.session_id
        assert await runs.state(started.session_id) in (
            SessionState.STARTING,
            SessionState.RUNNING,
            SessionState.IDLE,
            SessionState.WAITING,
        )

    async def test_a_start_repeated_with_the_same_run_gives_the_same_session(
        self, runs
    ):
        first = await runs.start(spec("r1"))
        again = await runs.start(spec("r1"))
        other = await runs.start(spec("r2"))

        assert again.session_id == first.session_id
        assert other.session_id != first.session_id

    async def test_whom_a_start_is_for_is_told_before_it_and_starts_nothing(self, runs):
        to = await runs.recipient(spec())

        assert to.person and to.secret_keys is not None
        started = await runs.start(spec())
        assert await runs.state(started.session_id) is not None

    async def test_a_stopped_session_is_closed_and_a_second_stop_does_nothing(
        self, runs
    ):
        started = await runs.start(spec())

        await runs.stop(started.session_id)
        await runs.stop(started.session_id)

        assert await runs.state(started.session_id) is SessionState.CLOSED

    async def test_a_stopped_session_takes_no_prompt_until_it_is_resumed(self, runs):
        started = await runs.start(spec())
        await runs.stop(started.session_id)

        with pytest.raises(SessionFailed):
            await runs.prompt(started.session_id, "Carry on.")
        resumed = await runs.resume(started.session_id, "Carry on.")

        assert resumed.session_id == started.session_id
        assert not (await runs.state(started.session_id)).ended

    async def test_a_closed_session_never_resumes_and_a_second_close_does_nothing(
        self, runs
    ):
        """For good, whether it runs or is stopped: its sandbox goes with it."""
        for run_id, stopped in (("r1", False), ("r2", True)):
            started = await runs.start(spec(run_id))
            if stopped:
                await runs.stop(started.session_id)
            assert await runs.close(started.session_id)
            assert not await runs.close(started.session_id)
            with pytest.raises(SessionFailed):
                await runs.resume(started.session_id, "Carry on.")
        with pytest.raises(SessionFailed):  # not read: not known to be closed
            await runs.close("nope")

    async def test_an_unknown_session_is_none_and_refuses_everything(self, runs):
        assert await runs.state("nope") is None
        for call in (
            runs.prompt("nope", "hi"),
            runs.resume("nope", "hi"),
            runs.cancel("nope"),
            runs.stop("nope"),
        ):
            with pytest.raises(SessionFailed):
                await call

    async def test_a_cancelled_turn_leaves_the_session_open(self, runs):
        started = await runs.start(spec())

        await runs.cancel(started.session_id)

        assert not (await runs.state(started.session_id)).ended
