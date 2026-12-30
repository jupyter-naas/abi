"""A task's landing through the routes, on in-memory forges: a project names its
repository, a move into QA opens the task's pull request, a move into Done merges it,
each as the person who moved the task. The routes of a serving engine call the work
service; those of a client engine call it over NATS (skipped without ``nats-server``).

Who may merge into the repository (``source_control:Merge``) lands its tasks: ``max`` (a
member) does, and ``ada`` (an admin of ``ws-1``) does not once that right is denied to her.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    Clients,
    activity,
    build_app,
    document_root,
    grouped_iam,
    served_work,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import as_service_account, call_subject
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.source_control.SourceControlService import repo_key
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.host.composition import ClosingBinding
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterKey,
    MasterKind,
    MasterRequest,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_landing_repository import (
    DocumentLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_sandboxes import (
    InMemoryRunSandboxes,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Role,
    Run,
    RunStatus,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.WorkService import WorkService

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
REPOSITORY = "acme/web"


class Landed:
    def __init__(self, nexus: Any, service: WorkService, forge: SourceControlWorld) -> None:
        self.nexus, self.service, self.forge = nexus, service, forge
        self.clients: Clients | None = None

    def place(self, repository: str) -> None:
        """A platform admin places the repository in ``ws-1``."""
        iam = self.nexus.iam
        canonical = self.forge.source_control._guard.canonical_id("repo", repo_key(repository))
        with as_service_account("engine"):
            container = iam.container("nexus", "workspace", "ws-1")
            for name in (canonical, f"{canonical}/*"):
                iam.put_placement("source_control", name, container)

    def built(self, project: int, task: int) -> None:
        """The task's agent built its branch and pushed it."""
        run = _build(project, task)
        runs = DocumentRunRepository(self.service.host._store)

        async def save(_work: Any) -> None:
            await runs.save(run)

        self.service._in("ws-1", save)
        self.forge.push(REPOSITORY, branch(task), {"app.py": "print('fixed')\n"})


def deny_merge(nexus: Any, person: str) -> None:
    """``person`` may merge into no repository."""
    deny = {"effect": "Deny", "actions": ["source_control:Merge"], "resources": ["*"]}
    with as_service_account("engine"):
        policy = nexus.iam.create_policy(
            f"no merge for {person}", {"version": "2026-10-13", "statements": [deny]}
        )
        nexus.iam.attach_policy(policy.id, nexus.principal(person), None)


def _build(project: int, task: int, base: str | None = "main") -> Run:
    return Run(
        f"b{task}",
        task,
        project,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.STOPPED,
        T0,
        "in_progress",
        "build",
        branch=branch(task),
        base=base,
        session_id=f"s{task}",
    )


def branch(task: int) -> str:
    return f"work/{task}-fix-login"


@pytest.fixture(params=("serving", "client"))
def world(request, tmp_path) -> Iterator[tuple[Landed, Clients]]:
    forge = SourceControlWorld()
    with (
        work_iam() as nexus,
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path, forge.source_control) as service,
        activity(),
    ):
        landed = Landed(nexus, service, forge)
        if request.param == "serving":
            clients = Clients(build_app(nexus, service))
            try:
                yield landed, clients
            finally:
                clients.close()
            return
        with nats_server() as url:
            remote = Served(service, url)
            clients = Clients(build_app(nexus, remote.client("api")))
            try:
                yield landed, clients
            finally:
                clients.close()
                remote.stop()


