"""What the work service asks of the other services, over a real broker, as production asks it: its `services` are the
NATS facades of the engine's owners (`nats_engine`), and each owner checks the caller that the token names.

- A task's changes, read for a Master: its account for its person, with the delegation that this account holds.
- The repository of a project: its branches, as the person who names it.
- The pull request refresh: as the work service's own account, which only reads the forge.
- The keys a person may use, when the secret is in another deployment's store.
- The reports of the agent sessions, on the bus.
- An item of Needs you: the inbox keeps its container and lets its recipient close it.

Each needs ``nats-server``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    SessionEvent,
)
from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
    NATSJetStreamAdapter,
)
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    nats_server,
)
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    IAMHarness,
    org,
    statement,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import OpenGate
from naas_abi_core.services.notification.NotificationService import NotificationService
from naas_abi_core.services.secret.adaptors.primary.secret__primary_adapter__NATS import (
    SecretPrimaryAdapterNATS,
)
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.work.host.agent_accounts import AgentAccounts
from naas_abi_core.services.work.host.agent_acting import (
    GivenConsent,
    master_account,
)
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.needs_you.adapters.secondary.notification_service_notifications import (
    NotificationServiceNotifications,
)
from naas_abi_core.services.work.needs_you.domain.models import Item
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (
    SourceControlBranchHeads,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlForges,
)
from naas_abi_core.services.work.runs.domain.models import ForgeInfo
from naas_abi_core.services.work.tests.nats_engine import nats_engine
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    ProjectChanges,
    WorkInvalid,
)
from naas_abi_core.services.work.WorkService import WorkService, _usable_by

WS = "ws-1"
REPOSITORY = "acme/web"


def wait_for(condition: Callable[[], Any], seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


@dataclass
class World:
    h: IAMHarness
    work: WorkService
    runs: InMemoryRuns
    forges: SourceControlWorld
    services: IEngine.Services
    people: dict[str, Any]
    workspace: str
    inbox: NotificationService


@pytest.fixture
def world(work_store, object_storage, nats_url: str) -> Iterator[World]:
    """An engine in NATS mode with IAM, two forges in memory, the inbox and the work service. `ada` is an admin of the
    workspace, which holds the repository; `bob` has the rights of Work there, and none on the repository."""
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    h = IAMHarness(iam)
    workspace = h.register(WS)
    people = {name: h.user(name) for name in ("ada", "bob")}
    h.attach("builtin.admin", people["ada"].id, workspace)
    h.grant(people["bob"].id, statement("Allow", ["work:*"], ["*"]))
    forges = SourceControlWorld()
    inbox = NotificationService(
        NotificationMemoryStore(),
        gate=OpenGate(),
        vapid_store=MemoryVapidKeyStore(),
        push_runner=lambda work: work(),
    )
    runs = InMemoryRuns()
    work = WorkService(history=InMemoryHistory())
    owners = IEngine.Services(
        iam=iam, source_control=forges.source_control, notification=inbox, work=work
    )
    with nats_engine(owners, nats_url) as facades:
        # In its workspace, as the web app makes it: an agent's account reaches what is in its organisation only.
        with (
            as_service_account("engine"),
            use_call_context(replace(current_call_context(), container=workspace)),
        ):
            owner, name = REPOSITORY.split("/")
            facades.source_control.ensure_repo(owner=owner, name=name)
        # The host on the facades, as `WorkService.start` makes it.
        host = WorkHost(
            work_store,
            object_storage,
            sessions=runs,
            lease_seconds=10.0,
            heads=SourceControlBranchHeads(facades.source_control),
        )
        work._host = host
        host.start()
        wait_for(lambda: host.serving)
        try:
            yield World(h, work, runs, forges, facades, people, workspace, inbox)
        finally:
            host.stop()


def _names(world: World, repository: str) -> int:
    """A project of the workspace that names the repository, made and changed by ada."""
    with world.h.as_(world.people["ada"]):
        project = world.work.create_project(
            WS, NewProject("web", default_branch="main")
        )
        world.work.update_project(project.id, ProjectChanges(repository=repository))
    return project.id


def _built(world: World, project_id: int) -> tuple[int, str]:
    with world.h.as_(world.people["ada"]):
        task = world.work.create_task(
            project_id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")

        def recorded() -> bool:
            return any(r.session_id for r in world.work.get_task(task.id).runs)

        wait_for(recorded)
    spec = next(s for s in world.runs.started if s.task_id == task.id)
    assert spec.branch is not None
    return task.id, spec.branch


# -- a task's changes for a Master ------------------------------------------------------------------------------------


def _master_of(world: World, name: str):
    """The context of a call by the person's own Master: its account for them, with a delegation from IAM."""
    person = world.people[name]
    accounts = AgentAccounts(world.h.iam, InMemoryHistory())
    account = master_account("org-1", person.id)
    consent = GivenConsent(person.id)
    with as_service_account("engine"):
        accounts.open_from(account, [org()], consent)
    return accounts.acting(account, consent)


