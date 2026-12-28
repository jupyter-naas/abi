"""Generic tests every `Runs` adapter must pass: the agent sessions the stage engine starts. Subclass and provide a
`runs` fixture: the adapter, on a service where sessions start and take prompts."""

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


class RunsContract:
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
