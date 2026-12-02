"""Generic tests every Retargets adapter must pass. Subclass `RetargetsContract` and provide a `harness`
fixture implementing `RetargetsHarness`."""

from typing import Protocol

import pytest

from naas_abi_core.services.work.board.domain.models import (
    InvalidTask,
    Retarget,
    Retargeted,
)
from naas_abi_core.services.work.board.ports import Retargets

WEB = 10  # the project of every task here: its sandbox accepts any branch until told to refuse


class RetargetsHarness(Protocol):
    retargets: Retargets

    async def built(self, task_id: int, base: str) -> None:
        """The task has a build in a checkout of its own, cut from `base`."""

    async def refuse(self, branch: str, reason: str) -> None:
        """The sandbox refuses to move work onto `branch`, saying `reason`."""

    async def base(self, task_id: int) -> str | None:
        """The base the task's latest session says it was cut from."""


class RetargetsContract:
    async def test_a_branch_the_machine_accepts_comes_back_as_the_local_branch_it_lands_on(
        self, harness
    ):
        await harness.built(12, "main")

        assert (
            await harness.retargets.check(
                Retarget(12, WEB, "main", "feat/permission-system")
            )
        ).base == "feat/permission-system"

    async def test_a_branch_only_a_remote_has_lands_on_its_local_branch(self, harness):
        await harness.built(12, "main")

        assert (
            await harness.retargets.check(
                Retarget(12, WEB, "main", "origin/release-2.3")
            )
        ).base == "release-2.3"

    async def test_a_new_branch_says_it_was_made(self, harness):
        await harness.built(12, "main")

        done = await harness.retargets.check(
            Retarget(12, WEB, "main", "feat/new", create=True)
        )

        assert (done.base, done.made is not None) == ("feat/new", True)

    async def test_a_refusal_is_an_invalid_change_with_the_machine_s_reason(
        self, harness
    ):
        await harness.built(12, "main")
        await harness.refuse(
            "release-2.3",
            "release-2.3 doesn't hold 1a2b3c4d5e6f, where work/12-fix started from main.",
        )

        with pytest.raises(
            InvalidTask,
            match="^release-2.3 doesn't hold 1a2b3c4d5e6f, where work/12-fix started from main.$",
        ):
            await harness.retargets.check(Retarget(12, WEB, "main", "release-2.3"))

    async def test_recorded_the_sessions_of_the_task_and_its_subtasks_follow(
        self, harness
    ):
        await harness.built(44, "main")
        await harness.built(55, "main")
        await harness.built(56, "develop")  # another base: never this family's
        change = Retarget(
            44, WEB, "main", "feat/permission-system", subtask_ids=(55, 56)
        )

        await harness.retargets.record(change, Retargeted("feat/permission-system"))

        assert [await harness.base(task_id) for task_id in (44, 55, 56)] == [
            "feat/permission-system",
            "feat/permission-system",
            "develop",
        ]

    async def test_an_undo_never_raises(self, harness):
        await harness.built(12, "main")
        change = Retarget(12, WEB, "main", "feat/new", create=True)

        await harness.retargets.undo(change, await harness.retargets.check(change))
