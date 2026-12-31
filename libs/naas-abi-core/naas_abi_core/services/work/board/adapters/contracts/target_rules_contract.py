"""Generic tests every TargetRules adapter must pass. Subclass and provide a `rules` fixture, a `given` fixture: an
async function `given(task_id, build)` that sets up the task's latest build in the adapter's own world, and a
`given_landing` fixture: an async function `given_landing(task_id, landing)` that sets up its latest landing, "landing",
"discarding", "landed", "failed" or None for none.

`build` is "cutting" for a build in a checkout of its own that is starting (cutting its checkout), "resuming" for a
build resumed in its checkout, "running" for one that started in its checkout, "shared" for one starting in the
project's shared checkout, "opening" for a reviewer opening the task's checkout on its branch (a parent's final review),
"reviewing" for a reviewer in the task's checkout, or None for a task the work service never built.

`given_built` fixture: an async function `given_built(task_id, how)` that sets up where the task built:
"own" for a build that worked in a checkout of its own, on a branch, "shared" for one that worked in the project's shared
checkout, "uncut" for one whose checkout was never cut, or None for a task the work service never built."""

import pytest

from naas_abi_core.services.work.board.adapters.secondary.target_refusals import (
    BUILD_CUTTING,
    DISCARDING,
    LANDING,
)
from naas_abi_core.services.work.board.domain.models import Built

# The project of every task that a fixture sets up.
PROJECT = 1


class TargetRulesContract:
    async def test_a_build_cutting_its_worktree_refuses_a_new_branch_with_the_reason(
        self, rules, given
    ):
        await given(12, "cutting")

        assert await rules.refusal(12) == BUILD_CUTTING

    @pytest.mark.parametrize("build", [None, "running", "resuming", "shared"])
    async def test_anything_else_lets_the_branch_change(self, rules, given, build):
        await given(12, build)

        assert await rules.refusal(12) is None

    async def test_each_task_has_its_own_builds(self, rules, given):
        await given(12, "cutting")
        await given(13, "running")

        assert (await rules.refusal(12), await rules.refusal(13)) == (
            BUILD_CUTTING,
            None,
        )

    async def test_refusals_say_it_for_many_tasks_at_once(self, rules, given):
        for task_id, build in (
            (12, "cutting"),
            (13, "running"),
            (14, "cutting"),
            (15, None),
        ):
            await given(task_id, build)

        assert await rules.refusals([12, 13, 15], [PROJECT]) == {12: BUILD_CUTTING}
        assert await rules.refusals([], []) == {}

    @pytest.mark.parametrize("build", ["opening", "reviewing"])
    async def test_a_reviewer_holds_no_branch(self, rules, given, build):
        await given(12, build)

        assert await rules.refusal(12) is None

    async def test_a_landing_under_way_holds_the_branch(self, rules, given_landing):
        await given_landing(12, "landing")
        await given_landing(13, "discarding")

        assert (await rules.landing(12), await rules.landing(13)) == (
            LANDING,
            DISCARDING,
        )

    @pytest.mark.parametrize("landing", [None, "landed", "failed"])
    async def test_a_landing_over_or_none_lets_the_branch_change(
        self, rules, given_landing, landing
    ):
        await given_landing(12, landing)

        assert await rules.landing(12) is None

    async def test_only_a_landing_that_landed_has_landed(self, rules, given_landing):
        for task_id, landing in (
            (12, "landed"),
            (13, "landing"),
            (14, "failed"),
            (15, None),
        ):
            await given_landing(task_id, landing)

        assert [await rules.landed(task_id) for task_id in (12, 13, 14, 15)] == [
            True,
            False,
            False,
            False,
        ]

    async def test_a_build_in_a_checkout_of_its_own_says_its_branch(
        self, rules, given_built
    ):
        await given_built(12, "own")

        assert await rules.built(12) == Built("work/12-t")

    async def test_a_build_in_the_project_s_shared_checkout_has_no_branch(
        self, rules, given_built
    ):
        await given_built(12, "shared")

        assert await rules.built(12) == Built()

    @pytest.mark.parametrize("how", [None, "uncut"])
    async def test_a_task_that_never_built_has_built_nowhere(
        self, rules, given_built, how
    ):
        await given_built(12, how)

        assert await rules.built(12) is None

    async def test_each_task_has_its_own_build(self, rules, given_built):
        await given_built(12, "own")
        await given_built(13, "shared")

        assert [await rules.built(task_id) for task_id in (12, 13, 14)] == [
            Built("work/12-t"),
            Built(),
            None,
        ]
