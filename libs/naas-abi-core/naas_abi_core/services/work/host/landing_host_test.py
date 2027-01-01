"""The landing in the work host, through the work service, with IAM and `source_control` over in-memory forges (the
default forge and one named `github`): entering QA opens the task's pull request, entering Done merges it, each step as
the person who moved the task. The right to merge is the right to land: a person who may merge into the repository
(`source_control:Merge`) lands its tasks, and one who may not lands none by any way; a
project names a repository its admin reads. The pull request refresh reads the forge as the work service's account,
which may not write there."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from naas_abi_proto.work.v1 import work_pb2 as pb

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.source_control.iam_catalog import CATALOG as SC_CATALOG
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    FileWrite,
)
from naas_abi_core.services.source_control.SourceControlService import repo_key
from naas_abi_core.services.work.adapters.work_codec import from_pb, to_pb
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.host.composition import LandingBinding
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost, _HostScope
from naas_abi_core.services.work.host.organisation_adapters import (
    OrganisationStageGates,
)
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.protection.adapters.secondary.document_landing_branches import (
    LANDING_BRANCHES,
)
from naas_abi_core.services.work.runs.adapters.secondary.call_acting import (
    CallActing,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
    InMemorySecretScan,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlLands,
)
from naas_abi_core.services.work.runs.domain.landing import (
    LINKED_AFTER_MOVE,
    NO_HEAD_KEPT,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    LandingFailed,
    PullCheck,
    PullState,
    Role,
    Run,
    RunStatus,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.tests.caps import cap_statements
from naas_abi_core.services.work.tests.landing_world import (
    FEATURES,
    uses_the_features,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    ProjectChanges,
    TaskLanding,
    WorkInvalid,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def served(call, seconds: float = 10.0):
    """`call`, again while the host does not serve the workspace yet (a busy machine)."""
    end = time.monotonic() + seconds
    while True:
        try:
            return call()
        except WorkUnavailable:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture(params=("acme/web", "github:acme/web"), ids=("default", "named"))
def repository(request) -> str:
    return request.param


@dataclass
class World:
    h: IAMHarness
    work: WorkService
    host: WorkHost
    forge: SourceControlWorld
    store: Any
    people: dict[str, Any]
    workspace: str
    reads: list[tuple[str, str]]
    serve: Any  # a new host and service on the same store and forges

    def restart(self) -> None:
        """The work service stops, and another process serves the same store."""
        self.host.stop()
        self.host, self.work = self.serve()

    def place(self, repository: str, container: str | None = None) -> None:
        """A platform admin places the repository in a workspace (this one by default)."""
        canonical = self.forge.source_control._guard.canonical_id(
            "repo", repo_key(repository)
        )
        for name in (canonical, f"{canonical}/*"):
            self.h.admin(
                "put_placement", "source_control", name, container or self.workspace
            )

    def built_task(self, project_id: int, repository: str, stage: str = "security"):
        """A task whose agent built its branch and pushed it to the forge."""
        with self.h.as_(self.people["admin"]):
            task = self.work.create_task(project_id, NewTask("Fix login", stage=stage))
        run = Run(
            f"b{task.id}",
            task.id,
            project_id,
            Role.BUILDS,
            AgentPreset("claude"),
            RunStatus.STOPPED,
            T0,
            "in_progress",
            "build",
            branch=branch(task.id),
            base="main",
            session_id=f"s{task.id}",
        )
        runs = DocumentRunRepository(self.store)

        async def save(_work) -> None:
            await runs.save(run)

        self.work._in(WS, save)
        self.forge.push(repository, branch(task.id), {"app.py": "print('fixed')\n"})
        return task

    def landing(self, task_id: int):
        with self.h.as_(self.people["admin"]):
            return self.work.get_landing(task_id)

    def settled(self) -> None:
        self.host.run_settled()


def branch(task_id: int) -> str:
    return f"work/{task_id}-fix-login"


@pytest.fixture
def world(work_store, object_storage) -> Iterator[World]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(FEATURES)
    iam._register_catalog(CATALOG)
    iam._register_catalog(SC_CATALOG)
    h = IAMHarness(iam)
    forge = SourceControlWorld()
    reads: list[tuple[str, str]] = []
    get_proposal = forge.source_control.get_proposal

    def spied(*args, **kwargs):
        reads.append(("get_proposal", current_call_context().principal.id))
        return get_proposal(*args, **kwargs)

    forge.source_control.get_proposal = spied  # type: ignore[method-assign]

    def serve() -> tuple[WorkHost, WorkService]:
        host = WorkHost(
            work_store,
            object_storage,
            lease_seconds=10.0,  # one host: a short lease is lost on a loaded machine, and nothing here takes it over
            landing=LandingBinding(
                forge.source_control,
                scan=lambda workspace, runs: InMemorySecretScan({}),
                acting=CallActing(),
                refresh_every=0.05,
                check_every=0.01,
                head_every=0.001,
                head_tries=3,
                checks_grace=0.003,
                stop_wait=1.0,
                poll=0.001,
            ),
        )
        work = WorkService(host, InMemoryHistory())
        work.set_services(
            IEngine.Services(iam=iam, source_control=forge.source_control)
        )
        forge.source_control.set_services(IEngine.Services(iam=iam, work=work))
        host.bind_clearance(work.clearance())  # as `WorkService._build_host` does
        host.start()
        wait_for(lambda: host.serving)
        return host, work

    workspace = h.register(WS)
    people = {}
    for role in ("viewer", "member", "admin"):
        people[role] = h.user(role)
        h.attach(f"builtin.{role}", people[role].id, workspace)
        uses_the_features(h, people[role].id, workspace)
    people["quinn"] = h.user("quinn")  # a second admin
    h.attach("builtin.admin", people["quinn"].id, workspace)
    uses_the_features(h, people["quinn"].id, workspace)
    host, work = serve()
    world = World(h, work, host, forge, work_store, people, workspace, reads, serve)
    try:
        yield world
    finally:
        world.host.stop()


def project_on(world: World, repository: str, **fields) -> int:
    world.forge.repository(repository, ["release"])
    world.place(repository)
    with world.h.as_(world.people["admin"]):
        project = world.work.create_project(
            WS, NewProject("web", repository=repository, **fields)
        )
    assert project.repository == repository
    return project.id


def test_qa_opens_the_pull_request_and_done_merges_it(world, repository):
    project = project_on(world, repository)
    task = world.built_task(project, repository)
    admin = world.people["admin"]

    with world.h.as_(admin):
        world.work.move_task(task.id, "qa")
    wait_for(lambda: (world.landing(task.id).pull_request or _none).number is not None)
    [proposal] = world.forge.proposals(repository)
    assert proposal.state == "open"
    assert proposal.source_branch == branch(task.id)
    record = world.landing(task.id).pull_request
    assert (record.number, record.repository, record.state) == (
        proposal.number,
        repository,
        "open",
    )

    with world.h.as_(admin):
        world.work.move_task(task.id, "done")
    wait_for(
        lambda: (world.landing(task.id).landing or _none).status == "landed",
        seconds=30,
    )
    assert world.forge.proposal(repository, proposal.number).state == "merged"
    assert world.forge.file(repository, "main", "app.py") == "print('fixed')\n"
    landing = world.landing(task.id).landing
    assert landing.pull_number == proposal.number


def test_with_pull_requests_off_done_opens_and_merges_at_once(world, repository):
    project = project_on(world, repository, pull_requests=False)
    task = world.built_task(project, repository, stage="qa")
    with world.h.as_(world.people["admin"]):
        world.work.move_task(task.id, "done")
    wait_for(
        lambda: (world.landing(task.id).landing or _none).status == "landed",
        seconds=30,
    )
    [proposal] = world.forge.proposals(repository)
    assert proposal.state == "merged"


def test_a_landing_acts_for_the_person_who_moved_the_task(world):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="qa")
    admin = world.people["admin"]
    with world.h.as_(admin):
        world.work.move_task(task.id, "done")
    wait_for(lambda: world.landing(task.id).landing is not None)
    stored = world.work._in(
        WS, lambda work: work.landing.landing(task.id)
    )  # the domain record keeps whom it acts for
    assert stored.acting_for == admin.id


def test_the_landing_says_whether_it_is_on_with_or_without_a_history_line(world):
    """`lands` is the task's own field: a change of it with no actor (a coordinator's) writes no history line, and
    the answer still says it. Through NATS, an unset `lands` (an older engine) stays None."""
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="qa")
    assert served(lambda: world.landing(task.id)).lands is True
    served(
        lambda: world.work._in(
            WS, lambda work: work.board.choose_landing(task.id, False)
        )
    )
    assert served(lambda: world.landing(task.id)).lands is False
    with world.h.as_(world.people["admin"]):
        detail = served(lambda: world.work.get_task(task.id))
    assert "landing_off" not in [event.kind for event in detail.history]

    for lands in (False, None):
        sent = to_pb(TaskLanding(task.id, lands=lands), pb.TaskLanding)
        assert from_pb(sent).lands is lands


def may_not_merge(world: World, who: str) -> None:
    world.h.grant(
        world.people[who].id, statement("Deny", ["source_control:Merge"], ["*"])
    )


def landed_in_done(world: World, task_id: int) -> None:
    landed(world, task_id)
    with world.h.as_(world.people["admin"]):
        assert world.work.get_task(task_id).task.stage == "done"


@pytest.mark.parametrize("way", ["move", "approve", "code"])
def test_a_member_who_may_merge_lands_the_task(world, repository, way):
    """A Member with the default rights: their own move, or approval, into Done is the approval. A merge of the pull
    request in the Code app gives the same end."""
    project = project_on(world, repository)
    task = world.built_task(project, repository)
    with world.h.as_(world.people["member"]):
        world.work.move_task(task.id, "qa")
        wait_for(
            lambda: (world.landing(task.id).pull_request or _none).number is not None
        )
        if way == "move":
            world.work.move_task(task.id, "done")
        elif way == "approve":
            world.work.approve_stage(task.id)
        else:
            number = world.landing(task.id).pull_request.number
            world.forge.source_control.merge(repo_id=repository, number=number)
    landed_in_done(world, task.id)
    [proposal] = world.forge.proposals(repository)
    assert proposal.state == "merged"


def test_a_member_who_may_merge_retries_and_discards_a_landing(world):
    repository = "acme/web"
    project = project_on(world, repository)
    kept = world.built_task(project, repository, stage="qa")
    world.work._in(WS, lambda work: work.board.choose_landing(kept.id, False))
    with world.h.as_(world.people["admin"]):
        world.work.move_task(kept.id, "done")  # landing off: an approval, not a merge
    with world.h.as_(world.people["member"]):
        world.settled()
        world.work.discard_landing(kept.id)
        world.settled()
    assert world.forge.proposals(repository) == []


def test_who_may_not_merge_lands_nothing_by_any_way(world, repository):
    """An administrator and a Member, each denied `source_control:Merge`: every way to Done is refused, with the right
    that is missing and who can give it, and the task stays in QA."""
    project = project_on(world, repository)
    task = world.built_task(project, repository)
    with world.h.as_(world.people["quinn"]):
        world.work.move_task(task.id, "qa")
    wait_for(lambda: (world.landing(task.id).pull_request or _none).number is not None)
    number = world.landing(task.id).pull_request.number
    why = (
        f"you don't have the right to merge into {repository} (source_control:Merge). An administrator of its "
        "workspace can give you that right."
    )
    for who in ("member", "admin"):
        may_not_merge(world, who)
        with world.h.as_(world.people[who]):
            for write, what in (
                (lambda: world.work.move_task(task.id, "done"), "land"),
                (lambda: world.work.approve_stage(task.id), "land"),
                (lambda: world.work.approve_stage(task.id, "done"), "land"),
                (lambda: world.work.land_task(task.id), "land"),
                (lambda: world.work.land_task(task.id, reopen=True), "land"),
                (
                    lambda: world.work.discard_landing(task.id),
                    "discard the work of",
                ),
                (
                    lambda: world.work.open_pull_request(task.id),
                    "open the pull request of",
                ),
            ):
                with pytest.raises(PermissionDeniedError) as refused:
                    write()
                assert str(refused.value) == f"You may not {what} #{task.id}: {why}"
            with pytest.raises(PermissionDeniedError):
                world.forge.source_control.merge(repo_id=repository, number=number)
            assert world.work.get_task(task.id).task.stage == "qa"
    world.settled()
    [proposal] = world.forge.proposals(repository)
    assert proposal.state == "open"
    assert world.landing(task.id).landing is None


def subtasks_workflow(world: World):
    with world.h.as_(world.people["admin"]):
        flows = world.work.list_workflows(WS)
        return next(w for w in flows if w.name == "Standard subtasks")


def test_an_agent_lands_nothing_by_a_workflow_it_chose(world, monkeypatch):
    """The agent of a Member's task in Scoping puts it on the workflow of subtasks, whose agents land with no gate of a
    person: refused, and Standard's way to Done waits for the person."""
    monkeypatch.setattr(WorkService, "_require_work_feature", lambda *_: None)
    project = project_on(world, "acme/web")
    member = world.people["member"]
    container = world.h.iam.container("work", "project", str(project))
    with world.h.as_(member):
        task = world.work.create_task(project, NewTask("Fix login", stage="scoping"))

    def agent(session: str, stage: str, name: str, op: str, args: dict[str, Any]):
        world.work._in(
            WS,
            lambda work: work.board.link_agent(
                task.id, AgentLink(session), stage, as_agent=name
            ),
        )
        with world.h.as_(member):
            return world.work.agent_task(session, container, op, args)

    with pytest.raises(WorkInvalid, match="only a person chooses it"):
        agent("s1", "scoping", "scoping", "workflow", {"name": "Standard subtasks"})
    with world.h.as_(member):
        assert world.work.get_task(task.id).task.stage == "scoping"
        world.work.move_task(task.id, "in_progress")
    agent("s2", "in_progress", "build", "move", {"stage": "review"})
    agent("s3", "review", "review", "move", {"stage": "security"})
    done = agent("s4", "security", "security", "approve", {})
    assert done["stage"] == "qa"
    assert world.landing(task.id).landing is None


