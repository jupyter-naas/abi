"""The rights a request's steps need, on real services (the world of `work_coordinators_test.py`, with a real
notification service as the people's inbox): the work service with a real IAM, on the SQLite and the PostgreSQL
document adapters.

A request needs the rights its person's own action needs. Mia is a Member of the workspace: she may move tasks, but
not approve a stage (`work:ApproveStage`), so she may not move a task from QA to Done herself. Ada is a Workspace Admin,
and a request approver of the project. A request of Mia's coordinator, or of its Master, that moves her task from QA to
Done needs `approve:<column>`: it goes to Mia and to Ada, only Ada approves it, and it runs as Ada's. A step that
approves nothing (a move back, landing off, lifting a hold) is Mia's alone. Ada's own coordinator asks for what Ada may
do: it is hers alone. Each step is checked again for its approver as it runs: an approver who lost the right runs
nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterKey,
    MasterKind,
    MasterRequest,
)
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.work_coordinators_test import (
    ORG,
    WS,
    World,
    wait_for,
)
from naas_abi_core.services.work.tests.work_needs_you_test import (
    _admins,
    _closed,
    _items,
    _live,
    _project,
    _switch,
    _tool,
)
from naas_abi_core.services.work.WorkPorts import NewTask

# The coordinators echo their briefs: only the test's calls act. The people's inbox is a real notification service.
QUIET_WORK_AGENTS = True
NEEDS_YOU_INBOX = True
world = coordinators.world  # the fixture


def _coordinator(world: World, who: str, project: Any) -> str:
    """`who`'s project coordinator, switched on and live: its session."""
    person = world.people[who].id
    key = project_key(project.id, person)
    _switch(world, who, f"project:{project.id}")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    return _live(world, key)


def _task_in_qa(world: World, who: str, project: Any) -> Any:
    with world.as_(who):
        return world.work.create_task(project.id, NewTask("Ship it", stage="qa"))


def _ask(world: World, who: str, session: str, task: Any, steps: list[str]) -> int:
    asked = _tool(
        world,
        who,
        session,
        "coordinator_ask",
        task=task.id,
        steps=steps,
        reason="It is ready.",
    )
    return asked["request"]["id"]


def _listed(world: World, who: str, request: int) -> Any:
    with world.as_(who):
        return next(
            r for r in world.work.list_coordinator_requests(WS) if r.id == request
        )


def _stage(world: World, task: Any) -> str:
    with world.as_("ada"):
        return world.work.get_task(task.id).task.stage


def test_a_member_s_move_over_the_gate_goes_to_the_admins_and_runs_as_the_approver(
    world,
):
    _admins(world)
    project = _project(world)
    task = _task_in_qa(world, "mia", project)
    with world.as_("mia"), pytest.raises(PermissionDeniedError):
        world.work.move_task(task.id, "done")  # her own move: she may not approve
    session = _coordinator(world, "mia", project)

    request = _ask(world, "mia", session, task, ["move:done"])

    mine = _listed(world, "mia", request)
    assert (mine.needs, mine.yours, mine.may_approve) == (
        ("approve:done",),
        True,
        False,
    )
    assert _listed(world, "ada", request).may_approve
    keyed = f"work/{ORG}/request/{request}"
    for who in ("mia", "ada"):
        wait_for(
            lambda who=who: any(i.key == keyed for i in _items(world, who)),
            what=f"{who}'s item",
        )
    with world.as_("mia"), pytest.raises(PermissionDeniedError, match="needs a right"):
        world.work.approve_coordinator_request(WS, request)
    assert _stage(world, task) == "qa"

    with world.as_("ada"):
        settled = world.work.approve_coordinator_request(WS, request)
    assert (settled.state, settled.settled_by) == ("approved", world.people["ada"].id)
    assert _stage(world, task) == "done"
    for who in ("mia", "ada"):
        _closed(world, who, keyed)


@pytest.mark.parametrize("steps", [["move:security"], ["landing:off"], ["lift-hold"]])
def test_a_member_s_step_that_approves_nothing_is_hers_alone(world, steps):
    project = _project(world)
    task = _task_in_qa(world, "mia", project)
    session = _coordinator(world, "mia", project)

    request = _ask(world, "mia", session, task, steps)

    mine = _listed(world, "mia", request)
    assert (mine.needs, mine.may_approve) == ((), True)
    with world.as_("mia"):
        settled = world.work.approve_coordinator_request(WS, request)
    assert settled.state == "approved", settled.outcome


