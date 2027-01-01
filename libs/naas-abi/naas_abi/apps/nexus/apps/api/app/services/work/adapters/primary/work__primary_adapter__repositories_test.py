"""The repositories a project may name: the routes of ``/api/work`` that list them and
their branches, on a default forge and a forge named ``github`` (in memory), in the
process that serves the services and through their NATS clients. The list and the check
of a save are held to the same cases.

``acme/web`` and ``github:acme/app`` are placed in ``ws-1``; ``github:acme/theirs`` in
``ws-2``; ``acme/shared``, ``acme/secret`` and ``github:acme/other`` on the platform. Ada
(admin of ``ws-1``) may read each of them but ``acme/secret``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI import (  # noqa: E501
    _project_summary,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    ProjectChangesRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__repositories import (  # noqa: E501
    get_source_control,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    WITHOUT_FEATURE,
    Clients,
    activity,
    build_app,
    document_root,
    served_work,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import (
    PrimaryServer,
    nats_server,
    wire,
)
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (  # noqa: E501
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (  # noqa: E501
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    SourceControlError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
    repo_key,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests.nats_support import Served

PLACED = {"acme/web": "ws-1", "github:acme/app": "ws-1", "github:acme/theirs": "ws-2"}
REPOSITORIES = (*PLACED, "acme/shared", "acme/secret", "github:acme/other")
READ = ["source_control:ListRepos", "source_control:ListBranches", "source_control:ListContents"]
LIST = "/workspaces/ws-1/repositories"
BRANCHES = f"{LIST}/branches"


class World:
    def __init__(self, nexus: Any, forge: SourceControlWorld, as_: Clients) -> None:
        self.nexus, self.forge, self.as_ = nexus, forge, as_

    def place(self, repository: str, workspace: str) -> None:
        iam = self.nexus.iam
        canonical = self.forge.source_control._guard.canonical_id("repo", repo_key(repository))
        with as_service_account("engine"):
            container = iam.container("nexus", "workspace", workspace)
            for name in (canonical, f"{canonical}/*"):
                iam.put_placement("source_control", name, container)

    def items(self, person: str = "ada") -> dict[str, dict[str, Any]]:
        answer = self.as_(person).get(LIST)
        assert answer.status_code == 200, answer.text
        return {item["id"]: item for item in answer.json()["items"]}


@pytest.fixture(params=("serving", "client"))
def world(request, tmp_path) -> Iterator[World]:
    forge = SourceControlWorld()
    for repository in REPOSITORIES:
        forge.repository(repository, ["release"])
    with ExitStack() as stack:
        nexus = stack.enter_context(work_iam())
        root = stack.enter_context(document_root(tmp_path))
        service = stack.enter_context(served_work(nexus, root, tmp_path, forge.source_control))
        stack.enter_context(activity())
        work: Any = service
        source_control = forge.source_control
        if request.param == "client":
            url = stack.enter_context(nats_server())
            remote = Served(service, url)
            stack.callback(remote.stop)
            work = remote.client("api")
            server = PrimaryServer(
                url, SourceControlPrimaryAdapterNATS(forge.source_control, TEST_TOKENS.verifier)
            )
            server.start()
            stack.callback(server.stop)
            client = SourceControlSecondaryAdapterNATSClient(url, TEST_TOKENS.source("api"))
            stack.callback(client.close)
            source_control = wire(SourceControlService(client), nexus.iam)
        clients = Clients(build_app(nexus, work, source_control=source_control))
        stack.callback(clients.close)
        made = World(nexus, forge, clients)
        for repository, workspace in PLACED.items():
            made.place(repository, workspace)
        nexus.allow("ada", READ, ["*"], None)
        nexus.deny("ada", READ, ["abi:source_control:repo/acme%2Fsecret"], None)
        yield made


def test_the_list_gives_the_repositories_a_save_accepts_the_workspace_s_first(world):
    answer = world.as_("ada").get(LIST).json()
    assert answer["available"] is True and answer["unanswered"] == []
    assert [i["id"] for i in answer["items"]] == ["acme/web", "github:acme/app", "acme/shared"]
    web, app, shared = answer["items"]
    assert web == {
        "id": "acme/web",
        "forge": "",
        "forge_label": "forge.local",
        "default_branch": "main",
        "url": "https://forge.local/acme/web",
        "empty": False,
        "in_workspace": True,
    }
    assert (app["forge"], app["forge_label"], app["in_workspace"]) == ("github", "github", True)
    assert shared["in_workspace"] is False


@pytest.mark.parametrize("repository", REPOSITORIES)
def test_the_list_and_the_check_of_a_save_agree(world, repository):
    ada = world.as_("ada")
    project = ada.post("/workspaces/ws-1/projects", json={"name": "web"}).json()
    saved = ada.patch(f"/projects/{project['id']}", json={"repository": repository})
    assert saved.status_code == (200 if repository in world.items() else 422), saved.text


def test_a_repository_with_no_branch_is_marked_and_no_project_takes_it(world):
    world.forge.doubles[""].create_repo(owner="acme", name="bare", auto_init=False)
    world.place("acme/bare", "ws-1")
    assert world.items()["acme/bare"]["empty"] is True
    ada = world.as_("ada")
    refused = ada.post("/workspaces/ws-1/projects", json={"name": "web", "repository": "acme/bare"})
    assert refused.status_code == 422, refused.text
    assert ada.get(BRANCHES, params={"repository": "acme/bare"}).json()["items"] == []


def test_a_member_and_a_viewer_list_what_they_may_read(world):
    for person in ("max", "vera"):
        assert list(world.items(person)) == ["acme/web", "github:acme/app"], person


def test_a_forge_that_does_not_answer_is_named_and_the_others_still_list(world):
    world.forge.doubles["github"].down = True
    answer = world.as_("ada").get(LIST).json()
    assert [i["id"] for i in answer["items"]] == ["acme/web", "acme/shared"]
    assert answer["unanswered"] == [{"forge": "github", "label": "github"}]
    world.forge.doubles["github"].down = False
    world.forge.doubles[""].down = True
    answer = world.as_("ada").get(LIST).json()
    assert [i["id"] for i in answer["items"]] == ["github:acme/app"]
    assert [f["forge"] for f in answer["unanswered"]] == [""]


def test_a_forge_the_engine_no_longer_has_holds_nothing(world):
    world.place("gone:acme/app", "ws-1")
    answer = world.as_("ada").get(LIST).json()
    assert answer["unanswered"] == []
    assert "gone:acme/app" not in [i["id"] for i in answer["items"]]


def test_the_default_forge_s_public_address_is_the_one_shown(world, monkeypatch):
    public = nexus_config.settings.model_copy(
        update={"coding_git_public_base": "https://git.example.com/"}
    )
    monkeypatch.setattr(nexus_config, "settings", public)
    items = world.items()
    web, app = items["acme/web"], items["github:acme/app"]
    assert (web["url"], web["forge_label"]) == (
        "https://git.example.com/acme/web",
        "git.example.com",
    )
    assert app["url"] == "https://forge.local/acme/app"
    world.forge.doubles[""].down = True
    named = world.as_("ada").get(LIST).json()["unanswered"]
    assert named == [{"forge": "", "label": "git.example.com"}]


def test_the_branches_mark_the_default_one(world):
    world.forge.push("github:acme/app", "work/12-fix-login")  # a task's own: no project lands on it
    answer = world.as_("vera").get(BRANCHES, params={"repository": "github:acme/app"})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "repository": "github:acme/app",
        "default_branch": "main",
        "items": [{"name": "main", "default": True}, {"name": "release", "default": False}],
    }


@pytest.mark.parametrize(
    "repository", ["acme/secret", "acme/none", "gone:acme/app", "not a repository", "../../etc"]
)
def test_the_branches_of_a_repository_the_caller_does_not_read_are_a_404(world, repository):
    answer = world.as_("ada").get(BRANCHES, params={"repository": repository})
    assert answer.status_code == 404
    assert answer.json() == {"detail": "Not found"}


def test_a_forge_that_does_not_answer_is_a_503_with_retry_after(world, monkeypatch):
    ada = world.as_("ada")
    double = world.forge.doubles[""]
    refusals = [
        ConnectionError("down"),
        SourceControlError("bad gateway", status=502),
        SourceControlError("no status"),
        # The forge refused the engine's own login: it says nothing of the repository.
        AccessDeniedError("token expired", status=401),
    ]
    for refusal in refusals:

        def refuse(*, repo_id: str, refusal: Exception = refusal) -> Any:
            raise refusal

        monkeypatch.setattr(double, "list_branches", refuse)
        answer = ada.get(BRANCHES, params={"repository": "acme/web"})
        assert answer.status_code == 503, refusal
        assert answer.headers["Retry-After"] == "1"
        assert answer.json()["detail"]["code"] == "UNAVAILABLE"


def test_both_are_off_without_the_feature_or_the_workspace(world):
    for person, path in (
        (WITHOUT_FEATURE, LIST),
        ("carol", LIST),
        ("ada", "/workspaces/nowhere/repositories"),
    ):
        assert world.as_(person).get(path).status_code == 404, (person, path)
        branches = world.as_(person).get(f"{path}/branches", params={"repository": "acme/web"})
        assert branches.status_code == 404, (person, path)


def test_an_engine_with_no_source_control_says_so(tmp_path):
    with (
        work_iam() as nexus,
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path) as service,
        activity(),
    ):
        clients = Clients(build_app(nexus, service))
        try:
            ada = clients("ada")
            assert ada.get(LIST).json() == {"available": False, "items": [], "unanswered": []}
            assert ada.get(BRANCHES, params={"repository": "acme/web"}).status_code == 404
        finally:
            clients.close()


def test_an_empty_default_branch_goes_back_to_the_repository_s(world):
    ada = world.as_("ada")
    project = ada.post(
        "/workspaces/ws-1/projects",
        json={"name": "web", "repository": "acme/web", "default_branch": "release"},
    ).json()
    assert project["default_branch"] == "release"
    path = f"/projects/{project['id']}"
    kept = ada.patch(path, json={"name": "site"}).json()
    assert kept["default_branch"] == "release"
    cleared = ada.patch(path, json={"default_branch": ""})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["default_branch"] is None
    assert ada.get(path).json()["default_branch"] is None
    assert ada.get(path).json()["repository"] == "acme/web"


def test_the_service_comes_from_the_engine_of_the_platform_module(monkeypatch):
    from naas_abi import ABIModule
    from naas_abi_core.engine.EngineProxy import EngineProxy
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.module.Module import ModuleDependencies

    def found(services: IEngine.Services) -> Any:
        engine: Any = SimpleNamespace(services=services, modules={})
        proxy = EngineProxy(
            engine, "naas_abi", ModuleDependencies(modules=[], services=[]), unlocked=True
        )
        monkeypatch.setitem(ABIModule._instances, ABIModule, SimpleNamespace(engine=proxy))
        request: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
        return get_source_control(request)

    forge = SourceControlWorld().source_control
    assert found(IEngine.Services(source_control=forge)) is forge
    assert found(IEngine.Services()) is None
    monkeypatch.delitem(ABIModule._instances, ABIModule)
    request: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    assert get_source_control(request) is None


@pytest.mark.parametrize("refused", (True, False))
def test_a_project_is_protected_only_after_the_forge_answered(world, monkeypatch, refused):
    """Until then it says neither: a page must not call the branch protected."""
    double, answered = world.forge.doubles[""], Event()
    protect = double.set_branch_protection

    def slow(**asked: Any) -> Any:
        assert answered.wait(30)
        if refused:
            raise AccessDeniedError("Upgrade the plan.")
        return protect(**asked)

    monkeypatch.setattr(double, "set_branch_protection", slow)
    ada = world.as_("ada")
    path = f"/projects/{ada.post('/workspaces/ws-1/projects', json={'name': 'Site'}).json()['id']}"

    def said() -> tuple[bool, str | None]:
        project = ada.get(path).json()
        return project["protected"], project["unprotected"]

    try:
        assert said() == (False, None)
        written = ada.patch(path, json={"repository": "acme/web"}).json()
        assert (written["protected"], written["unprotected"]) == (False, None)
        assert said() == (False, None)
    finally:
        answered.set()
    protected, problem = wait_for(lambda: said() if any(said()) else None, what="the answer")
    if refused:
        assert protected is False and problem.endswith("Upgrade the plan.")
    else:
        assert (protected, problem) == (True, None)
    # The answer for this branch says nothing of another one.
    answered.clear()
    try:
        ada.patch(path, json={"default_branch": "release"})
        assert said()[0] is False
    finally:
        answered.set()


def test_branches_the_caller_may_not_list_do_not_make_the_repository_empty(world):
    world.nexus.deny("ada", ["source_control:ListBranches"], ["*"], None)
    answer = world.as_("ada").get(BRANCHES, params={"repository": "acme/web"})
    assert answer.status_code == 200 and answer.json()["items"] == []
    assert world.items()["acme/web"]["empty"] is False


@pytest.mark.parametrize(
    ("changes", "summary"),
    [
        (
            {
                "name": "Site",
                "repository": "acme/web",
                "default_branch": "release",
                "pull_requests": False,
            },
            "Renamed to Site; Set its repository to acme/web; Set its default branch to release; "
            "Turned pull requests off",
        ),
        (
            {"repository": "", "default_branch": ""},
            "Cleared its repository; Cleared its default branch",
        ),
        ({"pull_requests": True}, "Turned pull requests on"),
        (
            {"instructions": "Use the secret door.", "setup": "make secret"},
            "Changed its instructions; Changed its setup command",
        ),
        ({"instructions": "", "setup": " "}, "Cleared its instructions; Cleared its setup command"),
        ({"use_workspace": False}, "Edited its settings"),
    ],
)
def test_the_activity_names_each_change_of_a_project(changes, summary):
    assert _project_summary(ProjectChangesRequest(**changes)) == summary