def test_qa_opens_the_pull_request_and_done_merges_it(world):
    landed, as_ = world
    ada, max_, vera = as_("ada"), as_("max"), as_("vera")
    landed.forge.repository(REPOSITORY, ["release"])
    landed.place(REPOSITORY)
    project = ada.post("/workspaces/ws-1/projects", json={"name": "web"}).json()
    changed = ada.patch(f"/projects/{project['id']}", json={"repository": REPOSITORY})
    assert changed.status_code == 200, changed.text
    assert changed.json()["repository"] == REPOSITORY
    made = ada.post(f"/projects/{project['id']}/tasks", json={"title": "Fix", "stage": "security"})
    task = made.json()["id"]
    landed.built(project["id"], task)

    assert ada.post(f"/tasks/{task}/move", json={"stage": "qa"}).status_code == 200

    def pull_request() -> Any:
        found = vera.get(f"/tasks/{task}/landing")
        assert found.status_code == 200, found.text
        record = found.json()["pull_request"]
        return record if record and record["number"] else None

    record = wait_for(pull_request, what="the pull request")
    assert (record["state"], record["repository"]) == ("open", REPOSITORY)
    assert vera.get(f"/tasks/{task}/landing").json()["lands"] is True
    [proposal] = landed.forge.proposals(REPOSITORY)
    assert proposal.number == record["number"]

    # Who may not merge lands it by no route, an admin neither, and the reads say so.
    deny_merge(landed.nexus, "ada")
    for path, body in (
        ("move", {"stage": "done"}),
        ("approve", None),
        ("land", {}),
        ("pull-request", None),
        ("landing/discard", None),
    ):
        refused = ada.post(f"/tasks/{task}/{path}", json=body)
        assert refused.status_code == 403, path
        assert "source_control:Merge" in refused.text, path
    key = str(project["id"])
    for person, may_land in ((ada, False), (max_, True)):
        card = person.get(f"/tasks/{task}").json()["task"]
        assert (card["stage"], card["lands"]) == ("qa", True)
        assert ("LandTask" in card["allowed"]) == may_land
        board = person.get("/workspaces/ws-1/board").json()["allowed"][key]
        assert ("LandTask" in board) == may_land

    # A member who may merge lands it: their approval is the merge.
    assert max_.post(f"/tasks/{task}/approve").status_code == 200

    def landed_now() -> bool:
        landing = vera.get(f"/tasks/{task}/landing").json()["landing"]
        return landing is not None and landing["status"] == "landed"

    wait_for(landed_now, timeout=30, what="the landing")
    assert landed.forge.proposal(REPOSITORY, proposal.number).state == "merged"


def test_with_no_repository_a_task_finishes_with_the_reason_that_nothing_landed(world):
    """At the move into Done, and on a Retry of a landing that failed before."""
    landed, as_ = world
    ada, vera = as_("ada"), as_("vera")
    project = ada.post("/workspaces/ws-1/projects", json={"name": "plain"}).json()["id"]
    tasks = [
        ada.post(f"/projects/{project}/tasks", json={"title": title, "stage": stage}).json()["id"]
        for title, stage in (("Moved", "qa"), ("Stuck", "done"))
    ]
    moved, stuck = tasks
    store = landed.service.host._store

    async def built(_work: Any) -> None:
        for task in tasks:
            await DocumentRunRepository(store).save(_build(project, task, base=None))
        await DocumentLandingRepository(store).save(
            TaskLanding(
                stuck, project, LandingStatus.FAILED, branch(stuck), T0, error="No repository."
            )
        )

    landed.service._in("ws-1", built)
    assert vera.get(f"/tasks/{stuck}/landing").json()["landing"]["nothing"] is None

    assert ada.post(f"/tasks/{moved}/move", json={"stage": "done"}).status_code == 200
    retried = ada.post(f"/tasks/{stuck}/land", json={})
    assert retried.status_code == 200, retried.text

    for task in tasks:

        def finished(task: int = task) -> Any:
            landing = vera.get(f"/tasks/{task}/landing").json()["landing"]
            return landing if landing and landing["status"] == "landed" else None

        landing = wait_for(finished, timeout=30, what="the landing")
        assert (landing["nothing"], landing["error"]) == ("no_repository", None)
        changes = vera.get(f"/tasks/{task}/changes").json()
        assert changes["nothing"] == "no_repository"


