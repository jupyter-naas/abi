"""`AgentSessionSandboxes`: which sandbox the Masters' git runs in, as whom it reads the session, and as whom git runs
in the sandbox."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionNotFoundError,
)
from naas_abi_core.services.agent_session.git_identity import (
    GitIdentity,
    NoGitIdentityError,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.host import master_sandboxes
from naas_abi_core.services.work.host.master_sandboxes import (
    MASTER_GONE,
    NO_CHECKOUT,
    NO_HOME,
    NO_ONE_S,
    NO_REPOSITORY,
    NO_SANDBOX,
    NO_SANDBOXES,
    NO_TASK,
    NOT_THEIRS,
    ONLY_HOME,
    OTHER_CLONE,
    AgentSessionSandboxes,
)
from naas_abi_core.services.work.master.adapters.secondary.sandbox_master_git import (
    Sandbox,
)
from naas_abi_core.services.work.master.domain.models import (
    GitUnavailable,
    Place,
    PlaceRefused,
)

pytestmark = pytest.mark.anyio

ADA, BOB = Actor("usr_ada", "Ada"), Actor("usr_bob", "Bob")
MASTER_ACCOUNT = service_account("agent/master/o1/usr_ada")
AS_MASTER = CallContext(
    principal=MASTER_ACCOUNT, on_behalf_of=user("usr_ada"), trace_id="t-1"
)
HOME = ("ws-1", 1)


def session(
    owner: str, environment: str | None = "env-1", repository: str | None = "acme/api"
) -> Any:
    return SimpleNamespace(
        owner=owner,
        environment_id=environment,
        repository=repository,
        container="abi:workspace/ws-1/work:project/2",
    )


class Sessions:
    """The `agent_session` service's reads: each with the context it was read in."""

    def __init__(
        self, sessions: dict[str, Any], refused: set[str] = frozenset()
    ) -> None:
        self.sessions = sessions
        self.refused = set(refused)
        self.read_as: list[CallContext] = []

    def get(self, session_id: str) -> Any:
        self.read_as.append(current_call_context())
        if session_id in self.refused:
            raise PermissionDeniedError("agent_session:GetSession denied")
        if session_id not in self.sessions:
            raise SessionNotFoundError(session_id)
        return self.sessions[session_id]


class Environments:
    """`coding_environment.open_process`: what each start was given, and in which context."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.opened: list[tuple[CallContext, dict[str, Any]]] = []

    async def open_process(self, **kwargs: Any) -> Any:
        self.opened.append((current_call_context(), kwargs))
        if self.failure is not None:
            raise self.failure
        return "process"


class Work:
    """One workspace's tasks (id -> (project, owner)), runs (task -> session ids, newest first) and projects."""

    def __init__(self, tasks, runs, repositories) -> None:
        self._tasks, self._runs, self._repositories = tasks, runs, repositories
        self.tasks, self.runs, self.projects = self, self, self

    async def get(self, task_id: int) -> Any:
        """As `DocumentTaskRepository.get`: None for no such task."""
        if task_id not in self._tasks:
            return None
        project_id, owner = self._tasks[task_id]
        return SimpleNamespace(id=task_id, project_id=project_id, owner_id=owner)

    async def sessions(self, task_id: int) -> list[Any]:
        return [SimpleNamespace(session_id=s) for s in self._runs.get(task_id, [])]

    async def project(self, project_id: int) -> Any:
        if project_id not in self._repositories:
            raise LookupError(project_id)
        return SimpleNamespace(repository=self._repositories[project_id])


class Scope:
    def __init__(self, work: Work, tasks: set[int], projects: set[int]) -> None:
        self._work, self._tasks, self._projects = work, tasks, projects

    async def of_task(self, task_id: int) -> Work | None:
        return self._work if task_id in self._tasks else None

    async def of_project(self, project_id: int) -> Work | None:
        return self._work if project_id in self._projects else None


