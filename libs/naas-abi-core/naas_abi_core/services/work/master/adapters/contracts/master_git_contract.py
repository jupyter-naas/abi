"""Generic tests every MasterGit adapter must pass.

Provide a `make` fixture: `make(available=True)` builds the adapter on projects 1 and 2, whose checkouts and the sandbox
of task 44 (in project 2) run git, and print `* main` for `branch --list`; project 9 has none. With `available` False,
their sandboxes can't run git now."""

import pytest

from naas_abi_core.services.work.master.domain.models import (
    GitRun,
    GitUnavailable,
    Place,
    PlaceRefused,
)

CHECKOUT = Place(1, None, "project web's checkout")
SANDBOX = Place(2, 44, "task 44's sandbox (api)")


class MasterGitContract:
    async def test_git_runs_in_a_checkout_and_in_a_task_s_sandbox(self, make):
        git = make()

        for place in (CHECKOUT, SANDBOX):
            result = await git.run(place, GitRun(("branch", "--list"), read=True))
            assert (result.code, result.stdout.strip(), result.timed_out) == (
                0,
                "* main",
                False,
            )

    async def test_a_place_with_no_checkout_is_refused(self, make):
        with pytest.raises(PlaceRefused):
            await make().run(
                Place(9, None, "project gone's checkout"),
                GitRun(("status",), read=True),
            )

    async def test_a_sandbox_that_can_t_run_git_now_says_so(self, make):
        with pytest.raises(GitUnavailable):
            await make(available=False).run(SANDBOX, GitRun(("status",), read=True))
