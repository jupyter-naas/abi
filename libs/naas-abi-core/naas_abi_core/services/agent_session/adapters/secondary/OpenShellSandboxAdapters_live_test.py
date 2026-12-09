"""Agent sessions in real OpenShell sandboxes: Claude Code and OpenCode.

Skipped unless ``AGENT_SANDBOX_LIVE_TEST=1``. It needs an OpenShell gateway
with the Docker driver on this host and ABI's agent image (pinned by digest).
Settings, by environment variable:

- ``OPENSHELL_LIVE_GATEWAY``: ``host:port`` of the gateway;
- ``OPENSHELL_LIVE_TLS_DIR``: its client bundle (``ca.crt``,
  ``client/tls.crt``, ``client/tls.key``);
- ``OPENSHELL_LIVE_IMAGE``: ``<name>@sha256:<digest>``;
- ``OPENSHELL_LIVE_DOTENV`` and ``OPENSHELL_LIVE_MODEL_KEY``: a dotenv file and
  the name of an Anthropic API key in it (granted to each sandbox);
- ``OPENSHELL_LIVE_CLAUDE_TOKEN_ENV`` and ``OPENSHELL_LIVE_CLAUDE_TOKEN_PROFILE``
  (optional): the name of an environment variable that holds a Claude
  subscription token, and the gateway's provider profile for it (credential
  ``CLAUDE_CODE_OAUTH_TOKEN``, a bearer token for api.anthropic.com); Claude
  Code then runs with the token, not the API key;
- ``AGENT_SANDBOX_LIVE_MODEL``: the model's id (default ``claude-haiku-4-5``);
- ``AGENT_SANDBOX_LIVE_PREFIX``: the sandboxes' name prefix (default ``live-``);
- ``AGENT_SANDBOX_LIVE_MCP_PORT``: the port of the test MCP server (default
  18461), which the sandboxes reach as ``host.openshell.internal``.

What it checks:

- each agent answers one prompt in a sandbox of its own session;
- Claude Code calls ``list_agents`` of a test MCP server over the sandbox's
  proxy: the server gets the real key, the agent holds only the placeholder;
- ``env`` in each sandbox shows placeholders only, for the model key and the
  MCP key;
- each agent is taken over: its TUI on a PTY in the same sandbox, one turn
  there, a resize, a give-back; the TUI's turn is imported (``source:
  terminal``) and the agent answers again on the same session;
- a close deletes each sandbox.

It prints what it checked, never a value.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import socket
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Self, cast

import pytest

LIVE = os.environ.get("AGENT_SANDBOX_LIVE_TEST") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="AGENT_SANDBOX_LIVE_TEST is not 1")

TLS_KEYS = {
    "OPENSHELL_CA_CERT": "ca.crt",
    "OPENSHELL_CLIENT_CERT": "client/tls.crt",
    "OPENSHELL_CLIENT_KEY": "client/tls.key",
}
AGENT_NAMES = ["live-agent-alpha", "live-agent-beta"]
TURN_SECONDS = 300


def _live_keys() -> type:
    from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (
        McpSessionKeyInMemoryAdapter,
    )

    class LiveKeys(McpSessionKeyInMemoryAdapter):
        """Session keys in memory, each with the test's one value (the test
        MCP server takes only it)."""

        def __init__(self, value: str) -> None:
            super().__init__()
            self._value = value

        def mint(self, session: Any, **kwargs: Any) -> Any:
            return replace(super().mint(session, **kwargs), value=self._value)

    return LiveKeys


def _say(what: str) -> None:
    print(f"[live] {what}", flush=True)


class _McpServer:
    """A test MCP server with one tool, ``list_agents``. Each request must
    carry ``Authorization: Bearer <key>``; it records what it got, as labels
    (``key``, ``placeholder``, ``other``, ``none``), never a value."""

    def __init__(self, port: int, key: str) -> None:
        import uvicorn
        from mcp.server.fastmcp import FastMCP
        from mcp.server.transport_security import TransportSecuritySettings

        self.key = key
        self.seen: list[str] = []
        self.calls = 0
        mcp = FastMCP(
            "abi-live",
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=False
            ),
        )

        @mcp.tool()
        def list_agents() -> list[str]:
            """The agents of this ABI platform."""
            self.calls += 1
            return AGENT_NAMES

        app = mcp.streamable_http_app()

        async def checked(scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] == "http":
                headers = dict(scope.get("headers") or [])
                got = headers.get(b"authorization", b"").decode()
                label = (
                    "key"
                    if got == f"Bearer {self.key}"
                    else "placeholder"
                    if "openshell:resolve" in got
                    else "none"
                    if not got
                    else "other"
                )
                self.seen.append(label)
                if label != "key":
                    await send(
                        {"type": "http.response.start", "status": 401, "headers": []}
                    )
                    await send({"type": "http.response.body", "body": b"no"})
                    return
            await app(scope, receive, send)

        config = uvicorn.Config(
            checked, host="127.0.0.1", port=port, log_level="warning", lifespan="on"
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> Self:
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            assert time.monotonic() < deadline, "the test MCP server did not start"
            time.sleep(0.05)
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def _free(port: int) -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))
    return port


class _Services:
    """What ``set_services`` hands the agent session's adapters."""

    def __init__(self, coding_environment: Any) -> None:
        self.coding_environment = coding_environment

    def coding_environment_available(self) -> bool:
        return True

    def __getattr__(self, name: str) -> Any:
        if name.endswith("_available"):
            return lambda: False
        raise AttributeError(name)


