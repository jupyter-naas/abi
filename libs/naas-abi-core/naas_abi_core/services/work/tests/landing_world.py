"""The world of the landing from end to end, and its scenarios: the work host with IAM, the `agent_session` service with
the fake ACP agent (in process), and a `source_control` service, wired as the engine wires them (the runs on agent
sessions that clone the project's repository, the round heads and the landing on `source_control`).
`host/landing_end_to_end_test.py` runs the scenarios on in-memory forges, `host/landing_live_test.py` on live ones.

The fake agent runs no git: its sandbox records what it clones, and what its build pushes is a
`source_control.upsert_files` on the task's branch, as the person the session is for, while its turn holds. Each move
is a person's (`ada`, an admin of the workspace) but the build's own moves to Review, which are its agent's.
"""

from __future__ import annotations

import contextlib
import dataclasses
import re
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_auth import AGENT_SESSION_AUDIENCE
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Profile,
    Session,
    SessionSandbox,
    SessionSandboxes,
    StoredSessionNotFound,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.iam_catalog import (
    CATALOG as AGENT_SESSION_CATALOG,
)
from naas_abi_core.services.agent_session.tests.own_logins import (
    login_catalog,
    login_services,
)
from naas_abi_core.services.agent_session.tests.support import FAKE, build
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.catalog import ActionSpec, ResourceType
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.iam.tests.authorization_contract import wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.secret.iam_catalog import CATALOG as SECRET_CATALOG
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.iam_catalog import CATALOG as SC_CATALOG
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    BranchNotFoundError,
    FileWrite,
    ISourceControlAdapter,
    Proposal,
    RepoNotFoundError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
    repo_key,
)
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.host.agent_accounts import AgentAccounts
from naas_abi_core.services.work.host.composition import LandingBinding
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
)
from naas_abi_core.services.work.runs.adapters.secondary.call_acting import (
    CallActing,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
    InMemorySecretScan,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (
    SourceControlBranchHeads,
)
from naas_abi_core.services.work.runs.domain.landing import NOTHING_LANDED
from naas_abi_core.services.work.runs.domain.models import PullState, RunStatus
from naas_abi_core.services.work.runs.domain.service import BUILT_ANEW
from naas_abi_core.services.work.WorkPorts import (
    AgentClone,
    LineComment,
    NewProject,
    NewTask,
    ProjectChanges,
    Run,
    SendBack,
    TaskChanges,
    WorkInvalid,
)
from naas_abi_core.services.work.WorkService import WorkService, _usable_by

WS = "ws-1"
MAIN = "main"
# Words of the fake agent in the build's prompt: its first turn holds until the test releases it, so its push and its
# move happen while it works. A resume's prompt is the work service's note, with no recipe words: it does not hold.
HOLD = "hold"
FIRST = "def login(password):\n    return 1\n"
SECOND = "def login(password):\n    return password == 'ok'\n"


def wait_for(check: Callable[[], Any], seconds: float = 30.0, what: str = "") -> Any:
    end = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


class Forge(Protocol):
    """What the scenarios read on the forge, and set up there, beside the work service: never as a person."""

    def prepare(self, repository: str) -> None:
        """The repository, with its default branch `main`."""

    def proposal(self, repository: str, number: int) -> Proposal: ...

    def branches(self, repository: str) -> set[str]: ...

    def file(self, repository: str, branch: str, path: str) -> str | None: ...

    def mergers(self, repository: str, number: int) -> set[str]:
        """Each account that a merged pull request shows as the one who merged it, its merge commit's author and
        committer too."""

    def merge_by_hand(self, repository: str, number: int) -> None:
        """Someone merges the pull request on the forge itself."""

    def own_account(self, repository: str) -> str:
        """The account of the adapter on the repository's forge."""

    def another_default(
        self, repository: str, branch: str
    ) -> contextlib.AbstractContextManager[None]:
        """Someone makes `branch`, a new one, the default branch of the repository on the forge itself. At the end `main`
        is it again."""

    def clean(self, repository: str, branch: str) -> None:
        """No open pull request from `branch`, and no `branch` (what an earlier run left)."""


class InMemoryForge:
    """The scenarios' forge side on `SourceControlWorld`'s in-memory forges."""

    def __init__(self, world: SourceControlWorld) -> None:
        self.world = world

    def prepare(self, repository: str) -> None:
        self.world.repository(repository, ["release"])

    def proposal(self, repository: str, number: int) -> Proposal:
        return self.world.proposal(repository, number)

    def branches(self, repository: str) -> set[str]:
        return self.world.branches(repository)

    def file(self, repository: str, branch: str, path: str) -> str | None:
        return self.world.file(repository, branch, path)

    def mergers(self, repository: str, number: int) -> set[str]:
        double, repo = self.world.double(repository)
        merged = double._proposal(repo, number)["merge_sha"]
        return {double._repo(repo)["graph"][merged]["commit"].author}

    def merge_by_hand(self, repository: str, number: int) -> None:
        self.world.change_by_hand(repository, number, PullState.MERGED)

    def own_account(self, repository: str) -> str:
        return "in-memory"

    @contextlib.contextmanager
    def another_default(self, repository: str, branch: str) -> Iterator[None]:
        double, repo = self.world.double(repository)
        double.create_branch(repo_id=repo, name=branch, from_ref=MAIN)
        double._repo(repo)["default_branch"] = branch
        yield
        double._repo(repo)["default_branch"] = MAIN

    def clean(self, repository: str, branch: str) -> None:
        return None


class LiveForge:
    """The scenarios' forge side on live forges: their adapters, by forge name (`""` for the default forge), read as
    the adapter's bot."""

    def __init__(self, adapters: Mapping[str, ISourceControlAdapter]) -> None:
        self.adapters = dict(adapters)

    def _on(self, repository: str) -> tuple[ISourceControlAdapter, str]:
        forge, separator, rest = repository.partition(":")
        return (
            (self.adapters[forge], rest)
            if separator
            else (self.adapters[""], repository)
        )

    def prepare(self, repository: str) -> None:
        assert MAIN in self.branches(repository), "the scratch repository has no main"

    def proposal(self, repository: str, number: int) -> Proposal:
        adapter, repo = self._on(repository)
        return adapter.get_proposal(repo_id=repo, number=number)

    def branches(self, repository: str) -> set[str]:
        adapter, repo = self._on(repository)
        return {branch.name for branch in adapter.list_branches(repo_id=repo)}

    def file(self, repository: str, branch: str, path: str) -> str | None:
        adapter, repo = self._on(repository)
        try:
            return adapter.get_file(repo_id=repo, path=path, ref=branch).text
        except (RepoNotFoundError, BranchNotFoundError):
            return None

    def mergers(self, repository: str, number: int) -> set[str]:
        adapter, repo = self._on(repository)
        assert isinstance(adapter, ForgejoAdapter), "only read on Forgejo"
        pull = adapter._request("GET", f"/repos/{repo}/pulls/{number}")
        commit = adapter._request(
            "GET", f"/repos/{repo}/git/commits/{pull['merge_commit_sha']}"
        )["commit"]
        names = (commit["author"]["name"], commit["committer"]["name"])
        return {pull["merged_by"]["login"], *names}

    def merge_by_hand(self, repository: str, number: int) -> None:
        adapter, repo = self._on(repository)
        adapter.merge(repo_id=repo, number=number)

    def own_account(self, repository: str) -> str:
        adapter, _ = self._on(repository)
        assert isinstance(adapter, ForgejoAdapter), "only read on Forgejo"
        return adapter._own_login()

    @contextlib.contextmanager
    def another_default(self, repository: str, branch: str) -> Iterator[None]:
        adapter, repo = self._on(repository)
        assert isinstance(adapter, ForgejoAdapter), "only changed on Forgejo"
        adapter.create_branch(repo_id=repo, name=branch, from_ref=MAIN)
        try:
            adapter._request("PATCH", f"/repos/{repo}", json={"default_branch": branch})
            yield
        finally:
            adapter._request("PATCH", f"/repos/{repo}", json={"default_branch": MAIN})
            # The work service protected it (the name of a rule can hold one letter in brackets): the forge deletes no
            # protected branch.
            rules = f"/repos/{repo}/branch_protections"
            for rule in adapter._request("GET", rules):
                name = rule["rule_name"]
                if re.sub(r"[\[\]]", "", name) == branch:
                    adapter._request("DELETE", f"{rules}/{quote(name, safe='')}")
            adapter.delete_branch(repo_id=repo, name=branch)

    def clean(self, repository: str, branch: str) -> None:
        adapter, repo = self._on(repository)
        for proposal in adapter.list_proposals(repo_id=repo, state="open"):
            if proposal.source_branch == branch:
                adapter.update_proposal(
                    repo_id=repo, number=proposal.number, state=PROPOSAL_CLOSED
                )
        if branch in self.branches(repository):
            with contextlib.suppress(BranchNotFoundError):
                adapter.delete_branch(repo_id=repo, name=branch)


# Nexus's own actions also have the switch of a workspace's features, which an agent's tool asks for.
FEATURES = dataclasses.replace(
    NEXUS,
    version=NEXUS.version + 1,
    resource_types=(
        *NEXUS.resource_types,
        ResourceType("feature", id="opaque", policy_only=True),
    ),
    actions=(*NEXUS.actions, ActionSpec("UseFeature", "read", ("feature",))),
)


AGENT_SESSIONS = "agent_session"  # the feature


def uses_the_features(h: IAMHarness, person: str, workspace: str) -> None:
    """The person may use Work and the agent sessions in the workspace, as a level gives them on a real server."""
    switches = [f"${{scope}}/nexus:feature/{key}" for key in ("work", AGENT_SESSIONS)]
    h.grant(person, statement("Allow", ["nexus:UseFeature"], switches), scope=workspace)


class WorkspaceOffers(OfferCheckStaticAdapter):
    """Each workspace offers the agent sessions, and IAM says who may use them, asked in the call's own context as
    Nexus asks it: the account that makes the call and its person each need the right."""

    def __init__(self, iam: IAMService) -> None:
        super().__init__()
        self._iam = iam

    def caller_may_use(self, container: str | None) -> bool:
        workspace = (container or "").partition("/work:project/")[0]
        switch = f"{workspace}/nexus:feature/{AGENT_SESSIONS}"
        return self._iam.authorize("nexus:UseFeature", switch).allowed


class LocalBus:
    """The bus's publish and subscribe in this process: each message goes to each subscriber of its topic at once."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[str, Callable[[bytes], None]]] = []
        self._lock = threading.Lock()

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            subscribers = [cb for t, cb in self._subscribers if t == topic]
        for callback in subscribers:
            callback(payload)

    def subscribe(
        self, topic: str, routing_key: str, callback: Callable[[bytes], None]
    ) -> None:
        with self._lock:
            self._subscribers.append((topic, callback))


class Sandboxes(SessionSandboxes):
    """A sandbox for each session, with no git in it: each records what it clones (the repository, the branch, where
    the branch is cut from). As the clone of a real one, it fails when the forge (`branches`, of a repository) has
    neither the branch nor one to cut it from."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.branches: Callable[[str], Collection[str]] | None = None
        self.clones: dict[str, tuple[str | None, str | None, tuple[str, ...]]] = {}

    def ensure(self, session: Session) -> SessionSandbox:
        if session.repository and session.branch and self.branches is not None:
            there = self.branches(session.repository)
            points = (session.branch, *session.cut_from)
            new = session.id not in self.clones
            if new and session.cut_from and not any(p in there for p in points):
                raise RuntimeError(f"the remote has none of the branches {points}")
        self.clones[session.id] = (session.repository, session.branch, session.cut_from)
        workdir = self.root / session.id
        workdir.mkdir(parents=True, exist_ok=True)
        return SessionSandbox(environment_id=f"env-{session.id}", workdir=str(workdir))

    def delete(self, session: Session) -> None:
        self.clones.pop(session.id, None)

    def sweep(self, keep: Callable[[str], bool]) -> list[str]:
        return []


class Delivery(CredentialDeliveryInMemoryAdapter):
    """Gives an agent placeholders for its profile's secrets, when its session's owner may `Use` each of them, checked
    on the secret service as a sandbox's delivery checks it."""

    def __init__(self, secrets: Secret) -> None:
        super().__init__()
        self._secrets = secrets

    def usable(self, session: Session, profile: Profile) -> tuple[str, ...]:
        keys = [key for _env, _provider, key in profile.secrets]
        may = _usable_by(self._secrets, session.owner, session.container, keys)
        return tuple(key for key in keys if key in may)

    def launch(self, session: Session, profile: Profile) -> dict[str, str]:
        may = self.usable(session, profile)
        if any(key not in may for _env, _provider, key in profile.secrets):
            raise PermissionError("A secret is not available to this session")
        return super().launch(session, profile)


@dataclasses.dataclass(frozen=True)
class Times:
    """The landing's times, and how long a test waits for each step. `sweep_every`: the host's sweep, which follows up
    the live sessions: a stop that missed its `stop_wait` on a loaded machine is tried again there."""

    refresh_every: float = 0.05
    check_every: float = 0.01
    head_every: float = 0.001
    head_tries: int = 3
    checks_grace: float = 0.003
    stop_wait: float = 1.0
    poll: float = 0.001
    wait: float = 30.0
    sweep_every: float = 1.0


# On a live forge: the refresh reads each open pull request every 2 seconds, and a merge waits for the forge to show a
# push, to work out whether it merges, and to list its checks.
LIVE_TIMES = Times(
    refresh_every=2.0,
    check_every=2.0,
    head_every=1.0,
    head_tries=20,
    checks_grace=8.0,
    stop_wait=10.0,
    poll=0.2,
    wait=180.0,
    sweep_every=5.0,
)


@dataclasses.dataclass
class World:
    h: IAMHarness
    work: WorkService
    host: WorkHost
    agent: AgentSessionService
    sc: SourceControlService
    forge: Forge
    sandboxes: Sandboxes
    people: dict[str, Any]
    state_root: Path
    times: Times
    title: str  # the task's title: its branch's name follows it
    path: str  # the file the build writes
    # Whether its projects name `main`; else they are on the default branch of the repository, which is `main` too.
    names_branch: bool = True

    def wait(self, check: Callable[[], Any], what: str) -> Any:
        return wait_for(check, self.times.wait, what)

    def as_ada(self):
        return self.h.as_(self.people["ada"])

    def run_of(self, task_id: int, agent: str = "build") -> Run | None:
        """The task's newest run of `agent`."""
        with self.as_ada():
            runs = self.work.get_task(task_id).runs
        return max(
            (r for r in runs if r.agent == agent),
            key=lambda r: r.asked_at or r.started_at,
            default=None,
        )

    def status(self, task_id: int) -> str | None:
        run = self.run_of(task_id)
        return run.status if run is not None else None

    def quiet(self, task_id: int, here: str) -> None:
        """Waits until no run of the task is live but those of its column `here` (QA's helper works while the task
        is there). Leaving a stage stops its agent in the background, and Done waits for the task's agents for
        `stop_wait` and a grace only: on a loaded machine the review agent's stop can miss its `stop_wait` (it was
        still starting) until the sweep tries it again."""

        last: list[Any] = []

        def none_live() -> bool:
            with self.as_ada():
                last[:] = self.work.get_task(task_id).runs
            return not any(RunStatus(r.status).live and r.column != here for r in last)

        try:
            self.wait(none_live, "the task's agents to stop")
        except AssertionError as timeout:
            seen = [(r.agent, r.status, self._state_of(r.session_id)) for r in last]
            raise AssertionError(f"{timeout}; the runs are {seen}") from None

    def _state_of(self, session_id: str | None) -> str | None:
        """The state of a run's session, for a message: None when it has none, or it is not in the store."""
        if session_id is None:
            return None
        try:
            return self.state(session_id)
        except StoredSessionNotFound:
            return None

    def working(self, task_id: int, held: bool = True) -> str:
        """The session of the task's build, once its run is live and linked to the task (and, `held`, while its
        turn holds)."""

        def named() -> str | None:
            run = self.run_of(task_id)
            return run.session_id if run is not None else None

        session_id = self.wait(named, "the build's session")
        if held:
            self.wait(lambda: self.state(session_id) == "running", "the held turn")
        self.wait(
            lambda: self.status(task_id) in ("running", "needs_you"), "the live run"
        )

        async def linked(work) -> bool:
            return await work.board.linked_task(AgentLink(session_id)) is not None

        self.wait(lambda: self.work._in(WS, linked), "the agent's link")
        return session_id

    def release(self, session_id: str) -> None:
        """Ends the fake agent's held turn."""
        owner = self.agent.store.get_session(session_id).owner
        folder = self.state_root / owner / session_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "release").write_text("go")

    def state(self, session_id: str) -> str:
        return self.agent.store.get_session(session_id).state.value

    def told(self, session_id: str) -> str:
        """What the agent of `session_id` was told: each of its prompts."""
        return "\n".join(
            str(event.data)
            for event in self.agent.store.read_events(session_id, limit=1000)
            if event.kind is EventKind.USER_MESSAGE
        )

    def push(
        self,
        repository: str,
        branch: str,
        content: str,
        message: str,
        path: str | None = None,
        cut_from: tuple[str, ...] = (MAIN,),
    ) -> str:
        """The build's agent commits `content` at `path` (the world's by default) on `branch` and pushes it, as the
        person its session is for: a `source_control` tree write (the branch is cut from the first of `cut_from` that
        the forge has, as its sandbox cuts it, the first time). Its new head."""
        with self.as_ada():
            branches = self.forge.branches(repository)
            if branch not in branches:
                start = next(point for point in cut_from if point in branches)
                self.sc.create_branch(repo_id=repository, name=branch, from_ref=start)
            commit = self.sc.upsert_files(
                repo_id=repository,
                files=[FileWrite(path or self.path, content)],
                message=message,
                branch=branch,
            )
        return commit.sha

    def agent_moves(self, session_id: str, stage: str) -> None:
        """The agent of `session_id` moves its task (its `task.move`)."""

        async def moves() -> Any:
            work = await self.host.workspace(WS)
            return await work.board.agent_move(AgentLink(session_id), stage)

        with self.as_ada():
            self.host.run(moves)

    def agent_calls(self, session_id: str, op: str, **args: Any) -> dict[str, Any]:
        """A Work tool of the agent of `session_id`, as ABI's MCP route calls it: with its session key, which acts for
        the session's owner and is not their own call."""
        session = self.agent.store.get_session(session_id)
        assert session.container is not None
        with use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=user(session.owner),
                audience=AGENT_SESSION_AUDIENCE,
                container=session.container,
            )
        ):
            return self.work.agent_task(session_id, session.container, op, args)

    def lands_on_a_new_branch(self, task_id: int) -> str:
        """Ada chooses that the task lands on a new branch, made from `main` and named after the task: its name. In a
        project that names no branch, she does not say from which one. (The board's choice: the service has no operation
        for it yet.)"""

        async def choose() -> Any:
            work = await self.host.workspace(WS)
            return await work.board.choose_target(
                task_id,
                None,
                new_branch=True,
                new_from=MAIN if self.names_branch else None,
            )

        with self.as_ada():
            task = self.host.run(choose)
        assert task.new_branch and task.target
        return task.target

    def target(self, task_id: int) -> str | None:
        """The branch the task lands on, as its board has it."""
        return self._on_board(task_id).target

    def base(self, task_id: int) -> str | None:
        """The branch the task was built from, as its board has it."""
        return self._on_board(task_id).base

    def _on_board(self, task_id: int) -> Any:

        async def read() -> Any:
            work = await self.host.workspace(WS)
            return await work.board.view(task_id)

        with self.as_ada():
            return self.host.run(read)

    def move(self, task_id: int, *stages: str) -> None:
        with self.as_ada():
            for stage in stages:
                self.work.move_task(task_id, stage)

    def landing(self, task_id: int):
        with self.as_ada():
            return self.work.get_landing(task_id)

    def stage(self, task_id: int) -> str:
        with self.as_ada():
            return self.work.get_task(task_id).task.stage

    def merges(self) -> list[tuple[str | None, str | None]]:
        """Each merge the landing asks of `source_control`: whom it acts for, and the head it is pinned to."""
        calls: list[tuple[str | None, str | None]] = []
        merge = self.sc.merge

        def spied(*args: Any, **kwargs: Any) -> Any:
            person = current_call_context().user
            calls.append(
                (person.id if person is not None else None, kwargs.get("head_sha"))
            )
            return merge(*args, **kwargs)

        self.sc.merge = spied  # type: ignore[method-assign]
        return calls


