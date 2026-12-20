"""The Masters' git finds a task's sandbox on the real composition (the world of `work_coordinators_test.py`): the
organisation's boards, its task repository and its runs, as the work host composes them, on the SQLite and the
PostgreSQL document adapters. The fake agent's sessions have no sandbox: git on a task says so, by its rule, and on a
task that is not there it says that."""

from __future__ import annotations

from typing import Any

import pytest

from naas_abi_core.services.work.host.master_sandboxes import NO_SANDBOX, NO_TASK
from naas_abi_core.services.work.master.domain.models import (
    GitRun,
    Place,
    PlaceRefused,
)
from naas_abi_core.services.work.master.ports import MasterGit
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.work_coordinators_test import ORG, World
from naas_abi_core.services.work.tests.work_needs_you_test import _project
from naas_abi_core.services.work.WorkPorts import NewTask

QUIET_WORK_AGENTS = True
world = coordinators.world  # the fixture


def _git(world: World) -> MasterGit:
    org = world.on_loop(lambda: world.host.organisation(ORG))
    return org.master._git


def _status(world: World, place: Place) -> Any:
    git = _git(world)

    async def run() -> Any:
        return await git.run(place, GitRun(("status",)))

    return world.on_loop(run)


def test_git_on_a_person_s_task_reads_its_runs_on_the_real_composition(world):
    project = _project(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix the login"))

    with pytest.raises(PlaceRefused, match=NO_SANDBOX.format(task=task.id)[:40]):
        _status(world, Place(project.id, task.id, f"task {task.id}'s sandbox"))


def test_git_on_a_task_that_is_not_there_says_so(world):
    project = _project(world)

    with pytest.raises(PlaceRefused, match=NO_TASK.format(task=999)):
        _status(world, Place(project.id, 999, "task 999's sandbox"))
