import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.domain.models import Task
from naas_abi_core.services.work.protection.adapters.secondary.board_project_places import (
    branch_chosen,
)

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def task(**fields) -> Task:
    made = Task(1, 1, "Fix login", "", (), "ready", 0.0, (), T0, T0)
    return dataclasses.replace(made, target="release", **fields)


def test_a_task_that_names_a_branch_that_exists_lands_there():
    assert branch_chosen(task()) == "release"
    assert (
        branch_chosen(dataclasses.replace(task(), target="origin/release")) == "release"
    )


def test_a_task_lands_where_its_build_was_cut_from_with_no_branch_chosen():
    built = dataclasses.replace(task(), target=None, base="main")
    assert branch_chosen(built) == "main"
    assert branch_chosen(dataclasses.replace(built, base="origin/main")) == "main"


@pytest.mark.parametrize("base", [None, "main"], ids=["not built", "built"])
@pytest.mark.parametrize(
    "fields",
    [
        {"new_branch": True},  # its build makes it, and pushes to it
        {"parent_id": 7},  # it lands on its family's branch
        {"lands": False},
        {"landed": True},
        {"archived_at": T0},
    ],
    ids=lambda fields: next(iter(fields)),
)
def test_a_branch_agents_push_to_or_nothing_lands_on_is_not_one(fields, base):
    assert branch_chosen(task(base=base, **fields)) is None


def test_a_task_that_names_none_lands_on_its_project_s_branch():
    assert branch_chosen(dataclasses.replace(task(), target=None)) is None
