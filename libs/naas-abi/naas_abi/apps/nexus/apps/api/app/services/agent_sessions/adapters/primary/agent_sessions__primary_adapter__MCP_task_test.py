"""The Work tools of a run's agent on ABI's MCP route, end to end: Nexus's identity
middleware and credentials, the engine's IAM, the core ``agent_session`` service with
the fake ACP agent and session keys, the core ``work`` service serving, a bus in this
process between them (and between the board's outbox and its live streams), and the
routes served by ``uvicorn``. On SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``.

The people and workspaces are those of ``services/work/testing.py``. The agents run on
the profile ``run``, which has no tools: a session in a project has the Work tools all
the same. The fake agent acts on the ``call`` lines of its prompts only, so a column's
recipe says what its agent does; the other tests call the tools with the session's key,
as the agent does.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI as session_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__MCP as mcp_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__MCP_task as task_tools,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    FAKE_PROGRAM,
    FAKE_SPEC,
    Served,
    build_service,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_auth_service,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.auth.service import AuthService
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE, WORKSPACE
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__changes as changes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    TEST_LEASE_SECONDS,
    ChangeReader,
    activity,
    build_app,
    document_root,
    names,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (  # noqa: E501
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (  # noqa: E501
    McpSessionKeyIAMAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (  # noqa: E501
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    FileReadError,
    FileTooBigError,
    FileWriteError,
    InvalidContentError,
)
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.LoginPorts import ORGANISATION
from naas_abi_core.services.agent_session.McpKeyPorts import WORK_TOOLS as TASK_TOOL_NAMES
from naas_abi_core.services.agent_session.ProfilePorts import SecretSlot
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.own_logins import (
    KEY_ENV,
    LOGIN,
    ORG_KEY,
    add_login,
    login_services,
)
from naas_abi_core.services.document.DocumentOutboxRelay import DocumentOutboxRelay
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.work.board.domain.files import DEFAULT_CONTENT_TYPE, MAX_CHUNK
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
)
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkPorts import WorkInvalid, WorkUnavailable
from naas_abi_core.services.work.WorkService import NO_LINKED_TASK, WorkService
from sse_starlette.sse import AppStatus

MCP_PATH = "/api/agent-sessions/mcp"
WS = "ws-1"
TASK_TOOLS = set(TASK_TOOL_NAMES)


class LocalBus:
    """The bus's publish and subscribe in this process: each subscription has its
    thread, as a bus adapter's, until its callback raises ``StopIteration``."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[str, Callable[[bytes], None], threading.Event]] = []
        self._lock = threading.Lock()

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            found = [s for s in self._subscribers if s[0] == topic]
        for subscriber in found:
            try:
                subscriber[1](payload)
            except StopIteration:
                with self._lock:
                    self._subscribers.remove(subscriber)
                subscriber[2].set()

    def subscribe(self, topic: str, routing_key: str, callback: Callable[[bytes], None]) -> Any:
        end = threading.Event()
        with self._lock:
            self._subscribers.append((topic, callback, end))
        thread = threading.Thread(target=end.wait, daemon=True)
        thread.start()
        return thread


def _as_person(nexus: NexusIam, name: str, container: str | None = None) -> Any:
    """Nexus's api for ``name``, by the id that its credentials name them by (a session's
    owner, and what a session key's token names)."""
    with as_service_account("api"):
        person = nexus.iam.user_name(nexus.iam.get_principal(principal_of(nexus, name)))
    return use_call_context(
        CallContext(
            principal=service_account("api"), on_behalf_of=user(person), container=container
        )
    )


class _SignIn:
    """A request with a bearer goes through Nexus's own identity middleware (the
    agents' session keys); any other is the user its ``X-Test-User`` names."""

    def __init__(self, app: Any, nexus: NexusIam) -> None:
        self._app, self._nexus = app, nexus
        self._by_key = RequestIdentityMiddleware(app)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        headers = dict(scope.get("headers") or [])
        if b"authorization" in headers:
            await self._by_key(scope, receive, send)
            return
        with _as_person(self._nexus, headers.get(b"x-test-user", b"ada").decode()):
            await self._app(scope, receive, send)