def sandboxes(
    sessions: Sessions,
    environments: Environments | None = None,
    home: tuple[str, int] | None = HOME,
    masters: tuple[str, ...] = ("m-ada",),
    person: Any = lambda person: GitIdentity("Ada Lovelace", "ada@example.com"),
) -> AgentSessionSandboxes:
    work = Work(
        tasks={
            44: (2, "usr_ada"),
            45: (2, "usr_ada"),
            46: (3, "usr_bob"),
            47: (2, None),
        },
        runs={
            44: ["s-gone", "s-no-sandbox", "s-44", "s-older"],
            45: ["s-bob"],
            46: ["s-46"],
            47: ["s-47"],
        },
        repositories={1: "acme/work", 2: "acme/api", 3: None},
    )

    async def home_of() -> tuple[str, int] | None:
        return home

    return AgentSessionSandboxes(
        Scope(work, {44, 45, 46, 47}, {1, 2, 3}),
        home_of,
        lambda: dict.fromkeys(masters, object()),
        sessions,
        lambda: environments,
        person,
    )


SESSIONS = {
    "s-no-sandbox": session("usr_ada", environment=None),
    "s-44": session("usr_ada", "env-44"),
    "s-older": session("usr_ada", "env-old"),
    "s-bob": session(
        "usr_bob", "env-bob"
    ),  # usr_bob started a run on usr_ada's task 45
    "s-46": session("usr_bob", "env-46"),
    "s-47": session("usr_ada", "env-47"),
    "m-ada": session("usr_ada", "env-master", "acme/work"),
    "m-old": session("usr_ada", "env-master-old", "acme/old"),
}


# A task's sandbox


async def test_a_task_s_sandbox_is_its_newest_run_session_s_with_a_clone():
    found = await sandboxes(Sessions(SESSIONS)).sandbox(
        Place(2, 44, "task 44's sandbox")
    )

    assert found == Sandbox(
        "env-44", "/sandbox/api", "usr_ada", "abi:workspace/ws-1/work:project/2"
    )


async def test_a_sandbox_of_another_person_on_the_task_is_refused():
    with pytest.raises(PlaceRefused, match=NOT_THEIRS.format(task=45)):
        await sandboxes(Sessions(SESSIONS)).sandbox(Place(2, 45))


@pytest.mark.parametrize(
    "place, why",
    [
        (Place(2, 99), NO_TASK.format(task=99)),  # not in this organisation
        (Place(1, 44), NO_TASK.format(task=44)),  # not of that project
        (Place(2, 47, "x"), NO_ONE_S.format(task=47)),
    ],
)
async def test_a_task_that_isn_t_there_or_is_no_one_s_has_no_sandbox(place, why):
    with pytest.raises(PlaceRefused, match=why):
        await sandboxes(Sessions(SESSIONS)).sandbox(place)


async def test_a_task_with_no_clone_yet_has_no_sandbox():
    with pytest.raises(PlaceRefused, match=NO_SANDBOX.format(task=44)):
        await sandboxes(Sessions({"s-no-sandbox": SESSIONS["s-no-sandbox"]})).sandbox(
            Place(2, 44)
        )


async def test_a_read_reads_the_session_as_the_master_and_a_write_as_the_work_account():
    sessions = Sessions(SESSIONS)
    found = sandboxes(sessions)

    with use_call_context(AS_MASTER):
        await found.sandbox(Place(2, 44))
        read = len(sessions.read_as)
        await found.sandbox(Place(2, 44), by=BOB)

    assert {c.principal for c in sessions.read_as[:read]} == {MASTER_ACCOUNT}
    assert {c.principal for c in sessions.read_as[read:]} == {
        service_account(WORK_ACCOUNT)
    }


async def test_a_session_the_master_may_not_read_is_refused():
    with pytest.raises(PlaceRefused, match="IAM refused git in task 44's sandbox"):
        await sandboxes(Sessions(SESSIONS, refused={"s-44"})).sandbox(Place(2, 44))


# The home project's checkout


async def test_the_home_project_s_checkout_is_the_asking_master_s_own_sandbox():
    found = await sandboxes(Sessions(SESSIONS)).sandbox(
        Place(1, None, "project work's checkout", "m-ada")
    )

    assert found == Sandbox(
        "env-master", "/sandbox/work", "usr_ada", "abi:workspace/ws-1/work:project/2"
    )


@pytest.mark.parametrize(
    "place, home, why",
    [
        (Place(1, None, "", None), HOME, NO_CHECKOUT),
        (Place(2, None, "", "m-ada"), HOME, ONLY_HOME),
        (Place(1, None, "", "m-ada"), None, NO_HOME),
        (Place(1, None, "", "m-gone"), HOME, MASTER_GONE),
        (Place(3, None, "", "m-ada"), ("ws-1", 3), NO_REPOSITORY),
    ],
    ids=[
        "no master",
        "not the home project",
        "no home",
        "master stopped",
        "no repository",
    ],
)
async def test_only_the_home_project_has_a_checkout_while_its_master_runs(
    place, home, why
):
    with pytest.raises(PlaceRefused, match=why[:30]):
        await sandboxes(
            Sessions(SESSIONS), home=home, masters=("m-ada", "m-old")
        ).sandbox(place)