def test_an_admin_s_move_over_the_gate_is_hers_alone(world):
    project = _project(world)
    task = _task_in_qa(world, "ada", project)
    session = _coordinator(world, "ada", project)

    request = _ask(world, "ada", session, task, ["move:done"])

    assert _listed(world, "ada", request).needs == ()
    with world.as_("ada"):
        settled = world.work.approve_coordinator_request(WS, request)
    assert settled.state == "approved"
    assert _stage(world, task) == "done"


def test_an_approver_who_lost_the_right_runs_no_step(world):
    """Ada approves requests on the project, but no longer holds `work:ApproveStage` when she approves: the move is
    refused for her as it runs, and the task stays in QA."""
    _admins(world)
    project = _project(world)
    task = _task_in_qa(world, "mia", project)
    session = _coordinator(world, "mia", project)
    request = _ask(world, "mia", session, task, ["move:done"])
    world.h.grant(
        world.people["ada"].id, statement("Deny", ["work:ApproveStage"], ["*"])
    )

    with world.as_("ada"):
        settled = world.work.approve_coordinator_request(WS, request)

    assert settled.state == "failed"
    ada = world.people["ada"]
    assert f"{ada.name or ada.id} doesn't hold the right it needs (approve:done)" in (
        settled.outcome
    )
    assert _stage(world, task) == "qa"


def _master_request(world: World, project: Any, task: Any, stage: str) -> int:
    """A write of Mia's project coordinator's Master that moves her task, as its Master asks for one."""
    org = world.on_loop(lambda: world.host.organisation(ORG))
    mia = world.people["mia"].id

    async def add() -> MasterRequest:
        return await org.master._requests.add(
            MasterRequest(
                0,
                ApiAction("POST", f"/api/work/tasks/{task.id}/move", {"stage": stage}),
                "It passed QA.",
                datetime.now(UTC),
                master=MasterKey(MasterKind.PROJECT, project.id, mia),
                master_label="web's coordinator's Master",
            )
        )

    return world.on_loop(add).id


def _master_listed(world: World, who: str, request: int) -> Any:
    with world.as_(who):
        return next(
            (r for r in world.work.list_master_requests(WS) if r.id == request), None
        )


def test_a_coordinator_s_master_s_move_over_the_gate_is_listed_and_settled_by_the_approvers(
    world,
):
    """Mia has no role at the organisation, so no Master of her own: her coordinator's Master's request is still hers
    to read, and Ada's to approve."""
    _admins(world)
    project = _project(world)
    task = _task_in_qa(world, "mia", project)
    _coordinator(world, "mia", project)

    request = _master_request(world, project, task, "done")

    mine = _master_listed(world, "mia", request)
    assert mine is not None
    assert (mine.needs, mine.yours, mine.may_approve, mine.may_decline) == (
        ("approve:done",),
        True,
        False,
        True,
    )
    assert mine.master == "web's coordinator's Master"
    theirs = _master_listed(world, "ada", request)
    assert theirs is not None and theirs.may_approve
    assert _master_listed(world, "max", request) is None
    keyed = f"work/{ORG}/master-request/{request}"
    for who in ("mia", "ada"):
        wait_for(
            lambda who=who: any(i.key == keyed for i in _items(world, who)),
            what=f"{who}'s item",
        )
    assert not any(i.key == keyed for i in _items(world, "max"))
    with world.as_("mia"), pytest.raises(PermissionDeniedError, match="needs a right"):
        world.work.approve_master_request(WS, request)

    with world.as_("ada"):
        answered = world.work.approve_master_request(WS, request)

    assert (answered.state, answered.decided_by, answered.error) == (
        "approved",
        world.people["ada"].id,
        None,
    )
    assert _stage(world, task) == "done"
    with world.as_("mia"):
        assert '"stage": "done"' in world.work.read_master_output(WS, request)
    for who in ("mia", "ada"):
        _closed(world, who, keyed)


def test_a_coordinator_s_master_s_move_that_approves_nothing_is_its_person_s(world):
    project = _project(world)
    task = _task_in_qa(world, "mia", project)
    _coordinator(world, "mia", project)

    request = _master_request(world, project, task, "security")

    mine = _master_listed(world, "mia", request)
    assert mine is not None and (mine.needs, mine.may_approve) == ((), True)
    with world.as_("mia"):
        answered = world.work.approve_master_request(WS, request)
    assert (answered.state, answered.error) == ("approved", None)
    assert _stage(world, task) == "security"