@contextlib.contextmanager
def landing_world(
    work_store: Any,
    object_storage: Any,
    tmp_path: Path,
    sc: SourceControlService,
    forge: Forge,
    times: Times = Times(),
    title: str = "Fix login",
    path: str = "login.py",
    given: Mapping[str, str] | None = None,
    # An idle agent keeps its place: a family's builds, reviewers and helpers are more than the default 8.
    settings: RunnerSettings = RunnerSettings(
        idle_check_seconds=0, idle_stop_seconds=600, max_live_agents=16
    ),
    logins: bool = False,
    events: Any = None,
    over: Callable[
        [IEngine.Services], contextlib.AbstractContextManager[IEngine.Services]
    ] = contextlib.nullcontext,
) -> Iterator[World]:
    """The world on `sc` (its forges unbound to IAM yet), with `forge` beside it. `given`: the secrets (name to value)
    that the agents' profile names, in a secret service on the same IAM: each agent gets those its person may `Use`,
    and the landing scans as `WorkService.landing_binding` binds it. None: no secret, and a scan that finds none.
    `settings`: the agents' runner's, with how many may be live. `logins`: the agents run on the organisation's key
    (`own_logins.ORG_KEY`, which `given` may hold), or on a login of their person's own. `events`: the event service that
    the audit events go to. `over`: what the work service reaches of the services it is given (`nats_engine`: their
    facades, over a broker); the services themselves by default. `World.sc` is the owner of the forges either way."""
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    for catalog in (
        FEATURES,
        CATALOG,
        SC_CATALOG,
        AGENT_SESSION_CATALOG,
        SECRET_CATALOG,
    ):
        iam._register_catalog(catalog)
    h = IAMHarness(iam)
    workspace = h.register(WS)
    people = {"ada": h.user("ada", email="ada@example.com", display_name="Ada Byron")}
    h.attach("builtin.admin", people["ada"].id, workspace)
    uses_the_features(h, people["ada"].id, workspace)
    sc.set_services(IEngine.Services(iam=iam))

    profile, services = FAKE, {}
    if events is not None:
        services["events"] = events
    credentials = None
    if given is not None:
        values = MemorySecrets()
        values.values.update(given)
        services["secret"] = wire(Secret([values]), iam)
        credentials = Delivery(services["secret"])
        profile = dataclasses.replace(
            FAKE,
            secrets=tuple(
                (f"FAKE_KEY_{n}", "generic", name) for n, name in enumerate(given)
            ),
        )

    bus = LocalBus()
    sandboxes = Sandboxes(tmp_path / "sandboxes")
    clock = FakeClock(datetime.now(UTC))
    runs_on: dict[str, Any] = {"profiles": (profile,), "credentials": credentials}
    if logins:
        runs_on = {"profiles": login_catalog(FAKE), **login_services(clock.now)}
        if credentials is not None:
            runs_on["credentials"] = credentials
    agent = build(
        tmp_path,
        sandboxes=sandboxes,
        publisher=LivePublisherBusAdapter(bus),
        offers=WorkspaceOffers(iam),
        clock=clock,
        settings=settings,
        **runs_on,
    )
    agent.set_services(IEngine.Services(iam=iam, **services))
    agent.start_runner("engine-1")

    # As `WorkService.agent_sessions` binds them: each run's session clones its project's repository.
    holder: list[WorkService] = []
    runs = AgentSessionRuns(
        agent,
        lambda w, p: holder[0]._project_container(w, p),
        {"claude": FAKE.id},
        repository_of=lambda w, p: holder[0]._project_repository(w, p),
        usable=lambda *asked: holder[0]._usable_at_a_start(*asked),
        may_start=lambda task_id: holder[0]._may_start_runs(task_id),
    )

    def scan(workspace: str, runs: Any) -> Any:
        if given is None:
            return InMemorySecretScan({})
        binding = holder[0].landing_binding()
        assert binding is not None and binding.scan is not None
        return binding.scan(workspace, runs)

    # As the engine's: the name of the fake agent's profile is the one `runs` starts.
    work = WorkService(history=InMemoryHistory(), profiles={"claude": FAKE.id})
    holder.append(work)
    owners = IEngine.Services(
        iam=iam, source_control=sc, agent_session=agent, work=work, **services
    )
    sc.set_services(IEngine.Services(iam=iam, work=work))
    with over(owners) as reached:
        work.set_services(reached)
        host = WorkHost(
            work_store,
            object_storage,
            sessions=runs,
            lease_seconds=10.0,  # one host: a short lease is lost on a loaded machine, and nothing here takes it over
            sweep_seconds=times.sweep_every,
            heads=SourceControlBranchHeads(reached.source_control),
            delegation=AgentAccounts(iam, None).delegation,
            landing=LandingBinding(
                reached.source_control,
                scan=scan,
                acting=CallActing(),
                refresh_every=times.refresh_every,
                check_every=times.check_every,
                head_every=times.head_every,
                head_tries=times.head_tries,
                checks_grace=times.checks_grace,
                stop_wait=times.stop_wait,
                poll=times.poll,
            ),
        )
        work._host = host
        host.bind_audit(work._audit_run)  # as `WorkService._build_host` does
        host.bind_clearance(work.clearance())
        AgentSessionRunEvents(bus).follow(host.session_reported, freed=host.place_free)
        host.start()  # with its own short sweep (`Times.sweep_every`), which tries a missed stop again
        wait_for(lambda: host.serving, what="the work lease")
        try:
            world = World(
                h,
                work,
                host,
                agent,
                sc,
                forge,
                sandboxes,
                people,
                tmp_path / "agents",
                times,
                title,
                path,
            )
            sandboxes.branches = forge.branches
            yield world
        finally:
            host.stop()
            agent.stop_runner()