def test_who_may_not_merge_makes_no_task_in_done_and_starts_no_agent_there(world):
    """Two ways into the column that lands that are not a move: a task made there, and the start of an agent of it."""
    project = project_on(world, "acme/web")
    flow = subtasks_workflow(world)
    definition = copy.deepcopy(flow.definition)
    columns = {column["id"]: column for column in definition["columns"]}
    [helper] = columns["security"]["agents"]
    columns["security"]["agents"] = []
    columns["done"]["agents"].append({**helper, "id": "after", "label": "After"})
    with world.h.as_(world.people["admin"]):
        world.work.update_workflow(WS, flow.id, definition, flow.version)
        task = world.work.create_task(
            project, NewTask("Fix login", stage="security", workflow_id=flow.id)
        )
    may_not_merge(world, "member")
    with world.h.as_(world.people["member"]):
        for workflow_id in (None, flow.id):
            with pytest.raises(PermissionDeniedError):
                world.work.create_task(
                    project, NewTask("x", stage="done", workflow_id=workflow_id)
                )
        for write in (
            lambda: world.work.move_task(task.id, "done"),
            lambda: world.work.start_run(task.id, "after"),
        ):
            with pytest.raises(PermissionDeniedError) as refused:
                write()
            assert "source_control:Merge" in str(refused.value)
        assert world.work.get_task(task.id).task.stage == "security"

    # As a Master's step names it, before anybody approves it.
    async def lands(work):
        organisation = world.host._organisation_of(WS) or ""
        gates = OrganisationStageGates(_HostScope(world.host, organisation))
        return [
            await gates.lands(task.id, agent="after"),
            await gates.lands(task.id, agent="review"),
        ]

    assert world.work._in(WS, lands) == ["done", None]


