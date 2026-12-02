from naas_abi_core.services.work.board.adapters.secondary.target_refusals import (
    BUILD_CUTTING,
)


def test_a_build_cutting_the_worktree_says_the_branch_can_t_change_and_why():
    assert (
        BUILD_CUTTING
        == "Its build is cutting the checkout right now: the branch it lands on can't change any more."
    )