@dataclass
class World:
    nexus: NexusIam
    agent: AgentSessionService
    work: WorkService
    served: Served
    delivery: CredentialDeliveryInMemoryAdapter
    files_root: Path
    readers: list[ChangeReader]

    @property
    def mcp_url(self) -> str:
        return self.served.url + MCP_PATH

    def as_(self, name: str, container: str | None = None) -> Any:
        container = container or self.nexus.iam.container(SERVICE, WORKSPACE, WS)
        return _as_person(self.nexus, name, container)

    # -- the people, on the board's routes ----------------------------------------------

    def request(self, name: str, method: str, path: str, **kwargs: Any) -> Any:
        with self.served.client(name) as client:
            answer = client.request(method, PREFIX + path, **kwargs)
        assert answer.status_code < 300, answer.text
        return answer.json() if answer.content else None

    def detail(self, task_id: int) -> dict[str, Any]:
        return self.request("ada", "GET", f"/tasks/{task_id}")

    def task(self, task_id: int) -> dict[str, Any]:
        return self.detail(task_id)["task"]

    def notes(self, task_id: int) -> list[dict[str, Any]]:
        return self.detail(task_id)["notes"]

    def runs(self, task_id: int) -> list[dict[str, Any]]:
        return self.request("ada", "GET", f"/tasks/{task_id}/runs")["items"]

    def reader(self, name: str) -> ChangeReader:
        url = f"{self.served.url}{PREFIX}/workspaces/{WS}/changes"
        reader = ChangeReader(url, name).start()
        self.readers.append(reader)
        return reader

    def session_of(self, task_id: int, agent: str) -> str:
        """The session of the newest run of ``agent``, once the turn of its brief ended."""

        def started() -> str | None:
            run = next((r for r in self.runs(task_id) if r["agent"] == agent), None)
            return run["session_id"] if run else None

        session_id: str = wait_for(started, what=f"the session of {agent}")
        wait_for(lambda: self.said(session_id), what="the agent's answer to its brief")
        wait_for(lambda: self.state(session_id) == "idle", what="the end of its brief's turn")
        return session_id

    # -- the agents, with their session key ----------------------------------------------

    def state(self, session_id: str) -> str:
        return self.agent.store.get_session(session_id).state.value

    def said(self, session_id: str) -> list[str]:
        events = self.agent.store.read_events(session_id, limit=1000)
        return [e.data["text"] for e in events if e.kind == EventKind.TEXT]

    def key(self, session_id: str) -> str:
        return wait_for(lambda: self.delivery.current.get(session_id), what="the session key")

    def tool(self, session_id: str, name: str, **arguments: Any) -> Any:
        return asyncio.run(_call(self.mcp_url, self.key(session_id), name, arguments))

    def tools(self, session_id: str) -> set[str]:
        return asyncio.run(_tools(self.mcp_url, self.key(session_id)))

    def folder(self, session_id: str) -> Path:
        """The session's folder on this host: the sandbox of the in-memory transport."""
        folder = self.files_root / self.agent.store.get_session(session_id).owner / session_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder


async def _call(url: str, value: str, tool: str, arguments: dict[str, Any]) -> Any:
    transport = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {value}"})
    async with Client(transport) as client:
        return await client.call_tool(tool, arguments, raise_on_error=False)


async def _tools(url: str, value: str) -> set[str]:
    transport = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {value}"})
    async with Client(transport) as client:
        return {tool.name for tool in await client.list_tools()}


def _text(result: Any) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


def _data(result: Any) -> dict[str, Any]:
    assert not result.is_error, _text(result)
    data: dict[str, Any] = result.structured_content
    return data


def _refusal(result: Any) -> str:
    assert result.is_error, _text(result)
    return _text(result)


def _profiles() -> ProfileCatalog:
    program = replace(FAKE_PROGRAM, env={"FAKE_ACP_WORDS": "call"})
    return ProfileCatalog(
        programs=[program],
        builtins=[("run", replace(FAKE_SPEC, name="Run"))],
        store=ProfileStoreDocumentAdapter(),
    )


def _login_profiles() -> ProfileCatalog:
    """The same profile, on the organisation's key or on a login of its person's own."""
    slot = SecretSlot(name="model_key", env=KEY_ENV, provider="fake-key", logins=(LOGIN,))
    program = replace(FAKE_PROGRAM, env={"FAKE_ACP_WORDS": "call"}, secrets=(slot,))
    spec = replace(FAKE_SPEC, name="Run", secrets={"model_key": ORG_KEY})
    return ProfileCatalog(
        programs=[program], builtins=[("run", spec)], store=ProfileStoreDocumentAdapter()
    )


def _app(nexus: NexusIam, agent: Any, work: Any, hub: Any) -> FastAPI:
    app = build_app(nexus, work, hub)
    app.user_middleware.clear()
    app.add_middleware(_SignIn, nexus=nexus)
    app.include_router(mcp_routes.router, prefix="/api/agent-sessions")
    app.include_router(session_routes.router, prefix="/api/agent-sessions")
    app.state.agent_session = agent
    app.state.work = work
    adapter = AsyncMock()
    adapter.get_user_by_id.side_effect = lambda user_id: AuthUserRecord(
        id=user_id, email="x@example.com", name="X", created_at=datetime.now(UTC)
    )
    app.dependency_overrides[get_auth_service] = lambda: AuthService(adapter=adapter)
    app.dependency_overrides[session_routes.get_agent_session_service] = lambda: agent
    return app