def protections(world: World, repository: str) -> dict[str, bool]:
    """By branch protected on the forge, whether only the platform's own account writes there."""
    double, path = world.forge.double(repository)
    return {
        name: rule["service_only"]
        for name, rule in double._repo(path)["protection"].items()
    }


def in_code_app(world: World, repository: str, branch: str) -> list[Any]:
    """Each write on `branch` the Code app has, as `source_control` takes it."""
    sc = world.forge.source_control
    return [
        lambda: sc.upsert_file(
            repo_id=repository, path="x.py", content="x", message="m", branch=branch
        ),
        lambda: sc.upsert_files(
            repo_id=repository,
            files=[FileWrite("y.py", "y")],
            message="m",
            branch=branch,
        ),
        lambda: sc.delete_branch(repo_id=repository, name=branch),
    ]


def test_the_branches_where_tasks_land_are_protected(world, repository):
    """The project's branch when it gets its repository, and another one when a task chooses it: only the platform's
    account writes there on the forge, and through `source_control` only who may merge. The other branches stay open."""
    project = project_on(world, repository)
    world.settled()
    assert protections(world, repository) == {"main": True}
    member, admin = world.people["member"], world.people["admin"]
    may_not_merge(world, "member")
    with world.h.as_(member):
        for write in in_code_app(world, repository, "main"):
            with pytest.raises(PermissionDeniedError, match="right to merge"):
                write()
        for write in in_code_app(world, repository, "release"):
            write()  # nothing lands there
    world.forge.push(repository, "stable")
    with world.h.as_(admin):
        task = world.work.create_task(project, NewTask("Fix login"))
    world.work._in(WS, lambda work: work.board.choose_target(task.id, "stable"))
    world.settled()
    assert protections(world, repository) == {"main": True, "stable": True}
    with world.h.as_(member):
        for write in in_code_app(world, repository, "stable"):
            with pytest.raises(PermissionDeniedError, match="right to merge"):
                write()
    with world.h.as_(admin):
        for write in in_code_app(world, repository, "stable"):
            write()
    # A task that names its branch when it is made, as a schedule makes one.
    world.forge.push(repository, "v2")
    world.work._in(WS, lambda work: work.board.create(project, "Nightly", target="v2"))
    world.settled()
    assert protections(world, repository)["v2"]


