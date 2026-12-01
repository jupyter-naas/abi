import dataclasses
from datetime import UTC, datetime

from naas_abi_core.services.work.runs.domain.builds import build_to_land, has_landed
from naas_abi_core.services.work.runs.domain.models import Role, Run, RunStatus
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