def _wait_turn(service: Any, session_id: str, turn_id: str) -> Any:
    """Wait for the turn's end; allow each permission it asks."""
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        Answer,
        EventKind,
    )

    answered: set[str] = set()
    deadline = time.monotonic() + TURN_SECONDS
    while time.monotonic() < deadline:
        events = service.store.read_events(session_id, limit=1000)
        # A request of an earlier turn is answered already.
        answered |= {
            e.data.get("request_id")
            for e in events
            if e.kind == EventKind.PERMISSION_ANSWER
        }
        for event in events:
            if (
                event.kind == EventKind.TURN_END
                and event.data.get("turn_id") == turn_id
            ):
                return event
            if event.kind == EventKind.PERMISSION:
                request_id = event.data["request_id"]
                if request_id in answered:
                    continue
                allow = [
                    o["id"]
                    for o in event.data["options"]
                    if str(o.get("kind", "")).startswith("allow")
                ]
                _say(
                    f"permission asked: {event.data.get('title', '')[:60]}; allowed once"
                )
                service.answer(session_id, request_id, Answer(option_id=allow[0]))
                answered.add(request_id)
        time.sleep(0.5)
    raise AssertionError(f"turn {turn_id} did not end in {TURN_SECONDS} s")


def _text(service: Any, session_id: str) -> str:
    from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind

    return "".join(
        e.data.get("text", "")
        for e in service.store.read_events(session_id, limit=1000)
        if e.kind == EventKind.TEXT and e.data.get("role", "agent") == "agent"
    )


def _errors(service: Any, session_id: str) -> str:
    """The session's error events: code, message and the agent's stderr tail."""
    from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind

    return "; ".join(
        f"{e.data.get('code')}: {str(e.data.get('message'))[:400]} "
        f"(stderr: {str(e.data.get('stderr', ''))[-400:]})"
        for e in service.store.read_events(session_id, limit=1000)
        if e.kind == EventKind.ERROR
    )


async def _env_of(ce: Any, environment_id: str) -> str:
    process = await ce.open_process(workspace_id=environment_id, argv=["env"])
    out = b""
    while (item := await process.read()) is not None:
        if item.stream == "stdout":
            out += item.data
    return out.decode(errors="replace")


def _quiet(
    tab: Any, *, quiet: float, limit: float, first: bytes | None = None
) -> bytes:
    """The TUI's output until it is quiet for ``quiet`` s (at most ``limit``);
    with ``first``, not before ``first`` is in it (case ignored)."""
    seen = bytearray()
    deadline = time.monotonic() + limit
    last = time.monotonic()
    while time.monotonic() < deadline and (
        time.monotonic() - last < quiet
        or (first is not None and first.lower() not in seen.lower())
    ):
        message = tab.receive(timeout=0.5)
        if isinstance(message, bytes):
            seen.extend(message)
            last = time.monotonic()
    return bytes(seen)