def _for_the_fake_agent(work: WorkService) -> None:
    """Standard, for the fake agent: the build agent's recipe says `hold`. QA keeps its helper, which starts on entry:
    its notes end with "wait for me", and on the word `wait` the fake agent holds its turn until it is cancelled.
    Leaving QA winds it down and stops it, `stop_wait` after the move at most, and Done waits that long for it."""
    with as_service_account("engine"):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        definition = dict(standard.definition)
        columns = [dict(c) for c in definition["columns"]]
        for column in columns:
            for agent in column.get("agents", []):
                if agent["id"] == "build":
                    agent["recipe"] = {**agent["recipe"], "prompt": HOLD}
        definition["columns"] = columns
        work.update_workflow(WS, standard.id, definition, standard.version)


def project_on(world: World, repository: str) -> int:
    """A project on `repository`, placed in the workspace by a platform admin. It names `main`, or no branch
    (`World.names_branch`)."""
    world.forge.prepare(repository)
    canonical = world.sc._guard.canonical_id("repo", repo_key(repository))
    for name in (canonical, f"{canonical}/*"):
        world.h.admin("put_placement", "source_control", name, world.h.register(WS))
    with world.as_ada():
        project = world.work.create_project(
            WS,
            NewProject(
                "web",
                repository=repository,
                default_branch=MAIN if world.names_branch else None,
            ),
        )
    assert project.repository == repository
    assert project.default_branch == (MAIN if world.names_branch else None)
    _for_the_fake_agent(world.work)
    return project.id


