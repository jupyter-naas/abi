import dataclasses
from types import SimpleNamespace
from typing import Any, cast

import pytest

from naas_abi_core.services.work.runs.adapters.contracts.run_repository_contract import (
    RunRepositoryContract,
    run,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    RUNS,
    DocumentRunRepository,
    _caller,
    run_data,
    run_of,
)
from naas_abi_core.services.work.runs.domain.builds import cloned
from naas_abi_core.services.work.runs.domain.models import Caller

pytestmark = pytest.mark.anyio


class TestDocumentRunRepository(RunRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentRunRepository(work_store)


async def test_a_run_lives_in_its_task_s_project(work_store):
    repository = DocumentRunRepository(work_store)

    await repository.save(run("r1", 12, project_id=3))

    stored = work_store.documents.get(RUNS.name, "r1")
    assert (stored.data["_partition"], stored.data["project"]) == ("project:3", 3)
    assert stored.data["_schema"] == 1


@pytest.mark.parametrize("keys", [None, (), ("TEAM_ANTHROPIC", "BOT_TOKEN")])
async def test_a_run_keeps_the_names_of_its_session_s_secrets(work_store, keys):
    repository = DocumentRunRepository(work_store)

    await repository.save(dataclasses.replace(run("r1", 12), secret_keys=keys))

    assert (await repository.get("r1")).secret_keys == keys


async def test_a_run_stored_before_its_person_was_recorded_has_none(work_store):
    repository = DocumentRunRepository(work_store)
    saved = await repository.save(run("r1", 12, person="usr_ada", secret_keys=("K",)))
    old = {**run_data(saved), "project": saved.project_id}
    del old["person"], old["secret_keys"]

    read = run_of(cast(Any, SimpleNamespace(id="r1", data=old, version=1)))

    assert (read.person, read.secret_keys) == (None, None)


@pytest.mark.parametrize(("base", "expected"), [("main", True), (None, False)])
async def test_a_run_stored_before_its_clone_was_recorded_cloned_when_it_has_a_base(
    work_store, base, expected
):
    saved = await DocumentRunRepository(work_store).save(run("r1", 12, base=base))
    old = {**run_data(saved), "project": saved.project_id}
    del old["cloned"]

    read = run_of(cast(Any, SimpleNamespace(id="r1", data=old, version=1)))

    assert read.cloned is None and cloned(read) is expected


@pytest.mark.parametrize(
    "stored",
    [
        None,
        {},
        [],
        "sa_1",
        {"account": "sa_1"},
        {"account": None, "name": "coordinator"},
        {"account": "", "name": None},
        {"account": 7, "name": None},
        {"account": "sa_1", "name": 7},
        {"account": "sa_1", "name": None, "more": 1},
    ],
)
def test_the_limits_of_a_wait_that_can_not_be_read_are_not_known(stored):
    """Never read as those of the person alone, which are none."""
    assert _caller(stored) is None


def test_the_limits_of_a_wait_are_read_as_they_were_written():
    for caller in (Caller(), Caller("sa_1"), Caller("sa_1", "coordinator")):
        assert _caller(dataclasses.asdict(caller)) == caller
