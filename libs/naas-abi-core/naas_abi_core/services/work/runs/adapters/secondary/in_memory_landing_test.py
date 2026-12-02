import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing import (
    InMemoryLanding,
)
from naas_abi_core.services.work.runs.domain.models import (
    Checkout,
    CommitChange,
    GitRefused,
    GitTimedOut,
    WorkGone,
)

pytestmark = pytest.mark.anyio

PROJECT, TASK = Checkout(1), Checkout(1, 12)


async def test_each_step_is_recorded_with_the_checkout_it_ran_in():
    git = InMemoryLanding()

    await git.rebase(TASK, "main")
    await git.fast_forward(PROJECT, "main", "work/12-x")

    assert git.calls == [
        ("rebase", TASK, "main"),
        ("fast_forward", PROJECT, "main", "work/12-x"),
    ]


async def test_the_step_it_was_told_to_fail_fails_as_git_would():
    with pytest.raises(GitRefused, match="push failed"):
        await InMemoryLanding(fail="push").push(PROJECT, "main")
    with pytest.raises(WorkGone):
        await InMemoryLanding(gone="uncommitted").uncommitted(TASK)
    with pytest.raises(GitTimedOut):
        await InMemoryLanding(fail="fetch_timed_out").fetch_target(
            PROJECT, "origin", "main"
        )


async def test_it_answers_what_it_was_set_up_with():
    change = CommitChange("c0ffee", "app.py", b"x = 1\n")
    git = InMemoryLanding(changes=(change,), heads={"main": "be4e00"})

    assert [c async for c in git.changes(TASK, "main", "work/12-x")] == [change]
    assert (await git.head(PROJECT, "main"), await git.head(PROJECT, "dev")) == (
        "be4e00",
        "0dd5",
    )
    assert await git.tracks(PROJECT, "main") is None
    assert git.asked == [("tracks", PROJECT, "main")]