def built(
    world: World, project_id: int, repository: str, new_branch: bool = False
) -> tuple[int, str, str]:
    """Ada moves a new task from Ready into In progress: its build starts in a sandbox with the repository cloned,
    pushes its branch, and moves the task to Review. The task, its branch and the pushed head. `new_branch`: ada chose
    first that the task lands on a new branch made from `main`, named after the task (`Task.target`)."""
    with world.as_ada():
        task = world.work.create_task(project_id, NewTask(world.title, stage="ready"))
    if new_branch:
        world.lands_on_a_new_branch(task.id)
    world.move(task.id, "in_progress")
    return (task.id, *builds(world, task.id, repository))


def builds(
    world: World, task_id: int, repository: str, content: str = FIRST
) -> tuple[str, str]:
    """The task's build, once it works: it pushes `content` on its branch and moves the task to Review. The branch and
    the pushed head."""
    session_id = world.working(task_id)
    with world.as_ada():
        changes = world.work.get_changes(task_id)
    branch = changes.branch
    assert branch and changes.nothing == "unpushed"
    assert world.sandboxes.clones[session_id] == (repository, branch, (MAIN,))
    # Its reviewers clone the branch from the forge: its brief asks it to push.
    assert "`git push -u origin HEAD`" in world.told(session_id)
    world.forge.clean(repository, branch)
    head = world.push(repository, branch, content, "Check the password")
    try:
        world.agent_moves(session_id, "review")
        world.release(session_id)
        world.wait(lambda: world.status(task_id) == "stopped", "the build to stop")
    except BaseException:
        # The scenario's own clean-up never starts: the branch must not stay.
        world.forge.clean(repository, branch)
        raise
    return branch, head


def shows(world: World, task_id: int, base: str, *files: str) -> None:
    """The changes that a person reads on the task are these files, against the branch `base`. A parent has them once
    the review of its family branch started."""

    def read() -> Any:
        with world.as_ada():
            changes = world.work.get_changes(task_id)
        return changes if changes.nothing is None else None

    changes = world.wait(read, "the task's changes")
    assert (changes.base, sorted(f.path for f in changes.files)) == (
        base,
        sorted(files),
    )


def in_qa(world: World, task_id: int) -> int:
    """Ada moves the task on from Review to QA: its pull request opens (or is updated), at the head that is reviewed
    then. Its number."""
    world.move(task_id, "security", "qa")
    world.host.run_settled()  # QA opens or updates the pull request in the background: Done must not come first
    world.quiet(task_id, "qa")  # the review agent stops once the task left Review

    def opened() -> int | None:
        record = world.landing(task_id).pull_request
        return record.number if record is not None else None

    return world.wait(opened, "the pull request")


def through_qa_again(
    world: World, task_id: int, repository: str, number: int, head: str
) -> None:
    """Ada moves the task, its landing refused, from Done back to QA: the same pull request is updated at the branch's
    head, which is the head reviewed now."""
    world.move(task_id, "qa")
    world.host.run_settled()  # QA's update of the pull request, done in the background
    world.wait(
        lambda: (
            not world.landing(task_id).opening
            and world.forge.proposal(repository, number).head_sha == head
        ),
        "the pull request updated at QA",
    )
    assert world.landing(task_id).pull_request.number == number


def retried_and_refused(world: World, task_id: int, reviewed: str) -> None:
    """Ada retries the task's failed landing: it runs again (a new landing, not the one that failed) and fails, since
    the branch is still not at the head that was reviewed."""
    before = world.landing(task_id).landing
    assert before is not None and before.status == "failed"
    with world.as_ada():
        world.work.land_task(task_id)
    world.host.run_settled()

    def again():
        landing = world.landing(task_id).landing
        return (
            landing
            if landing is not None
            and (landing.started_at, landing.version)
            != (before.started_at, before.version)
            and landing.status == "failed"
            else None
        )

    world.wait(again, "the Retry to fail again")
    refused_as_unreviewed(world, task_id, reviewed)


def refused_as_unreviewed(world: World, task_id: int, reviewed: str) -> None:
    """The task's landing failed: its branch's head is not the head that was reviewed. It says what to do."""
    landing = ended(world, task_id, "failed")
    assert landing.error is not None
    assert f"moved after the review at {reviewed[:8]}" in landing.error, landing.error
    assert "Move the task back to QA (or send it back)" in landing.error, landing.error