def test_a_master_reads_a_task_s_changes_with_its_own_delegation(world: World):
    """The forge sees the Master's account for its person, not the engine: the account's delegation crosses the wire."""
    task_id, branch = _built(world, _names(world, REPOSITORY))
    head = world.forges.push(REPOSITORY, branch, {"login.py": "x = 1\n"})
    seen: list[tuple[str | None, str | None]] = []
    _spy(world.forges.source_control, "get_diff", seen)
    with _master_of(world, "ada") as context:
        changes = world.work.get_changes(task_id)
    assert (changes.head, [f.path for f in changes.files]) == (head, ["login.py"])
    assert seen == [(context.principal.id, world.people["ada"].id)]


def test_a_master_reads_no_more_than_its_person(world: World):
    """bob reads the task, and not its repository: neither does his Master."""
    task_id, branch = _built(world, _names(world, REPOSITORY))
    world.forges.push(REPOSITORY, branch, {"login.py": "x = 1\n"})
    with _master_of(world, "bob"), pytest.raises(WorkInvalid, match="may not read it"):
        world.work.get_changes(task_id)


def _spy(service: Any, name: str, seen: list) -> None:
    """Keep who acts, and for whom, at each call of the owner's operation."""
    call = getattr(service, name)

    def spied(*args: Any, **kwargs: Any) -> Any:
        context = current_call_context()
        seen.append((context.principal.id, context.user.id if context.user else None))
        return call(*args, **kwargs)

    setattr(service, name, spied)


# -- the repository of a project --------------------------------------------------------------------------------------


def test_a_project_names_a_repository_that_its_person_reads(world: World):
    seen: list[tuple[str | None, str | None]] = []
    _spy(world.forges.source_control, "list_branches", seen)
    project = _names(world, REPOSITORY)
    with world.h.as_(world.people["ada"]):
        assert world.work.get_project(project).repository == REPOSITORY
    # The engine carries the person: the owner decides with their rights.
    assert {person for _, person in seen} == {world.people["ada"].id}


@pytest.mark.parametrize("repository", [REPOSITORY, "acme/none"])
def test_a_project_names_no_repository_that_its_person_does_not_read(
    world: World, repository: str
):
    """One that they may not read, and one that is not there: the same answer."""
    with world.h.as_(world.people["bob"]):
        project = world.work.create_project(WS, NewProject("site"))
        with pytest.raises(WorkInvalid, match="or you may not (read it|list)|list the"):
            world.work.update_project(project.id, ProjectChanges(repository=repository))
        assert world.work.get_project(project.id).repository is None


# -- the pull request refresh -----------------------------------------------------------------------------------------


def _proposal(world: World) -> int:
    world.forges.push(REPOSITORY, "work/1-fix", {"login.py": "x = 1\n"})
    with as_service_account("engine"):
        return world.forges.source_control.create_proposal(
            repo_id=REPOSITORY,
            title="Fix",
            body="",
            source_branch="work/1-fix",
            target_branch="main",
        ).number


def test_the_refresh_reads_a_pull_request_as_the_work_account(world: World):
    number = _proposal(world)
    account = world.h.iam.store.find_service_account(WORK_ACCOUNT)
    assert account is not None
    seen: list[tuple[str | None, str | None]] = []
    for name in ("get_proposal", "list_checks"):
        _spy(world.forges.source_control, name, seen)
    forges = SourceControlForges(world.services.source_control)
    with as_service_account(WORK_ACCOUNT):
        status = asyncio.run(
            forges.pull_request(ForgeInfo(repository=REPOSITORY), number)
        )
    assert status.number == number
    # Its own account, never the engine, whose token opens everything.
    assert seen == [(account.id, None)] * 2


def test_the_work_account_reads_the_forge_and_changes_nothing(world: World):
    number = _proposal(world)
    sc = world.services.source_control
    with as_service_account(WORK_ACCOUNT):
        heads = {b.name: b.commit_sha for b in sc.list_branches(repo_id=REPOSITORY)}
        changed = sc.get_diff(
            repo_id=REPOSITORY, base=heads["main"], head=heads["work/1-fix"]
        )
        assert [f.path for f in changed.files] == ["login.py"]
        writes: dict[str, Callable[[], Any]] = {
            "merge": lambda: sc.merge(repo_id=REPOSITORY, number=number),
            "update": lambda: sc.update_proposal(
                repo_id=REPOSITORY, number=number, title="Other"
            ),
            "delete": lambda: sc.delete_branch(repo_id=REPOSITORY, name="work/1-fix"),
            "commit": lambda: sc.upsert_file(
                repo_id=REPOSITORY, path="x", content="x", message="m", branch="main"
            ),
        }
        for write in writes.values():
            with pytest.raises(PermissionDeniedError):
                write()