def test_the_branches_chosen_follow_the_project_to_another_repository(world):
    """The project leaves `acme/web` for `acme/api`: what its open tasks chose is protected there, and what an archived
    one chose is once it is back on the board."""
    project = project_on(world, "acme/web")
    world.forge.repository("acme/api", ["stable", "v2"])
    world.place("acme/api")

    def make(target: str, stage: str) -> int:
        world.forge.push("acme/web", target)
        made = world.work._in(
            WS,
            lambda work: work.board.create(project, "Fix", stage=stage, target=target),
        )
        return made.id

    make("stable", "ready")
    old = make("v2", "done")
    world.settled()  # what the creates protect, before the project leaves
    world.work._in(WS, lambda work: work.board.archive(old))
    with world.h.as_(world.people["admin"]):
        world.work.update_project(project, ProjectChanges(repository="acme/api"))
    world.settled()
    assert protections(world, "acme/api") == {"main": True, "stable": True}

    world.work._in(WS, lambda work: work.board.unarchive(old))
    world.settled()
    assert protections(world, "acme/api")["v2"]


def test_a_task_says_that_it_lands_only_where_there_is_a_repository(world):
    """A page asks for the right to merge for a move that lands: with no repository the move lands nothing."""
    with world.h.as_(world.people["admin"]):
        bare = world.work.create_project(WS, NewProject("notes"))
        made = world.work.create_task(bare.id, NewTask("Write"))
        assert made.lands is False
        assert world.work.get_task(made.id).task.lands is False
        [shown] = world.work.board(WS).tasks
        assert shown.lands is False
    project = project_on(world, "acme/web")
    with world.h.as_(world.people["admin"]):
        made = world.work.create_task(project, NewTask("Fix login"))
        assert made.lands is True
        assert {t.id: t.lands for t in world.work.board(WS).tasks}[made.id] is True


def test_a_project_from_before_gets_its_protection_at_the_next_start(world):
    """A project stored by an engine that protected nothing: the first start of this one protects its branch."""
    repository = "acme/web"
    project_on(world, repository)
    world.settled()
    double, path = world.forge.double(repository)
    world.host.stop()
    double._repo(path)["protection"].clear()
    for stored in world.store.read_all(LANDING_BRANCHES):
        world.store.documents.delete(LANDING_BRANCHES.name, stored.id)

    world.host, world.work = world.serve()
    wait_for(lambda: protections(world, repository) == {"main": True})


def test_a_protection_the_forge_refuses_shows_on_the_project_until_it_takes_it(world):
    repository = "acme/web"
    double, _ = world.forge.double(repository)
    set_protection = double.set_branch_protection

    def refuse(**_: Any) -> None:
        raise AccessDeniedError("Upgrade to GitHub Pro.")

    double.set_branch_protection = refuse  # type: ignore[method-assign]
    project = project_on(world, repository)
    world.settled()
    with world.h.as_(world.people["member"]):
        shown = world.work.get_project(project).unprotected
        assert shown is not None and shown.endswith("Upgrade to GitHub Pro.")
        assert [p.unprotected for p in world.work.list_projects(WS)] == [shown]
        assert world.work.get_project(project).protected is False

    double.set_branch_protection = set_protection  # type: ignore[method-assign]
    world.work._in(WS, lambda work: work.branches.retry())
    with world.h.as_(world.people["member"]):
        assert world.work.get_project(project).unprotected is None
        assert world.work.get_project(project).protected is True
    assert protections(world, repository) == {"main": True}


def test_what_the_landing_of_a_waiting_task_needs(world):
    """`needs_you.LandingGates` on real boards: the right to land for a task in QA, the approval of the stage where the
    project names no repository, and nothing where no approval of a person leads to Done."""
    project = project_on(world, "acme/web")
    with world.h.as_(world.people["admin"]):
        bare = world.work.create_project(WS, NewProject("notes")).id
        tasks = [
            world.work.create_task(where, NewTask("Fix", stage=stage)).id
            for where, stage in ((project, "qa"), (bare, "qa"), (project, "review"))
        ]

    async def steps(work):
        organisation = world.host._organisation_of(WS) or ""
        gates = OrganisationStageGates(_HostScope(world.host, organisation))
        return [await gates.landing_steps(task_id) for task_id in (*tasks, 9999)]

    assert world.work._in(WS, steps) == [
        ("move:done", "land"),
        ("move:done", "approve:done"),
        (),
        (),
    ]