def ended(world: World, task_id: int, status: str):
    """The task's landing, once it has `status`; on a timeout, the error names the landing's last status and its
    reason."""
    last: list[Any] = [None]

    def found():
        last[0] = landing = world.landing(task_id).landing
        return landing if landing is not None and landing.status == status else None

    try:
        return world.wait(found, f"the landing {status}")
    except AssertionError as timeout:
        landing = last[0]
        seen = (landing.status, landing.error) if landing is not None else None
        with world.as_ada():
            runs = [
                (r.agent, r.status, world._state_of(r.session_id))
                for r in world.work.get_task(task_id).runs
            ]
        raise AssertionError(
            f"{timeout}; the landing is {seen}; the runs are {runs}"
        ) from None


def lands_after_a_review_round(world: World, repository: str) -> None:
    """Ready → build → QA (the pull request opens) → a round with a line comment → a new push → QA (the pull request
    shows it) → Done: merged, pinned to the head that was reviewed; the branch is deleted; the task has landed."""
    merges = world.merges()
    project_id = project_on(world, repository)
    task_id, branch, first = built(world, project_id, repository)
    try:
        # QA opens the task's pull request on the forge, from its branch into main, at the pushed head.
        number = in_qa(world, task_id)
        proposal = world.forge.proposal(repository, number)
        assert (proposal.state, proposal.source_branch, proposal.target_branch) == (
            "open",
            branch,
            MAIN,
        )
        assert proposal.head_sha == first
        record = world.landing(task_id).pull_request
        assert (record.repository, record.state) == (repository, "open")

        # A round: ada sends the task back from QA with a line comment.
        comment = LineComment(
            path=world.path,
            line=2,
            end_line=2,
            commit=first,
            text="    return 1",
            body="Compare the password.",
        )
        with world.as_ada():
            sent = world.work.send_back(
                task_id, SendBack("One finding.", (comment,), idempotency_key="qa-1")
            )
        assert sent.task.stage == "in_progress"

        def recorded():
            with world.as_ada():
                [round_] = world.work.list_rounds(task_id)
            return round_ if round_.head is not None else None

        # The stage engine reads the branch's head on the forge and records it on the round before the builder
        # goes on.
        round_ = world.wait(recorded, "the round's head")
        assert (round_.number, round_.source, round_.target) == (1, "qa", "in_progress")
        assert round_.head == first
        assert round_.note is not None and round_.note.comments == (comment,)

        # The builder is told the round's note, its line comment and its head.
        builder = world.working(task_id, held=False)
        world.wait(lambda: first in world.told(builder), "the round's head, told")
        told = world.told(builder)
        assert "One finding." in told and "Compare the password." in told

        # It pushes the fix: the changes since the round are that push. It moves the task to Review again.
        second = world.push(repository, branch, SECOND, "Compare the password")
        assert second != first
        with world.as_ada():
            since = world.work.get_changes(task_id, since=1)
        assert [f.path for f in since.files] == [world.path]
        assert since.head == second
        world.agent_moves(builder, "review")

        # QA again: the same pull request, at the new head.
        assert in_qa(world, task_id) == number
        world.wait(
            lambda: world.forge.proposal(repository, number).head_sha == second,
            "the pull request at the new head",
        )

        # Done merges it as ada, pinned to the head that was reviewed, and deletes the branch.
        world.move(task_id, "done")
        landing = ended(world, task_id, "landed")
        assert landing.pull_number == number
        # (A forge still checking the pull request is asked again: each ask is the same.)
        assert merges and set(merges) == {(world.people["ada"].id, second)}
        assert world.forge.proposal(repository, number).state == "merged"
        assert world.forge.file(repository, MAIN, world.path) == SECOND
        world.wait(
            lambda: branch not in world.forge.branches(repository),
            "the branch's delete",
        )
        assert world.stage(task_id) == "done"
    finally:
        world.forge.clean(repository, branch)


def lands_where_it_was_built_after_the_default_changes(
    world: World, repository: str
) -> None:
    """In a project that names no branch, someone makes another branch the default one after the build: the pull
    request and the landing stay on the branch the task was built on, and that one stays protected beside the new
    default."""
    world.names_branch = False
    project_id = project_on(world, repository)
    task_id, branch, _ = built(world, project_id, repository)
    other = f"release-{uuid.uuid4().hex[:10]}"

    async def checks_again() -> None:
        branches = (await world.host.workspace(WS)).branches
        assert branches is not None
        branches.start()
        await branches.settled()

    try:
        with world.forge.another_default(repository, other):
            world.host.run(checks_again)
            for lands in (MAIN, other):
                assert world.work.tasks_land_on(repository, lands)

            shows(world, task_id, MAIN, world.path)
            number = in_qa(world, task_id)
            assert world.forge.proposal(repository, number).target_branch == MAIN
            world.move(task_id, "done")
            landing = ended(world, task_id, "landed")
            assert (landing.base, landing.pull_number) == (MAIN, number)
            assert world.forge.file(repository, MAIN, world.path) == FIRST
            assert world.forge.file(repository, other, world.path) is None
    finally:
        world.forge.clean(repository, branch)


def the_forge_shows_who_opened_and_who_merged_it(
    world: World, repository: str, forge_user: bool
) -> None:
    """The pull request opened at QA is ada's on the forge, when it has user accounts and she has one (`forge_user`).
    Else the forge's own account opens it, and the text names her, also once the text followed a change of the task.
    The forge's own account merges it for her in each case: the project's branch is protected, so that nobody else
    merges there. The task's history names her."""
    username = f"ada-{uuid.uuid4().hex[:10]}"
    if forge_user:
        with world.h.as_(actor="api", on_behalf_of=world.people["ada"]):
            world.sc.ensure_user(email=f"{username}@example.com", username=username)
    hers = forge_user and ":" not in repository  # only the default forge has users
    ends = "" if hers else "\n\nOpened for Ada Byron."
    project_id = project_on(world, repository)
    task_id, branch, _ = built(world, project_id, repository)
    try:
        number = in_qa(world, task_id)
        opened = world.forge.proposal(repository, number)
        assert (opened.author == username) is hers
        assert opened.body == f"Task #{task_id}{ends}"

        # Back in QA, its text is the task's as it is then.
        with world.as_ada():
            world.work.update_task(task_id, TaskChanges(description="Check it."))
        world.move(task_id, "review")
        assert in_qa(world, task_id) == number
        updated = world.wait(
            lambda: (
                found
                if (found := world.forge.proposal(repository, number)).body
                != opened.body
                else None
            ),
            "the pull request's new text",
        )
        assert updated.body == f"Check it.\n\nTask #{task_id}{ends}"
        assert updated.author == opened.author

        world.move(task_id, "done")
        assert ended(world, task_id, "landed").pull_number == number
        assert world.forge.proposal(repository, number).state == "merged"
        if ":" not in repository:
            own = world.forge.own_account(repository)
            assert world.forge.mergers(repository, number) == {own}
        with world.as_ada():
            history = world.work.get_task(task_id).history
        [to_done] = [event for event in history if event.target == "done"]
        assert to_done.by_id == world.people["ada"].id
    finally:
        world.forge.clean(repository, branch)


def _called(world: World, name: str) -> list[tuple[str | None, str | None]]:
    """Each call of `name` that reaches the owner of the forges from now on: its account, and whom it acts for."""
    calls: list[tuple[str | None, str | None]] = []
    step = getattr(world.sc, name)

    def spied(*args: Any, **kwargs: Any) -> Any:
        context = current_call_context()
        person = context.user
        calls.append(
            (context.principal.name, person.id if person is not None else None)
        )
        return step(*args, **kwargs)

    setattr(world.sc, name, spied)
    return calls


def lands_after_a_merge_by_hand(world: World, repository: str) -> None:
    """Someone merges the pull request on the forge while the task is in QA: the refresh sees it, moves the task to
    Done and lands it, as the work service's own account. That account only reads the forge: the task's branch stays,
    and the note says why, and that a person deletes it. Its deletion is the act of a person who may."""
    project_id = project_on(world, repository)
    task_id, branch, _ = built(world, project_id, repository)
    try:
        number = in_qa(world, task_id)
        deletes = _called(world, "delete_branch")
        world.forge.merge_by_hand(repository, number)

        landed = ended(world, task_id, "landed")
        assert world.stage(task_id) == "done"
        assert (landed.pull_number, landed.error) == (number, None)
        assert world.forge.file(repository, MAIN, world.path) == FIRST
        assert deletes == [(WORK_ACCOUNT, None)]  # for no person, and never the engine
        assert branch in world.forge.branches(repository)
        assert landed.branch_note == (
            f"{branch} stays on the forge: it could not be deleted (the account that finished the landing may not "
            "delete a branch there). Delete it there once it isn't needed."
        )
    finally:
        world.forge.clean(repository, branch)