# -- a secret of another deployment -----------------------------------------------------------------------------------


@pytest.fixture
def upstream() -> Iterator[MemorySecrets]:
    """The secret store of another deployment, on its own broker: it knows this engine by a key, and none of its
    people."""
    from naas_abi_core.services.iam.tests.authorization_contract import PrimaryServer

    values = MemorySecrets()
    with nats_server() as url:
        server = PrimaryServer(
            url, SecretPrimaryAdapterNATS(Secret([values]), TEST_TOKENS.verifier)
        )
        server.start()
        values.url = url  # type: ignore[attr-defined]
        try:
            yield values
        finally:
            server.stop()


def test_a_secret_that_is_only_upstream_is_usable_by_who_may_use_it(
    nats_url: str, upstream: MemorySecrets
):
    """`usable` answers in this engine, for the person, and reads the value upstream as this engine: over the broker,
    a person of this engine is no one there."""
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    h = IAMHarness(iam)
    ada, bob = h.user("ada"), h.user("bob")
    h.grant(ada.id, statement("Allow", ["secret:Use"], ["*"]))
    upstream.values["UPSTREAM_KEY"] = "a value"
    client = SecretSecondaryAdapterNATSClient(
        upstream.url,  # type: ignore[attr-defined]
        TEST_TOKENS.source("engine", delegating=False),
    )
    local = MemorySecrets()
    local.values["LOCAL_KEY"] = "another value"
    owners = IEngine.Services(iam=iam, secret=Secret([local, client]))
    with nats_engine(owners, nats_url) as services:
        wanted = ["UPSTREAM_KEY", "LOCAL_KEY", "MISSING_KEY"]
        assert _usable_by(services.secret, ada.id, None, wanted) == {
            "UPSTREAM_KEY",
            "LOCAL_KEY",
        }
        assert _usable_by(services.secret, bob.id, None, wanted) == set()


# -- an item of Needs you ---------------------------------------------------------------------------------------------


def test_an_item_keeps_its_container_and_its_recipient_closes_it(world: World):
    ada = world.people["ada"]
    notifications = NotificationServiceNotifications(
        lambda: world.services.notification
    )
    item = Item(
        ref="wait:1",
        key="work/org-1/wait/1",
        recipients=(ada.id,),
        title="Approve the plan",
        body="",
        link="/workspace/ws-1/work",
        container=world.workspace,
    )
    assert asyncio.run(notifications.notify(item))
    with world.h.as_(ada):
        [kept] = world.services.notification.list_needs_you().items
        assert (kept.container, kept.closable_by_recipient) == (world.workspace, True)
        assert world.services.notification.close_wait(kept.id).closed_at is not None
        assert world.services.notification.list_needs_you().items == []


def test_the_current_context_is_not_changed_by_a_call(world: World):
    """A facade's call reads the context and leaves it: the next call of the same operation acts for the same person."""
    with world.h.as_(world.people["ada"]):
        before = current_call_context()
        world.services.source_control.list_branches(repo_id=REPOSITORY)
        assert current_call_context() is before
        with use_call_context(before):
            assert world.services.source_control.list_branches(repo_id=REPOSITORY)


# -- the reports of agent sessions -------------------------------------------------------------------------------------


def test_the_report_of_an_agent_session_crosses_the_bus(nats_url: str):
    """The bus is the broker itself, with no owner and no facade: what the agent session service publishes reaches the
    work service of the engine that holds the work lease."""
    url = nats_url
    publishing, following = NATSJetStreamAdapter(url), NATSJetStreamAdapter(url)
    reported: list[str] = []
    freed: list[bool] = []

    def event(session_id: str, kind: EventKind, **data: Any) -> SessionEvent:
        return SessionEvent(
            session_id=session_id, seq=1, at=datetime.now(UTC), kind=kind, data=data
        )

    try:
        AgentSessionRunEvents(BusService(following)).follow(
            reported.append, freed=lambda: freed.append(True)
        )
        publisher = LivePublisherBusAdapter(BusService(publishing))

        # A subscription starts in the background, and what is sent before it is up is lost.
        def up() -> bool:
            publisher.publish(event("probe", EventKind.STATUS, state="running"))
            return bool(reported)

        wait_for(up)
        assert not freed  # it runs: its place is not free
        publisher.publish(event("s-1", EventKind.TEXT, role="agent", text="Hello"))
        publisher.publish(event("s-2", EventKind.STATUS, state="stopped"))
        wait_for(lambda: "s-2" in reported and freed)
        assert "s-1" not in reported  # words of an agent are no report
    finally:
        publishing.close()
        following.close()