def test_a_viewer_lands_nothing(world):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="qa")
    with world.h.as_(world.people["viewer"]):
        for write in (
            lambda: world.work.move_task(task.id, "done"),
            lambda: world.work.approve_stage(task.id),
            lambda: world.work.land_task(task.id),
            lambda: world.work.discard_landing(task.id),
            lambda: world.work.open_pull_request(task.id),
        ):
            with pytest.raises(PermissionDeniedError):
                write()
        assert world.work.get_task(task.id).task.stage == "qa"


def test_what_lands_nowhere_still_needs_an_administrator(world):
    """A task with no repository, one whose landing is off, and a task made in Done: the right to merge says nothing
    of them, so each keeps its approval (`work:ApproveStage`)."""
    member, admin = world.people["member"], world.people["admin"]
    with world.h.as_(admin):
        nowhere = world.work.create_project(WS, NewProject("notes"))
        note = world.work.create_task(nowhere.id, NewTask("Write it", stage="qa"))
    project = project_on(world, "acme/web")
    off = world.built_task(project, "acme/web", stage="qa")
    world.work._in(WS, lambda work: work.board.choose_landing(off.id, False))
    with world.h.as_(member):
        for write in (
            lambda: world.work.move_task(note.id, "done"),
            lambda: world.work.approve_stage(note.id),
            lambda: world.work.land_task(note.id),
            lambda: world.work.discard_landing(note.id),
            lambda: world.work.open_pull_request(note.id),
            lambda: world.work.move_task(off.id, "done"),
            lambda: world.work.create_task(project, NewTask("Shipped", stage="done")),
        ):
            with pytest.raises(PermissionDeniedError) as refused:
                write()
            assert refused.value.action == "work:ApproveStage"
        for task in (note, off):
            assert world.work.get_task(task.id).task.stage == "qa"
    with world.h.as_(admin):
        assert world.work.move_task(note.id, "done").stage == "done"


def test_a_read_only_cap_refuses_each_landing_write(world):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="qa")
    h = world.h
    with as_service_account("engine"):
        cap = h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        h.iam.attach_policy(cap.id, world.people["admin"].id, world.workspace)
    with h.as_(world.people["admin"]):
        assert world.work.get_landing(task.id).task_id == task.id
        for write in (
            lambda: world.work.land_task(task.id),
            lambda: world.work.discard_landing(task.id),
            lambda: world.work.open_pull_request(task.id),
            lambda: world.work.update_project(project, ProjectChanges(repository="")),
            lambda: world.work.update_project(
                project, ProjectChanges(pull_requests=False)
            ),
        ):
            with pytest.raises(PermissionDeniedError):
                write()


def test_a_project_names_only_a_repository_its_admin_reads(world):
    admin = world.people["admin"]
    world.forge.repository("acme/web", [])
    world.forge.repository("acme/secret", [])
    world.place("acme/web")
    world.place("acme/secret", world.h.register("ws-2"))
    with world.h.as_(admin):
        project = world.work.create_project(WS, NewProject("web"))
        with pytest.raises(WorkInvalid, match="may not read it"):
            world.work.update_project(
                project.id, ProjectChanges(repository="acme/secret")
            )
        with pytest.raises(WorkInvalid, match="may not read it"):
            world.work.create_project(WS, NewProject("api", repository="acme/none"))
        changed = world.work.update_project(
            project.id, ProjectChanges(repository="acme/web")
        )
        assert changed.repository == "acme/web"
        assert world.work.get_project(project.id).repository == "acme/web"
        cleared = world.work.update_project(project.id, ProjectChanges(repository=""))
        assert cleared.repository is None


def test_a_repository_of_a_named_forge_must_be_placed_in_the_project_s_workspace(
    world,
):
    admin = world.people["admin"]
    world.forge.repository("github:acme/web", [])
    world.h.grant(
        admin.id,
        statement(
            "Allow",
            ["source_control:ListBranches", "source_control:ListContents"],
            ["*"],
        ),
    )
    with world.h.as_(admin):
        project = world.work.create_project(WS, NewProject("web"))
        with pytest.raises(WorkInvalid, match="not placed in this workspace"):
            world.work.update_project(
                project.id, ProjectChanges(repository="github:acme/web")
            )
    world.place("github:acme/web")
    with world.h.as_(admin):
        changed = world.work.update_project(
            project.id, ProjectChanges(repository="github:acme/web")
        )
    assert changed.repository == "github:acme/web"


def test_the_refresh_reads_as_the_work_account_which_may_not_write(world):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository)
    with world.h.as_(world.people["admin"]):
        world.work.move_task(task.id, "qa")
    wait_for(lambda: (world.landing(task.id).pull_request or _none).number is not None)
    number = world.landing(task.id).pull_request.number
    world.reads.clear()
    wait_for(lambda: any(who == WORK_ACCOUNT for _, who in world.reads))

    sc = world.forge.source_control
    with as_service_account(WORK_ACCOUNT):
        assert sc.get_proposal(repo_id=repository, number=number).number == number
        sc.list_checks(repo_id=repository, number=number)
        assert branch(task.id) in {b.name for b in sc.list_branches(repo_id=repository)}
        sc.get_diff(
            repo_id=repository,
            base=world.forge.head(repository, "main"),
            head=world.forge.head(repository, branch(task.id)),
        )
        with pytest.raises(PermissionDeniedError):
            sc.merge(repo_id=repository, number=number)
        with pytest.raises(PermissionDeniedError):
            sc.update_proposal(repo_id=repository, number=number, state="closed")
        with pytest.raises(PermissionDeniedError):
            sc.delete_branch(repo_id=repository, name=branch(task.id))
        with pytest.raises(PermissionDeniedError):
            sc.create_branch(repo_id=repository, name="other", from_ref="main")
    assert world.forge.proposal(repository, number).state == "open"