def a_refused_read_decides_nothing(world: World, repository: str) -> None:
    """IAM refuses the refresh a read of the pull request: its record says so and stays open, and the task stays where
    it is. The next read that works clears it."""
    project_id = project_on(world, repository)
    task_id, branch, _ = built(world, project_id, repository)
    try:
        number = in_qa(world, task_id)
        read = world.sc.get_proposal

        def refused(*args: Any, **kwargs: Any) -> Any:
            raise PermissionDeniedError(
                "source_control:GetProposal", f"abi:source_control:repo/{repository}"
            )

        def record() -> Any:
            return world.landing(task_id).pull_request

        world.sc.get_proposal = refused  # type: ignore[method-assign]
        reason = world.wait(lambda: record().reason, "the refused read")
        assert reason.startswith("Couldn't read it from the forge: "), reason
        assert "source_control:GetProposal is not allowed" in reason
        assert (record().state, record().number) == ("open", number)
        assert world.stage(task_id) == "qa"
        assert world.landing(task_id).landing is None

        world.sc.get_proposal = read  # type: ignore[method-assign]
        world.wait(lambda: record().reason is None, "the next read")
        assert (record().state, world.stage(task_id)) == ("open", "qa")
    finally:
        world.forge.clean(repository, branch)


def lands_once_the_qa_helper_stopped(world: World, repository: str) -> None:
    """The QA helper still works when ada moves the task to Done: it brought the app up, and its turn holds ("... then
    wait for me."). Leaving QA winds it down and stops its session, `stop_wait` after the move at most (a turn that
    runs can't take the wind-down's note: the helper is stopped as it is, once that time is over). Done waits for
    that, and lands the task once the helper stopped, with no Retry."""
    merges = world.merges()
    project_id = project_on(world, repository)
    task_id, branch, head = built(world, project_id, repository)
    try:
        number = in_qa(world, task_id)

        def helper_session() -> str | None:
            run = world.run_of(task_id, "qa")
            return (
                run.session_id if run is not None and run.status == "running" else None
            )

        helper = world.wait(helper_session, "the QA helper's session")
        world.wait(lambda: world.state(helper) == "running", "the QA helper's turn")

        # At each merge, the state of the helper's session: it must have stopped working first.
        at_merge: list[str] = []
        merge = world.sc.merge

        def merge_after_the_helper(*args: Any, **kwargs: Any) -> Any:
            at_merge.append(world.state(helper))
            return merge(*args, **kwargs)

        world.sc.merge = merge_after_the_helper  # type: ignore[method-assign]
        world.move(task_id, "done")

        landing = ended(world, task_id, "landed")
        assert landing.pull_number == number
        assert merges and set(merges) == {(world.people["ada"].id, head)}
        assert at_merge and "running" not in at_merge, at_merge
        stopped = world.run_of(task_id, "qa")
        assert stopped is not None and stopped.status == "stopped"
        assert world.forge.proposal(repository, number).state == "merged"
        assert world.forge.file(repository, MAIN, world.path) == FIRST
    finally:
        world.forge.clean(repository, branch)


def a_push_after_the_review_merges_nothing(world: World, repository: str) -> None:
    """The builder pushes again after the task entered QA (the review) and before Done: Done finds the branch at a head
    that was not reviewed, nothing merges, and the task says why. A Retry refuses again. Once the task went through QA
    again, Done lands the new head."""
    merges = world.merges()
    project_id = project_on(world, repository)
    task_id, branch, first = built(world, project_id, repository)
    try:
        number = in_qa(world, task_id)
        second = world.push(repository, branch, SECOND, "One more change")
        world.move(task_id, "done")

        refused_as_unreviewed(world, task_id, first)
        assert merges == []
        assert world.forge.proposal(repository, number).state == "open"
        assert world.forge.file(repository, MAIN, world.path) is None
        assert branch in world.forge.branches(repository)
        assert world.stage(task_id) == "done"

        # A Retry does not merge the head that was not reviewed.
        retried_and_refused(world, task_id, first)
        assert merges == []

        # Through QA again: the new head is reviewed, and Done lands it.
        through_qa_again(world, task_id, repository, number, second)
        world.move(task_id, "done")
        landing = ended(world, task_id, "landed")
        assert landing.pull_number == number
        assert merges and set(merges) == {(world.people["ada"].id, second)}
        assert world.forge.proposal(repository, number).state == "merged"
        assert world.forge.file(repository, MAIN, world.path) == SECOND
    finally:
        world.forge.clean(repository, branch)


def a_push_after_the_read_merges_nothing(world: World, repository: str) -> None:
    """The builder pushes again while Done lands the task, after the landing read the head and before its merge: the
    forge refuses the merge pinned to the head that was read, nothing merges, and the task says why. A Retry refuses
    too: that push was not reviewed. Once the task went through QA again, Done lands the new head."""
    project_id = project_on(world, repository)
    task_id, branch, first = built(world, project_id, repository)
    try:
        number = in_qa(world, task_id)
        late: list[str] = []
        merges: list[tuple[str | None, str | None]] = []
        merge = world.sc.merge

        def merge_after_a_push(*args: Any, **kwargs: Any) -> Any:
            person = current_call_context().user
            merges.append(
                (person.id if person is not None else None, kwargs.get("head_sha"))
            )
            if not late:
                late.append(world.push(repository, branch, SECOND, "One more change"))
            return merge(*args, **kwargs)

        world.sc.merge = merge_after_a_push  # type: ignore[method-assign]
        world.move(task_id, "done")

        landing = ended(world, task_id, "failed")
        assert landing.error is not None
        moved = f"PR #{number}'s head moved after it was read at {first[:8]}"
        assert moved in landing.error, landing.error
        assert world.forge.proposal(repository, number).state == "open"
        assert world.forge.file(repository, MAIN, world.path) is None
        assert branch in world.forge.branches(repository)
        assert world.stage(task_id) == "done"

        # A Retry does not merge the new head: it was not reviewed.
        retried_and_refused(world, task_id, first)
        ada = world.people["ada"].id
        assert set(merges) == {(ada, first)}

        # Through QA again: the new head is reviewed, and Done lands it.
        through_qa_again(world, task_id, repository, number, late[0])
        world.move(task_id, "done")
        ended(world, task_id, "landed")
        assert merges[0] == (ada, first) and merges[-1] == (ada, late[0])
        assert set(merges) == {(ada, first), (ada, late[0])}
        assert world.forge.proposal(repository, number).state == "merged"
        assert world.forge.file(repository, MAIN, world.path) == SECOND
    finally:
        world.forge.clean(repository, branch)