def _take_over_and_give_back(
    service: Any, session_id: str, as_alice: Any, *, ready: bytes
) -> None:
    """The owner takes the agent over in its TUI (a PTY in the same sandbox,
    on the same ACP session), makes one turn there, resizes it, gives it back;
    the TUI's turn is imported (``source: terminal``) and the agent goes on."""
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        EventKind,
        TerminalStatus,
    )

    started = time.monotonic()
    with use_call_context(as_alice):
        taken = service.take_over(session_id)
    took = time.monotonic() - started
    assert taken.state.value == "taken_over", _errors(service, session_id)
    assert taken.import_mark is not None
    _say(f"take_over: {took:.1f} s; import mark: {taken.import_mark.count} updates")
    with use_call_context(as_alice):
        tab = service.attach_terminal(session_id, cols=100, rows=30)
    try:
        status = tab.receive(timeout=10)
        assert isinstance(status, TerminalStatus) and status.writer
        # The TUI is ready when it shows the history (``ready``: a word of it).
        drawn = _quiet(tab, quiet=3, limit=120, first=ready)
        assert ready.lower() in drawn.lower(), "the TUI did not show the history"
        # The words of the answer are not in the prompt as one word.
        tab.send(b"Reply with TUI and PONG as one word, nothing else")
        time.sleep(0.5)
        tab.send(b"\r")
        _quiet(tab, quiet=10, limit=TURN_SECONDS)
        tab.resize(132, 43)
        redrawn = _quiet(tab, quiet=3, limit=30)
        _say(f"TUI: {len(drawn)} bytes drawn; {len(redrawn)} bytes after a resize")
        assert redrawn, "the TUI did not draw again after a resize"
        started = time.monotonic()
        with use_call_context(as_alice):
            back = service.give_back(session_id)
        gave = time.monotonic() - started
    finally:
        tab.close()
    assert back.lease is None, back
    deadline = time.monotonic() + TURN_SECONDS
    while service.store.get_session(session_id).state.value != "idle":
        assert time.monotonic() < deadline, _errors(service, session_id)
        time.sleep(1)
    events = service.store.read_events(session_id, limit=1000)
    give_back = [e for e in events if e.kind == EventKind.GIVE_BACK][-1]
    imported = [e for e in events if e.data.get("source") == "terminal"]
    said = "".join(
        e.data.get("text", "")
        for e in imported
        if e.kind == EventKind.TEXT and e.data.get("role") == "agent"
    )
    _say(
        f"give_back: {gave:.1f} s, then {back.state.value}; {give_back.data}; "
        f"imported kinds {[e.kind.value for e in imported]}; said {said[-40:]!r}"
    )
    assert give_back.data["import"] == "done"
    assert give_back.data["count"] == len(imported) >= 2
    assert "TUIPONG" in said.upper().replace(" ", "")
    # The agent goes on, on the same ACP session.
    with use_call_context(as_alice):
        turn = service.prompt(session_id, "Reply with the single word: again")
    _wait_turn(service, session_id, turn)
    assert "again" in _text(service, session_id).lower()
    _say("after the give-back the agent answered on the same session")


