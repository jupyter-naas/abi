from __future__ import annotations

import json
import time
from collections.abc import AsyncGenerator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.agents.remote.adapters.in_memory import (
    InMemoryRemoteAgentDirectory,
)
from naas_abi.apps.nexus.apps.api.app.services.agents.remote.port import (
    RemoteAgent,
    RemoteAgentUnavailable,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.openai_gateway.adapters.primary import (
    openai_gateway__primary_adapter__FastAPI as shim,
)

_AIA_KEY = "naas_abi.agents.AiaAgent/AiaAgent"
_AIA = ModuleScope("agent", "naas_abi", "Aia")
WS1 = workspace_container("org-1", "ws-1")
_SUPPORT = ModuleScope("agent", "naas_abi", "Support")


def _client(monkeypatch: pytest.MonkeyPatch, user_id: str = "admin") -> TestClient:
    app = FastAPI()
    app.include_router(shim.router, prefix="/v1")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email="user@example.com", name="User One"
    )

    async def _fake_stream(
        model: str,
        messages: object,
        thread_id: str,
        ws_base: str | None = None,
        ws_secret: str | None = None,
        user_context_preamble: str | None = None,
        allowed: frozenset[str] | None = None,
        processes: frozenset[tuple[str, str, str]] | None = None,
        models: object = None,
        container: str | None = None,
    ) -> AsyncGenerator[str, None]:
        STREAMED.append(allowed)
        PROCESSES.append(processes)
        MODELS.append(models)
        CONTAINERS.append(container)
        for piece in ["Hello", " world"]:
            yield piece

    STREAMED.clear()
    PROCESSES.clear()
    MODELS.clear()
    CONTAINERS.clear()
    # This engine has no module workflows (the class registry is process-wide).
    from naas_abi.apps.nexus.apps.api.app.services.agents import scopes as agent_scopes

    monkeypatch.setattr(agent_scopes, "engine_process_scopes", lambda: [])
    aia = type("AiaAgent", (), {"name": "Aia"})
    monkeypatch.setattr(shim, "_stream_agent_text", _fake_stream)
    monkeypatch.setattr(shim, "_list_agent_model_ids", lambda: ["aia", "support"])
    monkeypatch.setattr(shim, "_model_scopes", lambda: {"aia": _AIA, "support": _SUPPORT})
    monkeypatch.setattr(
        shim,
        "_agent_scope_of",
        lambda model: (_AIA_KEY, _AIA) if model == "aia" else None,
    )
    monkeypatch.setattr(shim, "_agent_classes", lambda: ({_AIA_KEY: aia}, {_AIA_KEY: "naas_abi"}))
    monkeypatch.setattr(shim, "_remote_agents", _no_remote_agents)
    return TestClient(app)


async def _no_remote_agents() -> dict:
    return {}


PROCESSES: list = []
MODELS: list = []
CONTAINERS: list = []
STREAMED: list[frozenset[str] | None] = []
RECORDED: list[dict] = []


@pytest.fixture(autouse=True)
def _recorded_turns(monkeypatch: pytest.MonkeyPatch):
    """Each turn kept as a conversation (``conversations.record_turn``) is noted here,
    never written to a database (``conversations_test`` writes one)."""
    RECORDED.clear()

    async def record(**turn: object) -> bool:
        RECORDED.append(turn)
        return True

    monkeypatch.setattr(shim.conversations, "record_turn", record)
    return RECORDED


def _grant_every_agent(team: NexusIam, user: str = "admin") -> None:
    """No role holds a module scope: a policy grants naas_abi's agents."""
    team.allow(user, ["module:UseAgent"], ["${scope}/module:agent/naas_abi/*"], WS1)