def a_new_branch_task_with_a_push_after_the_review_merges_nothing(
    world: World, repository: str
) -> None:
    """A task that lands on a new branch: QA puts its branch onto the new branch and opens the new branch's pull request
    into main. The builder pushes again after QA (the review): Done finds the task's branch at a head that was not
    reviewed, nothing merges onto the new branch, and the task says why. A Retry refuses again. Once the task went
    through QA again, the new branch holds the new head, and Done lands it, with the pull request left open for
    others."""
    merges = world.merges()
    project_id = project_on(world, repository)
    task_id, branch, first = built(world, project_id, repository, new_branch=True)
    new = world.target(task_id)
    assert new is not None
    try:
        # The forge gets the new branch only in QA, at the head of the task: its changes are against `main` always.
        assert new not in world.forge.branches(repository)
        shows(world, task_id, MAIN, world.path)

        # QA makes the new branch at the task's work and opens its pull request into main.
        number = in_qa(world, task_id)
        assert new in world.forge.branches(repository)
        shows(world, task_id, MAIN, world.path)
        proposal = world.forge.proposal(repository, number)
        assert (proposal.source_branch, proposal.target_branch) == (new, MAIN)
        assert proposal.head_sha == first

        second = world.push(repository, branch, SECOND, "One more change")
        world.move(task_id, "done")

        refused_as_unreviewed(world, task_id, first)
        assert "The task's branch moved after the review" in (
            world.landing(task_id).landing.error or ""
        )
        assert merges == []
        assert world.forge.file(repository, new, world.path) == FIRST
        assert branch in world.forge.branches(repository)

        # A Retry does not merge the head that was not reviewed.
        retried_and_refused(world, task_id, first)
        assert merges == []
        assert world.forge.file(repository, new, world.path) == FIRST

        # Through QA again: the new branch takes the new head, which is reviewed, and Done lands it.
        world.move(task_id, "qa")
        world.host.run_settled()
        world.wait(
            lambda: (
                not world.landing(task_id).opening
                and world.forge.file(repository, new, world.path) == SECOND
            ),
            "the new branch at the new head",
        )
        assert merges and set(merges) == {(world.people["ada"].id, second)}
        world.move(task_id, "done")
        landing = ended(world, task_id, "landed")
        assert landing.pull_number == number  # left open for others to merge into main
        assert set(merges) == {(world.people["ada"].id, second)}
        assert world.forge.proposal(repository, number).state == "open"
        assert world.forge.file(repository, new, world.path) == SECOND
        assert world.forge.file(repository, MAIN, world.path) is None
        world.wait(
            lambda: branch not in world.forge.branches(repository),
            "the task branch's delete",
        )
    finally:
        world.forge.clean(repository, branch)
        world.forge.clean(repository, new)


def a_build_moves_on_once_its_work_is_pushed(world: World, repository: str) -> None:
    """The agent's own move, as ABI's MCP route makes it (`WorkService.agent_task`, with its session's clone): refused
    while the forge lacks the branch, then while it lacks the clone's last commit; it goes on once all is pushed."""
    project_id = project_on(world, repository)
    with world.as_ada():
        task = world.work.create_task(project_id, NewTask(world.title, stage="ready"))
    world.move(task.id, "in_progress")
    session = world.agent.store.get_session(world.working(task.id))
    with world.as_ada():
        branch = world.work.get_changes(task.id).branch
    cloned, container = session.repository, session.container
    assert branch and cloned and container
    commit = ["c1" * 20]

    def moves() -> dict[str, Any]:
        clone = AgentClone(cloned, lambda: commit[0])
        with world.as_ada():
            return world.work.agent_task(
                session.id, container, "move", {"stage": "review"}, clone
            )

    world.forge.clean(repository, branch)
    try:
        with pytest.raises(WorkInvalid, match=f"has no branch {branch}.*git push"):
            moves()
        pushed = world.push(repository, branch, FIRST, "Check the password")
        with pytest.raises(WorkInvalid, match="does not have c1c1c1c1c1c1.*git push"):
            moves()
        assert world.stage(task.id) == "in_progress"

        commit[0] = pushed
        assert moves()["moved"] and world.stage(task.id) == "review"
        world.release(session.id)
    finally:
        world.forge.clean(repository, branch)


def a_branch_its_owner_may_not_list_stops_no_build(
    world: World, repository: str
) -> None:
    """The forge's list hides a branch from who may not list it, and says nothing: the build's agent can't push what
    is there already, so its move goes on, and a note on the task says that nobody checked."""
    project_id = project_on(world, repository)
    with world.as_ada():
        task = world.work.create_task(project_id, NewTask(world.title, stage="ready"))
    world.move(task.id, "in_progress")
    session = world.agent.store.get_session(world.working(task.id))
    cloned, container = session.repository, session.container
    assert cloned and container
    ada = world.people["ada"].id
    world.h.grant(ada, statement("Deny", ["source_control:ListBranches"], ["*"]))

    with world.as_ada():
        moved = world.work.agent_task(
            session.id,
            container,
            "move",
            {"stage": "review"},
            AgentClone(cloned, lambda: "c1" * 20),
        )
        notes = [note.body for note in world.work.get_task(task.id).notes]
    assert moved["moved"] and world.stage(task.id) == "review"
    assert any("may not list that branch on the forge" in body for body in notes)
    world.release(session.id)


def a_review_compares_with_what_its_build_was_cut_from(
    world: World, repository: str
) -> None:
    """What a Review agent is told to compare with is what the sandbox of the build was asked to cut from, in the same
    order: for a subtask whose family branch is not on the forge yet, and for a task that lands on a new branch. The
    changes that a person reads are against the first of them that the forge has."""
    project_id = project_on(world, repository)
    with world.as_ada():
        world.sc.create_branch(repo_id=repository, name="develop", from_ref=MAIN)
        whole = world.work.create_task(project_id, NewTask("Whole job", stage="ready"))
        login = world.work.create_task(project_id, NewTask("Login", stage="ready"))

        async def split() -> Any:
            board = (await world.host.workspace(WS)).board
            await board.choose_target(whole.id, "develop")
            await board.add_subtask(whole.id, "One part")
            return await board.subtasks(whole.id)

        [part] = world.host.run(split)
    new = world.lands_on_a_new_branch(login.id)

    for task_id, points in (
        (part.id, (f"work/{whole.id}-whole-job", "develop")),
        (login.id, (MAIN,)),
    ):
        world.move(task_id, "in_progress")
        build = world.working(task_id)
        _, branch, cut_from = world.sandboxes.clones[build]
        assert branch and cut_from == points
        world.push(repository, branch, FIRST, "Work")
        world.agent_moves(build, "review")
        world.release(build)
        told = world.wait(
            partial(_review_told, world, task_id), "the brief of the Review agent"
        )
        asked = re.findall(r"see the changes with `git diff (\S+)\.\.\.HEAD`", told)
        asked += re.findall(r"compare with `([^`]+)` instead", told)
        assert asked == [f"origin/{point}" for point in points]
        assert f"origin/{new}" not in told
        # A person reads the changes against the same branch: the first of them that the forge has.
        there = world.forge.branches(repository)
        shows(world, task_id, next(p for p in points if p in there), world.path)


def _review_told(world: World, task_id: int) -> str:
    with world.as_ada():
        runs = world.work.get_task(task_id).runs
    session = next((r.session_id for r in runs if r.agent == "review"), None)
    return world.told(session) if session else ""


# A split task, and a project with no repository


def split_in_two(
    world: World, project_id: int, new_branch: bool = False
) -> tuple[int, int, int]:
    """Ada makes a task in Ready and splits it in two: the parent and its subtasks, the second after the first.
    `new_branch`: she chose first that the parent lands on a new branch made from `main`."""
    with world.as_ada():
        whole = world.work.create_task(project_id, NewTask(world.title, stage="ready"))
    if new_branch:
        world.lands_on_a_new_branch(whole.id)

    async def split() -> Any:
        board = (await world.host.workspace(WS)).board
        await board.add_subtask(whole.id, f"{world.title} one")
        [one] = await board.subtasks(whole.id)
        await board.add_subtask(whole.id, f"{world.title} two", after=[one.id])
        return await board.subtasks(whole.id)

    with world.as_ada():
        one, two = world.host.run(split)
    return whole.id, one.id, two.id


def worked_on(
    world: World,
    task_id: int,
    repository: str | None,
    cut_from: tuple[str, ...],
    path: str,
) -> str:
    """The build of a task in In progress, once it works: its sandbox cloned `repository`, with its branch cut from the
    first of `cut_from` that the forge has, and it pushes a file at `path` there. With no `repository`, nothing was
    cloned and nothing is pushed. It moves the task to Review and stops. Its branch on the forge ("" with none)."""
    session_id = world.working(task_id)
    cloned, branch, points = world.sandboxes.clones[session_id]
    assert (cloned, points) == (repository, cut_from)
    if repository is not None:
        assert branch is not None
        world.forge.clean(repository, branch)
        world.push(repository, branch, FIRST, f"Add {path}", path, cut_from)
    world.agent_moves(session_id, "review")
    world.release(session_id)
    world.wait(lambda: world.status(task_id) == "stopped", "the build to stop")
    return branch or ""


def to_done(world: World, task_id: int, *stages: str) -> Any:
    """Ada moves the task on through `stages` to Done: its landing, landed."""
    world.move(task_id, *stages)
    world.host.run_settled()
    world.quiet(task_id, stages[-1])
    world.move(task_id, "done")
    landing = ended(world, task_id, "landed")
    with world.as_ada():
        assert world.work.get_task(task_id).task.stage == "done"
    return landing


