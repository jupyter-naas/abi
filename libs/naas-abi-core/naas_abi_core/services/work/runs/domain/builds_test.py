import dataclasses
from datetime import UTC, datetime

from naas_abi_core.services.work.runs.domain.builds import (
    build_to_land,
    cut_from,
    has_landed,
)
from naas_abi_core.services.work.runs.domain.models import (
    Role,
    Run,
    RunStatus,
    TaskInfo,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)


def build(run_id: str, minute: int = 0, **changes) -> Run:
    run = Run(
        run_id,
        12,
        10,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STOPPED,
        T0.replace(minute=minute),
        "in_progress",
        "build",
        branch="work/12-x",
        session_id=f"s-{run_id}",
        base="main",
    )
    return dataclasses.replace(run, **changes)


NEVER_CUT = {"status": RunStatus.FAILED, "session_id": None, "base": None}


def test_the_build_to_land_is_the_latest_build_that_cut_its_branch():
    first = build("first")
    failed = build("failed", 5, **NEVER_CUT)

    assert build_to_land([failed, first]) == first


def test_a_build_that_failed_once_its_branch_was_cut_is_the_build_to_land():
    cut_then_failed = build("cut", status=RunStatus.FAILED, session_id=None)

    assert build_to_land([cut_then_failed]) == cut_then_failed


def test_a_task_whose_only_build_never_cut_its_branch_has_nothing_to_land_and_has_landed_in_done():
    failed = build("failed", **NEVER_CUT)

    assert build_to_land([failed]) is None
    assert has_landed("done", None, [failed], "done")
    assert not has_landed("done", None, [build("ok")], "done")


def info(**changes) -> TaskInfo:
    return dataclasses.replace(TaskInfo(12, 10, "x", "", (), {}), **changes)


def test_a_task_s_work_is_cut_from_its_base_its_target_or_the_default_branch():
    assert cut_from(info(base="a", target="b"), None, "main") == ("a",)
    assert cut_from(info(target="b"), None, "main") == ("b",)
    assert cut_from(info(), None, "main") == ("main",)
    assert cut_from(info(), None, None) == (None,)  # the repository's own default


def test_a_new_branch_s_work_is_cut_from_the_branch_it_is_made_from():
    """The new branch itself is not on the forge, or is there at the task's own head."""
    new = info(new_branch=True, target="login", base="login")

    assert cut_from(
        dataclasses.replace(new, made_from="old", new_from="other"), None, "main"
    ) == ("old",)
    assert cut_from(dataclasses.replace(new, new_from="dev"), None, "main") == ("dev",)
    assert cut_from(new, None, "main") == ("main",)


def test_a_subtask_s_work_is_cut_from_its_family_branch_else_from_where_that_is_cut():
    subtask = info(parent_id=31, base="work/31-x", family_branch="work/31-x")
    parent = info(family_branch="work/31-x", target="develop")

    assert cut_from(subtask, parent, "main") == ("work/31-x", "develop")
    new = dataclasses.replace(
        parent, target="big", base="big", new_branch=True, made_from="develop"
    )
    assert cut_from(subtask, new, "main") == ("work/31-x", "develop")
    unknown = dataclasses.replace(parent, target=None)
    assert cut_from(subtask, unknown, None) == ("work/31-x", None)
    # A family from before family branches lands on its parent's base.
    old = info(parent_id=31, base="develop")
    assert cut_from(old, info(base="develop"), "main") == ("develop",)
