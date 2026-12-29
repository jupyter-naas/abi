"""Which branch a task's changes are compared with, on the in-memory forges: the first of the branches its work was cut
from that the forge has. The limits, the rounds and the IAM checks are in `WorkService_changes_test.py`."""

import pytest

from naas_abi_core.services.work.host.task_changes import forge_changes
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.domain.models import ChangesPlace
from naas_abi_core.services.work.WorkPorts import WorkInvalid, WorkUnavailable

BRANCH = "work/12-two"
FAMILY = "work/11-job"
PLACE = ChangesPlace(BRANCH, (FAMILY, "develop"))


@pytest.fixture
def forges() -> SourceControlWorld:
    return SourceControlWorld()


@pytest.fixture(params=("acme/web", "github:acme/web"), ids=("default", "named"))
def repository(request, forges: SourceControlWorld) -> str:
    return forges.repository(request.param)


def read(forges: SourceControlWorld, repository: str, place=PLACE, since=None):
    """The base, the commit it was at, and the files."""
    found = forge_changes(forges.source_control, 12, repository, place, since)
    return found.base, found.base_commit, [f.path for f in found.files]


def test_the_first_branch_that_the_forge_has_is_the_base(forges, repository):
    """A sibling landed on the family branch: its file is not this task's."""
    forges.push(repository, "develop", {"base.py": "x = 1\n"})
    landed = forges.push(repository, FAMILY, {"one.py": "one\n"}, "develop")
    forges.push(repository, BRANCH, {"two.py": "two\n"}, FAMILY)

    assert read(forges, repository) == (FAMILY, landed, ["two.py"])


def test_the_next_branch_is_the_base_while_the_forge_lacks_the_first(
    forges, repository
):
    base = forges.push(repository, "develop", {"base.py": "x = 1\n"})
    forges.push(repository, BRANCH, {"two.py": "two\n"}, "develop")

    assert read(forges, repository) == ("develop", base, ["two.py"])
    # A name with its remote is the branch of the forge.
    remote = ChangesPlace(BRANCH, (FAMILY, "origin/develop"))
    assert read(forges, repository, remote) == ("develop", base, ["two.py"])


def test_with_none_of_the_branches_the_error_names_each(forges, repository):
    forges.push(repository, BRANCH, {"two.py": "two\n"})

    with pytest.raises(WorkInvalid) as none:
        read(forges, repository)
    assert f"none of the branches the task's work was cut from ({FAMILY}, develop)" in (
        str(none.value)
    )
    with pytest.raises(WorkInvalid, match="has no branch develop, which"):
        read(forges, repository, ChangesPlace(BRANCH, ("develop",)))
    with pytest.raises(WorkInvalid, match="names no default branch"):
        read(forges, repository, ChangesPlace(BRANCH, ()))


def test_the_changes_since_a_round_need_none_of_the_branches(forges, repository):
    first = forges.push(repository, BRANCH, {"two.py": "two\n"})
    forges.push(repository, BRANCH, {"three.py": "three\n"})

    found = read(forges, repository, since=(1, first))

    assert found == (None, first, ["three.py"])


def test_a_branch_that_was_not_pushed_says_so_with_none_of_the_branches(
    forges, repository
):
    found = forge_changes(forges.source_control, 12, repository, PLACE)

    assert (found.nothing, found.base) == ("unpushed", None)


def test_a_failed_read_selects_no_other_branch(forges, repository):
    forges.push(repository, "develop")
    forges.push(repository, BRANCH, {"two.py": "two\n"}, "develop")
    forges.unreachable()

    with pytest.raises(WorkUnavailable):
        read(forges, repository)