def files_of(world: World) -> tuple[str, str]:
    """The file each of the two subtasks writes."""
    stem = world.path.removesuffix(".py")
    return f"{stem}-one.py", f"{stem}-two.py"


def a_split_task_lands_through_its_family_branch(
    world: World, repository: str, new_branch: bool = False
) -> None:
    """A task split in two. The first subtask that lands makes the family branch, from where the parent's work is cut;
    the second is cut from it and lands on it; then the parent lands both, on `main`, or with `new_branch` on the new
    branch, whose pull request stays open for others. The family branch is deleted. On the way, a person reads the
    changes of each: a subtask's own files only, and all of them on the parent, in Review and in QA."""
    project_id = project_on(world, repository)
    whole, one, two = split_in_two(world, project_id, new_branch)
    first, second = files_of(world)
    target = world.target(whole) if new_branch else MAIN
    assert target is not None

    branches = [target] if new_branch else []
    try:
        # The forge has no family branch yet: the first subtask is cut from `main`, where it starts.
        world.move(one, "in_progress")
        _, _, (family, _) = world.sandboxes.clones[world.working(one)]
        assert family.startswith(f"work/{whole}-")
        branches.append(family)
        world.forge.clean(repository, family)
        branches.append(worked_on(world, one, repository, (family, MAIN), first))
        assert family not in world.forge.branches(repository)
        shows(world, one, MAIN, first)

        landed = to_done(world, one, "security")

        assert (landed.base, landed.nothing) == (family, None)
        assert world.forge.file(repository, family, first) == FIRST
        assert world.forge.file(repository, MAIN, first) is None
        if new_branch:
            assert target not in world.forge.branches(repository)

        # The second one is cut from the family branch, so it has the work of the first.
        world.move(two, "in_progress")
        branch = worked_on(world, two, repository, (family, MAIN), second)
        branches.append(branch)
        assert world.forge.file(repository, branch, first) == FIRST
        shows(world, two, family, second)

        assert to_done(world, two, "security").base == family
        assert world.forge.file(repository, family, second) == FIRST

        # The whole job, which a person moves on.
        world.move(whole, "review")
        shows(world, whole, MAIN, first, second)
        number = in_qa(world, whole)
        shows(world, whole, MAIN, first, second)
        world.move(whole, "done")
        landing = ended(world, whole, "landed")

        assert (landing.pull_number, landing.nothing) == (number, None)
        assert [world.forge.file(repository, target, f) for f in (first, second)] == [
            FIRST,
            FIRST,
        ]
        state = world.forge.proposal(repository, number).state
        assert state == ("open" if new_branch else "merged")
        if new_branch:
            assert world.forge.file(repository, MAIN, first) is None
        world.wait(
            lambda: not set(branches) - {target} & world.forge.branches(repository),
            "the branches' delete",
        )
    finally:
        for branch in branches:
            world.forge.clean(repository, branch)


def a_first_subtask_is_reviewed_before_its_branch_is_pushed(
    world: World, repository: str
) -> None:
    """A person moves the first subtask to Review while its build pushed nothing: the forge has neither its branch nor
    the family branch, so the reviewer's sandbox cuts the branch from `main`, as the build's did."""
    project_id = project_on(world, repository)
    _, one, _ = split_in_two(world, project_id)
    world.move(one, "in_progress")
    build = world.working(one)
    _, branch, points = world.sandboxes.clones[build]
    family, _ = points
    assert not {branch, family} & world.forge.branches(repository)
    world.release(build)

    world.move(one, "review")

    review = world.wait(
        lambda: (run := world.run_of(one, "review")) and run.session_id,
        "the review's session",
    )
    assert world.sandboxes.clones[review] == (repository, branch, (family, MAIN))


def names_a_repository(world: World, project_id: int, repository: str) -> None:
    project_on(world, repository)  # places it in the workspace
    with world.as_ada():
        world.work.update_project(
            project_id, ProjectChanges(repository=repository, default_branch=MAIN)
        )


def a_parent_whose_project_names_a_repository_later_is_built_again(
    world: World, repository: str
) -> None:
    """A parent and its two subtasks finish with nothing to land. No build opened the parent's family branch, only the
    agents that read it. Its project names a repository, and the parent goes on to Done with no new build: the reason names
    the column where one starts. It does start there, with a clone, and its work lands."""
    with world.as_ada():
        plain = world.work.create_project(WS, NewProject("plain"))
    _for_the_fake_agent(world.work)
    whole, one, two = split_in_two(world, plain.id)
    for subtask in (one, two):
        world.move(subtask, "in_progress")
        worked_on(world, subtask, None, (), "")
        assert to_done(world, subtask, "security").nothing == "no_repository"
    assert to_done(world, whole, "review", "security", "qa").nothing == "no_repository"

    names_a_repository(world, plain.id, repository)
    world.move(whole, "qa")
    world.host.run_settled()
    world.quiet(whole, "qa")
    world.move(whole, "done")
    error = ended(world, whole, "failed").error
    assert "Move the task to In progress: a new build starts there" in error

    world.move(whole, "in_progress")
    _, family, points = world.sandboxes.clones[world.working(whole)]
    assert family is not None and MAIN in points
    try:
        worked_on(world, whole, repository, points, world.path)
        assert to_done(world, whole, "security", "qa").nothing is None
        assert world.forge.file(repository, MAIN, world.path) == FIRST
    finally:
        world.forge.clean(repository, family)


def a_repository_named_later_takes_the_work_of_a_new_build(
    world: World, repository: str
) -> None:
    """A task finishes with nothing to land; then its project names a repository. Back in In progress it is no longer
    finished, and a new build starts, as the first one has no clone. Its work lands."""
    with world.as_ada():
        plain = world.work.create_project(WS, NewProject("plain"))
        task = world.work.create_task(plain.id, NewTask(world.title, stage="ready")).id
    _for_the_fake_agent(world.work)
    world.move(task, "in_progress")
    worked_on(world, task, None, (), "")
    assert to_done(world, task, "security", "qa").nothing == "no_repository"
    first = world.run_of(task)
    assert first is not None

    names_a_repository(world, plain.id, repository)
    world.move(task, "in_progress")
    world.wait(
        lambda: (run := world.run_of(task)) and run.session_id != first.session_id,
        "a new build",
    )
    world.host.run_settled()
    assert world.landing(task).landing is None
    with world.as_ada():
        notes = [note.body for note in world.work.get_task(task).notes]
    assert notes.count(BUILT_ANEW) == 1

    branch = worked_on(world, task, repository, (MAIN,), world.path)
    try:
        assert to_done(world, task, "security", "qa").nothing is None
        assert world.forge.file(repository, MAIN, world.path) == FIRST
    finally:
        world.forge.clean(repository, branch)


def with_no_repository_tasks_finish_with_nothing_to_land(world: World) -> None:
    """In a project that names no repository: a task alone finishes, then a parent whose second subtask comes after the
    first. Each says why nothing landed, on its landing and in one note."""
    with world.as_ada():
        project = world.work.create_project(WS, NewProject("plain"))
    assert project.repository is None
    _for_the_fake_agent(world.work)
    with world.as_ada():
        alone = world.work.create_task(project.id, NewTask("Alone", stage="ready")).id
    whole, one, two = split_in_two(world, project.id)

    def finished(task_id: int, *stages: str) -> None:
        landing = to_done(world, task_id, *stages)
        assert (landing.nothing, landing.error, landing.commit) == (
            "no_repository",
            None,
            None,
        )

        def noted() -> bool:
            with world.as_ada():
                notes = [n.body for n in world.work.get_task(task_id).notes]
            return notes.count(NOTHING_LANDED) == 1

        world.wait(noted, "the note that says why nothing landed")

    for task_id, stages in (
        (alone, ("security", "qa")),
        (one, ("security",)),
        (two, ("security",)),
    ):
        world.move(task_id, "in_progress")
        worked_on(world, task_id, None, (), "")
        finished(task_id, *stages)
    finished(whole, "review", "security", "qa")