def test_models(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    _grant_every_agent(team)
    client = _client(monkeypatch)
    resp = client.get("/v1/models")
    assert resp.status_code == 200, resp.text
    ids = [m["id"] for m in resp.json()["data"]]
    assert "aia" in ids


def test_chat_completion_non_streaming(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    _grant_every_agent(team)
    client = _client(monkeypatch)
    resp = client.post(
        "/v1/chat/completions",
        json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 200, resp.text
    content = resp.json()["choices"][0]["message"]["content"]
    # the reply carries a hidden chat-id marker; the visible text is the answer
    assert shim._CHAT_MARKER_RE.search(content)
    assert shim._CHAT_MARKER_RE.sub("", content).strip() == "Hello world"


def test_chat_completion_streaming(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    _grant_every_agent(team)
    client = _client(monkeypatch)
    resp = client.post(
        "/v1/chat/completions",
        json={
            "model": "aia",
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert resp.status_code == 200
    body = resp.text
    assert "data: [DONE]" in body
    contents: list[str] = []
    for line in body.splitlines():
        if line.startswith("data: ") and "[DONE]" not in line:
            payload = json.loads(line[len("data: ") :])
            delta = payload["choices"][0]["delta"]
            if "content" in delta:
                contents.append(delta["content"])
    joined = "".join(contents)
    assert shim._CHAT_MARKER_RE.search(joined)
    assert shim._CHAT_MARKER_RE.sub("", joined).strip() == "Hello world"


def test_gateway_turn_carries_the_caller_profile_onto_the_agent_prompt(
    team: NexusIam,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The profile has to arrive on the prompt the agent actually runs.

    ABI agents build their own system prompt, so prepending to the latest user
    message is the only channel that reaches them. Nexus uses it; this gateway
    called ``stream_with_abi_inprocess`` with three positional arguments and
    never named the fourth, so every turn from an OpenAI-compatible client ran
    with no idea who it was acting for.

    Read off a fake agent rather than off the call, because a test that
    asserts the gateway passes an argument passes just as well when the
    argument is dropped one frame later.
    """

    class _Agent:
        """Enough of ``Agent.stream_invoke`` to be driven for real.

        The closing ``done`` event is not decoration: ``stream_with_abi_inprocess``
        pumps this generator with ``asyncio.to_thread(next, ...)``, and a
        ``StopIteration`` cannot be set on a future, so a double that ends by
        running out hangs the request instead of finishing it.
        """

        def __init__(self) -> None:
            self.prompt: str | None = None

        def stream_invoke(self, prompt: str):
            self.prompt = prompt
            yield {"event": "ai_message", "data": "answer"}
            yield {"event": "done", "data": "[DONE]"}

    agent = _Agent()
    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.provider_runtime._resolve_inprocess_abi_agent",
        lambda _model: agent,
    )
    key = f"{_Agent.__module__}/{_Agent.__name__}"
    monkeypatch.setattr(shim, "_agent_classes", lambda: ({key: _Agent}, {key: "naas_abi"}))

    _grant_every_agent(team)
    app = FastAPI()
    app.include_router(shim.router, prefix="/v1")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id="admin",
        email="user@example.com",
        name="User One",
        organization="NaasAI",
        job_title="CTO",
        bio=None,
    )

    resp = TestClient(app).post(
        "/v1/chat/completions",
        json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
    )

    assert resp.status_code == 200, resp.text
    assert agent.prompt is not None
    assert "User One" in agent.prompt
    assert "user@example.com" in agent.prompt
    assert agent.prompt.endswith("hi")


def test_format_tool_event_renders_calls_and_results() -> None:
    # tool call -> a visible markdown header with the tool name
    call = shim._format_tool_event({"event": "tool_usage", "tool": "kg_sparql_query"})
    assert "kg_sparql_query" in call and "🔧" in call
    # tool result -> a fenced code block with the output
    resp = shim._format_tool_event({"event": "tool_response", "output": "42 rows"})
    assert "```" in resp and "42 rows" in resp
    # long output is truncated
    big = shim._format_tool_event({"event": "tool_response", "output": "x" * 5000})
    assert "truncated" in big and len(big) < 1200
    # empty / unrelated events render nothing
    assert shim._format_tool_event({"event": "tool_usage", "tool": ""}) == ""
    assert shim._format_tool_event({"event": "call_model", "agent": "AbiAgent"}) == ""


_COMPLETION = {"model": "aia", "messages": [{"role": "user", "content": "hi"}]}


@pytest.mark.parametrize("user", ["admin", "owner"])
def test_a_policy_granting_every_agent_lets_admins_and_owners_use_them(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, user: str
) -> None:
    _grant_every_agent(team, user)
    client = _client(monkeypatch, user)

    assert [m["id"] for m in client.get("/v1/models").json()["data"]] == ["aia", "support"]
    assert client.post("/v1/chat/completions", json=_COMPLETION).status_code == 200
    # The agent reaches the sub-agents the caller may use there.
    assert STREAMED == [frozenset({_AIA_KEY})]
    # And the module workflows its tools may run there (this engine has none).
    assert PROCESSES == [frozenset()]


@pytest.mark.parametrize("user", ["viewer", "member", "admin", "owner"])
def test_no_role_uses_an_agent_without_a_policy(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, user: str
) -> None:
    client = _client(monkeypatch, user)

    assert client.get("/v1/models").json()["data"] == []
    assert client.post("/v1/chat/completions", json=_COMPLETION).status_code == 403


def test_a_member_granted_one_agent_lists_and_uses_that_one(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.allow_scope("member", _AIA, WS1)
    client = _client(monkeypatch, "member")

    assert [m["id"] for m in client.get("/v1/models").json()["data"]] == ["aia"]
    assert client.post("/v1/chat/completions", json=_COMPLETION).status_code == 200
    support = {**_COMPLETION, "model": "support"}
    monkeypatch.setattr(shim, "_agent_scope_of", lambda model: ("naas_abi.agents.S/S", _SUPPORT))
    assert client.post("/v1/chat/completions", json=support).status_code == 403


def test_an_unknown_model_is_not_found(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)

    assert (
        client.post("/v1/chat/completions", json={**_COMPLETION, "model": "x"}).status_code == 404
    )


def test_a_user_with_no_workspace_may_not_use_the_gateway(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(monkeypatch, "stranger")

    assert client.get("/v1/models").status_code == 403
    assert client.post("/v1/chat/completions", json=_COMPLETION).status_code == 403
    assert (
        client.post("/v1/chat/completions", json={**_COMPLETION, "stream": True}).status_code == 403
    )


def test_a_workspace_named_by_the_client_is_the_one_that_decides(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.workspace("org-1", "ws-2")
    team.allow_scope("member", _AIA, WS1)
    client = _client(monkeypatch, "member")

    assert (
        client.post("/v1/chat/completions?workspace_id=ws-1", json=_COMPLETION).status_code == 200
    )
    assert (
        client.post("/v1/chat/completions?workspace_id=ws-2", json=_COMPLETION).status_code == 403
    )
    assert client.get("/v1/models?workspace_id=ws-2").status_code == 403


def test_the_gateway_needs_the_chat_feature(monkeypatch: pytest.MonkeyPatch) -> None:
    flags = FeatureFlagsConfig(
        enabled_features=["files"], role_baseline={"owner": ["files"], "member": ["files"]}
    )
    nexus = NexusIam(flags)
    nexus.grant("member", "member", nexus.workspace("org-1", "ws-1"))

    with nexus.installed():
        client = _client(monkeypatch, "member")

        assert client.get("/v1/models").status_code == 403
        assert client.post("/v1/chat/completions", json=_COMPLETION).status_code == 403


def test_a_turn_runs_on_the_models_of_the_workspace_it_is_decided_in(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent's turn is handed the models of the workspace the gateway decided it
    in (``iam/workspace_models``), streamed or not."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import workspace_models
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import WorkspaceModels

    only_qwen = WorkspaceModels(frozenset({"qwen-3.8"}), "qwen-3.8")
    seen: list = []

    async def models_of(workspace_id):
        seen.append(workspace_id)
        return only_qwen

    _grant_every_agent(team)
    client = _client(monkeypatch)
    monkeypatch.setattr(workspace_models, "models_in_workspace", models_of)
    for stream in (False, True):
        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "aia",
                "stream": stream,
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert resp.status_code == 200, resp.text
    assert MODELS == [only_qwen, only_qwen]
    # Its container goes with it: the engine keeps a backup model to the same offer.
    assert CONTAINERS[0] is not None and CONTAINERS == [CONTAINERS[0]] * 2
    assert seen and all(seen)


# --- Agents published by remote modules (jupyter-naas/abi#2039) ---

_RESEARCHER = RemoteAgent("acme.research", "Researcher", "Answers research questions.")
_WRITER = RemoteAgent("acme.writing", "Writer")
_RESEARCHER_SCOPE = ModuleScope("agent", "acme.research", "Researcher")


class _RecordingDirectory(InMemoryRemoteAgentDirectory):
    """The in-memory directory, keeping each run's prompt and placement."""

    def __init__(self, agents: dict) -> None:
        super().__init__(agents)
        self.runs: list[dict] = []

    async def stream(self, key, prompt, *, thread_id, invocation_id=None, workspace_id=None):
        self.runs.append(
            {"key": key, "prompt": prompt, "thread_id": thread_id, "workspace_id": workspace_id}
        )
        async for event in super().stream(
            key, prompt, thread_id=thread_id, invocation_id=invocation_id, workspace_id=workspace_id
        ):
            yield event


class _FailingDirectory(InMemoryRemoteAgentDirectory):
    async def stream(self, key, prompt, *, thread_id, invocation_id=None, workspace_id=None):
        raise RemoteAgentUnavailable(key, "NATS 503 on agent.invoke.v1 replica 7")
        yield {}  # pragma: no cover - makes this an async generator


async def _research(prompt: str, thread_id: str) -> str:
    return "Found 3 papers"


async def _write(prompt: str, thread_id: str) -> str:
    return "Drafted"


def _remote_client(
    monkeypatch: pytest.MonkeyPatch, user: str = "member", directory=None
) -> tuple[TestClient, InMemoryRemoteAgentDirectory]:
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote import factory

    client = _client(monkeypatch, user)
    directory = directory or _RecordingDirectory({_RESEARCHER: _research, _WRITER: _write})

    async def published() -> dict:
        return {agent.key: agent for agent in await directory.list_agents()}

    monkeypatch.setattr(shim, "_remote_agents", published)
    monkeypatch.setattr(factory, "get_remote_agent_directory", lambda: directory)
    return client, directory


def _streamed_text(body: str) -> str:
    contents: list[str] = []
    for line in body.splitlines():
        if line.startswith("data: ") and "[DONE]" not in line:
            payload = json.loads(line[len("data: ") :])
            assert payload["object"] == "chat.completion.chunk"
            delta = payload["choices"][0]["delta"]
            if "content" in delta:
                contents.append(delta["content"])
    return shim._CHAT_MARKER_RE.sub("", "".join(contents)).strip()


def test_models_lists_the_remote_agents_the_caller_may_use(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.allow_scope("member", _RESEARCHER_SCOPE, WS1)
    client, _ = _remote_client(monkeypatch)

    assert [m["id"] for m in client.get("/v1/models").json()["data"]] == [
        "acme.research/Researcher"
    ]


@pytest.mark.parametrize("model", ["acme.research/Researcher", "Researcher"])
def test_a_remote_agent_answers_a_completion_by_its_key_or_its_name(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    team.allow_scope("member", _RESEARCHER_SCOPE, WS1)
    client, directory = _remote_client(monkeypatch)

    resp = client.post(
        "/v1/chat/completions",
        json={"model": model, "messages": [{"role": "user", "content": "papers on BFO?"}]},
    )

    assert resp.status_code == 200, resp.text
    content = resp.json()["choices"][0]["message"]["content"]
    assert shim._CHAT_MARKER_RE.sub("", content).strip() == "Found 3 papers"
    [run] = directory.runs
    assert run["key"] == "acme.research/Researcher"
    # Placed in the workspace the turn is decided in, on the conversation's thread.
    assert run["workspace_id"] == "ws-1"
    assert run["thread_id"].startswith("openai-")
    # The caller's profile reaches the remote agent on its first turn, as in Nexus.
    assert "User One" in run["prompt"] and run["prompt"].endswith("papers on BFO?")


def test_a_remote_agent_streams_openai_chunks_and_keeps_its_thread(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.allow_scope("member", _RESEARCHER_SCOPE, WS1)
    client, directory = _remote_client(monkeypatch)
    first = {"model": "Researcher", "stream": True, "messages": [{"role": "user", "content": "hi"}]}

    resp = client.post("/v1/chat/completions?workspace_id=ws-1", json=first)

    assert resp.status_code == 200, resp.text
    assert "data: [DONE]" in resp.text
    assert _streamed_text(resp.text) == "Found 3 papers"
    reply = "".join(
        json.loads(line[len("data: ") :])["choices"][0]["delta"].get("content", "")
        for line in resp.text.splitlines()
        if line.startswith("data: ") and "[DONE]" not in line
    )
    follow_up = {
        **first,
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": reply},
            {"role": "user", "content": "more"},
        ],
    }
    assert client.post("/v1/chat/completions", json=follow_up).status_code == 200
    assert directory.runs[0]["thread_id"] == directory.runs[1]["thread_id"]
    assert directory.runs[1]["prompt"] == "more"


def test_a_remote_agent_the_caller_may_not_use_is_refused(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.allow_scope("member", _RESEARCHER_SCOPE, WS1)
    client, directory = _remote_client(monkeypatch)

    writer = {"model": "acme.writing/Writer", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=writer).status_code == 403
    assert client.post("/v1/chat/completions", json={**writer, "stream": True}).status_code == 403
    assert directory.runs == []


def test_no_role_uses_a_remote_agent_without_a_policy(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, directory = _remote_client(monkeypatch, "owner")

    assert client.get("/v1/models").json()["data"] == []
    researcher = {"model": "Researcher", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=researcher).status_code == 403
    assert directory.runs == []


def test_a_bare_name_two_remote_agents_share_is_not_found(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    twin = RemoteAgent("acme.other", "Researcher")
    team.allow("member", ["module:UseAgent"], ["${scope}/module:agent/acme.research/*"], WS1)
    client, _ = _remote_client(
        monkeypatch,
        directory=_RecordingDirectory({_RESEARCHER: _research, twin: _research}),
    )

    bare = {"model": "Researcher", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=bare).status_code == 404
    keyed = {**bare, "model": "acme.research/Researcher"}
    assert client.post("/v1/chat/completions", json=keyed).status_code == 200


@pytest.mark.parametrize("stream", [False, True])
def test_a_failed_remote_run_ends_with_a_generic_message(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    team.allow_scope("member", _RESEARCHER_SCOPE, WS1)
    client, _ = _remote_client(monkeypatch, directory=_FailingDirectory({_RESEARCHER: _research}))

    resp = client.post(
        "/v1/chat/completions",
        json={
            "model": "Researcher",
            "stream": stream,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )

    assert resp.status_code == 200, resp.text
    text = (
        _streamed_text(resp.text)
        if stream
        else shim._CHAT_MARKER_RE.sub("", resp.json()["choices"][0]["message"]["content"]).strip()
    )
    assert text == shim.REMOTE_AGENT_FAILED.strip()
    assert "NATS" not in resp.text and "replica" not in resp.text


def test_an_engine_agent_wins_over_a_remote_agent_of_the_same_name(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    _grant_every_agent(team, "member")
    team.allow("member", ["module:UseAgent"], ["${scope}/module:agent/acme.research/*"], WS1)
    same_name = RemoteAgent("acme.research", "aia")
    client, directory = _remote_client(
        monkeypatch, directory=_RecordingDirectory({same_name: _research})
    )

    resp = client.post("/v1/chat/completions", json=_COMPLETION)

    assert resp.status_code == 200, resp.text
    assert directory.runs == []
    assert STREAMED == [frozenset({_AIA_KEY})]


# -- the turns kept as Nexus conversations (#2047) ---------------------------------------


def test_each_turn_is_recorded_as_the_callers_conversation(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer, without its marker, in the workspace the turn is decided in, under
    the chat id the marker carries; the response is the same. (Kept for an External
    viewer only: ``kept_for`` answers yes here.)"""
    _grant_every_agent(team)
    client = _client(monkeypatch)
    monkeypatch.setattr(shim.conversations, "kept_for", _always_kept)
    first = client.post(
        "/v1/chat/completions?workspace_id=ws-1",
        json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert first.status_code == 200, first.text
    reply = first.json()["choices"][0]["message"]["content"]
    chat_id = shim._CHAT_MARKER_RE.search(reply).group(1)
    [turn] = RECORDED
    assert turn["workspace_id"] == "ws-1" and turn["chat_id"] == chat_id
    assert (turn["agent"], turn["prompt"], turn["answer"]) == ("aia", "hi", "Hello world")
    assert turn["user"].id == "admin"

    streamed = client.post(
        "/v1/chat/completions?workspace_id=ws-1",
        json={
            "model": "aia",
            "stream": True,
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": reply},
                {"role": "user", "content": "again"},
            ],
        },
    )
    assert streamed.status_code == 200 and "data: [DONE]" in streamed.text
    second = RECORDED[1]
    assert (second["chat_id"], second["prompt"], second["answer"]) == (
        chat_id,
        "again",
        "Hello world",
    )


async def _always_kept(_user: object) -> bool:
    return True


def test_only_an_external_viewers_turns_are_recorded(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gateway's other callers (Continue on a coding station, an app) keep their
    turns out of Nexus's chats: only a portal's people (External viewers) have theirs
    recorded (``conversations.RECORDED_LEVELS``)."""
    _grant_every_agent(team)
    client = _client(monkeypatch)
    for stream in (False, True):
        resp = client.post(
            "/v1/chat/completions?workspace_id=ws-1",
            json={
                "model": "aia",
                "stream": stream,
                "messages": [{"role": "user", "content": "def f(): pass"}],
            },
        )
        assert resp.status_code == 200, resp.text
    assert RECORDED == []


def test_a_slow_record_does_not_hold_the_stream(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record is awaited before ``[DONE]`` at most ``RECORD_SECONDS``: a slow write
    goes on without holding the stream."""
    import asyncio

    _grant_every_agent(team)
    client = _client(monkeypatch)
    monkeypatch.setattr(shim.conversations, "kept_for", _always_kept)
    monkeypatch.setattr(shim.conversations, "RECORD_SECONDS", 0.05)

    async def slow(**turn: object) -> bool:
        await asyncio.sleep(5)
        return True

    monkeypatch.setattr(shim.conversations, "record_turn", slow)
    started = time.monotonic()
    resp = client.post(
        "/v1/chat/completions?workspace_id=ws-1",
        json={"model": "aia", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 200 and "data: [DONE]" in resp.text
    assert time.monotonic() - started < 3


def test_a_failed_record_leaves_the_answer_as_it_was(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    _grant_every_agent(team)
    client = _client(monkeypatch)
    monkeypatch.setattr(shim.conversations, "kept_for", _always_kept)
    from naas_abi.apps.nexus.apps.api.app.services.openai_gateway import conversations

    monkeypatch.setattr(shim.conversations, "record_turn", conversations.record_turn)

    def broken():
        raise RuntimeError("no database")

    before = conversations.configure(broken)  # type: ignore[arg-type]
    try:
        resp = client.post(
            "/v1/chat/completions?workspace_id=ws-1",
            json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
        )
    finally:
        conversations.configure(before)
    assert resp.status_code == 200, resp.text
    content = resp.json()["choices"][0]["message"]["content"]
    assert shim._CHAT_MARKER_RE.sub("", content).strip() == "Hello world"


def test_an_external_viewer_chats_with_their_portal_agent_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A client's External viewer, in a portal of ws-1 whose agent is Aia: Aia answers
    them in ws-1; Support, which ws-1 offers too, is refused."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
    from naas_abi.apps.nexus.apps.api.app.services.iam.portals import PORTALS
    from naas_abi.apps.nexus.apps.api.app.services.iam.testing import widen_org
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
    from naas_abi_core.engine.call_context import as_service_account

    offer = Offer.of(
        agents=[("naas_abi", "Aia"), ("naas_abi", "Support")],
        features=["chat", "files", "apps"],
        models=["*"],
    )
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        org = nexus.grouped_org("org-1", "Acme")
        with as_service_account("api"):
            widen_org(nexus.iam, org, offer)
        record = nexus.grouped_workspace("org-1", "ws-1", "Alpha", offer=offer)
        for person in ("client", "wadmin"):
            nexus.user(person)

        class _By:
            id = "wadmin"
            name = "Wadmin"

        async def setup() -> None:
            await MEMBERSHIPS.grant("wadmin", "admin", WS1)
            portal = await PORTALS.create("ws-1", name="Client", agent="naas_abi/Aia")
            await PORTALS.add("ws-1", portal.group_id, "client", by=_By())

        asyncio.run(setup())
        client = _client(monkeypatch, "client")
        monkeypatch.setattr(
            shim,
            "_agent_scope_of",
            lambda model: {"aia": (_AIA_KEY, _AIA), "support": ("support", _SUPPORT)}.get(model),
        )
        ok = client.post(
            "/v1/chat/completions?workspace_id=ws-1",
            json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert ok.status_code == 200, ok.text
        refused = client.post(
            "/v1/chat/completions?workspace_id=ws-1",
            json={"model": "support", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert refused.status_code == 403, refused.text
        # The portal's agent leaves W's offer: its people no longer chat with it.
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import with_offer

        with as_service_account("api"):
            policy = nexus.iam.get_policy(record.access_policy_id)
            nexus.iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=with_offer(
                    policy.document,
                    Offer.of(
                        agents=[("naas_abi", "Support")],
                        features=["chat", "files", "apps"],
                        models=["*"],
                    ),
                ),
            )
        nexus.authz.forget_offers()
        for named in ("?workspace_id=ws-1", ""):
            gone = client.post(
                f"/v1/chat/completions{named}",
                json={"model": "aia", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert gone.status_code == 403, gone.text
    assert [t["workspace_id"] for t in RECORDED] == ["ws-1"]


# -- a chat's thread is its caller's (#2046 review) ----------------------------------------


def test_a_chat_id_sent_back_by_someone_else_resumes_none_of_their_thread(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The marker's chat id comes back from the client: another caller presenting it
    (a portal holding several people's replies) gets a thread of their own, never the
    first caller's memory."""
    _grant_every_agent(team, "admin")
    _grant_every_agent(team, "owner")
    threads: list[str] = []

    async def stream(model, messages, thread_id, *args, **kwargs):
        threads.append(thread_id)
        yield "Hello"

    def turn(user: str, history: list[dict]) -> str:
        client = _client(monkeypatch, user)
        monkeypatch.setattr(shim, "_stream_agent_text", stream)
        resp = client.post("/v1/chat/completions", json={"model": "aia", "messages": history})
        assert resp.status_code == 200, resp.text
        return resp.json()["choices"][0]["message"]["content"]

    reply = turn("admin", [{"role": "user", "content": "hi"}])
    follow_up = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": reply},
        {"role": "user", "content": "more"},
    ]
    turn("admin", follow_up)
    turn("owner", follow_up)
    first, again, other = threads
    assert first == again  # the caller's conversation keeps its memory
    assert other != first  # someone else's thread is not resumed
    chat_id = shim._CHAT_MARKER_RE.search(reply).group(1)
    assert all(t.startswith(f"openai-{chat_id}-") for t in threads)