def test_live_claude_code_and_opencode_in_sandboxes() -> None:
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
        OPENCODE,
        AgentProgramConfiguration,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
        LivePublisherInMemoryAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
        MCP_KEY_ENV,
        AgentTransportOpenShellAdapter,
        CredentialDeliveryOpenShellAdapter,
        SessionSandboxesOpenShellAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
        SessionStoreInMemoryAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
        OfferCheckStaticAdapter,
        WaitNotifierRecordingAdapter,
    )
    from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
    from naas_abi_core.services.agent_session.AgentSessionService import (
        AgentSessionService,
    )
    from naas_abi_core.services.agent_session.ProfilePorts import ProfileSpec
    from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
        CodingEnvironmentService,
    )
    from naas_abi_core.services.iam.names import anywhere
    from naas_abi_core.services.iam.tests.authorization_contract import (
        contract_iam,
        wire,
    )
    from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
    from naas_abi_core.services.secret.adaptors.secondary.dotenv_secret_secondaryadaptor import (
        DotenvSecretSecondaryAdaptor,
    )
    from naas_abi_core.services.secret.Secret import Secret
    from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

    env = os.environ
    model_key = env["OPENSHELL_LIVE_MODEL_KEY"]
    model = env.get("AGENT_SANDBOX_LIVE_MODEL", "claude-haiku-4-5")
    prefix = env.get("AGENT_SANDBOX_LIVE_PREFIX", "live-")
    port = _free(int(env.get("AGENT_SANDBOX_LIVE_MCP_PORT", "18461")))
    tls_dir = Path(env["OPENSHELL_LIVE_TLS_DIR"])
    image = env["OPENSHELL_LIVE_IMAGE"]

    # -- services, as an engine wires them ----------------------------------------
    iam = contract_iam()
    h = IAMHarness(iam)
    tls = MemorySecrets()
    for key, path in TLS_KEYS.items():
        tls.values[key] = (tls_dir / path).read_text()
    dotenv = DotenvSecretSecondaryAdaptor(
        path=env["OPENSHELL_LIVE_DOTENV"], read_only=True
    )
    model_value = str(dotenv.get(model_key) or "")
    # Checks that touch a value assert a bool with a fixed message: a failure
    # never shows the value.
    found = bool(model_value)
    assert found, f"{model_key} is not in the dotenv file"
    # A Claude subscription token, from an environment variable: held in
    # memory only, under that variable's name.
    token_env = env.get("OPENSHELL_LIVE_CLAUDE_TOKEN_ENV", "")
    token_value = env.get(token_env, "") if token_env else ""
    if token_env:
        found = bool(token_value)
        assert found, f"{token_env} is not set"
        tls.values[token_env] = token_value
    claude_credential = "CLAUDE_CODE_OAUTH_TOKEN" if token_env else "ANTHROPIC_API_KEY"
    credential_env = {"claude-code": claude_credential, "opencode": "ANTHROPIC_API_KEY"}
    secret = wire(Secret([tls, dotenv]), iam)
    adapter = OpenShellAdapter(
        gateway=env["OPENSHELL_LIVE_GATEWAY"],
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        server_name="127.0.0.1",
        templates=[{"id": "agents", "image": image}],
    )
    ce = wire(CodingEnvironmentService(adapter), iam, secret=secret)

    def program(example: dict[str, Any], own_model: str) -> Any:
        return AgentProgramConfiguration(
            **{**example, "image": image, "models": {"live-model": own_model}}
        ).program()

    claude = dict(CLAUDE_CODE)
    if token_env:
        claude["secrets"] = [
            {
                "name": "model_key",
                "env": "CLAUDE_CODE_OAUTH_TOKEN",
                "provider": env["OPENSHELL_LIVE_CLAUDE_TOKEN_PROFILE"],
            }
        ]
    catalog = ProfileCatalog(
        programs=[
            program(claude, model),
            program(OPENCODE, f"anthropic/{model}"),
        ],
        builtins=[
            (
                pid,
                ProfileSpec(
                    name=pid,
                    program=pid,
                    model="live-model",
                    secrets={
                        "model_key": token_env
                        if pid == "claude-code" and token_env
                        else model_key
                    },
                    tools=("list_agents",),
                ),
            )
            for pid in ("claude-code", "opencode")
        ],
    )
    mcp_value = "live-mcp-key-" + secrets.token_hex(16)  # made here, never printed
    mcp_url = f"http://host.openshell.internal:{port}/mcp"
    sandboxes = SessionSandboxesOpenShellAdapter(template="agents", name_prefix=prefix)
    service = AgentSessionService(
        store=SessionStoreInMemoryAdapter(),
        transport=AgentTransportOpenShellAdapter(),
        publisher=LivePublisherInMemoryAdapter(),
        waits=WaitNotifierRecordingAdapter(),
        profiles=catalog,
        settings=RunnerSettings(idle_check_seconds=0),
        offers=OfferCheckStaticAdapter(),
        credentials=CredentialDeliveryOpenShellAdapter(),
        sandboxes=sandboxes,
        mcp_url=mcp_url,
        mcp_keys=_live_keys()(mcp_value),
    )
    service.set_services(cast(Any, _Services(ce)))

    alice = h.user("alice-live")
    h.grant(
        alice.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
        statement(
            "Allow",
            ["secret:Use"],
            [f"abi:secret:secret/{name}" for name in (model_key, token_env) if name],
        ),
    )
    as_alice = h.context(actor="api", on_behalf_of=alice)
    as_engine_for_alice = h.context(actor="engine", on_behalf_of=alice)

    service.start_runner("live-engine")
    sessions: dict[str, Any] = {}
    environments: list[tuple[str, str]] = []
    try:
        with _McpServer(port, mcp_value) as mcp_server:
            for profile_id in ("claude-code", "opencode"):
                with use_call_context(as_alice):
                    session = service.start(workspace_id="ws-1", profile_id=profile_id)
                sessions[profile_id] = session
                deadline = time.monotonic() + TURN_SECONDS
                while service.store.get_session(session.id).state.value == "starting":
                    assert time.monotonic() < deadline, f"{profile_id} did not start"
                    time.sleep(1)
                stored = service.store.get_session(session.id)
                assert stored.state.value == "idle", _errors(service, session.id)
                assert stored.environment_id
                environments.append((profile_id, stored.environment_id))
                _say(
                    f"{profile_id}: session {session.id[:8]} idle in sandbox "
                    f"{stored.environment_id} ({stored.agent.name if stored.agent else '?'} "
                    f"{stored.agent.version if stored.agent else ''})"
                )

            # -- one prompt each ------------------------------------------------------
            with use_call_context(as_alice):
                turn = service.prompt(
                    sessions["opencode"].id,
                    "Reply with the single word: pong",
                )
            end = _wait_turn(service, sessions["opencode"].id, turn)
            reply = _text(service, sessions["opencode"].id)
            _say(
                f"opencode: turn ended {end.data.get('stop_reason')}; said {reply[-80:]!r}"
            )
            assert "pong" in reply.lower()

            _take_over_and_give_back(
                service, sessions["opencode"].id, as_alice, ready=b"pong"
            )

            with use_call_context(as_alice):
                turn = service.prompt(
                    sessions["claude-code"].id,
                    "Call the list_agents tool of the MCP server named abi, then "
                    "reply with the agent names it gives, one per line.",
                )
            end = _wait_turn(service, sessions["claude-code"].id, turn)
            reply = _text(service, sessions["claude-code"].id)
            _say(
                f"claude-code: turn ended {end.data.get('stop_reason')}; said "
                f"{reply[-120:]!r}"
            )
            _say(
                f"test MCP server: {mcp_server.calls} list_agents call(s); "
                f"Authorization seen as {sorted(set(mcp_server.seen))}"
            )
            assert mcp_server.calls >= 1
            assert set(mcp_server.seen) == {"key"}  # the proxy put the key in
            assert all(name in reply for name in AGENT_NAMES)

            _take_over_and_give_back(
                service,
                sessions["claude-code"].id,
                as_alice,
                ready=AGENT_NAMES[0].encode(),
            )

            # -- env in each sandbox: placeholders only ------------------------------
            values_kept = [v for v in (model_value, mcp_value, token_value) if v]
            for profile_id, environment_id in environments:
                with use_call_context(as_engine_for_alice):
                    shown = asyncio.run(_env_of(ce, environment_id))
                values = dict(
                    line.split("=", 1) for line in shown.splitlines() if "=" in line
                )
                credential = credential_env[profile_id]
                placeholders = all(
                    values.get(name, "").startswith("openshell:resolve:env:")
                    for name in (credential, MCP_KEY_ENV)
                )
                assert placeholders, "a credential variable is not a placeholder"
                leaked = any(value in shown for value in values_kept)
                assert not leaked, "a key value is in the sandbox's env"
                _say(
                    f"{environment_id}: env shows {credential} and {MCP_KEY_ENV} "
                    "as placeholders only; no key value"
                )
            texts = "".join(
                str(e.data)
                for s in sessions.values()
                for e in service.store.read_events(s.id, limit=1000)
            )
            leaked = any(value in texts for value in values_kept)
            assert not leaked, "a key value is in a session event"
            _say("no key value in any session event")
    finally:
        for session in sessions.values():
            with use_call_context(as_alice):
                try:
                    service.close(session.id)
                except Exception as exc:  # noqa: BLE001 - the others still close
                    _say(f"close of {session.id[:8]} failed: {type(exc).__name__}")
        service.stop_runner()
        with use_call_context(as_engine_for_alice):
            left = [e.id for e in ce.list_environments() if e.name.startswith(prefix)]
        _say(f"sandboxes left after the close: {left}")
        for environment_id in left:
            with use_call_context(as_engine_for_alice):
                ce.delete(workspace_id=environment_id)
    assert not left
