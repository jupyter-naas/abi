"""A run that did not start does not block the landing of its task, and the secret scan is never skipped: from end to
end, on `tests/landing_world.py` with a secret service, so with the scan as the engine binds it (`RunSecretKeys` and
`SecretServiceScan`).

The agents' profile names the organisation's key. `grace`, an admin of the workspace, may use it; `ada`, an admin too,
may not, and she moves the tasks. A start has no session when:

- it was refused (its profile is gone, say): no agent ran, so no key was given, and the task lands with the
  keys of the runs that did start;
- its result is not known (its answer was lost, or the work service restarted meanwhile): its agent may run with the
  key, so the branch is scanned for it, also once `grace` lost the right and the profile no longer names it.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import AgentSessionError
from naas_abi_core.services.agent_session.tests.support import FAKE, catalog
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests.landing_world import (
    FIRST,
    MAIN,
    WS,
    InMemoryForge,
    World,
    builds,
    ended,
    in_qa,
    landing_world,
    project_on,
    uses_the_features,
)
from naas_abi_core.services.work.WorkPorts import NewTask

REPOSITORY = "acme/web"
KEY = "ORGANISATION_MODEL_KEY"
# Built at run time: a value shaped like a key, never one in the source.
VALUE = "-".join(("sk", "test", "4f9c2a7e1b8d6053", "a1b2c3d4e5f60718"))  # noqa: FLY002
LEAKED = f"KEY = '{VALUE}'\n"


@pytest.fixture
def world(work_store, object_storage, tmp_path) -> Iterator[World]:
    forges = SourceControlWorld()
    with landing_world(
        work_store,
        object_storage,
        tmp_path,
        forges.source_control,
        InMemoryForge(forges),
        given={KEY: VALUE},
    ) as world:
        grace = world.people["grace"] = world.h.user("grace")
        workspace = world.h.register(WS)
        world.h.attach("builtin.admin", grace.id, workspace)
        uses_the_features(world.h, grace.id, workspace)
        world.h.grant(
            grace.id, statement("Allow", ["secret:Use"], [f"abi:secret:secret/{KEY}"])
        )
        yield world


def ready(world: World) -> int:
    project_id = project_on(world, REPOSITORY)
    with world.as_ada():
        return world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id


def not_started(world: World, task_id: int, error: str) -> None:
    """`grace` moves the task into In progress; its build ends with no session, and says `error`."""
    with world.h.as_(world.people["grace"]):
        world.work.move_task(task_id, "in_progress")

    def failed() -> bool:
        run = world.run_of(task_id)
        return run is not None and run.status == "failed"

    world.wait(failed, "the start to fail")
    run = world.run_of(task_id)
    assert run is not None and run.session_id is None
    assert run.error is not None and error in run.error


def refused(world: World, task_id: int) -> None:
    def no_profile(**asked: Any) -> Any:
        raise AgentSessionError("This profile is gone")

    with replaced(world, no_profile):
        not_started(world, task_id, "This profile is gone")


def unanswered(world: World, task_id: int) -> None:
    """The start's answer is lost: its agent runs, with the key, and the work service does not know it."""
    start = world.agent.start

    def lost(**asked: Any) -> Any:
        start(**asked)
        raise TimeoutError("no answer")

    with replaced(world, lost):
        not_started(world, task_id, "did not answer")


def cut_short(world: World, task_id: int) -> None:
    """The work service restarts while the start is on its way: its agent runs, with the key, all the same."""
    start = world.agent.start
    asked_now, go_on, done = threading.Event(), threading.Event(), threading.Event()

    def held(**asked: Any) -> Any:
        asked_now.set()
        go_on.wait(world.times.wait)
        try:
            return start(**asked)
        finally:
            done.set()

    with replaced(world, held):
        with world.h.as_(world.people["grace"]):
            world.work.move_task(task_id, "in_progress")
        assert asked_now.wait(world.times.wait)
        world.host.stop(timeout=0.1)
        go_on.set()
        assert done.wait(world.times.wait)
    world.host.start()
    world.wait(lambda: world.host.serving, "the work lease")
    run = world.run_of(task_id)
    assert run is not None and (run.status, run.session_id) == ("failed", None)
    assert run.error == "The work service restarted while it was starting."