def test_a_pull_request_merged_on_the_forge_brings_its_task_to_done(world):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository)
    with world.h.as_(world.people["admin"]):
        world.work.move_task(task.id, "qa")
    wait_for(lambda: (world.landing(task.id).pull_request or _none).number is not None)
    number = world.landing(task.id).pull_request.number
    world.forge.change_by_hand(repository, number, PullState.MERGED)

    def done() -> bool:
        with world.h.as_(world.people["admin"]):
            return world.work.get_task(task.id).task.stage == "done"

    wait_for(done, seconds=30)
    wait_for(
        lambda: (world.landing(task.id).landing or _none).status == "landed",
        seconds=30,
    )


def test_a_landing_waiting_for_checks_goes_on_after_a_restart_for_the_same_person(
    world,
):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository)
    admin = world.people["admin"]
    merged_by: list[str | None] = []
    merge = world.forge.source_control.merge

    def spied(*args, **kwargs):
        person = current_call_context().user
        merged_by.append(person.id if person is not None else None)
        return merge(*args, **kwargs)

    world.forge.source_control.merge = spied  # type: ignore[method-assign]
    with world.h.as_(admin):
        world.work.move_task(task.id, "qa")
    wait_for(lambda: (world.landing(task.id).pull_request or _none).number is not None)
    number = world.landing(task.id).pull_request.number
    world.forge.set_checks(
        repository, number, [PullCheck("ci", CheckState.PENDING, None)]
    )
    with world.h.as_(admin):
        world.work.move_task(task.id, "done")
    wait_for(lambda: (world.landing(task.id).landing or _none).waiting is not None)

    started = time.monotonic()
    world.restart()
    assert (
        time.monotonic() - started < 10
    )  # the stop cut the wait: it did not wait for the checks
    landing = world.landing(task.id).landing
    assert (landing.status, landing.waiting is not None) == ("landing", True)
    assert world.forge.proposal(repository, number).state == "open"

    world.forge.set_checks(
        repository, number, [PullCheck("ci", CheckState.PASSING, None)]
    )
    wait_for(
        lambda: (world.landing(task.id).landing or _none).status == "landed",
        seconds=30,
    )
    assert world.forge.proposal(repository, number).state == "merged"
    assert merged_by == [admin.id]


def merges_by(world: World) -> dict[int, str | None]:
    """Whom each merge of a pull request acts for, by its number: spied on the forge."""
    merged: dict[int, str | None] = {}
    merge = world.forge.source_control.merge

    def spied(*args, **kwargs):
        person = current_call_context().user
        merged[kwargs["number"]] = person.id if person is not None else None
        return merge(*args, **kwargs)

    world.forge.source_control.merge = spied  # type: ignore[method-assign]
    return merged


def opened(world: World, task_id: int) -> int:
    wait_for(lambda: (world.landing(task_id).pull_request or _none).number is not None)
    return world.landing(task_id).pull_request.number


def landed(world: World, task_id: int) -> None:
    wait_for(
        lambda: (world.landing(task_id).landing or _none).status == "landed",
        seconds=30,
    )


def held_after(world: World, repository: str):
    """Task A in QA with its pull request; task B moved into Done by the admin while it lands after A."""
    project = project_on(world, repository)
    first = world.built_task(project, repository, stage="security")
    second = world.built_task(project, repository, stage="security")
    admin = world.people["admin"]
    with world.h.as_(admin):
        world.work.move_task(first.id, "qa")
        world.work.move_task(second.id, "qa")
    numbers = opened(world, first.id), opened(world, second.id)
    with world.h.as_(admin):
        world.work.link_tasks(second.id, first.id, "lands")
        world.work.move_task(second.id, "done")
    world.settled()
    assert world.landing(second.id).landing is None  # held: it waits for A
    return first, second, numbers


def test_a_held_task_lands_for_who_moved_it_once_a_pull_request_merged_by_hand_lifts_it(
    world,
):
    repository = "acme/web"
    merged = merges_by(world)
    first, second, (first_number, second_number) = held_after(world, repository)

    # A's pull request is merged by hand: the refresh, as the work account, brings A to Done, and A's landing lifts
    # B's link. B lands for the admin who moved it into Done, never as the work account.
    world.forge.change_by_hand(repository, first_number, PullState.MERGED)
    landed(world, first.id)
    landed(world, second.id)
    assert world.forge.proposal(repository, second_number).state == "merged"
    assert merged == {second_number: world.people["admin"].id}
    stored = world.work._in(WS, lambda work: work.landing.landing(second.id))
    assert stored.acting_for == world.people["admin"].id


def test_a_held_task_lands_for_who_moved_it_once_another_person_landed_the_task_it_waits_for(
    world,
):
    repository = "acme/web"
    merged = merges_by(world)
    first, second, (first_number, second_number) = held_after(world, repository)

    with world.h.as_(world.people["quinn"]):
        world.work.move_task(first.id, "done")
    landed(world, first.id)
    landed(world, second.id)
    assert merged == {
        first_number: world.people["quinn"].id,
        second_number: world.people["admin"].id,
    }


def test_a_task_that_landed_enters_done_again_without_a_landing_check(world):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="qa")
    admin = world.people["admin"]
    with world.h.as_(admin):
        world.work.move_task(task.id, "done")
    landed(world, task.id)
    world.h.grant(admin.id, statement("Deny", ["source_control:Merge"], ["*"]))
    with world.h.as_(admin):
        world.work.move_task(task.id, "qa")
        assert world.work.move_task(task.id, "done").stage == "done"
    world.settled()
    assert world.landing(task.id).landing.status == "landed"