@pytest.fixture
def world(request: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    kind, _, logins = getattr(request, "param", "sqlite").partition("+")
    monkeypatch.setattr(AppStatus, "should_exit_event", None)
    with work_iam() as nexus, document_root(tmp_path, kind) as root, activity():
        previous = credentials.configure_iam(lambda: nexus.iam)
        bus: Any = LocalBus()
        given = login_services(lambda: datetime.now(UTC)) if logins else {}
        delivery = given.pop("credentials", None) or CredentialDeliveryInMemoryAdapter()
        agent = build_service(
            tmp_path,
            nexus,
            root,
            profiles=_login_profiles() if logins else _profiles(),
            credentials=delivery,
            **given,
            mcp_keys=McpSessionKeyIAMAdapter(nexus.iam),
        )
        agent.publisher = agent.runner.publisher = LivePublisherBusAdapter(bus)
        store = WorkStore(root.for_namespace(NAMESPACE), OutboxChangeEvents())
        objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
        work = WorkService(None, InMemoryHistory(), profiles={"claude": "run"})
        host = WorkHost(
            store, objects, sessions=work.agent_sessions(agent), lease_seconds=TEST_LEASE_SECONDS
        )
        work._host = host
        work.set_services(IEngine.Services(iam=nexus.iam))
        AgentSessionRunEvents(bus).follow(host.session_reported)
        outbox: Any = root.adapter
        relay = DocumentOutboxRelay(outbox, outbox, bus, poll_interval=0.1)
        hub = changes.ChangeHub()
        served = Served(_app(nexus, agent, work, hub))
        agent.mcp_url = agent.runner.mcp_url = served.url + MCP_PATH
        readers: list[ChangeReader] = []
        try:
            with served:
                agent.start_runner("engine-1")
                host.start()
                wait_for(lambda: host.serving, what="the work lease")
                relay.start()
                hub.start(bus)
                try:
                    yield World(nexus, agent, work, served, delivery, tmp_path / "files", readers)
                finally:
                    hub.stop()
                    for reader in readers:
                        reader.close()
                    relay.stop()
                    host.stop()
                    agent.stop_runner()
        finally:
            credentials.configure_iam(previous)


# -- helpers -----------------------------------------------------------------------------


def _recipes(world: World, **prompts: str) -> None:
    """The recipe's prompt of each agent named, in the default workflow of ``ws-1``."""
    with as_service_account("engine"):
        standard = next(w for w in world.work.list_workflows(WS) if w.default)
        definition = json.loads(json.dumps(standard.definition))
        for column in definition["columns"]:
            for agent in column.get("agents", []):
                if agent["id"] in prompts:
                    agent["recipe"] = {**agent["recipe"], "prompt": prompts[agent["id"]]}
        world.work.update_workflow(WS, standard.id, definition, standard.version)


def _project(world: World, name: str = "web") -> int:
    made: int = world.request("ada", "POST", f"/workspaces/{WS}/projects", json={"name": name})[
        "id"
    ]
    return made


def _task(world: World, project: int, title: str = "Fix the login", stage: str = "ready") -> int:
    body = {"title": title, "stage": stage}
    made: int = world.request("ada", "POST", f"/projects/{project}/tasks", json=body)["id"]
    return made


def _building(world: World, who: str = "mia") -> tuple[int, int, str]:
    """A project with a task that ``who`` moved into In progress: its build's session,
    ``who``'s, waits for a prompt."""
    project = _project(world)
    task = _task(world, project)
    world.request(who, "POST", f"/tasks/{task}/move", json={"stage": "in_progress"})
    return project, task, world.session_of(task, "build")


def _write(world: World, session_id: str, name: str, data: bytes) -> str:
    path = world.folder(session_id) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


# -- the whole way: the agent of a run moves its task on ------------------------------------


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_runs_agent_moves_its_task_on_and_the_next_columns_agent_starts(world: World):
    _recipes(
        world,
        build='call task_note {"text": "The form is fixed."}\ncall task_move {"stage": "review"}',
    )
    project = _project(world)
    task = _task(world, project)
    board = world.reader("vera")
    world.request("mia", "POST", f"/tasks/{task}/move", json={"stage": "in_progress"})

    # The agent did it by itself, from its brief: nobody prompted it.
    wait_for(lambda: world.task(task)["stage"] == "review", what="the agent's move")
    review = world.session_of(task, "review")
    build = next(r for r in world.runs(task) if r["agent"] == "build")
    assert build["session_id"] != review
    wait_for(
        lambda: next(r for r in world.runs(task) if r["agent"] == "build")["ended_at"],
        what="the end of the build's run",
    )
    [note] = [n for n in world.notes(task) if n["body"] == "The form is fixed."]
    assert note["author"] == "build"
    # The board's stream had the agent's note and its move, as it has a person's.
    assert any(str(task) in names(c, "task_cards") for c in board.changes(project))


@pytest.mark.parametrize("world", ["sqlite+logins"], indirect=True)
@pytest.mark.parametrize("on_login", [True, False], ids=["login", "key"])
def test_the_next_agent_runs_on_what_the_one_that_moved_the_task_runs_on(
    world: World, on_login: bool
):
    """With the session's real key, on the real route: its person's login, or the
    organisation's key, also when the person has a login since."""

    def add() -> str:
        with world.as_("mia"):
            return str(add_login(world.agent).id)

    login = add() if on_login else ORGANISATION
    _project_id, task, build = _building(world)
    if not on_login:
        add()
    assert world.agent.store.get_session(build).credential == login

    assert _data(world.tool(build, "task_move", stage="review"))["moved"] is True

    review = world.agent.store.get_session(world.session_of(task, "review"))
    assert (review.credential, review.owner) == (
        login,
        world.agent.store.get_session(build).owner,
    )


def test_an_sse_client_of_the_board_gets_the_agents_move(world: World):
    """The client gets the version of the card that the agent's move wrote, not only an
    earlier change of it."""
    project, task, session = _building(world)
    world.work.host.run_settled()
    was = world.task(task)["version"]
    board = world.reader("vera")

    done = _data(world.tool(session, "task_move", stage="review"))

    assert done["moved"] is True and done["stage"] == "review"

    def told(heard: Any) -> bool:
        return heard.event == "work.changed" and any(
            d["collection"] == "task_cards" and d["id"] == str(task) and d.get("version", 0) > was
            for d in heard.data["documents"]
        )

    heard = board.wait(told, what="the agent's move on the stream")
    assert heard.data["project"] == project
    # What the client then reads is the move.
    assert world.task(task)["stage"] == "review"


# -- the tools on the task ---------------------------------------------------------------------


def test_a_session_in_a_project_has_the_work_tools_and_one_in_a_workspace_none(world: World):
    _project_id, _task_id, session = _building(world)
    assert world.agent.store.get_session(session).profile.tools == ()
    assert world.tools(session) == TASK_TOOLS
    with world.as_("mia"):
        alone = world.agent.start(workspace_id=WS, profile_id="run")
    wait_for(lambda: world.state(alone.id) == "idle", what="the workspace's session")
    assert alone.id not in world.delivery.current  # no tool: no key, and no server


def test_the_agent_notes_describes_and_summarizes_its_task(world: World):
    _project_id, task, session = _building(world)

    noted = world.tool(session, "task_note", text="Started.")
    assert _data(noted)["notes"][-1]["body"] == "Started."
    assert _text(noted) == f"Note added to #{task}."  # the text alone holds no long JSON
    _data(world.tool(session, "task_describe", text="Fix it **well**."))
    _data(world.tool(session, "task_summary", text="The form checks it."))

    seen = world.task(task)
    assert (seen["description"], seen["summary"]) == ("Fix it **well**.", "The form checks it.")
    assert world.notes(task)[-1]["body"] == "Started."
    shown = world.tool(session, "task_show")
    assert _data(shown)["description"] == "Fix it **well**."
    # A client that reads only text has it all too.
    said, _, data = _text(shown).partition("\n\n")
    assert said.startswith(f"#{task} 'Fix the login' is in In progress. You may move it to: ")
    assert json.loads(data) == _data(shown)


def test_the_agent_reads_lists_and_adds_tasks_of_its_project(world: World):
    project, task, session = _building(world)
    other = _task(world, project, "Clean the CSS")

    assert _data(world.tool(session, "task_show", id=other))["title"] == "Clean the CSS"
    listed = _data(world.tool(session, "task_workflow"))
    assert listed["id"] == task and listed["workflows"]
    made = world.tool(session, "task_new", text="=== Speed up CI\nIt is slow.\n\nVery.")
    new = _data(made)["task"]
    assert _text(made) == f"#{new['id']} 'Speed up CI' waits in Incoming."
    seen = world.task(new["id"])
    assert (seen["stage"], seen["description"]) == ("incoming", "It is slow.\n\nVery.")
    refused = _refusal(world.tool(session, "task_new", text="Speed up CI"))
    assert "=== <title>" in refused


def test_a_scoping_agent_splits_its_task(world: World):
    project = _project(world)
    task = _task(world, project, "Two parts", stage="incoming")
    world.request("mia", "POST", f"/tasks/{task}/move", json={"stage": "scoping"})
    session = world.session_of(task, "scoping")

    split = world.tool(session, "task_split", plan="=== First\nOne.\n=== Second\nafter: 1\nTwo.")

    first, second = (t["id"] for t in _data(split)["subtasks"])
    assert _text(split) == f"#{task} has 2 subtasks."
    family = _data(world.tool(session, "task_family"))
    assert {t["id"]: t["after"] for t in family["subtasks"]} == {first: [], second: [first]}
    # Only a subtask's agent notes another task of the family: the board says so.
    refused = _refusal(world.tool(session, "task_note", text="Mind the API.", task=first))
    assert "`task_note` without `task`" in refused


def test_a_builder_adds_subtasks_to_its_task(world: World):
    _project_id, task, session = _building(world)

    added = world.tool(session, "task_subtask", text="=== First\nOne.")

    first = _data(added)["subtask"]["id"]
    assert _text(added).startswith(f"#{first} 'First' is a new subtask of #{task}.")
    assert world.task(first)["parent_id"] == task
    assert world.task(first)["description"] == "One."


# -- files, both ways ----------------------------------------------------------------------------


def test_task_files_puts_the_tasks_files_in_the_sandbox(world: World):
    _project_id, task, session = _building(world)
    # More than one chunk, a name to clean, an empty file and an image (its name stays).
    big = bytes(range(256)) * (MAX_CHUNK // 256) + b"the end"
    files = {"a report.bin": big, "empty.txt": b"", "shot.png": b"\x89PNG"}
    assert _text(world.tool(session, "task_files")) == f"#{task} has no file."
    with world.served.client("ada") as client:
        for name, data in files.items():
            url = f"{PREFIX}/tasks/{task}/files"
            sent = client.post(url, params={"name": name}, content=data)
            assert sent.status_code < 300, sent.text

    answer = world.tool(session, "task_files")

    given = {f["name"]: f for f in _data(answer)["files"]}
    assert set(given) == set(files)
    for name, data in files.items():
        path = Path(given[name]["path"])
        assert path.is_relative_to(world.folder(session))
        assert hashlib.sha256(path.read_bytes()).hexdigest() == given[name]["sha256"]
        assert path.read_bytes() == data
        assert str(path) in _text(answer)
    assert Path(given["shot.png"]["path"]).name == "shot.png"


def test_a_file_that_does_not_arrive_keeps_its_error_and_the_others_their_paths(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    _project_id, task, session = _building(world)
    with world.served.client("ada") as client:
        for name in ("a.txt", "big.txt", "broken.txt", "damaged.txt", "z.txt"):
            url = f"{PREFIX}/tasks/{task}/files"
            sent = client.post(url, params={"name": name}, content=name.encode())
            assert sent.status_code < 300, sent.text
    add_file, agent_task = world.agent.add_file, world.work.agent_task
    failing = {
        "big.txt": FileTooBigError("At most 3 bytes."),
        "broken.txt": FileWriteError("The sandbox did not take the file."),
    }

    def add(session_id: str, *, name: str, **given: Any) -> Any:
        if name in failing:
            raise failing[name]
        return add_file(session_id, name=name, **given)

    def files(session_id: str, container: str, op: str, args: dict[str, Any]) -> Any:
        done = agent_task(session_id, container, op, args)
        if op == "files":
            for file in done["files"]:
                if file["name"] == "damaged.txt":
                    file["sha256"] = "0" * 64
        return done

    monkeypatch.setattr(world.agent, "add_file", add)
    monkeypatch.setattr(world.work, "agent_task", files)

    answer = world.tool(session, "task_files")

    given = {f["name"]: f for f in _data(answer)["files"]}
    for name in ("a.txt", "z.txt"):
        assert Path(given[name]["path"]).read_text() == name
        assert given[name]["path"] in _text(answer)
    assert given["big.txt"]["error"] == "At most 3 bytes."
    assert given["broken.txt"]["error"] == "The sandbox did not take the file."
    assert "damaged" in given["damaged.txt"]["error"]
    assert "- broken.txt: The sandbox did not take the file." in _text(answer)

    # None of them arrives: a refusal, which names each file.
    failing |= {name: FileTooBigError("At most 3 bytes.") for name in ("a.txt", "z.txt")}
    refused = _refusal(world.tool(session, "task_files"))
    assert all(f"{name}: " in refused for name in given)


def test_task_attach_attaches_files_of_the_sandbox(world: World):
    _project_id, task, session = _building(world)
    big = bytes(range(256)) * (MAX_CHUNK // 256) + b"the end"
    paths = [
        _write(world, session, "out/report.html", b"<p>Fixed</p>"),
        _write(world, session, "out/big.bin", big),
        _write(world, session, "empty.txt", b""),
    ]

    attached = world.tool(session, "task_attach", paths=paths)

    assert _text(attached) == f"Attached to #{task}: report.html, big.bin, empty.txt."
    stored = {f["name"]: f for f in world.detail(task)["files"]}
    assert {n: f["sha256"] for n, f in stored.items()} == {
        "report.html": hashlib.sha256(b"<p>Fixed</p>").hexdigest(),
        "big.bin": hashlib.sha256(big).hexdigest(),
        "empty.txt": hashlib.sha256(b"").hexdigest(),
    }
    assert stored["report.html"]["content_type"] == "text/html"
    # The same name again replaces the agent's own file.
    _write(world, session, "out/report.html", b"<p>Again</p>")
    again = world.tool(session, "task_attach", paths=paths[:1])
    assert "report.html (replaces your earlier one)" in _text(again)


def test_task_attach_attaches_all_or_nothing(world: World):
    _project_id, task, session = _building(world)
    good = _write(world, session, "good.txt", b"good")

    missing = _refusal(world.tool(session, "task_attach", paths=[good, good + ".no"]))
    outside = _refusal(world.tool(session, "task_attach", paths=[good, "/etc/hostname"]))
    relative = _refusal(world.tool(session, "task_attach", paths=["good.txt"]))

    assert "good.txt.no" in missing and "no file at that path" in missing
    assert "/etc/hostname" in outside
    assert "absolute path" in relative
    assert world.detail(task)["files"] == []


@pytest.mark.parametrize(
    "name, content_type",
    [
        ("r.csv", "text/csv"),
        ("r.csv.gz", "application/gzip"),
        ("r.tar.bz2", DEFAULT_CONTENT_TYPE),
        ("r", DEFAULT_CONTENT_TYPE),
    ],
)
def test_the_type_of_a_file_is_the_one_of_its_bytes(name: str, content_type: str):
    assert task_tools._content_type(name) == content_type


def test_a_read_that_fails_names_the_file_and_says_nothing_was_attached():
    def fails(*_args: Any, **_kwargs: Any) -> Any:
        raise FileReadError("The sandbox did not give the file in time")

    session: Any = SimpleNamespace(id="s-1", container="c", repository="acme/web")
    ops = Ops()
    tools = task_tools.Tools(session=session, sessions=SimpleNamespace(read_file=fails), work=ops)

    with pytest.raises(WorkInvalid) as attach:
        tools.call("task_attach", {"paths": ["/sandbox/r.csv"]})
    with pytest.raises(WorkInvalid, match="src/a.py: The sandbox did not give"):
        tools.call("task_note", {"text": "Wrong.", "at": "src/a.py:1"})

    assert str(attach.value) == (
        "'/sandbox/r.csv': The sandbox did not give the file in time. Nothing was attached."
    )
    assert ops.calls == []


@pytest.mark.parametrize("more", [{}, {"approval": True}, {"vote": {"waiting": ["Security"]}}])
def test_a_hold_that_keeps_the_task_gives_its_reason(more: dict[str, Any]):
    done = {"id": 12, "label": "QA", "moved": False, "held": "Sent back 3 times.", **more}

    assert task_tools._taken(done).said.endswith(" It is held: Sent back 3 times.")
    assert "held" not in task_tools._taken({**done, "held": None}).said
    assert "held" not in task_tools._taken({**done, "moved": True}).said


# -- what is refused --------------------------------------------------------------------------------


def test_an_agent_never_takes_an_edge_of_yours(world: World):
    """The workflow gives the move out of In progress to a person: its agent asks for it in vain."""
    with as_service_account("engine"):
        standard = next(w for w in world.work.list_workflows(WS) if w.default)
        definition = json.loads(json.dumps(standard.definition))
        for edge in definition["edges"]:
            if (edge["from"], edge["to"]) == ("in_progress", "review"):
                edge["by"] = "you"
        world.work.update_workflow(WS, standard.id, definition, standard.version)
    _project_id, task, session = _building(world)
    shown = _data(world.tool(session, "task_show"))
    assert [e["by"] for e in shown["edges"] if e["to"] == "review"] == ["you"]
    assert "review" not in shown["moves"]

    _refusal(world.tool(session, "task_move", stage="review"))
    _refusal(world.tool(session, "task_approve"))

    assert world.task(task)["stage"] == "in_progress"
    # A person who may approve moves it: the edge is theirs.
    world.request("ada", "POST", f"/tasks/{task}/move", json={"stage": "review"})


def test_a_task_of_another_project_reads_as_no_task_here(world: World):
    _project_id, _task_id, session = _building(world)
    elsewhere = _task(world, _project(world, "api"), "Elsewhere")

    refused = _refusal(world.tool(session, "task_show", id=elsewhere))
    unknown = _refusal(world.tool(session, "task_show", id=999_999))

    assert "Elsewhere" not in refused
    assert refused.replace(str(elsewhere), "N") == unknown.replace("999999", "N")
    _refusal(world.tool(session, "task_note", text="Hi.", task=elsewhere))
    assert world.notes(elsewhere) == []


def _stops_idle(world: World, task: int, session: str) -> None:
    """The agent waits for its person past the idle limit: its session stops and its run ends."""
    runner = world.agent.runner
    limit, runner.settings = runner.settings, replace(runner.settings, idle_stop_seconds=0)
    try:
        runner.check_idle()
    finally:
        runner.settings = limit
    assert world.state(session) == "stopped"
    wait_for(lambda: world.runs(task)[0]["status"] == "exited", what="the end of the run")


def _answers(world: World, session: str, text: str) -> None:
    """The person answers on the session's own route."""
    with world.served.client("mia") as client:
        sent = client.post(f"/api/agent-sessions/{session}/prompt", json={"content": text})
    assert sent.status_code < 300, sent.text


def test_an_agent_answered_after_its_idle_stop_has_its_tools_and_moves_its_task_on(world: World):
    """The same session goes on, with a new key: the agent notes and moves its task by itself."""
    _project_id, task, session = _building(world)
    before = world.key(session)
    _stops_idle(world, task, session)

    _answers(
        world,
        session,
        'call task_note {"text": "Done as you said."}\ncall task_move {"stage": "review"}',
    )

    wait_for(lambda: world.task(task)["stage"] == "review", what="the agent's move")
    assert world.key(session) != before
    [note] = [n for n in world.notes(task) if n["body"] == "Done as you said."]
    assert note["author"] == "build"
    [build] = [r for r in world.runs(task) if r["agent"] == "build"]
    assert build["session_id"] == session


def test_an_agent_answered_once_its_task_left_the_column_is_told_so(world: World):
    _project_id, task, session = _building(world)
    _stops_idle(world, task, session)
    world.request("mia", "POST", f"/tasks/{task}/move", json={"stage": "ready"})
    _answers(world, session, "Yes, do it.")
    wait_for(lambda: world.state(session) == "idle", what="the agent up again")

    said = _refusal(world.tool(session, "task_note", text="x"))

    assert said.startswith(f"#{task} left In progress while you were stopped")
    assert "start an agent on the task" in said
    assert world.notes(task) == []


def test_a_session_with_no_linked_task_gets_nothing_from_the_tools(world: World):
    project = _project(world)
    container = world.nexus.iam.container("work", "project", str(project))
    assert container is not None
    with world.as_("mia", container):
        session = world.agent.start(workspace_id=WS, profile_id="run")
    wait_for(lambda: world.state(session.id) == "idle", what="the session")

    assert world.tools(session.id) == TASK_TOOLS
    good = _write(world, session.id, "good.txt", b"good")
    calls: dict[str, dict[str, Any]] = {
        "task_show": {},
        "task_note": {"text": "x"},
        "task_move": {"stage": "review"},
        "task_approve": {},
        "task_describe": {"text": "x"},
        "task_summary": {"text": "x"},
        "task_family": {},
        "task_files": {},
        "task_attach": {"paths": [good]},
        "task_new": {"text": "=== x"},
        "task_subtask": {"text": "=== x"},
        "task_split": {"plan": "=== x"},
        "task_workflow": {},
    }
    assert set(calls) == TASK_TOOLS
    for name, arguments in calls.items():
        assert _refusal(world.tool(session.id, name, **arguments)) == NO_LINKED_TASK, name


def test_an_owner_who_lost_a_right_loses_the_tool(world: World):
    _project_id, task, session = _building(world)
    workspace = world.nexus.workspace("org-1", WS)
    world.nexus.deny("mia", ["work:MoveTask"], ["${scope}/*"], workspace)

    _refusal(world.tool(session, "task_move", stage="review"))
    _data(world.tool(session, "task_note", text="I can still write."))
    assert world.task(task)["stage"] == "in_progress"

    world.nexus.deny("mia", ["nexus:UseFeature"], ["${scope}/nexus:feature/work"], workspace)
    assert "may not use Work" in _refusal(world.tool(session, "task_show"))


def test_the_key_of_a_session_that_ended_is_refused(world: World):
    _project_id, _task_id, session = _building(world)
    value = world.key(session)
    with world.as_("mia"):
        world.agent.close(session)
    answer = httpx.post(
        world.mcp_url,
        headers={
            "Authorization": f"Bearer {value}",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        timeout=30,
    )
    assert answer.status_code == 401, answer.text


def test_a_wrong_argument_is_refused_before_the_work_service(world: World):
    _project_id, task, session = _building(world)

    assert "Missing: stage" in _refusal(world.tool(session, "task_move"))
    unknown = _refusal(world.tool(session, "task_show", container="abi:other"))
    assert "Unknown arguments: container" in unknown
    both = _refusal(world.tool(session, "task_note", text="x", task=task, at="a.py:1"))
    assert "your own task" in both
    # The sessions of these tests have no clone: a pinned note says what to do.
    assert "without `at`" in _refusal(world.tool(session, "task_note", text="x", at="a.py:1"))


def test_an_engine_that_does_not_serve_work_says_so(world: World, monkeypatch: pytest.MonkeyPatch):
    _project_id, _task_id, session = _building(world)

    def fenced(*_args: Any) -> Any:
        raise WorkUnavailable("another engine holds the lease")

    monkeypatch.setattr(world.work, "agent_task", fenced)
    assert _refusal(world.tool(session, "task_show")) == mcp_routes.UNAVAILABLE
    monkeypatch.setattr(world.work, "agent_task", None)
    assert _refusal(world.tool(session, "task_show")) == mcp_routes.NOT_SERVED_HERE


# -- a note pinned to code: the clone as the tool reads it ------------------------------------------


COMMIT, OTHER = "a1" * 20, "b2" * 20


class Clone:
    """The ``agent_session`` service's ``read_file`` on files in memory."""

    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def read_file(self, session_id: str, path: str, *, max_bytes: int) -> Any:
        if path not in self.files:
            raise InvalidContentError("There is no file at that path in the sandbox")
        data = self.files[path].encode()
        assert len(data) <= max_bytes
        file = SimpleNamespace(read=lambda: data)
        return _Closing(file)


class _Closing:
    def __init__(self, file: Any) -> None:
        self._file = file

    def __enter__(self) -> Any:
        return self._file

    def __exit__(self, *_exc: object) -> None: ...


class Ops:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def agent_task(self, session_id: str, container: str, op: str, args: Any) -> dict[str, Any]:
        self.calls.append((op, args))
        return {"id": 12}


def test_a_note_on_a_task_of_the_family_names_it():
    ops = Ops()
    session: Any = SimpleNamespace(id="s-1", container="c", repository=None)
    tools = task_tools.Tools(session=session, sessions=None, work=ops)

    assert tools.call("task_note", {"text": "Mind the API.", "task": 12}).said == (
        "Note added to #12."
    )
    assert ops.calls == [("note_to", {"task": 12, "body": "Mind the API."})]


@pytest.mark.parametrize("name, given", [("task_move", {"stage": "review"}), ("task_approve", {})])
def test_a_move_gives_the_sessions_clone_to_the_work_service(name: str, given: dict[str, Any]):
    """The work service reads it for a build only; a session with no clone gives none."""
    clones: list[Any] = []

    class Moves:
        def agent_task(self, _id: str, _container: str, _op: str, args: Any, **more: Any) -> Any:
            assert args == given
            clones.append(more.get("clone"))
            return {"id": 12, "label": "Review", "moved": True}

    files = Clone({"/sandbox/web/.git/HEAD": f"{COMMIT}\n"})
    for repository in ("github:acme/web", None):
        session: Any = SimpleNamespace(id="s-1", container="c", repository=repository)
        task_tools.Tools(session=session, sessions=files, work=Moves()).call(name, dict(given))

    clone, none = clones
    assert (clone.repository, clone.head(), none) == ("github:acme/web", COMMIT, None)


def _pin(git: dict[str, str], at: str, repository: str | None = "acme/web") -> dict[str, Any]:
    files = {"/sandbox/web/src/a.py": "one\ntwo\nthree\n"}
    files |= {f"/sandbox/web/.git/{name}": text for name, text in git.items()}
    ops = Ops()
    session: Any = SimpleNamespace(id="s-1", container="c", repository=repository)
    tools = task_tools.Tools(session=session, sessions=Clone(files), work=ops)
    answer = tools.call("task_note", {"text": "Wrong.", "at": at})
    assert answer.said == f"Note added to #12, pinned to {at}."
    [(op, args)] = ops.calls
    assert op == "note_at"
    comment: dict[str, Any] = args["comment"]
    return comment


@pytest.mark.parametrize(
    "git",
    [
        {"HEAD": f"{COMMIT}\n"},
        {"HEAD": "ref: refs/heads/work/12-x\n", "refs/heads/work/12-x": f"{COMMIT}\n"},
        {
            "HEAD": "ref: refs/heads/work/12-x\n",
            "packed-refs": f"# pack-refs with: peeled\n{OTHER} refs/heads/main\n"
            f"{COMMIT} refs/heads/work/12-x\n",
        },
    ],
    ids=["detached", "a branch", "a packed branch"],
)
def test_a_pinned_note_quotes_the_lines_and_names_the_commit(git: dict[str, str]):
    assert _pin(git, "src/a.py:2-3") == {
        "path": "src/a.py",
        "side": "new",
        "line": 2,
        "end_line": 3,
        "commit": COMMIT,
        "text": "two\nthree",
        "body": "Wrong.",
    }


@pytest.mark.parametrize(
    "at, git, repository, why",
    [
        ("src/a.py", {"HEAD": COMMIT}, "acme/web", "isn't <path>:<line>"),
        ("../b.py:1", {"HEAD": COMMIT}, "acme/web", "outside the repository"),
        ("/etc/passwd:1", {"HEAD": COMMIT}, "acme/web", "outside the repository"),
        ("src/a.py:4", {"HEAD": COMMIT}, "acme/web", "has 3 lines"),
        ("src/a.py:1-900", {"HEAD": COMMIT}, "acme/web", "at most 500 lines"),
        ("src/b.py:1", {"HEAD": COMMIT}, "acme/web", "no file at that path"),
        ("src/a.py:1", {"HEAD": "ref: refs/heads/../../x"}, "acme/web", "commit of your"),
        ("src/a.py:1", {}, "acme/web", "commit of your"),
        ("src/a.py:1", {"HEAD": COMMIT}, None, "no clone"),
    ],
)
def test_a_place_that_cannot_be_pinned_is_refused(
    at: str, git: dict[str, str], repository: str | None, why: str
):
    with pytest.raises(WorkInvalid, match=why):
        _pin(git, at, repository)
