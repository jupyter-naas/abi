"""What becomes of the sandboxes of a task, through the work service: a real IAM and the `agent_session` service with
the fake ACP agent (the world of `work_runs_test.py`), with sandboxes that hold what a test says.

A sandbox that is the only copy of the work stays until its task is archived or deleted, and the task says so. A person
who loses their last role in the workspace: their agent stops, their keys go, their sandbox stays, and an administrator
of the workspace takes the work over. A member can't, and the administrator gets neither the session nor its chat."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionNotFoundError,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_sandboxes import (
    InMemoryRunSandboxes,
)
from naas_abi_core.services.work.runs.domain.models import SessionFailed
from naas_abi_core.services.work.tests import work_runs_test as runs
from naas_abi_core.services.work.tests.work_runs_test import (
    WS,
    World,
    _started_task,
    sid,
    wait_for,
)
from naas_abi_core.services.work.WorkPorts import WorkInvalid, WorkRefused


class Boxes(InMemoryRunSandboxes):
    """Each session's person is the one the `agent_session` service says."""

    def __init__(self, world: World) -> None:
        super().__init__()
        self._world = world

    async def owner(self, session_id: str) -> str:
        return self._world.agent.store.get_session(session_id).owner


@pytest.fixture
def world(work_store, object_storage, tmp_path):
    made = runs.world.__wrapped__(work_store, object_storage, tmp_path)
    world = next(made)
    boxes = Boxes(world)
    closing = world.work.closing_binding(None)
    assert closing.member is not None
    # This world's host knows no organisations: it takes the workspace for its own.
    member = closing.member
    world.work.host.closing = dataclasses.replace(
        closing,
        sandboxes=boxes,
        member=lambda _, workspace, person: member("org-1", workspace, person),
    )
    try:
        yield world
    finally:
        next(made, None)


project = runs.project


def _boxes(world: World) -> Boxes:
    closing = world.work.host.closing
    assert closing is not None
    boxes = closing.sandboxes
    assert isinstance(boxes, Boxes)
    return boxes


def _check_people(world: World) -> None:
    async def check() -> None:
        await (await world.work.host.workspace(WS)).check_people()

    with as_service_account("engine"):
        world.work.host.run(check)
    world.work.host.run_settled()


def _leaves(world: World, who: str = "mia") -> None:
    world.h.iam.detach_policy(
        "builtin.member",
        world.people[who].id,
        world.h.iam.container("nexus", "workspace", WS),
    )


def _kept(world: World, task_id: int) -> list[Any]:
    with world.as_("ada"):
        return list(world.work.get_task(task_id).kept)


def _left_behind(world: World, project: Any) -> tuple[int, str]:
    """A task whose build ran in Mia's sandbox, and Mia left the workspace."""
    task_id, build = _started_task(world, project)
    session_id = sid(build)
    _boxes(world).without_clone.add(session_id)
    _boxes(world).keys[session_id] = {"CLAUDE", "git"}
    world.release(session_id)
    wait_for(lambda: world.turn_ends(session_id) == ["end_turn"], what="the turn's end")
    with world.as_("ada"):
        _leaves(world)
    _check_people(world)
    return task_id, session_id


def test_a_person_who_left_has_no_agent_and_no_keys_and_their_sandbox_stays(
    world, project
):
    task_id, session_id = _left_behind(world, project)
    assert world.state(session_id) == "stopped"
    assert _boxes(world).keys == {}
    [kept] = _kept(world, task_id)
    assert (kept.agent, kept.why, kept.left) == ("build", "in_work", True)
    assert (kept.only_copy, kept.taking, kept.refused) == (None, False, None)


def test_a_person_with_a_role_left_and_one_iam_does_not_answer_for_keep_their_agent(
    world, project, monkeypatch
):
    task_id, build = _started_task(world, project)
    _check_people(world)
    assert world.state(sid(build)) == "running" and _kept(world, task_id) == []

    with world.as_("ada"):
        _leaves(world)

    def away(*_: Any, **__: Any) -> bool:
        raise RuntimeError("IAM is away")

    monkeypatch.setattr(world.work, "_member", away)
    _check_people(world)
    assert world.state(sid(build)) == "running" and _kept(world, task_id) == []
    monkeypatch.undo()
    _check_people(world)
    wait_for(lambda: world.state(sid(build)) == "stopped", what="the stop")