def test_an_administrator_takes_over_the_work_of_a_person_who_left(world):
    """The task says that a sandbox stays, and why. A member may look into it before an archive, and
    may not take the work over."""
    landed, as_ = world
    ada, max_, vera = as_("ada"), as_("max"), as_("vera")
    boxes = InMemoryRunSandboxes()
    landed.service.host.closing = ClosingBinding(boxes, lambda _org, _ws, person: person != "gone")
    project = ada.post("/workspaces/ws-1/projects", json={"name": "web"}).json()["id"]
    task = ada.post(f"/projects/{project}/tasks", json={"title": "Fix", "stage": "review"}).json()[
        "id"
    ]
    run = replace(_build(project, task), person="gone", cloned=True, left_at=T0, stripped=True)
    boxes.work[f"s{task}"] = ("1 commit not pushed",)

    async def built(_work: Any) -> None:
        await DocumentRunRepository(landed.service.host._store).save(run)

    landed.service._in("ws-1", built)
    [kept] = vera.get(f"/tasks/{task}").json()["kept"]
    assert kept == {
        "run_id": f"b{task}",
        "agent": "build",
        "why": "in_work",
        "left": True,
        "taking": False,
        "refused": None,
        "only_copy": None,
    }
    assert vera.post(f"/tasks/{task}/sandboxes/check").status_code == 403
    [looked] = max_.post(f"/tasks/{task}/sandboxes/check").json()["items"]
    assert looked["only_copy"] is True

    refused = max_.post(f"/tasks/{task}/take-over")
    assert refused.status_code == 403 and boxes.saved == []
    assert "TakeOverWork" not in max_.get(f"/tasks/{task}").json()["task"]["allowed"]
    assert "TakeOverWork" in ada.get(f"/tasks/{task}").json()["task"]["allowed"]

    boxes.unsaved = ("stashed changes",)
    taken = ada.post(f"/tasks/{task}/take-over")
    assert taken.status_code == 200, taken.text
    body = taken.json()
    assert (body["branch"], body["file"], body["running"]) == (branch(task), None, False)
    assert body["commit"] and body["left"] == ["stashed changes"]
    [(session, _, taker)] = boxes.saved
    read = ada.get(f"/tasks/{task}").json()
    assert (session, taker.person) == (f"s{task}", read["you"])
    assert read["task"]["owner_id"] == read["you"]
    assert len(read["kept"]) == 1  # what could not be saved is only there


def _ask(service: WorkService, person: str, project: int, task: int, steps: list[str]) -> int:
    """``person``'s coordinator of the project asks them those steps on the task."""

    async def ask() -> int:
        organisation = await service.host.organisation("org-1")
        key = project_key(project, person)
        place = await organisation.coordinators._places.place(key)
        request, _ = await organisation.requests.ask(place, task, steps, "It is ready.")
        return request.id

    with as_service_account("engine"):
        return service.host.run(ask)


@dataclass
class Asked:
    """A Member's request that lands her task, open: what the tests read and act with."""

    nexus: Any
    forge: SourceControlWorld
    ada: Any
    mia: Any
    task: int
    proposal: int
    request: int
    project: int
    service: WorkService


ASKS = pytest.mark.parametrize(
    "asks",
    [
        [["move:done"]],
        [["landing:off", "move:done"], ["landing:on", "land"]],
    ],
    ids=["a move that lands", "a land step"],
)


@contextmanager
def _member_asks_to_land(
    tmp_path: Any, asks: list[list[str]], *, merges: bool = False
) -> Iterator[Asked]:
    """Mia (a member) has her coordinator ask her to land her task, in
    QA with its pull request open: a move into Done with landing on, or a ``land`` step on
    the task in Done (Ada approves the steps before it). The request needs the right to
    merge: with it (``merges``) Mia approves it herself, without it Ada does. Both are users of
    the old Nexus login: their calls name them by their Nexus id."""
    forge = SourceControlWorld()
    with (
        grouped_iam() as grouped,
        document_root(tmp_path) as root,
        served_work(
            grouped.nexus, root, tmp_path, forge.source_control, organisations=True
        ) as service,
        activity(),
    ):
        nexus = grouped.nexus
        as_ = Clients(build_app(nexus, service, by_nexus_id=True))
        try:
            landed = Landed(nexus, service, forge)
            ada, mia = as_("ada"), as_("mia")
            if not merges:
                deny_merge(nexus, "mia")
            forge.repository(REPOSITORY, [])
            landed.place(REPOSITORY)
            made = ada.post(
                "/workspaces/ws-1/projects", json={"name": "web", "repository": REPOSITORY}
            )
            project = made.json()["id"]
            made = mia.post(
                f"/projects/{project}/tasks", json={"title": "Fix", "stage": "security"}
            )
            assert made.status_code == 201, made.text
            task = made.json()["id"]
            landed.built(project, task)
            assert ada.post(f"/tasks/{task}/move", json={"stage": "qa"}).status_code == 200

            def pull_request() -> Any:
                record = mia.get(f"/tasks/{task}/landing").json()["pull_request"]
                return record if record and record["number"] else None

            wait_for(pull_request, what="the pull request")
            [proposal] = forge.proposals(REPOSITORY)
            key = f"project:{project}"
            assert mia.put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
            for steps in asks[:-1]:  # what comes before: no landing
                before = _ask(service, "mia", project, task, steps)
                approved = ada.post(f"/coordinators/requests/{before}/approve", params=PARAMS)
                assert approved.json()["state"] == "approved", approved.text
            if any("move:done" in steps for steps in asks[:-1]):
                # In Done with its landing off, the task's work is kept: that record is
                # saved after the move returns. Wait for it, so the tests read a landing
                # that no longer changes.
                def kept() -> bool:
                    landing = mia.get(f"/tasks/{task}/landing").json()["landing"]
                    return landing is not None and landing["status"] == "not_landed"

                wait_for(kept, what="the work kept in Done")
            assert forge.proposal(REPOSITORY, proposal.number).state == "open"
            asked = _ask(service, "mia", project, task, asks[-1])

            [request] = [
                r
                for r in mia.get("/coordinators/requests", params=PARAMS).json()["items"]
                if r["state"] == "open"
            ]
            assert request["id"] == asked
            assert ("land" in request["needs"]) is not merges  # what Mia lacks
            assert request["may_approve"] is merges
            if not merges:
                refused = mia.post(f"/coordinators/requests/{asked}/approve", params=PARAMS)
                assert refused.status_code == 403, refused.text
                listed = ada.get("/coordinators/requests", params=PARAMS).json()["items"]
                assert any(r["id"] == asked and r["may_approve"] for r in listed)
            yield Asked(nexus, forge, ada, mia, task, proposal.number, asked, project, service)
        finally:
            as_.close()


