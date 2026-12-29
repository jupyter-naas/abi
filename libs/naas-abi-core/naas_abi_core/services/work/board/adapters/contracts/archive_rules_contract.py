"""Generic tests every ArchiveRules adapter must pass. Subclass and provide a `rules` fixture, and a `given` fixture:
an async function `given(task_id, landing)` that sets up the task's landing in the adapter's own world.

`landing` is the task's landing status ("landing", "landed", "failed", "conflict", and with its landing off
"not_landed", "discarding" or "discarded"), "starting" for a landing on its way but not recorded yet (the task just
entered Done), "no_repository" for one that landed with nothing to land as its project names no repository, "unlanded" for a build in a checkout that never landed, "shared" for a build in the project's shared checkout, or
None for a task the work service never built."""

import pytest

NOTHING_TO_LAND = [None, "shared"]


class ArchiveRulesContract:
    @pytest.mark.parametrize("landing", ["starting", "landing"])
    async def test_a_landing_on_its_way_refuses_archiving_by_hand_with_the_reason(
        self, rules, given, landing
    ):
        await given(12, landing)

        assert "landing is" in (await rules.refusal(12)).lower()

    async def test_work_being_discarded_refuses_archiving_by_hand_with_the_reason(
        self, rules, given
    ):
        await given(12, "discarding")

        assert "discarded" in (await rules.refusal(12)).lower()

    @pytest.mark.parametrize(
        "landing",
        [
            *NOTHING_TO_LAND,
            "unlanded",
            "landed",
            "no_repository",
            "failed",
            "conflict",
            "not_landed",
            "discarded",
        ],
    )
    async def test_anything_else_can_be_archived_by_hand(self, rules, given, landing):
        await given(12, landing)

        assert await rules.refusal(12) is None

    @pytest.mark.parametrize("landing", [*NOTHING_TO_LAND, "landed", "discarded"])
    async def test_tasks_that_landed_or_had_nothing_to_land_are_archived_automatically(
        self, rules, given, landing
    ):
        await given(12, landing)

        assert await rules.auto_archivable(12)
        assert await rules.finished(12)

    async def test_a_task_that_holds_the_only_copy_of_its_work_is_finished_but_never_archived_automatically(
        self, rules, given
    ):
        await given(12, "no_repository")

        assert await rules.finished(12)
        assert not await rules.auto_archivable(12)

    @pytest.mark.parametrize(
        "landing",
        [
            "starting",
            "landing",
            "failed",
            "conflict",
            "unlanded",
            "not_landed",
            "discarding",
        ],
    )
    async def test_tasks_whose_branch_did_not_land_are_never_archived_automatically(
        self, rules, given, landing
    ):
        """Work kept with landing off waits for you to take what you need, then discard it."""
        await given(12, landing)

        assert not await rules.auto_archivable(12)
        assert not await rules.finished(12)

    async def test_each_task_has_its_own_landing(self, rules, given):
        await given(12, "landing")
        await given(13, "landed")

        assert (await rules.refusal(13), await rules.auto_archivable(13)) == (
            None,
            True,
        )