@contextlib.contextmanager
def replaced(world: World, start: Callable[..., Any]) -> Iterator[None]:
    original = world.agent.start
    world.agent.start = start  # type: ignore[method-assign]
    try:
        yield
    finally:
        world.agent.start = original  # type: ignore[method-assign]


def starts_again(world: World, task_id: int, person: str) -> None:
    with world.h.as_(world.people[person]):
        world.work.start_run(task_id, "build")


def the_key_is_gone_from_the_profile_and_from_its_person(world: World) -> None:
    """What the scan could read now says nothing of the key: `grace` may not use it, and the profile names none."""
    world.h.grant(
        world.people["grace"].id,
        statement("Deny", ["secret:Use"], [f"abi:secret:secret/{KEY}"]),
    )
    edited = catalog(FAKE)
    world.agent.profiles.programs = edited.programs
    world.agent.profiles.builtins = edited.builtins


def scanned(world: World) -> list[dict[str, Any]]:
    records = world.work._history.records  # type: ignore[union-attr]
    return [attributes for _, action, attributes in records if action == "scan_branch"]


def lands(world: World, task_id: int) -> None:
    """`ada` moves the task to QA, where its pull request opens at the head that is reviewed, then to Done."""
    merges = world.merges()
    in_qa(world, task_id)
    world.move(task_id, "done")
    ended(world, task_id, "landed")
    assert merges and world.forge.file(REPOSITORY, MAIN, world.path) == FIRST
    ada = world.people["ada"].id
    scans = scanned(world)
    assert scans and all(s["keys"] == [KEY] and s["person"] == ada for s in scans)


def stops(world: World, task_id: int) -> None:
    """`ada` moves the task to QA: the scan finds the key's value, no pull request opens, nothing merges, and the task
    goes back to its builder."""
    merges = world.merges()
    world.move(task_id, "security", "qa")

    def said() -> str | None:
        record = world.landing(task_id).pull_request
        return record.reason if record is not None else None

    reason = world.wait(said, "the pull request refused")
    assert KEY in reason and world.path in reason and VALUE not in reason
    assert world.landing(task_id).pull_request.number is None and merges == []
    assert world.forge.file(REPOSITORY, MAIN, world.path) is None
    assert scanned(world)[-1]["found"] == [KEY]
    world.wait(lambda: world.stage(task_id) == "in_progress", "the task sent back")


def test_a_refused_start_then_a_good_run_lands_for_an_admin_who_may_not_use_the_key(
    world: World,
):
    task_id = ready(world)
    refused(world, task_id)
    starts_again(world, task_id, "grace")
    builds(world, task_id, REPOSITORY)
    lands(world, task_id)


def test_a_refused_start_does_not_hide_a_key_that_the_good_run_leaked(world: World):
    task_id = ready(world)
    refused(world, task_id)
    starts_again(world, task_id, "grace")
    builds(world, task_id, REPOSITORY, LEAKED)
    stops(world, task_id)


@pytest.mark.parametrize("not_known", [unanswered, cut_short])
def test_a_start_with_no_known_result_is_scanned_for_its_key_and_a_clean_branch_lands(
    world: World, not_known: Callable[[World, int], None]
):
    task_id = ready(world)
    not_known(world, task_id)
    the_key_is_gone_from_the_profile_and_from_its_person(world)
    starts_again(world, task_id, "ada")
    builds(world, task_id, REPOSITORY)
    lands(world, task_id)


@pytest.mark.parametrize("not_known", [unanswered, cut_short])
def test_a_start_with_no_known_result_stops_a_branch_that_holds_its_key(
    world: World, not_known: Callable[[World, int], None]
):
    task_id = ready(world)
    not_known(world, task_id)
    the_key_is_gone_from_the_profile_and_from_its_person(world)
    starts_again(world, task_id, "ada")
    builds(world, task_id, REPOSITORY, LEAKED)
    stops(world, task_id)