PARAMS = {"workspace_id": "ws-1"}


@ASKS
def test_a_member_s_coordinator_asks_to_land_and_the_admin_who_approves_lands_it(
    tmp_path, monkeypatch, asks
):
    """Ada approves Mia's request to land, and the landing runs as Ada: the forge merges as her."""
    with _member_asks_to_land(tmp_path, asks) as asked:
        forge, mia = asked.forge, asked.mia
        merged_by: list[str | None] = []
        merge = forge.source_control.merge

        def merging(**options: Any) -> Any:
            merged_by.append(call_subject())
            return merge(**options)

        monkeypatch.setattr(forge.source_control, "merge", merging)
        settled = asked.ada.post(f"/coordinators/requests/{asked.request}/approve", params=PARAMS)
        assert settled.status_code == 200, settled.text

        def landed_now() -> bool:
            landing = mia.get(f"/tasks/{asked.task}/landing").json()["landing"]
            return landing is not None and landing["status"] == "landed"

        wait_for(landed_now, timeout=30, what="the landing")
        assert forge.proposal(REPOSITORY, asked.proposal).state == "merged"
        assert merged_by and set(merged_by) == {"ada"}


@ASKS
def test_a_member_who_may_merge_approves_her_coordinator_s_request_to_land(tmp_path, asks):
    with _member_asks_to_land(tmp_path, asks, merges=True) as asked:
        mia = asked.mia
        settled = mia.post(f"/coordinators/requests/{asked.request}/approve", params=PARAMS)
        assert settled.status_code == 200, settled.text
        assert settled.json()["state"] == "approved", settled.text

        def landed_now() -> bool:
            landing = mia.get(f"/tasks/{asked.task}/landing").json()["landing"]
            return landing is not None and landing["status"] == "landed"

        wait_for(landed_now, timeout=30, what="the landing")
        assert asked.forge.proposal(REPOSITORY, asked.proposal).state == "merged"


@ASKS
def test_an_approver_who_may_not_merge_runs_no_step_that_lands(tmp_path, asks):
    """Ada may approve Mia's request, but may not merge into the repository (a Deny of
    ``source_control:Merge``): the step that lands is refused before it runs, as her own move
    into Done or Land is. The request fails and says why, the task stays where it was, and
    no landing starts."""
    with _member_asks_to_land(tmp_path, asks) as asked:
        mia = asked.mia
        stage = mia.get(f"/tasks/{asked.task}").json()["task"]["stage"]
        landing = mia.get(f"/tasks/{asked.task}/landing").json()["landing"]
        deny_merge(asked.nexus, "ada")

        settled = asked.ada.post(f"/coordinators/requests/{asked.request}/approve", params=PARAMS)

        assert settled.status_code == 200, settled.text
        assert settled.json()["state"] == "failed"
        assert "source_control:Merge" in settled.json()["outcome"]
        assert mia.get(f"/tasks/{asked.task}").json()["task"]["stage"] == stage
        assert mia.get(f"/tasks/{asked.task}/landing").json()["landing"] == landing
        assert asked.forge.proposal(REPOSITORY, asked.proposal).state == "open"


