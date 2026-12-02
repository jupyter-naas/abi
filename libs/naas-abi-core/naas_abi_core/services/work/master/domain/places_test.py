import pytest

from naas_abi_core.services.work.master.domain.models import InvalidRequest, Place
from naas_abi_core.services.work.master.domain.places import (
    ProjectRef,
    find_project,
    project_place,
    task_place,
)

pytestmark = pytest.mark.anyio

WEB = ProjectRef(1, "web")
API = ProjectRef(2, "api")
OTHER = ProjectRef(3, "Other")
PROJECTS = [WEB, API, OTHER]


def test_a_project_is_found_by_id_or_by_name_ignoring_case():
    assert find_project(PROJECTS, "2") == API
    assert find_project(PROJECTS, "other") == OTHER


def test_an_unknown_project_lists_the_others():
    with pytest.raises(InvalidRequest, match=r"api \(2\)"):
        find_project(PROJECTS, "nope")


def test_two_projects_of_the_same_name_are_named_by_id():
    with pytest.raises(InvalidRequest, match="ids 2, 4"):
        find_project([*PROJECTS, ProjectRef(4, "API")], "api")


def test_a_project_s_git_runs_in_its_checkout():
    assert project_place(PROJECTS, "api") == Place(2, None, "project api's checkout")


def test_a_task_s_git_runs_in_its_sandbox():
    assert task_place(44, API) == Place(2, 44, "task 44's sandbox (api)")