def test_a_project_saved_with_its_repository_unchanged_checks_nothing(world):
    repository = "acme/web"
    project = project_on(world, repository)
    admin = world.people["admin"]
    # The admin no longer reads the repository: a form that sends each field again still saves.
    world.h.grant(admin.id, statement("Deny", ["source_control:ListBranches"], ["*"]))
    with world.h.as_(admin):
        changed = world.work.update_project(
            project, ProjectChanges(name="web app", repository=f" {repository} ")
        )
        assert (changed.name, changed.repository) == ("web app", repository)
        with pytest.raises(WorkInvalid, match="may not read it"):
            world.work.update_project(project, ProjectChanges(repository="acme/api"))


def test_a_workspace_composed_while_the_host_stops_starts_no_refresh(world):
    world.h.register("ws-2")
    host = world.host

    async def composed_while_closing():
        host._closing = True
        try:
            work = await host.workspace("ws-2")
            return work.pulls._refreshing, work.landing._stopping
        finally:
            host._closing = False

    assert host._loop is not None
    refreshing, stopping = asyncio.run_coroutine_threadsafe(
        composed_while_closing(), host._loop
    ).result(10)
    assert (refreshing, stopping) == (None, True)


def merges_tried(world: World, fail_first: bool = False) -> list[str | None]:
    """Whom each merge acts for, in order; with `fail_first`, the forge fails the first one."""
    calls: list[str | None] = []
    merge = world.forge.source_control.merge

    def spied(*args, **kwargs):
        person = current_call_context().user
        calls.append(person.id if person is not None else None)
        if fail_first and len(calls) == 1:
            raise RuntimeError("the forge is down")
        return merge(*args, **kwargs)

    world.forge.source_control.merge = spied  # type: ignore[method-assign]
    return calls


def failed(world: World, task_id: int):
    wait_for(
        lambda: (world.landing(task_id).landing or _none).status == "failed",
        seconds=30,
    )
    return world.landing(task_id).landing


def held_in_done(world: World, repository: str):
    """Task T in Done, its pull request open, held by a `lands` link to U that the admin made before the move."""
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="security")
    admin = world.people["admin"]
    with world.h.as_(admin):
        world.work.move_task(task.id, "qa")
        other = world.work.create_task(project, NewTask("Write the spec"))
        world.work.link_tasks(task.id, other.id, "lands")
    opened(world, task.id)
    with world.h.as_(admin):
        world.work.move_task(task.id, "done")
    world.settled()
    assert world.landing(task.id).landing is None  # held: it waits for U
    return project, task, other


def test_a_link_added_and_removed_on_a_failed_landing_lands_nothing_for_the_mover(
    world,
):
    repository = "acme/web"
    project = project_on(world, repository)
    task = world.built_task(project, repository, stage="qa")
    admin, member = world.people["admin"], world.people["member"]
    calls = merges_tried(world, fail_first=True)
    with world.h.as_(admin):
        world.work.move_task(task.id, "done")
        other = world.work.create_task(project, NewTask("Write the spec"))
    before = failed(world, task.id)
    assert calls == [admin.id]

    # A member, with LinkTasks but no LandTask and no Merge, adds a lands link and removes it.
    with world.h.as_(member):
        world.work.link_tasks(task.id, other.id, "lands")
        world.work.unlink_tasks(task.id, other.id)
    world.settled()

    after = world.landing(task.id).landing
    assert (after.status, after.error, after.started_at) == (
        before.status,
        before.error,
        before.started_at,
    )
    assert calls == [admin.id]  # no forge call acted for the admin again
    assert [p.state for p in world.forge.proposals(repository)] == ["open"]


def test_a_link_made_after_the_move_into_done_lends_the_mover_nothing(world):
    repository = "acme/web"
    calls = merges_tried(world)
    project, task, first = held_in_done(world, repository)
    admin, member = world.people["admin"], world.people["member"]
    with world.h.as_(admin):
        second = world.work.create_task(project, NewTask("Review the spec"))
    with world.h.as_(member):
        world.work.link_tasks(task.id, second.id, "lands")
    with world.h.as_(admin):
        world.work.delete_task(
            first.id
        )  # its link goes: the member's still holds the task
    world.settled()
    assert world.landing(task.id).landing is None

    with world.h.as_(member):
        world.work.unlink_tasks(task.id, second.id)
    landing = failed(world, task.id)
    assert landing.error == LINKED_AFTER_MOVE
    assert calls == []
    assert [p.state for p in world.forge.proposals(repository)] == ["open"]


def test_a_held_task_does_not_land_once_its_link_lifts(world):
    repository = "acme/web"
    calls = merges_tried(world)
    _, task, other = held_in_done(world, repository)

    async def refused(work) -> None:
        for _ in range(
            3
        ):  # git refused as many landings as Done allows: the work service holds the task
            await work.board.landing_refused(task.id)

    world.work._in(WS, refused)
    with world.h.as_(world.people["member"]):
        world.work.unlink_tasks(task.id, other.id)
    landing = failed(world, task.id)
    assert landing.error.startswith("It is held, a hold only the owner lifts:")
    assert calls == []


class _None:
    number = None
    status = None
    waiting = None


_none = _None()


# What was pushed after the approval


def _run_is(world: World, task_id: int, status: RunStatus) -> None:
    runs = DocumentRunRepository(world.store)

    async def save(_work) -> None:
        run = await runs.get(f"b{task_id}")
        assert run is not None
        await runs.save(dataclasses.replace(run, status=status))

    world.work._in(WS, save)


def _ended(world: World, task_id: int):
    """The task's landing, once it landed or failed."""
    wait_for(
        lambda: (
            (found := world.landing(task_id).landing) is not None
            and found.status in ("landed", "failed")
        )
    )
    return world.landing(task_id).landing