def _master_asks(asked: Asked, action: str, body: dict[str, Any]) -> int:
    """The Master of Mia's coordinator of the project asks to write on her task."""

    async def ask() -> int:
        organisation = await asked.service.host.organisation("org-1")
        added = await organisation.master._requests.add(
            MasterRequest(
                0,
                ApiAction("POST", f"/api/work/tasks/{asked.task}/{action}", body),
                "It passed QA.",
                datetime.now(UTC),
                master=MasterKey(MasterKind.PROJECT, asked.project, "mia"),
                master_label="web's coordinator's Master",
            )
        )
        return added.id

    with as_service_account("engine"):
        return asked.service.host.run(ask)


@pytest.mark.parametrize("merges", [True, False], ids=["may merge", "may not merge"])
@pytest.mark.parametrize(
    ("action", "body"),
    [("move", {"stage": "done"}), ("approve", {}), ("land", {})],
    ids=["move", "approve", "land"],
)
def test_a_master_s_request_that_lands_is_for_who_may_merge(tmp_path, merges, action, body):
    """Mia approves what her Master asks, when she may merge. When she may not, she is refused, and the task
    stays in QA."""
    with _member_asks_to_land(tmp_path, [["move:done"]], merges=merges) as asked:
        mia = asked.mia
        request = _master_asks(asked, action, body)
        answer = mia.post(f"/masters/requests/{request}/approve", params=PARAMS, json={})
        if not merges:
            assert answer.status_code == 403, answer.text
            assert mia.get(f"/tasks/{asked.task}").json()["task"]["stage"] == "qa"
            assert asked.forge.proposal(REPOSITORY, asked.proposal).state == "open"
            return
        assert answer.status_code == 200, answer.text
        assert answer.json()["state"] == "approved", answer.text


@pytest.mark.parametrize("merges", [True, False], ids=["may merge", "may not merge"])
@pytest.mark.parametrize("action", ["landing/discard", "pull-request"])
def test_a_master_s_request_on_a_landing_is_for_who_may_merge(tmp_path, merges, action):
    """To discard a landing, or to open its pull request again, needs what a landing needs."""
    with _member_asks_to_land(tmp_path, [["move:done"]], merges=merges) as asked:
        mia = asked.mia
        request = _master_asks(asked, action, {})
        listed = mia.get("/masters/requests", params=PARAMS).json()["items"]
        [item] = [r for r in listed if r["id"] == request]
        assert item["may_approve"] is merges
        assert bool(item["needs"]) is not merges
        if not merges:
            answer = mia.post(f"/masters/requests/{request}/approve", params=PARAMS, json={})
            assert answer.status_code == 403, answer.text
            assert asked.forge.proposal(REPOSITORY, asked.proposal).state == "open"


def test_a_repository_the_caller_does_not_read_is_refused_with_the_reason(world):
    landed, as_ = world
    ada = as_("ada")
    landed.forge.repository("acme/secret", [])  # on the platform: no one of ws-1 reads it
    project = ada.post("/workspaces/ws-1/projects", json={"name": "web"}).json()
    refused = ada.patch(f"/projects/{project['id']}", json={"repository": "acme/secret"})
    assert refused.status_code == 422
    assert "may not read it" in refused.text
    named = ada.post(
        "/workspaces/ws-1/projects", json={"name": "api", "repository": "github:acme/none"}
    )
    assert named.status_code == 422


def test_without_merge_on_the_repository_the_move_into_done_is_refused(world):
    landed, as_ = world
    ada = as_("ada")
    landed.forge.repository(REPOSITORY, [])
    landed.place(REPOSITORY)
    project = ada.post(
        "/workspaces/ws-1/projects", json={"name": "web", "repository": REPOSITORY}
    ).json()
    task = ada.post(f"/projects/{project['id']}/tasks", json={"title": "Fix", "stage": "qa"})
    task_id = task.json()["id"]
    deny_merge(landed.nexus, "ada")
    refused = ada.post(f"/tasks/{task_id}/approve")
    assert refused.status_code == 403
    assert "source_control:Merge" in refused.text
    assert ada.post(f"/tasks/{task_id}/land", json={}).status_code == 403
    assert ada.get(f"/tasks/{task_id}").json()["task"]["stage"] == "qa"