async def test_a_master_sandbox_cloned_from_another_repository_is_refused():
    with pytest.raises(PlaceRefused, match=OTHER_CLONE[:30]):
        await sandboxes(Sessions(SESSIONS), masters=("m-old",)).sandbox(
            Place(1, None, "", "m-old")
        )


# git in the sandbox


async def test_git_runs_in_the_sandbox_for_its_owner_in_its_clone():
    environments = Environments()
    found = Sandbox(
        "env-44", "/sandbox/api", "usr_ada", "abi:workspace/ws-1/work:project/2"
    )

    with use_call_context(AS_MASTER):
        assert await sandboxes(Sessions(SESSIONS), environments).open_process(
            found, ("git", "status"), {"A": "1"}
        )

    [(context, kwargs)] = environments.opened
    assert kwargs == {
        "workspace_id": "env-44",
        "argv": ["git", "status"],
        "env": {"A": "1"},
        "workdir": "/sandbox/api",
    }
    assert context.principal == service_account(
        "engine"
    ) and context.on_behalf_of == user("usr_ada")
    assert context.container == found.container and context.trace_id == "t-1"


@pytest.mark.parametrize(
    "environments, raised",
    [
        (None, GitUnavailable),
        (Environments(NotImplementedError("no sandbox processes")), GitUnavailable),
        (
            Environments(PermissionDeniedError("coding_environment:Exec denied")),
            PlaceRefused,
        ),
    ],
    ids=["no coding environment", "no sandbox processes", "refused"],
)
async def test_a_sandbox_that_can_t_run_git_says_why(environments, raised):
    found = Sandbox("env-44", "/sandbox/api", "usr_ada")

    with pytest.raises(raised) as caught:
        await sandboxes(Sessions(SESSIONS), environments).open_process(
            found, ("git", "status"), {}
        )
    if environments is None:
        assert str(caught.value) == NO_SANDBOXES


async def test_git_names_the_sandbox_s_owner(monkeypatch):
    monkeypatch.setattr(master_sandboxes, "IDENTITY_WAITS", (0, 0))
    asked: list[str] = []
    answers: list[Any] = [
        ConnectionError("IAM did not answer"),
        GitIdentity("Ada Lovelace", "ada@example.com"),
    ]

    def person(owner: str) -> Any:
        asked.append(owner)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    places = sandboxes(Sessions(SESSIONS), person=person)
    found = Sandbox("env-44", "/sandbox/api", "usr_ada")

    assert await places.identity(found) == {
        "GIT_AUTHOR_NAME": "Ada Lovelace",
        "GIT_AUTHOR_EMAIL": "ada@example.com",
        "GIT_COMMITTER_NAME": "Ada Lovelace",
        "GIT_COMMITTER_EMAIL": "ada@example.com",
    }
    assert asked == ["usr_ada", "usr_ada"]
    answers[:] = [ConnectionError("IAM did not answer")] * 3
    with pytest.raises(GitUnavailable):
        await places.identity(found)
    answers[:] = [NoGitIdentityError("no email")]
    with pytest.raises(PlaceRefused, match="no email"):
        await places.identity(found)
    answers[:] = [None]  # no IAM: nobody to name
    assert await places.identity(found) == {}


def test_the_work_service_binds_the_masters_git_to_the_sandboxes():
    """With agent sessions, the Masters' git runs in their sandboxes; without them, it runs nowhere and says so."""
    from naas_abi_core.services.work.master.adapters.secondary.sandbox_master_git import (
        RefusingMasterGit,
        SandboxMasterGit,
    )
    from naas_abi_core.services.work.WorkService import WorkService

    async def home() -> tuple[str, int] | None:
        return HOME

    context: Any = SimpleNamespace(scope=None, home=home, master_agent=None)
    work = WorkService()

    assert isinstance(
        work.organisation_binding(Sessions({})).master_git(context), SandboxMasterGit
    )
    assert isinstance(
        work.organisation_binding().master_git(context), RefusingMasterGit
    )