def test_an_administrator_takes_the_work_over_and_gets_no_session(world, project):
    task_id, session_id = _left_behind(world, project)
    with world.as_("ada"):
        taken = world.work.take_over_work(task_id)
    world.work.host.run_settled()
    assert (taken.task_id, taken.running) == (task_id, False)
    assert (taken.file, taken.branch, taken.left) == (
        f"task-{task_id}-work.tar.gz",
        None,
        (),
    )
    with world.as_("ada"):
        detail = world.work.get_task(task_id)
    ada = world.people["ada"].id
    assert detail.task.owner_id == ada and detail.kept == ()
    assert [f.name for f in detail.files] == [taken.file]
    wait_for(lambda: world.state(session_id) == "closed", what="the close")
    # The session stays Mia's: its administrator reads no chat of it.
    assert world.agent.store.get_session(session_id).owner == world.people["mia"].id
    with world.as_("ada"), pytest.raises((PermissionDeniedError, SessionNotFoundError)):
        world.agent.events(session_id)
    [event] = [e for e in world.audit if type(e).__name__ == "WorkTaskTakenOver"]
    assert str(task_id) in repr(event.__dict__)


@pytest.mark.parametrize(
    ("profile", "name", "email"),
    [
        (
            {"display_name": "Alice <alice@example.com>"},
            "Alice",
            "ada@example.com",
        ),
        ({"display_name": "alice@example.com"}, "ada", "ada@example.com"),
        ({"display_name": "Alice\nMartin"}, "Alice Martin", "ada@example.com"),
        # Only a push needs an email: the work folder is taken over with none.
        ({"display_name": "Alice (alice@example.com)", "email": None}, "Alice", ""),
        ({"display_name": "alice@example.com", "email": None}, None, ""),
    ],
)
def test_a_take_over_names_the_administrator_as_their_agents_commits_do(
    world, project, profile, name, email
):
    task_id, _ = _left_behind(world, project)
    world.h.user("ada", **profile)
    ada = world.people["ada"].id
    with world.as_("ada"):
        taker = world.work._taker()
        world.work.take_over_work(task_id)
        notes = world.work.get_task(task_id).notes
    assert (taker.person, taker.name, taker.email) == (ada, name or ada, email)
    [note] = [n for n in notes if "took over the work" in n.body]
    assert note.body.startswith(f"{name or ada} took over") and "@" not in note.body


def test_a_second_try_adds_no_second_archive(world, project, monkeypatch):
    task_id, _ = _left_behind(world, project)

    async def served() -> Any:
        return (await world.work.host.workspace(WS)).closing

    closing = world.work.host.run(served)

    async def fails(*_: Any) -> None:
        raise ConnectionError("the store does not answer")

    monkeypatch.setattr(closing, "_hand_over", fails)
    with world.as_("ada"), pytest.raises(WorkInvalid, match="is saved"):
        world.work.take_over_work(task_id)
    [kept] = _kept(world, task_id)
    assert "is saved" in kept.refused
    monkeypatch.undo()
    with world.as_("ada"):
        taken = world.work.take_over_work(task_id)
        files = world.work.get_task(task_id).files
    assert [f.name for f in files] == [taken.file]


def test_a_member_does_not_take_work_over(world, project):
    task_id, session_id = _left_behind(world, project)
    with world.as_("max"), pytest.raises(WorkRefused, match="administrator"):
        world.work.take_over_work(task_id)
    with world.as_("vera"), pytest.raises(WorkRefused):
        world.work.take_over_work(task_id)
    assert _boxes(world).saved == [] and world.state(session_id) == "stopped"
    assert not [e for e in world.audit if type(e).__name__ == "WorkTaskTakenOver"]


def test_nothing_is_taken_over_from_a_person_who_is_here(world, project):
    task_id, build = _started_task(world, project)
    with world.as_("ada"), pytest.raises(WorkInvalid):
        world.work.take_over_work(task_id)
    assert world.state(sid(build)) == "running"


def test_the_only_copy_stays_in_done_and_goes_with_an_archive_that_said_so(
    world, project
):
    task_id, build = _started_task(world, project)
    session_id = sid(build)
    _boxes(world).without_clone.add(session_id)
    world.release(session_id)
    wait_for(lambda: world.turn_ends(session_id) == ["end_turn"], what="the turn's end")
    with world.as_("ada"):
        world.work.move_task(task_id, "done")
    world.work.host.run_settled()
    [kept] = _kept(world, task_id)
    assert (kept.why, kept.left) == ("only_copy", False)
    assert world.state(session_id) != "closed"

    with world.as_("vera"), pytest.raises(PermissionDeniedError):
        world.work.check_sandboxes(task_id)
    with world.as_("mia"):
        [asked] = world.work.check_sandboxes(task_id)
        assert (asked.run_id, asked.only_copy) == (build.id, True)
        world.work.archive_task(task_id)
    world.work.host.run_settled()
    wait_for(lambda: world.state(session_id) == "closed", what="the close")
    assert _kept(world, task_id) == []


def test_a_session_closes_once_and_one_that_is_not_read_is_not_known_to_be_closed(
    world, project
):
    _, build = _started_task(world, project)
    session_id = sid(build)
    assert asyncio.run(world.runs.close(session_id))
    assert not asyncio.run(world.runs.close(session_id))
    assert world.state(session_id) == "closed"
    with pytest.raises(SessionFailed):
        asyncio.run(world.runs.close("nope"))