@pytest.mark.parametrize("pulls", [False, True], ids=["no-pulls", "pulls"])
def test_a_task_that_waited_for_another_lands_only_what_was_approved(
    world, repository, pulls
):
    """With pull requests off, or with no stay in QA, no review names a head: the move into Done does, and it waits for
    its link here."""
    project = project_on(world, repository, pull_requests=pulls)
    world.settled()
    first = world.built_task(project, repository)
    task = world.built_task(project, repository)
    with world.h.as_(world.people["admin"]):
        world.work.link_tasks(task.id, first.id, "lands")
        world.work.move_task(task.id, "done")
        world.settled()
    assert world.landing(task.id).landing is None

    world.forge.push(repository, branch(task.id), {"late.py": "nobody read it\n"})
    with world.h.as_(world.people["admin"]):
        world.work.move_task(first.id, "done")
    assert _ended(world, first.id).status == "landed"

    ended = _ended(world, task.id)
    assert ended.status == "failed"
    assert "when its landing was approved" in ended.error
    assert world.forge.file(repository, "main", "late.py") is None

    with world.h.as_(world.people["admin"]):
        world.work.land_task(task.id)  # a person read it
    wait_for(lambda: world.landing(task.id).landing.status == "landed")
    assert world.forge.file(repository, "main", "late.py") == "nobody read it\n"


@pytest.mark.parametrize("pulls", [False, True], ids=["no-pulls", "pulls"])
def test_a_coordinator_s_retry_lands_only_what_was_approved(world, repository, pulls):
    project = project_on(world, repository, pull_requests=pulls)
    world.settled()
    task = world.built_task(project, repository)
    _run_is(world, task.id, RunStatus.RUNNING)
    with world.h.as_(world.people["admin"]):
        world.work.move_task(task.id, "done")
    world.forge.push(repository, branch(task.id), {"late.py": "nobody read it\n"})
    _run_is(world, task.id, RunStatus.STOPPED)
    first = _ended(world, task.id)
    assert first.status == "failed"

    async def retry(work) -> None:  # `BoardTaskAgents.retry_landing`
        await work.landing.land(task.id, allow_held=False)
        await work.landing.settled()

    with world.h.as_(world.people["admin"]):
        world.work._in(WS, retry)
    again = world.landing(task.id).landing
    assert (again.status, again.error) == ("failed", first.error)
    assert again.started_at > first.started_at
    assert world.forge.file(repository, "main", "late.py") is None


def _pushes(monkeypatch, answer) -> None:
    """Each read of a task's branch for its pull request ends with `answer`."""

    async def push(self, spec):
        raise answer

    monkeypatch.setattr(SourceControlLands, "push", push)


def test_a_retry_after_an_early_failure_lands_only_what_was_approved(
    world, repository, monkeypatch
):
    """The forge did not answer before a pull request was opened, so its record names no head: the landing does."""
    project = project_on(world, repository, pull_requests=True)
    world.settled()
    task = world.built_task(project, repository)
    with monkeypatch.context() as down:
        _pushes(down, LandingFailed("The forge did not answer."))
        with world.h.as_(world.people["admin"]):
            world.work.move_task(task.id, "done")
        assert _ended(world, task.id).error == "The forge did not answer."
    world.forge.push(repository, branch(task.id), {"late.py": "nobody read it\n"})

    async def retry(work) -> None:
        await work.landing.land(task.id, allow_held=False)
        await work.landing.settled()

    for _ in range(2):  # a second one finds no head on a record either
        with world.h.as_(world.people["admin"]):
            world.work._in(WS, retry)
        again = world.landing(task.id).landing
        assert again.status == "failed"
        assert "when its landing was approved" in again.error
    assert world.forge.proposals(repository) == []
    assert world.forge.file(repository, "main", "late.py") is None

    with world.h.as_(world.people["admin"]):
        world.work.land_task(task.id)  # a person read it
    wait_for(lambda: world.landing(task.id).landing.status == "landed")
    assert world.forge.file(repository, "main", "late.py") == "nobody read it\n"


@pytest.mark.parametrize("pulls", [False, True], ids=["no-pulls", "pulls"])
def test_a_head_that_was_not_read_at_the_move_lands_nothing_until_a_retry(
    world, repository, pulls, monkeypatch
):
    project = project_on(world, repository, pull_requests=pulls)
    world.settled()
    task = world.built_task(project, repository)

    async def head(self, repository, branch):
        raise LandingFailed("The forge did not answer.")

    with monkeypatch.context() as down:
        down.setattr(SourceControlLands, "head", head)
        with world.h.as_(world.people["admin"]):
            moved = world.work.move_task(task.id, "done")
    assert moved.stage == "done"
    ended = _ended(world, task.id)
    assert ended.status == "failed"
    assert ended.error in (NO_HEAD_KEPT, "The forge did not answer.")
    assert world.forge.proposals(repository) == []

    with world.h.as_(world.people["admin"]):
        world.work.land_task(task.id)
    wait_for(lambda: world.landing(task.id).landing.status == "landed")


def test_a_branch_put_back_or_removed_after_the_approval_is_not_nothing_to_land(
    world, repository
):
    project = project_on(world, repository, pull_requests=True)
    world.settled()
    task = world.built_task(project, repository)
    _run_is(world, task.id, RunStatus.RUNNING)
    with world.h.as_(world.people["admin"]):
        world.work.move_task(task.id, "done")
    double, path = world.forge.double(repository)
    double.delete_branch(repo_id=path, name=branch(task.id))
    _run_is(world, task.id, RunStatus.STOPPED)
    ended = _ended(world, task.id)
    assert ended.status == "failed"
    assert "and is gone, so nothing merged" in ended.error
