"""Tests for the host split in `abi dev`.

The browser is not necessarily on the machine running the services — on WSL it
is a Windows app talking to a Linux VM, where `127.0.0.1` in the address bar is
Windows' own loopback and reaches nothing. So browser-facing URLs speak
`localhost` (the name WSL forwarding publishes), while binds and probes stay on
the literal. These two must not drift back together.
"""

import importlib
import os
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import click
import pytest

# `naas_abi_cli.cli` re-exports the click Group as `dev`, which shadows the
# module of the same name — import the module explicitly.
dev = importlib.import_module("naas_abi_cli.cli.dev")
# The `stack` fixture replaces it; one test needs the real check.
_nats_server_binary = dev._nats_server_binary

if TYPE_CHECKING:
    # The importlib call above is opaque to mypy, so `dev.ServiceSpec` reads as
    # an undefined name. Pull the type in statically instead; this branch never
    # executes, so the runtime shadowing described above still does not bite.
    from naas_abi_cli.cli.dev import ServiceSpec


# The retired shared deployment key, spelled in two parts so that
# `git grep -i` for its name finds only the decision text (libs/naas-abi-cli/AGENTS.md).
RETIRED_KEY = "ABI_API" + "_KEY"
PORTS = {"oxigraph": 7878, "api": 9879, "nexus-web": 12000}

# Generated: the broker's system password in these tests.
SYSTEM_PASSWORD = f"nats-{secrets.token_urlsafe(16)}"


def _spec(name: str, port: int) -> "ServiceSpec":
    return dev._service_spec(name, port)


@pytest.fixture(autouse=True)
def _outside_the_repository(monkeypatch, tmp_path) -> None:
    """Run from an empty folder: `abi dev up` writes secrets into the project's
    .env, which must not be the repository's own."""
    monkeypatch.chdir(tmp_path)


# =============================================================================
# Browser-facing URLs
# =============================================================================


def test_service_url_uses_localhost() -> None:
    assert dev._service_url(12000) == "http://localhost:12000"


def test_service_url_never_emits_the_ipv4_literal() -> None:
    for port in PORTS.values():
        assert "127.0.0.1" not in dev._service_url(port)


def test_api_env_points_the_frontend_at_localhost(monkeypatch) -> None:
    """FRONTEND_URL builds magic links — it must match the origin the user is on."""
    captured: dict = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(env=env, cmd=cmd) or 1234,
    )

    dev._launch_api(_spec("api", PORTS["api"]), PORTS)

    env = captured["env"]
    assert env["FRONTEND_URL"] == f"http://localhost:{PORTS['nexus-web']}"
    assert env["PUBLIC_WEB_HOST"] == f"localhost:{PORTS['nexus-web']}"
    # Nexus's redirect URI at the identity providers is built from it, and the
    # built-in IdP's issuer lives on the same origin.
    assert env["API_URL"] == f"http://localhost:{PORTS['api']}"
    assert env["ABI_IDP_ISSUER"] == f"http://localhost:{PORTS['api']}/idp"


def test_api_allows_both_loopback_origins_for_cors(monkeypatch) -> None:
    """We hand out localhost, but a hand-typed 127.0.0.1 should still work."""
    captured: dict = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(env=env) or 1234,
    )

    dev._launch_api(_spec("api", PORTS["api"]), PORTS)

    origins = captured["env"]["ABI_CORS_EXTRA_ORIGINS"].split(",")
    nexus_port = PORTS["nexus-web"]
    assert f"http://localhost:{nexus_port}" in origins
    assert f"http://127.0.0.1:{nexus_port}" in origins


def test_api_preserves_preexisting_cors_origins(monkeypatch) -> None:
    captured: dict = {}
    monkeypatch.setenv("ABI_CORS_EXTRA_ORIGINS", "https://example.test")
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(env=env) or 1234,
    )

    dev._launch_api(_spec("api", PORTS["api"]), PORTS)

    assert "https://example.test" in captured["env"]["ABI_CORS_EXTRA_ORIGINS"].split(
        ","
    )


def test_the_api_child_gets_no_generated_shared_key(monkeypatch, tmp_path) -> None:
    """Each caller brings its own credential (#1354): `abi dev` makes no shared
    deployment key, for the API child or in .env."""
    captured: dict = {}
    monkeypatch.delenv(RETIRED_KEY, raising=False)
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(env=env) or 1234,
    )

    dev._launch_api(_spec("api", PORTS["api"]), PORTS)

    assert RETIRED_KEY not in captured["env"]
    env_file = tmp_path / ".env"
    assert not env_file.exists() or RETIRED_KEY not in env_file.read_text()
    for name in ("ensure_api_key", "_ensure_default_api_key_env"):
        assert not hasattr(dev, name)


def test_up_makes_no_admin_password_and_says_how_to_sign_in() -> None:
    assert not hasattr(dev, "_ensure_default_admin_env")
    lines = dev._sign_in_hint({"api": 9879, "nexus-web": 3042})
    text = "\n".join(lines)
    assert "http://localhost:3042" in text and "admin@example.com" in text
    assert "abi dev code" in text and "password" not in text.lower()
    # Without the web app the API's address is given instead.
    assert "http://localhost:9879" in "\n".join(dev._sign_in_hint({"api": 9879}))


def test_dev_code_prints_the_newest_code_of_the_admin(monkeypatch, tmp_path) -> None:
    from email.message import EmailMessage

    from click.testing import CliRunner

    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    mail = tmp_path / "storage" / "email"
    mail.mkdir(parents=True)
    for name, code in (("1000-a", "111111"), ("2000-b", "222222")):
        message = EmailMessage()
        message["To"] = "admin@example.com"
        message["Subject"] = "Your ABI sign-in code"
        message.set_content(f"Your ABI sign-in code is: {code}\n")
        (mail / f"{name}.eml").write_bytes(bytes(message))

    result = CliRunner().invoke(dev.dev, ["code"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[0] == "222222"
    refused = CliRunner().invoke(dev.dev, ["code", "--email", "nobody@example.com"])
    assert refused.exit_code != 0 and "No sign-in code" in refused.output


# =============================================================================
# Bind / probe targets stay on the literal
# =============================================================================


def test_oxigraph_binds_the_ipv4_literal(monkeypatch) -> None:
    """Server-to-server hop: no DNS, no ::1 ambiguity."""
    captured: dict = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(cmd=cmd) or 1234,
    )

    dev._launch_oxigraph(_spec("oxigraph", PORTS["oxigraph"]))

    cmd = captured["cmd"]
    assert f"127.0.0.1:{PORTS['oxigraph']}" in cmd


def test_dev_sparql_server_keeps_one_token_per_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.delenv(dev.OXIGRAPH_TOKEN_ENV, raising=False)
    spawned: dict[str, dict] = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: spawned.update({spec.name: env}) or 1234,
    )

    dev._launch_oxigraph(_spec("oxigraph", PORTS["oxigraph"]))
    first = spawned["oxigraph"][dev.OXIGRAPH_TOKEN_ENV]
    dev._launch_api(_spec("api", PORTS["api"]), PORTS)

    assert len(first) >= 32
    assert spawned["api"][dev.OXIGRAPH_TOKEN_ENV] == first
    token_file = dev._oxigraph_token_path()
    assert token_file.stat().st_mode & 0o777 == 0o600
    dev._launch_oxigraph(_spec("oxigraph", PORTS["oxigraph"]))
    assert spawned["oxigraph"][dev.OXIGRAPH_TOKEN_ENV] != first  # a new run


def test_dev_sparql_server_keeps_its_token_while_its_clients_run(
    monkeypatch, tmp_path
) -> None:
    import os

    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.delenv(dev.OXIGRAPH_TOKEN_ENV, raising=False)
    spawned: dict[str, dict] = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: spawned.update({spec.name: env}) or 1234,
    )
    dev._launch_oxigraph(_spec("oxigraph", PORTS["oxigraph"]))
    first = spawned["oxigraph"][dev.OXIGRAPH_TOKEN_ENV]
    # The api read it at its start and still runs: restarting the server alone
    # keeps it, so the api's calls go on being accepted.
    api_pid = dev._pid_path(_spec("api", PORTS["api"]))
    api_pid.parent.mkdir(parents=True, exist_ok=True)
    api_pid.write_text(str(os.getpid()))

    dev._launch_oxigraph(_spec("oxigraph", PORTS["oxigraph"]))
    assert spawned["oxigraph"][dev.OXIGRAPH_TOKEN_ENV] == first

    api_pid.unlink()  # nothing holds it any more: the next run gets its own
    dev._launch_oxigraph(_spec("oxigraph", PORTS["oxigraph"]))
    assert spawned["oxigraph"][dev.OXIGRAPH_TOKEN_ENV] != first


def test_oxigraph_url_is_not_browser_facing() -> None:
    assert dev._oxigraph_url(PORTS) == f"http://127.0.0.1:{PORTS['oxigraph']}"


def test_the_api_gets_the_idp_issuer(monkeypatch) -> None:
    """A config naming `{{ secret.ABI_IDP_ISSUER }}` hard-fails to render in a
    process that lacks it and has no TTY."""
    issuer = f"http://localhost:{PORTS['api']}/idp"

    assert _captured_env(monkeypatch)["ABI_IDP_ISSUER"] == issuer


# =============================================================================
# Boot visibility
#
# `Engine.load()` runs behind the api's lazy app factory and narrates itself
# only at DEBUG. At the library default (WARNING) a slow boot and a wedged one
# look identical from the log pane, so `abi dev up` raises the level itself.
# =============================================================================


def _captured_env(monkeypatch, **kwargs) -> dict:
    captured: dict = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(env=env) or 1234,
    )
    dev._launch_api(_spec("api", PORTS["api"]), PORTS, **kwargs)
    return captured["env"]


def test_the_api_defaults_to_debug(monkeypatch) -> None:
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    assert _captured_env(monkeypatch)["LOG_LEVEL"] == "DEBUG"


def test_the_dev_api_reloads_on_edits(monkeypatch) -> None:
    monkeypatch.delenv("ABI_API_RELOAD", raising=False)

    assert _captured_env(monkeypatch)["ABI_API_RELOAD"] == "true"


def test_an_exported_abi_api_reload_wins(monkeypatch) -> None:
    monkeypatch.setenv("ABI_API_RELOAD", "false")

    assert _captured_env(monkeypatch)["ABI_API_RELOAD"] == "false"


def test_explicit_log_level_wins(monkeypatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "ERROR")

    env = _captured_env(monkeypatch, log_level="info")
    assert env["LOG_LEVEL"] == "INFO"


def test_inherited_log_level_is_honoured(monkeypatch) -> None:
    """The new flag adds a knob; it must not take the existing one away."""
    monkeypatch.setenv("LOG_LEVEL", "warning")

    assert _captured_env(monkeypatch)["LOG_LEVEL"] == "WARNING"


def test_health_probe_targets_the_literal(monkeypatch) -> None:
    """`localhost` may resolve to ::1 and report a live IPv4 service as down."""
    seen: list[str] = []

    def fake_urlopen(url, timeout):
        seen.append(url)
        raise ConnectionError("probe stub")

    monkeypatch.setattr(dev.urllib.request, "urlopen", fake_urlopen)

    assert dev._http_ready(9879, path="/health") is False
    assert seen == ["http://127.0.0.1:9879/health"]


# =============================================================================
# Escape hatches for WSL setups where forwarding misbehaves
# =============================================================================


def _reloaded(monkeypatch, **env):
    """Re-import dev with `env` applied, since hosts are resolved at import."""
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return importlib.reload(dev)


def test_browser_host_is_overridable(monkeypatch) -> None:
    """WSL mirrored-mode users may need to point at the VM address directly."""
    reloaded = _reloaded(monkeypatch, ABI_DEV_BROWSER_HOST="172.24.80.1")
    try:
        assert reloaded._service_url(12000) == "http://172.24.80.1:12000"
    finally:
        monkeypatch.undo()
        importlib.reload(dev)


def test_bind_host_is_overridable(monkeypatch) -> None:
    # The literal is the subject of the assertion, not a bind: these tests
    # check that the override is honoured and that probes stay on loopback.
    reloaded = _reloaded(monkeypatch, ABI_DEV_BIND_HOST="0.0.0.0")  # nosec B104
    try:
        assert reloaded.BIND_HOST == "0.0.0.0"  # nosec B104
    finally:
        monkeypatch.undo()
        importlib.reload(dev)


def test_wildcard_bind_still_probes_loopback(monkeypatch) -> None:
    """0.0.0.0 is an accept-any address, not something you can dial."""
    reloaded = _reloaded(monkeypatch, ABI_DEV_BIND_HOST="0.0.0.0")  # nosec B104
    try:
        assert reloaded.PROBE_HOST == "127.0.0.1"
        assert reloaded._oxigraph_url(PORTS) == f"http://127.0.0.1:{PORTS['oxigraph']}"
    finally:
        monkeypatch.undo()
        importlib.reload(dev)


def test_custom_browser_host_is_allowed_by_cors(monkeypatch) -> None:
    """A custom host that isn't in the CORS list is a silent browser failure."""
    reloaded = _reloaded(monkeypatch, ABI_DEV_BROWSER_HOST="172.24.80.1")
    try:
        captured: dict = {}
        monkeypatch.setattr(
            reloaded,
            "_spawn",
            lambda spec, cmd, cwd, env: captured.update(env=env) or 1234,
        )
        reloaded._launch_api(reloaded._service_spec("api", PORTS["api"]), PORTS)

        origins = captured["env"]["ABI_CORS_EXTRA_ORIGINS"].split(",")
        nexus_port = PORTS["nexus-web"]
        assert f"http://172.24.80.1:{nexus_port}" in origins
        # The defaults must survive alongside the override.
        assert f"http://localhost:{nexus_port}" in origins
        assert f"http://127.0.0.1:{nexus_port}" in origins
    finally:
        monkeypatch.undo()
        importlib.reload(dev)


# =============================================================================
# nats — added by NATS mode, the default
#
# Unlike oxigraph (embedded via pyoxigraph), nats-server is a real external
# binary this shells out to. It is not in ALL_SERVICES: NATS mode adds it
# (_services_for), and `--without-nats` leaves it out.
# =============================================================================


def test_nats_is_added_by_the_mode_not_listed_by_default() -> None:
    assert "nats" not in dev.ALL_SERVICES
    assert "nats" in dev.OPTIONAL_SERVICES
    assert "nats" in dev.KNOWN_SERVICES


def test_validate_services_default_excludes_nats() -> None:
    assert "nats" not in dev._validate_services(())


def test_validate_services_accepts_nats_when_explicit() -> None:
    # NATS before the api: in NATS mode the engine connects to it while booting.
    assert dev._validate_services(("api", "nats")) == ["nats", "api"]


def test_nats_monitor_port_is_derived_from_the_client_port() -> None:
    assert dev._nats_monitor_port(13000) == 13000 + dev.NATS_MONITOR_PORT_OFFSET


def test_ready_probe_port_targets_the_monitor_port_for_nats() -> None:
    assert dev._ready_probe_port("nats", 13000) == dev._nats_monitor_port(13000)


def test_ready_probe_port_is_a_no_op_for_every_other_service() -> None:
    for name in dev.ALL_SERVICES:
        assert dev._ready_probe_port(name, 9999) == 9999


def test_nats_binds_the_ipv4_literal_and_both_ports(monkeypatch, tmp_path) -> None:
    """Server-to-server hop: no DNS, no ::1 ambiguity — same discipline as oxigraph."""
    captured: dict = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(cmd=cmd) or 1234,
    )
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/usr/local/bin/nats-server")
    monkeypatch.setattr(dev, "_nats_server_version", lambda binary: (2, 14, 7))
    # The launcher writes storage/nats/nats.conf and the passwords in .env.
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)

    client_port = 13380
    dev._launch_nats(_spec("nats", client_port))

    cmd = captured["cmd"]
    assert cmd[cmd.index("-a") + 1] == "127.0.0.1"
    assert cmd[cmd.index("-p") + 1] == str(client_port)
    assert cmd[cmd.index("-m") + 1] == str(dev._nats_monitor_port(client_port))
    assert "-js" in cmd


def test_nats_is_started_with_a_config_file_raising_max_payload_to_8mb(
    monkeypatch, tmp_path
) -> None:
    """nats-server's 1 MB default refuses any single RPC reply bigger than
    that (a 2 MB get_object, a whole-store triple_store.get). There is no CLI
    flag for it, only the config-file key, so the launcher must write one and
    pass it with -c. 8 MB is the ceiling NATS recommends; anything bigger
    should stream or hand back a storage reference, not grow this."""
    captured: dict = {}
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(cmd=cmd) or 1234,
    )
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/usr/local/bin/nats-server")
    monkeypatch.setattr(dev, "_nats_server_version", lambda binary: (2, 14, 7))
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)

    dev._launch_nats(_spec("nats", 13380))

    cmd = captured["cmd"]
    config_path = Path(cmd[cmd.index("-c") + 1])
    assert config_path == tmp_path / "storage" / "nats" / "nats.conf"
    assert f"max_payload: {dev.NATS_MAX_PAYLOAD}" in config_path.read_text()
    assert dev.NATS_MAX_PAYLOAD == "8MB"
    # Config + flags coexist: flags still carry ports/bind/JetStream.
    assert "-js" in cmd and "-p" in cmd and "-m" in cmd


def test_nats_config_file_is_rewritten_on_every_launch(monkeypatch, tmp_path) -> None:
    """A stale hand-edited file must not silently pin an old limit."""
    monkeypatch.setattr(dev, "_spawn", lambda spec, cmd, cwd, env: 1234)
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/usr/local/bin/nats-server")
    monkeypatch.setattr(dev, "_nats_server_version", lambda binary: (2, 14, 7))
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    config_path = tmp_path / "storage" / "nats" / "nats.conf"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("max_payload: 1MB\n")

    dev._launch_nats(_spec("nats", 13380))

    assert "max_payload: 8MB" in config_path.read_text()
    # The limit, not "1MB" anywhere: a generated password may contain it.
    assert "max_payload: 1MB" not in config_path.read_text()


def _env_value(path: Path, key: str) -> str:
    (value,) = [
        line.split("=", 1)[1]
        for line in path.read_text().splitlines()
        if line.startswith(f"{key}=")
    ]
    return value


def test_the_dev_broker_has_the_engine_and_auth_users_and_a_callout(
    monkeypatch, tmp_path
) -> None:
    """The engine's users log in with a password; everyone else is asked of the
    engine's auth callout, as in the Docker stack."""
    captured: dict = {}
    monkeypatch.setattr(
        dev, "_spawn", lambda spec, cmd, cwd, env: captured.update(cmd=cmd) or 1234
    )
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/usr/local/bin/nats-server")
    monkeypatch.setattr(dev, "_nats_server_version", lambda binary: (2, 14, 7))
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)

    dev._launch_nats(_spec("nats", 13380))

    config_path = Path(captured["cmd"][captured["cmd"].index("-c") + 1])
    config = config_path.read_text()
    for user, key in (
        ("engine", "NATS_ENGINE_PASSWORD"),
        ("auth", "NATS_AUTH_PASSWORD"),
        ("sys", "NATS_SYSTEM_PASSWORD"),
    ):
        password = _env_value(tmp_path / ".env", key)
        assert len(password) >= 32
        assert f'{{ user: {user}, password: "{password}"' in config
    issuer = _env_value(tmp_path / ".env", "NATS_AUTH_CALLOUT_ISSUER")
    assert (
        f"auth_callout {{ issuer: {issuer}, auth_users: [engine, auth, sys] }}"
        in config
    )
    # The connection warden's user is in the system account.
    assert "system_account: SYS" in config
    assert "module" not in config
    assert config_path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(
    shutil.which("nats-server") is None, reason="nats-server not installed"
)
def test_the_dev_broker_refuses_a_client_the_engine_does_not_admit(tmp_path) -> None:
    import asyncio
    import socket
    import subprocess
    import time

    import nats
    from naas_abi_core.engine.nats_nkeys import KeyPair
    from nats.errors import Error as NATSError

    passwords = {
        "NATS_ENGINE_PASSWORD": "nats-engine-pw",
        "NATS_AUTH_PASSWORD": "nats-auth-pw",
        "NATS_SYSTEM_PASSWORD": SYSTEM_PASSWORD,
    }
    config = tmp_path / "nats.conf"
    config.write_text(dev._nats_server_config(passwords, KeyPair.create().public_key))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [
            str(shutil.which("nats-server")),
            "-c",
            str(config),
            "-a",
            "127.0.0.1",
            "-p",
            str(port),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    async def connect(login: str):
        return await nats.connect(
            f"nats://{login}127.0.0.1:{port}", allow_reconnect=False, connect_timeout=2
        )

    async def scenario() -> None:
        # No engine answers the callout here: only its static users get in.
        for login in ("", "engine:wrong@", "sa:abi_sk_x@", "module:nats-engine-pw@"):
            with pytest.raises((NATSError, TimeoutError)):
                await connect(login)
        for login in ("engine:nats-engine-pw@", "auth:nats-auth-pw@"):
            await (await connect(login)).close()

    try:
        deadline = time.monotonic() + 5
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
                break
            except OSError:
                assert server.poll() is None, "nats-server refused the dev nats.conf"
                assert time.monotonic() < deadline
                time.sleep(0.05)
        asyncio.run(scenario())
    finally:
        server.terminate()
        server.wait(timeout=5)


def test_nats_raises_a_helpful_error_when_the_binary_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(dev.shutil, "which", lambda name: None)

    with pytest.raises(dev.click.ClickException, match="nats-server.*PATH"):
        dev._launch_nats(_spec("nats", 13380))


# =============================================================================
# `abi dev up --with-nats`: the engine runs in NATS mode against the dev broker
# =============================================================================


def test_with_nats_starts_nats_before_the_api() -> None:
    assert dev._services_for((), with_nats=True) == [
        "oxigraph",
        "nats",
        "api",
        "nexus-web",
    ]
    assert dev._services_for((), with_nats=False) == list(dev.ALL_SERVICES)


def test_with_nats_adds_nats_to_an_explicit_selection() -> None:
    assert dev._services_for(("api",), with_nats=True) == ["nats", "api"]


def test_a_selection_without_an_engine_needs_no_broker() -> None:
    assert dev._services_for(("nexus-web",), with_nats=True) == ["nexus-web"]
    assert dev._services_for(("nats",), with_nats=False) == ["nats"]


def test_the_nats_overlay_points_the_engine_at_the_dev_broker(
    monkeypatch, tmp_path
) -> None:
    import yaml

    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path / "my project.v2")
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path / "dev")
    monkeypatch.setattr(dev, "_project_config", lambda: None)

    path = dev._write_dev_overlay(
        {"nats": 13042},
        nats_passwords={
            "NATS_ENGINE_PASSWORD": "nats-engine-pw",
            "NATS_AUTH_PASSWORD": "nats-auth-pw",
            "NATS_SYSTEM_PASSWORD": SYSTEM_PASSWORD,
        },
        callout_seed="SA-seed",
    )

    overlay = yaml.safe_load(path.read_text())
    nats = overlay["nats"]
    # The engine logs in as `engine`, answers the auth callout as `auth` and
    # ends the connections an IAM change affects as `sys`.
    assert nats["nats_url"] == "nats://engine:nats-engine-pw@127.0.0.1:13042"
    assert nats["auth_callout"] == {
        "nats_url": "nats://auth:nats-auth-pw@127.0.0.1:13042",
        "system_url": f"nats://sys:{SYSTEM_PASSWORD}@127.0.0.1:13042",
        "issuer_seed": "SA-seed",
    }
    assert "jwt_secret" not in nats
    # dev.modules start without review: in this overlay only.
    assert overlay["services"]["iam"] == {"modules": {"auto_approve": True}}
    assert nats["monitoring_url"] == f"http://127.0.0.1:{dev._nats_monitor_port(13042)}"
    assert nats["discovery"] == {"project": "my-project-v2"}
    bus = yaml.safe_load(path.read_text())["services"]["bus"]["bus_adapter"]
    assert bus == {
        "adapter": "nats_jetstream",
        "config": {"nats_url": "nats://engine:nats-engine-pw@127.0.0.1:13042"},
    }
    assert path.stat().st_mode & 0o777 == 0o600


def test_the_api_reads_the_overlay_only_in_nats_mode(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("ABI_CONFIG_OVERLAY", raising=False)
    overlay = tmp_path / "nats.overlay.yaml"

    with_overlay = _captured_env(monkeypatch, config_overlay=overlay)
    without = _captured_env(monkeypatch)

    assert with_overlay["ABI_CONFIG_OVERLAY"] == str(overlay)
    assert "ABI_CONFIG_OVERLAY" not in without


def test_dev_down_stops_nats_too_by_default() -> None:
    assert dev._services_to_stop(()) == [
        "nexus-web",
        "api",
        "jaeger",
        "nats",
        "oxigraph",
    ]
    assert dev._services_to_stop(("api",)) == ["api"]


# =============================================================================
# Stopping waits for the port: a restart must find its port free, not drift
# =============================================================================


def _stoppable(monkeypatch, tmp_path, *, alive, busy):
    signals: list = []
    monkeypatch.setattr(dev, "_read_pid", lambda spec: 4242)
    monkeypatch.setattr(dev, "_pid_path", lambda spec: tmp_path / f"{spec.name}.pid")
    monkeypatch.setattr(dev.os, "getpgid", lambda pid: 4242)
    monkeypatch.setattr(dev.os, "killpg", lambda pgid, sig: signals.append(sig))
    monkeypatch.setattr(dev.time, "sleep", lambda s: None)
    monkeypatch.setattr(dev, "_pid_alive", lambda pid: next(alive))
    monkeypatch.setattr(dev, "_port_in_use", lambda port: next(busy))
    return signals


def test_stop_waits_until_the_port_is_released(monkeypatch, tmp_path) -> None:
    import itertools

    # The parent exits at once; a child keeps the port for two more polls.
    signals = _stoppable(
        monkeypatch,
        tmp_path,
        alive=itertools.chain([True], itertools.repeat(False)),
        busy=itertools.chain([True, True], itertools.repeat(False)),
    )

    dev._stop_service("api", 10014)

    assert signals == [dev.signal.SIGTERM]


def test_stop_kills_the_group_when_a_child_keeps_the_port(
    monkeypatch, tmp_path
) -> None:
    import itertools

    clock = itertools.count(0, 1.0)
    monkeypatch.setattr(dev.time, "monotonic", lambda: next(clock))
    # The leader exits on SIGTERM; a child holds the port past the deadline.
    signals = _stoppable(
        monkeypatch,
        tmp_path,
        alive=itertools.chain([True], itertools.repeat(False)),
        busy=itertools.repeat(True),
    )

    dev._stop_service("api", 10014)

    assert signals == [dev.signal.SIGTERM, dev.signal.SIGKILL]


def test_a_port_still_being_released_is_waited_for_not_abandoned(monkeypatch) -> None:
    import itertools

    busy = itertools.chain([True, True], itertools.repeat(False))
    monkeypatch.setattr(dev, "_port_in_use", lambda port: next(busy))
    monkeypatch.setattr(dev.time, "sleep", lambda s: None)

    assert dev._find_free_port("api", 10015) == 10015


def test_a_port_that_stays_busy_moves_the_service(monkeypatch) -> None:
    import itertools

    clock = itertools.count(0, 1.0)
    monkeypatch.setattr(dev.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(dev.time, "sleep", lambda s: None)
    monkeypatch.setattr(dev, "_port_in_use", lambda port: port == 10015)

    assert dev._find_free_port("api", 10015) == 10016


def test_a_port_with_only_closed_connections_left_is_free() -> None:
    """Connections the old server closed linger in TIME_WAIT on its port; servers
    bind with SO_REUSEADDR and can take it, so the probe must not call it busy."""
    import socket

    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    assert dev._port_in_use(port) is True  # really listening

    client = socket.create_connection(("127.0.0.1", port))
    accepted, _ = server.accept()
    accepted.close()  # the server side closes first: TIME_WAIT on `port`
    client.close()
    server.close()

    assert dev._port_in_use(port) is False


# =============================================================================
# `abi dev up --with-tracing`: a native Jaeger and the engine exporting to it
# =============================================================================


def test_tracing_starts_jaeger_before_the_api() -> None:
    assert dev._services_for((), with_nats=True, with_tracing=True) == [
        "oxigraph",
        "nats",
        "jaeger",
        "api",
        "nexus-web",
    ]
    assert dev._services_for((), with_nats=False, with_tracing=True) == [
        "oxigraph",
        "jaeger",
        "api",
        "nexus-web",
    ]
    assert "jaeger" not in dev._services_for((), with_nats=True)
    assert "jaeger" in dev.OPTIONAL_SERVICES


def test_jaeger_ports_are_derived_from_its_query_port() -> None:
    assert dev._jaeger_ports(15042) == {"query": 15042, "otlp": 16042, "grpc": 17042}


def test_jaeger_runs_from_a_generated_config_on_its_dev_ports(
    monkeypatch, tmp_path
) -> None:
    captured: dict = {}
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/usr/local/bin/jaeger")
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(cmd=cmd, env=env) or 1234,
    )

    dev._launch_jaeger(_spec("jaeger", 15042))

    cmd = captured["cmd"]
    config = Path(cmd[cmd.index("--config") + 1]).read_text()
    assert "endpoint: 127.0.0.1:15042" in config  # query API + UI
    assert "endpoint: 127.0.0.1:16042" in config  # OTLP/HTTP in
    assert "endpoint: 127.0.0.1:17042" in config  # query gRPC
    assert captured["env"]["OTEL_TRACES_EXPORTER"] == "none"  # no self-tracing


def _jaeger_backend(config: dict) -> tuple[str, dict]:
    backends = config["extensions"]["jaeger_storage"]["backends"]
    assert len(backends) == 1
    return next(iter(backends.items()))


def test_jaeger_keeps_traces_on_disk_with_badger_for_7_days(tmp_path) -> None:
    import yaml

    data_dir = tmp_path / "storage" / "jaeger" / "data"
    text = dev._jaeger_config(dev._jaeger_ports(15042), data_dir)
    config = yaml.safe_load(text)

    assert "memstore" not in text
    assert "memory" not in text
    store, backend = _jaeger_backend(config)
    badger = backend["badger"]
    assert badger["ephemeral"] is False
    assert badger["ttl"]["spans"] == "168h"
    assert badger["directories"] == {
        "keys": str(data_dir / "keys"),
        "values": str(data_dir / "values"),
    }
    # The query API reads and the pipeline writes the same Badger store.
    assert config["extensions"]["jaeger_query"]["storage"]["traces"] == store
    assert config["exporters"]["jaeger_storage_exporter"]["trace_storage"] == store


def test_jaeger_config_keeps_a_path_outside_the_bmp_readable(tmp_path) -> None:
    """go-yaml, Jaeger's config loader, refuses surrogate pair escapes such as
    `\\ud83d\\ude80`: the path must be written as it is."""
    import re

    import yaml

    data_dir = tmp_path / 'dev \U0001f680 "abi"' / "storage" / "jaeger" / "data"
    text = dev._jaeger_config(dev._jaeger_ports(15042), data_dir)

    assert "\U0001f680" in text
    assert not re.search(r"\\ud[89a-f]", text, re.IGNORECASE)
    _, backend = _jaeger_backend(yaml.safe_load(text))
    assert backend["badger"]["directories"] == {
        "keys": str(data_dir / "keys"),
        "values": str(data_dir / "values"),
    }


def test_jaeger_keeps_its_data_apart_from_its_config_under_storage(
    monkeypatch, tmp_path
) -> None:
    import yaml

    captured: dict = {}
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/usr/local/bin/jaeger")
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: captured.update(cmd=cmd) or 1234,
    )

    dev._launch_jaeger(_spec("jaeger", 15042))

    cmd = captured["cmd"]
    config_path = Path(cmd[cmd.index("--config") + 1])
    assert config_path == tmp_path / "storage" / "jaeger" / "config.yaml"
    _, backend = _jaeger_backend(yaml.safe_load(config_path.read_text()))
    keys = Path(backend["badger"]["directories"]["keys"])
    values = Path(backend["badger"]["directories"]["values"])
    data_dir = tmp_path / "storage" / "jaeger" / "data"
    assert (keys, values) == (data_dir / "keys", data_dir / "values")
    # Made before Jaeger starts, and its owner's only like the rest of storage/.
    for folder in (tmp_path / "storage" / "jaeger", data_dir, keys, values):
        assert folder.is_dir()
        assert folder.stat().st_mode & 0o777 == 0o700


def test_dev_nuke_deletes_the_stored_traces(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev, "_instance_path", lambda: tmp_path / "instance.json")
    traces = tmp_path / "storage" / "jaeger" / "data" / "values"
    traces.mkdir(parents=True)
    (traces / "000001.vlog").write_bytes(b"span")

    result = _abi("nuke", "--yes")

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "storage" / "jaeger").exists()


def _free_ports(count: int) -> list[int]:
    """``count`` different free ports: each socket stays open until all are known."""
    import contextlib
    import socket

    with contextlib.ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("jaeger") is None, reason="jaeger not installed")
def test_jaeger_keeps_a_trace_across_a_restart(tmp_path) -> None:
    import json
    import subprocess
    import time
    import urllib.error
    import urllib.request

    ports = dict(zip(("query", "otlp", "grpc"), _free_ports(3)))
    config = tmp_path / "config.yaml"
    config.write_text(dev._jaeger_config(ports, tmp_path / "data"))
    env = {**os.environ, "OTEL_TRACES_EXPORTER": "none"}
    trace_id = secrets.token_hex(16)
    now = time.time_ns()
    span = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "restart"}}
                    ]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": trace_id,
                                "spanId": secrets.token_hex(8),
                                "name": "kept-on-disk",
                                "kind": 1,
                                "startTimeUnixNano": str(now - 1_000_000),
                                "endTimeUnixNano": str(now),
                            }
                        ]
                    }
                ],
            }
        ]
    }
    trace_url = f"http://127.0.0.1:{ports['query']}/api/v3/traces/{trace_id}"

    def start() -> subprocess.Popen:
        return subprocess.Popen(
            [str(shutil.which("jaeger")), "--config", str(config)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stop(process: subprocess.Popen) -> None:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def until(check, what: str):
        deadline = time.monotonic() + 30
        while True:
            try:
                result = check()
                if result:
                    return result
            except OSError:
                # URLError, a refused connection, or a read timeout while Badger
                # is still opening: try again until the deadline.
                pass
            if time.monotonic() > deadline:
                raise AssertionError(f"Jaeger: {what} in 30s")
            time.sleep(0.2)

    def read_trace() -> dict | None:
        try:
            with urllib.request.urlopen(trace_url, timeout=5) as response:  # nosec B310 - http://127.0.0.1
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise

    def send_span() -> bool:
        request = urllib.request.Request(
            f"http://127.0.0.1:{ports['otlp']}/v1/traces",
            data=json.dumps(span).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:  # nosec B310 - http://127.0.0.1
            return response.status == 200

    jaeger = start()
    try:
        until(send_span, "did not take the span")
        until(read_trace, "did not store the span")
    finally:
        stop(jaeger)

    jaeger = start()
    try:
        trace = until(read_trace, "lost the trace after a restart")
    finally:
        stop(jaeger)

    spans = [
        span
        for resource in trace["result"]["resourceSpans"]
        for scope in resource["scopeSpans"]
        for span in scope["spans"]
    ]
    assert [span["name"] for span in spans] == ["kept-on-disk"]


def test_jaeger_raises_a_helpful_error_when_the_binary_is_missing(monkeypatch) -> None:
    import click

    monkeypatch.setattr(dev.shutil, "which", lambda name: None)
    with pytest.raises(
        click.ClickException, match="github.com/jaegertracing/jaeger/releases"
    ):
        dev._launch_jaeger(_spec("jaeger", 15042))


def test_the_overlay_turns_tracing_on_when_asked(monkeypatch, tmp_path) -> None:
    import yaml

    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path / "zen")
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path / "dev")
    # No discovery project in a config: the service is named after the folder.
    monkeypatch.setattr(dev, "_project_nats", lambda: None)

    path = dev._write_dev_overlay(
        {"nats": 13042, "jaeger": 15042},
        nats_passwords={
            "NATS_ENGINE_PASSWORD": "pw",
            "NATS_AUTH_PASSWORD": "apw",
            "NATS_SYSTEM_PASSWORD": SYSTEM_PASSWORD,
        },
        callout_seed="SA-seed",
        tracing=True,
    )

    overlay = yaml.safe_load(path.read_text())
    assert overlay["telemetry"] == {
        "enabled": True,
        "otlp_endpoint": "http://127.0.0.1:16042",
        "service_name": "zen-engine",
        "ui_url": "http://localhost:15042",
        "query_url": "http://127.0.0.1:15042",
    }
    assert overlay["nats"]["nats_url"] == "nats://engine:pw@127.0.0.1:13042"
    assert path.name == "dev.overlay.yaml"


def test_tracing_without_nats_has_no_nats_block(monkeypatch, tmp_path) -> None:
    import yaml

    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path / "zen")
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path / "dev")

    overlay = yaml.safe_load(
        dev._write_dev_overlay({"jaeger": 15042}, tracing=True).read_text()
    )

    assert set(overlay) == {"telemetry"}


# =============================================================================
# dev.modules: SDK modules `abi dev up --with-nats` runs next to the engine
# =============================================================================


_DEV_MODULES = dev._dev_modules  # the real one; the `stack` fixture fakes it


def _modules(*names: str) -> dict:
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_Dev import (
        DevModuleConfiguration,
    )

    return {
        name: DevModuleConfiguration(
            name=name, module="probe", module_id=f"acme.{name}", args=[name]
        )
        for name in names
    }


@pytest.fixture
def stack(monkeypatch, tmp_path):
    """`abi dev up/down` over fakes, recording what starts and stops in order."""
    calls: list[tuple[str, str]] = []
    ports = dict(dev.SERVICE_PORT_BASES)
    (tmp_path / "instance.json").write_text("{}")
    monkeypatch.setattr(
        dev,
        "_dev_modules",
        lambda strict=True, **_: _modules("researcher", "orchestrator"),
    )
    monkeypatch.setattr(dev, "_load_or_create_instance", lambda: {"ports": ports})
    monkeypatch.setattr(dev, "_instance_path", lambda: tmp_path / "instance.json")
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path)
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev, "_ensure_storage_layout", lambda: None)
    monkeypatch.setattr(dev, "ensure_nats_callout_seed", lambda path: "SA-seed")
    monkeypatch.setattr(dev, "_wait_until_ready", lambda *a, **k: True)
    monkeypatch.setattr(
        dev, "_nats_server_binary", lambda: "/usr/local/bin/nats-server"
    )
    monkeypatch.setattr(dev, "_project_nats", lambda: None)

    def start_service(name, ports, log_level=None, config_overlay=None):
        calls.append(("start", name))
        return dev._service_spec(name, ports[name])

    def start_module(module, overlay):
        assert overlay["nats"]["auth_callout"]["issuer_seed"] == "SA-seed"
        calls.append(("start", module.name))
        return dev._module_spec(module.name)

    monkeypatch.setattr(dev, "_start_service", start_service)
    monkeypatch.setattr(dev, "_start_module", start_module)
    monkeypatch.setattr(
        dev,
        "_stop_service",
        lambda name, port, force=False: calls.append(("stop", name)),
    )
    monkeypatch.setattr(
        dev, "_stop_module", lambda name, force=False: calls.append(("stop", name))
    )
    return calls


def _abi(*args: str):
    from click.testing import CliRunner

    return CliRunner().invoke(dev.dev, list(args))


def test_with_nats_runs_the_built_in_idp_on_a_project_without_a_nats_block(
    stack, monkeypatch, tmp_path
) -> None:
    """`--with-nats` names the built-in IdP as the engine's provider in the
    overlay when the project names none: the IdP has to run too, `nats:`
    block or not, or nothing serves its issuer."""
    monkeypatch.setattr(dev, "_dev_modules", _DEV_MODULES)
    monkeypatch.setattr(dev, "load_dev_modules", dict)
    monkeypatch.setattr(dev, "_project_identity", lambda: None)

    result = _abi("up", "--with-nats", "-d")

    assert result.exit_code == 0, result.output
    assert [name for _, name in stack][-1] == "idp"
    overlay = dev.read_overlay(tmp_path / dev.DEV_OVERLAY_FILENAME)
    (provider,) = overlay["identity"]["providers"]
    assert provider["issuer"].endswith("/idp")

    # And `abi dev down` (which has no --with-nats) stops it again.
    stack.clear()
    assert _abi("down", "--service", "idp").exit_code == 0
    assert stack == [("stop", "idp")]


def test_with_nats_starts_the_dev_modules_after_the_stack(stack) -> None:
    result = _abi("up", "--with-nats", "-d")

    assert result.exit_code == 0, result.output
    assert [name for _, name in stack] == [
        "oxigraph",
        "nats",
        "api",
        "nexus-web",
        "researcher",
        "orchestrator",
    ]


def test_up_runs_on_nats_by_default_when_the_config_has_a_nats_block(
    stack, monkeypatch
) -> None:
    monkeypatch.setattr(dev, "_project_nats", lambda: {"jwt_secret": ""})

    result = _abi("up", "-d")

    assert result.exit_code == 0, result.output
    assert [name for _, name in stack] == [
        "oxigraph",
        "nats",
        "api",
        "nexus-web",
        "researcher",
        "orchestrator",
    ]


def test_up_stays_in_process_by_default_without_a_nats_block(stack, tmp_path) -> None:
    """A project without `nats:` keeps its mode: no broker, no modules, no overlay."""
    result = _abi("up", "-d")

    assert result.exit_code == 0, result.output
    assert [name for _, name in stack] == list(dev.ALL_SERVICES)
    assert not (tmp_path / dev.DEV_OVERLAY_FILENAME).exists()


def test_in_process_says_that_nothing_schedules_work(stack) -> None:
    """Dagster was the scheduler of a project without NATS: its removal must
    not be silent. No notice where no engine starts, or on NATS."""
    assert dev.IN_PROCESS_NOTICE in _abi("up", "--without-nats", "-d").output
    assert dev.IN_PROCESS_NOTICE not in _abi("up", "--with-nats", "-d").output
    web = _abi("up", "--without-nats", "--service", "nexus-web", "-d")
    assert dev.IN_PROCESS_NOTICE not in web.output


def test_up_makes_sure_the_api_has_a_chromium_before_anything_starts(
    stack, monkeypatch
) -> None:
    """The Slides render check is blocking (#2201): `abi dev up` installs the
    headless shell, or stops, before it starts the api; not for the other
    services alone."""

    def ensure() -> None:
        stack.append(("chromium", "api"))

    monkeypatch.setattr(dev, "_ensure_slides_chromium", ensure)

    assert _abi("up", "--without-nats", "-d").exit_code == 0
    assert stack[0] == ("chromium", "api")
    assert ("start", "api") in stack

    stack.clear()
    assert _abi("up", "--service", "oxigraph", "-d").exit_code == 0
    assert stack == [("start", "oxigraph")]

    def missing() -> None:
        raise click.ClickException("no Chromium")

    monkeypatch.setattr(dev, "_ensure_slides_chromium", missing)
    stack.clear()
    result = _abi("up", "--without-nats", "-d")
    assert result.exit_code != 0 and "no Chromium" in result.output
    assert stack == []


def test_dagster_is_no_longer_a_service(stack) -> None:
    result = _abi("up", "--service", "dagster", "-d")

    assert result.exit_code != 0
    assert "dagster" not in dev.KNOWN_SERVICES
    assert stack == []


def test_without_nats_is_the_in_process_stack(stack, tmp_path) -> None:
    result = _abi("up", "--without-nats", "-d")

    assert result.exit_code == 0, result.output
    assert [name for _, name in stack] == list(dev.ALL_SERVICES)
    # Nothing for the engine to merge: the project config has no nats: block.
    assert not (tmp_path / dev.DEV_OVERLAY_FILENAME).exists()


def test_without_nats_turns_off_the_project_nats_block(
    stack, monkeypatch, tmp_path
) -> None:
    """A NATS project's config enables NATS itself: the overlay switches it off."""
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        deep_merge,
    )

    monkeypatch.setattr(dev, "_project_nats", lambda: {"nats_url": ""})

    result = _abi("up", "--without-nats", "-d")

    assert result.exit_code == 0, result.output
    overlay = dev.read_overlay(tmp_path / dev.DEV_OVERLAY_FILENAME)
    assert overlay == {"nats": None}
    assert deep_merge({"nats": {"nats_url": "x"}}, overlay)["nats"] is None
    assert "--without-nats" in result.output


@pytest.fixture
def restart_hotkey(stack, monkeypatch):
    """`abi dev up` in the foreground presses `r` once, and leaves after the restart.

    Gives the keyboard (`press`) and the event the view sets when it quits (`quit`).
    """
    view: dict = {}

    class Keyboard:
        def __init__(self, on_key) -> None:
            view["press"] = on_key

        def start(self) -> None: ...

        def stop(self) -> None: ...

    def press_r_then_report_all_dead(started, ports, health, lock, stop) -> None:
        """In the health probe's place: the view leaves once every service is dead."""
        view["quit"] = stop
        view["press"]("r")
        for thread in threading.enumerate():
            if thread.name == "restart":
                thread.join(timeout=10)
        with lock:
            for name in health:
                health[name] = {"pid": 1, "alive": False, "ready": False}

    monkeypatch.setattr(dev, "_KeyboardReader", Keyboard)
    monkeypatch.setattr(dev, "_health_probe_loop", press_r_then_report_all_dead)
    return view


@pytest.mark.parametrize("mode", ["--with-nats", "--without-nats"])
def test_the_restart_hotkey_keeps_the_config_overlay(
    stack, restart_hotkey, monkeypatch, tmp_path, mode
) -> None:
    """`r` in the live view starts the api with what `abi dev up` gave it: the
    overlay it wrote, or none when the run has none (#2324)."""
    overlays: list[Path | None] = []
    start_service = dev._start_service

    def start(name, ports, log_level=None, config_overlay=None):
        if name == "api":
            overlays.append(config_overlay)
        return start_service(name, ports, log_level, config_overlay)

    monkeypatch.setattr(dev, "_start_service", start)

    result = _abi("up", mode)

    assert result.exit_code == 0, result.output
    overlay = tmp_path / dev.DEV_OVERLAY_FILENAME if mode == "--with-nats" else None
    assert overlays == [overlay, overlay]


def test_the_restart_hotkey_starts_the_stack_as_dev_up_did(
    stack, restart_hotkey, monkeypatch
) -> None:
    """Same order, same readiness waits: the api not before the broker, the
    modules not before the api."""

    def ready(port, **_) -> bool:
        stack.append(("wait", port))
        return True

    monkeypatch.setattr(dev, "_wait_until_ready", ready)

    result = _abi("up", "--with-nats", "--with-tracing")

    assert result.exit_code == 0, result.output
    calls = [call for call in stack if call[0] != "stop"]
    first, again = calls[: len(calls) // 2], calls[len(calls) // 2 :]
    assert first == again
    nats = dev._nats_monitor_port(dev.SERVICE_PORT_BASES["nats"])
    jaeger = dev.SERVICE_PORT_BASES["jaeger"]
    api = dev.SERVICE_PORT_BASES["api"]
    assert first.index(("wait", nats)) < first.index(("start", "api"))
    assert first.index(("wait", jaeger)) < first.index(("start", "api"))
    assert first.index(("wait", api)) < first.index(("start", "researcher"))


def test_the_restart_hotkey_writes_the_port_the_broker_moved_to(
    stack, restart_hotkey, monkeypatch, tmp_path
) -> None:
    urls: list[str] = []
    start_service = dev._start_service

    def start(name, ports, log_level=None, config_overlay=None):
        if name == "nats" and urls:  # the restart finds its port taken
            ports["nats"] += 1
        if name == "api":
            urls.append(dev.read_overlay(config_overlay)["nats"]["nats_url"])
        return start_service(name, ports, log_level, config_overlay)

    monkeypatch.setattr(dev, "_start_service", start)

    result = _abi("up", "--with-nats")

    assert result.exit_code == 0, result.output
    base = dev.SERVICE_PORT_BASES["nats"]
    assert [url.rsplit(":", 1)[1] for url in urls] == [str(base), str(base + 1)]


@pytest.mark.parametrize("key", ["q", "Q"])
@pytest.mark.parametrize(
    ("moment", "nth"),
    [(("stop", "api"), 1), (("wait", "nats"), 2), (("start", "api"), 2)],
)
def test_quitting_during_a_restart_leaves_nothing_running(
    stack, restart_hotkey, monkeypatch, moment, nth, key
) -> None:
    """Whatever the restart is doing when the view quits (stopping a service,
    waiting for one, launching one), it starts nothing after, and what it
    started is stopped before `abi dev up` returns."""
    monitor = dev._nats_monitor_port(dev.SERVICE_PORT_BASES["nats"])
    start_service, stop_service = dev._start_service, dev._stop_service
    at_quit: list[int] = []

    def quit_at(call) -> None:
        if call == moment and stack.count(call) == nth and not at_quit:
            at_quit.append(len(stack))
            restart_hotkey["press"](key)
            assert restart_hotkey["quit"].wait(timeout=10)
            time.sleep(0.2)  # the quit path gets ahead, if it does not wait

    def start(name, *args):
        spec = start_service(name, *args)
        quit_at(("start", name))
        return spec

    def stop(name, port, force=False) -> None:
        stop_service(name, port, force)
        quit_at(("stop", name))

    def ready(port, **_) -> bool:
        if port == monitor:
            stack.append(("wait", "nats"))
            quit_at(("wait", "nats"))
        return True

    monkeypatch.setattr(dev, "_start_service", start)
    monkeypatch.setattr(dev, "_stop_service", stop)
    monkeypatch.setattr(dev, "_wait_until_ready", ready)

    result = _abi("up", "--with-nats")

    assert result.exit_code == 0, result.output
    assert at_quit
    assert not [t for t in threading.enumerate() if t.name == "restart"]
    assert "start" not in [action for action, _ in stack[at_quit[0] :]]
    last = {name: action for action, name in stack if action != "wait"}
    assert set(last.values()) == {"stop"}
    assert "restart complete" not in result.output
    assert "restart failed" not in result.output


def test_a_readiness_wait_ends_when_dev_up_quits(monkeypatch) -> None:
    monkeypatch.setattr(dev, "_http_ready", lambda port, path: False)
    quitting = threading.Event()
    quitting.set()

    with pytest.raises(dev._Quitting):
        dev._wait_until_ready(9879, max_wait=60, quitting=quitting)


@pytest.mark.parametrize("mode", ["--with-nats", "--without-nats"])
def test_up_seeds_the_secrets_of_the_project_nats_block(
    stack, monkeypatch, tmp_path, mode
) -> None:
    """The engine renders the config's `nats:` block before the overlay turns
    it off, and a missing secret fails without a TTY: seeded in both modes."""
    from naas_abi_cli.cli import admin_credentials

    monkeypatch.setattr(dev, "_project_nats", lambda: {"nats_url": ""})
    monkeypatch.setattr(
        dev, "ensure_nats_callout_seed", admin_credentials.ensure_nats_callout_seed
    )
    monkeypatch.setattr(dev, "_dev_modules", lambda strict=True, **_: {})

    result = _abi("up", mode, "-d")

    assert result.exit_code == 0, result.output
    env = (tmp_path / ".env").read_text()
    for key in (
        "NATS_ENGINE_PASSWORD",
        "NATS_AUTH_PASSWORD",
        "NATS_AUTH_CALLOUT_SEED",
    ):
        assert f"{key}=" in env


@pytest.mark.parametrize("existing", [None, "keep-me"])
def test_up_writes_no_shared_key_and_keeps_an_existing_line(
    stack, monkeypatch, tmp_path, existing
) -> None:
    """`abi dev up` generates no shared deployment key. A line a person wrote
    stays as it is: the CLI does not delete it."""
    from naas_abi_cli.cli import admin_credentials

    monkeypatch.delenv(RETIRED_KEY, raising=False)
    monkeypatch.setattr(dev, "_project_nats", lambda: {"nats_url": ""})
    monkeypatch.setattr(
        dev, "ensure_nats_callout_seed", admin_credentials.ensure_nats_callout_seed
    )
    monkeypatch.setattr(dev, "_dev_modules", lambda strict=True, **_: {})
    env = tmp_path / ".env"
    if existing:
        env.write_text(f"{RETIRED_KEY}={existing}\n")

    result = _abi("up", "-d")

    assert result.exit_code == 0, result.output
    text = env.read_text()
    assert "NATS_ENGINE_PASSWORD=" in text  # .env was written
    if existing:
        assert text.count(f"{RETIRED_KEY}=") == 1
        assert f"{RETIRED_KEY}={existing}\n" in text
    else:
        assert RETIRED_KEY not in text
    assert RETIRED_KEY not in os.environ


def test_up_writes_no_nats_secret_for_a_project_without_nats(stack, tmp_path) -> None:
    result = _abi("up", "-d")

    assert result.exit_code == 0, result.output
    env = tmp_path / ".env"
    assert not env.exists() or "NATS_" not in env.read_text()


def test_up_fails_before_starting_anything_without_nats_server(
    stack, monkeypatch
) -> None:
    monkeypatch.setattr(dev, "_nats_server_binary", _nats_server_binary)
    monkeypatch.setattr(dev.shutil, "which", lambda name: None)

    result = _abi("up", "--with-nats", "-d")

    assert result.exit_code != 0
    assert "nats-server" in result.output and "--without-nats" in result.output
    assert stack == []


def _nats_server_reporting(monkeypatch, output: str) -> None:
    import subprocess

    monkeypatch.setattr(dev, "_nats_server_binary", _nats_server_binary)
    monkeypatch.setattr(dev.shutil, "which", lambda name: "/opt/bin/nats-server")
    monkeypatch.setattr(
        dev.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, stdout=output, stderr=""),
    )


def test_up_refuses_a_nats_server_older_than_2_14(stack, monkeypatch) -> None:
    """Module job schedules need JetStream message schedules (2.14)."""
    _nats_server_reporting(monkeypatch, "nats-server: v2.11.8\n")

    result = _abi("up", "--with-nats", "-d")

    assert result.exit_code != 0
    assert "2.11.8" in result.output and "2.14" in result.output
    assert stack == []


def test_up_refuses_a_nats_server_whose_version_it_cannot_read(
    stack, monkeypatch
) -> None:
    _nats_server_reporting(monkeypatch, "")

    result = _abi("up", "--with-nats", "-d")

    assert result.exit_code != 0
    assert "version" in result.output
    assert stack == []


@pytest.mark.parametrize("output", ["nats-server: v2.14.7\n", "nats-server: v3.0.0\n"])
def test_up_accepts_nats_server_2_14_and_later(stack, monkeypatch, output) -> None:
    _nats_server_reporting(monkeypatch, output)

    result = _abi("up", "--with-nats", "-d")

    assert result.exit_code == 0, result.output


def test_selecting_services_leaves_the_modules_alone(stack) -> None:
    assert _abi("up", "--with-nats", "--service", "api", "-d").exit_code == 0
    assert [name for _, name in stack] == ["nats", "api"]


def test_a_module_can_be_started_on_its_own(stack, tmp_path) -> None:
    dev._write_dev_overlay(
        {"nats": 13042},
        nats_passwords={
            "NATS_ENGINE_PASSWORD": "pw",
            "NATS_AUTH_PASSWORD": "apw",
            "NATS_SYSTEM_PASSWORD": SYSTEM_PASSWORD,
        },
        callout_seed="SA-seed",
    )

    result = _abi("up", "--service", "orchestrator", "-d")

    assert result.exit_code == 0, result.output
    assert stack == [("start", "orchestrator")]


def test_a_module_without_the_nats_stack_is_refused(stack) -> None:
    result = _abi("up", "--service", "orchestrator", "-d")

    assert result.exit_code != 0
    assert "abi dev up" in result.output
    assert stack == []


def test_the_discovery_project_is_the_configured_one(monkeypatch, tmp_path) -> None:
    """Remote modules default to the project config's discovery project."""
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path / "folder")
    monkeypatch.setattr(
        dev, "_project_nats", lambda: {"discovery": {"project": "acme"}}
    )
    assert dev._discovery_project() == "acme"

    monkeypatch.setattr(dev, "_project_nats", lambda: {"nats_url": ""})
    assert dev._discovery_project() == "folder"


def test_unknown_names_list_the_modules_too(stack) -> None:
    result = _abi("up", "--service", "nope", "-d")

    assert result.exit_code != 0
    assert "researcher" in result.output and "api" in result.output


def test_down_stops_the_modules_before_the_stack(stack) -> None:
    assert _abi("down").exit_code == 0
    assert [name for _, name in stack] == [
        "orchestrator",
        "researcher",
        "nexus-web",
        "api",
        "jaeger",
        "nats",
        "oxigraph",
    ]


def test_down_can_target_a_module_or_a_service(stack) -> None:
    assert _abi("down", "--service", "researcher").exit_code == 0
    assert _abi("down", "--service", "api").exit_code == 0
    assert stack == [("stop", "researcher"), ("stop", "api")]


def test_a_module_named_like_a_stack_service_is_refused(monkeypatch) -> None:
    monkeypatch.setattr(dev, "load_dev_modules", lambda: _modules("api"))

    with pytest.raises(dev.click.ClickException, match="api"):
        dev._dev_modules()


def test_an_invalid_dev_block_does_not_block_down(monkeypatch) -> None:
    def broken():
        raise ValueError("dev.modules: bad")

    monkeypatch.setattr(dev, "load_dev_modules", broken)

    with pytest.raises(dev.click.ClickException):
        dev._dev_modules()
    assert dev._dev_modules(strict=False) == {}


def test_a_module_runs_supervised_with_the_dev_broker(monkeypatch, tmp_path) -> None:
    spawned: dict = {}
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path)
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev, "_read_pid", lambda spec: None)
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: spawned.update(spec=spec, cmd=cmd, env=env) or 4242,
    )
    monkeypatch.setattr(
        dev, "_module_key", lambda module, overlay: "abi_sk_" + "a" * 16 + "_k"
    )
    monkeypatch.setenv("NATS_ENGINE_PASSWORD", "never-passed-on")
    overlay = {
        "nats": {
            "nats_url": "nats://engine:engine-pw@127.0.0.1:13042",
            "discovery": {"project": "zen"},
        }
    }

    spec = dev._start_module(_modules("researcher")["researcher"], overlay)

    assert spawned["cmd"][2] == "naas_abi_cli.cli.dev_supervisor"
    # Modules reach the broker with no login: they bring their own key.
    assert spawned["env"]["ABI_NATS_URL"] == "nats://127.0.0.1:13042"
    assert spawned["env"]["ABI_SERVICE_KEY"] == "abi_sk_" + "a" * 16 + "_k"
    assert "NATS_ENGINE_PASSWORD" not in spawned["env"]
    assert spec.log_relpath == "logs/researcher.log"
    assert (tmp_path / "researcher.pid").read_text() == "4242\n"


def test_stopping_a_module_signals_its_group_and_waits(monkeypatch, tmp_path) -> None:
    import itertools

    signals: list = []
    monkeypatch.setattr(dev, "_read_pid", lambda spec: 4242)
    monkeypatch.setattr(dev, "_pid_path", lambda spec: tmp_path / f"{spec.name}.pid")
    monkeypatch.setattr(dev.os, "getpgid", lambda pid: 4242)
    monkeypatch.setattr(dev.os, "killpg", lambda pgid, sig: signals.append(sig))
    monkeypatch.setattr(dev.time, "sleep", lambda s: None)
    clock = itertools.count(0, 1.0)
    monkeypatch.setattr(dev.time, "monotonic", lambda: next(clock))

    # Drains in time: one SIGTERM.
    alive = itertools.chain([True, True, True], itertools.repeat(False))
    monkeypatch.setattr(dev, "_pid_alive", lambda pid: next(alive))
    dev._stop_module("researcher")
    assert signals == [dev.signal.SIGTERM]

    # Never exits: SIGKILL after the grace period.
    signals.clear()
    monkeypatch.setattr(dev, "_pid_alive", lambda pid: True)
    dev._stop_module("researcher")
    assert signals == [dev.signal.SIGTERM, dev.signal.SIGKILL]


def test_a_module_is_ready_when_alive_and_has_no_url() -> None:
    started = [dev._service_spec("api", 9879), dev._module_spec("researcher")]
    table = dev._build_status_panel(
        started,
        {"api": 9879, "researcher": 0},
        "all",
        {
            "api": {"pid": 1, "alive": True, "ready": True},
            "researcher": {"pid": 2, "alive": True, "ready": True},
        },
    )

    assert table.row_count == 2
    assert dev._display_url(started[1]) == "dev module"
    assert dev._open_letter_map(started) == {"a": "api"}


# -- the built-in identity provider ---------------------------------------------


def test_the_overlay_adds_the_builtin_idp_as_the_identity_provider(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path)
    monkeypatch.setattr(dev, "_discovery_project", lambda: "zen")
    ports = dict(dev.SERVICE_PORT_BASES)
    block = dev.builtin_identity(f"{dev._api_origin(ports)}/idp", "secret-" * 5)
    path = dev._write_dev_overlay(
        ports,
        nats_passwords={
            "NATS_ENGINE_PASSWORD": "e",
            "NATS_AUTH_PASSWORD": "a",
            "NATS_SYSTEM_PASSWORD": SYSTEM_PASSWORD,
        },
        callout_seed="SAA-seed",
        identity=block,
    )
    overlay = dev.read_overlay(path)
    assert overlay["identity"]["providers"][0]["provisioning"] == "builtin"
    assert (
        overlay["identity"]["providers"][0]["issuer"]
        == f"http://localhost:{ports['api']}/idp"
    )
    without = dev._write_dev_overlay(
        ports,
        nats_passwords={
            "NATS_ENGINE_PASSWORD": "e",
            "NATS_AUTH_PASSWORD": "a",
            "NATS_SYSTEM_PASSWORD": SYSTEM_PASSWORD,
        },
        callout_seed="SAA-seed",
    )
    assert "identity" not in dev.read_overlay(without)


def test_only_the_idp_module_is_told_the_client_secret(monkeypatch, tmp_path) -> None:
    spawned: dict = {}
    monkeypatch.delenv("ABI_IDP_POST_LOGOUT_REDIRECT_URIS", raising=False)
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path)
    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev, "_read_pid", lambda spec: None)
    monkeypatch.setattr(
        dev,
        "_load_or_create_instance",
        lambda: {"ports": {"api": 9942, "nexus-web": 9943}},
    )
    monkeypatch.setattr(
        dev,
        "_spawn",
        lambda spec, cmd, cwd, env: spawned.update({spec.name: env}) or 4242,
    )
    monkeypatch.setattr(
        dev, "_module_key", lambda module, overlay: "abi_sk_" + "a" * 16 + "_k"
    )
    overlay = {
        "nats": {"nats_url": "nats://127.0.0.1:13042", "discovery": {"project": "zen"}}
    }

    from naas_abi_cli.cli.dev_modules import implicit_idp_module

    dev._start_module(implicit_idp_module(), overlay)
    dev._start_module(_modules("researcher")["researcher"], overlay)

    secret = (
        (tmp_path / ".env").read_text().split("ABI_IDP_CLIENT_SECRET=")[1].split()[0]
    )
    assert spawned["idp"]["ABI_IDP_CLIENT_SECRET"] == secret
    assert spawned["idp"]["ABI_IDP_ISSUER"] == "http://localhost:9942/idp"
    assert (
        spawned["idp"]["ABI_IDP_REDIRECT_URIS"]
        == "http://localhost:9942/api/auth/oidc/callback"
    )
    # The exact login page Nexus sends after sign-out: its FRONTEND_URL plus
    # /auth/login.
    public: dict[str, str] = {}
    dev._set_public_hosts(public, 9943, 9942)
    assert (
        spawned["idp"]["ABI_IDP_POST_LOGOUT_REDIRECT_URIS"]
        == public["FRONTEND_URL"] + "/auth/login"
        == "http://localhost:9943/auth/login"
    )
    assert not any(k.startswith("ABI_IDP_") for k in spawned["researcher"])

    # A value the project sets (its own frontend_url) is kept.
    monkeypatch.setenv(
        "ABI_IDP_POST_LOGOUT_REDIRECT_URIS", "https://app.example.com/auth/login"
    )
    dev._start_module(implicit_idp_module(), overlay)
    assert (
        spawned["idp"]["ABI_IDP_POST_LOGOUT_REDIRECT_URIS"]
        == "https://app.example.com/auth/login"
    )


def test_nexus_web_keeps_its_open_key_next_to_nats() -> None:
    """nats has no web page on its client port: `n` opens Nexus web."""
    started = [
        dev._service_spec(name, port)
        for name, port in (("nats", 13042), ("api", 9879), ("nexus-web", 12042))
    ]

    assert dev._open_letter_map(started) == {"a": "api", "n": "nexus-web"}


# =============================================================================
# Commands that load the engine while `abi dev up` runs
# =============================================================================


def _running_dev_project(tmp_path: Path, *, alive: bool = True) -> Path:
    """A project with the overlay `abi dev up` wrote and the api's pid file."""
    (tmp_path / "pyproject.toml").write_text("[tool.uv.sources]\n")
    dev_dir = tmp_path / ".abi" / "dev"
    dev_dir.mkdir(parents=True)
    overlay = dev_dir / "dev.overlay.yaml"
    overlay.write_text('{"nats": null}\n')
    (dev_dir / "instance.json").write_text(
        '{"project_root": "x", "offset": 1, "ports": {"api": 9880}}'
    )
    # PID 1 is alive; a huge pid is not.
    (dev_dir / "api.pid").write_text("1" if alive else "4194000")
    return overlay


def test_commands_use_the_overlay_of_the_running_dev_stack(
    monkeypatch, tmp_path
) -> None:
    overlay = _running_dev_project(tmp_path)
    monkeypatch.setenv("ABI_CONFIG_OVERLAY", "")

    dev.use_running_dev_overlay(["chat"])

    assert Path(dev.os.environ["ABI_CONFIG_OVERLAY"]) == overlay


def test_a_subfolder_of_the_project_uses_the_overlay_too(monkeypatch, tmp_path) -> None:
    overlay = _running_dev_project(tmp_path)
    (tmp_path / "src").mkdir()
    monkeypatch.chdir(tmp_path / "src")
    monkeypatch.setenv("ABI_CONFIG_OVERLAY", "")

    dev.use_running_dev_overlay(["agent", "list"])

    assert Path(dev.os.environ["ABI_CONFIG_OVERLAY"]) == overlay
    assert Path.cwd() == tmp_path / "src"


def test_an_overlay_chosen_by_the_caller_wins(monkeypatch, tmp_path) -> None:
    _running_dev_project(tmp_path)
    monkeypatch.setenv("ABI_CONFIG_OVERLAY", "/somewhere/else.yaml")

    dev.use_running_dev_overlay(["chat"])

    assert dev.os.environ["ABI_CONFIG_OVERLAY"] == "/somewhere/else.yaml"


def test_a_stopped_dev_stack_leaves_its_overlay_alone(monkeypatch, tmp_path) -> None:
    _running_dev_project(tmp_path, alive=False)
    monkeypatch.setenv("ABI_CONFIG_OVERLAY", "")

    dev.use_running_dev_overlay(["chat"])

    assert not dev.os.environ.get("ABI_CONFIG_OVERLAY")


@pytest.mark.parametrize("command", ["dev", "stack", "start", "new", "deploy"])
def test_commands_that_do_not_load_the_engine_keep_their_environment(
    monkeypatch, tmp_path, command: str
) -> None:
    _running_dev_project(tmp_path)
    monkeypatch.setenv("ABI_CONFIG_OVERLAY", "")

    dev.use_running_dev_overlay([command, "up"])

    assert not dev.os.environ.get("ABI_CONFIG_OVERLAY")


def test_outside_a_dev_project_nothing_changes(monkeypatch) -> None:
    monkeypatch.setenv("ABI_CONFIG_OVERLAY", "")

    dev.use_running_dev_overlay(["chat"])

    assert not dev.os.environ.get("ABI_CONFIG_OVERLAY")


def test_a_run_without_nats_has_no_built_in_identity_provider(
    monkeypatch, tmp_path
) -> None:
    # The IdP is a module over NATS: an in-process run neither runs nor lists it.
    monkeypatch.setattr(dev, "load_dev_modules", dict)
    monkeypatch.setattr(dev, "_project_identity", lambda: None)
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path)

    monkeypatch.setattr(dev, "_project_declares_nats", lambda: True)
    assert "idp" in dev._dev_modules()
    assert dev._dev_modules(with_nats=False) == {}

    monkeypatch.setattr(dev, "_project_declares_nats", lambda: False)
    assert dev._dev_modules() == {}
    assert "idp" in dev._dev_modules(with_nats=True)


def test_down_and_status_list_the_idp_of_a_with_nats_run(monkeypatch, tmp_path) -> None:
    """Without the flag, the mode is the one the last `abi dev up` ran in."""
    monkeypatch.setattr(dev, "load_dev_modules", dict)
    monkeypatch.setattr(dev, "_project_identity", lambda: None)
    monkeypatch.setattr(dev, "_project_declares_nats", lambda: False)
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path)
    overlay = tmp_path / dev.DEV_OVERLAY_FILENAME

    overlay.write_text('# generated\n{"nats": {"nats_url": "nats://x"}}\n')
    assert "idp" in dev._dev_modules(strict=False)

    overlay.write_text('# generated\n{"nats": null}\n')
    assert dev._dev_modules(strict=False) == {}

    overlay.write_text("not json")
    assert dev._dev_modules(strict=False) == {}


def test_nexus_web_keeps_to_the_bind_host(monkeypatch, tmp_path) -> None:
    captured: dict = {}
    web = tmp_path / "libs/naas-abi/naas_abi/apps/nexus/apps/web"
    (web / "node_modules").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        dev, "_spawn", lambda spec, cmd, cwd, env: captured.update(cmd=cmd) or 1234
    )
    monkeypatch.setattr(
        dev.shutil, "which", lambda name: "/usr/bin/pnpm" if name == "pnpm" else None
    )

    dev._launch_nexus_web(_spec("nexus-web", PORTS["nexus-web"]), PORTS)

    cmd = captured["cmd"]
    assert cmd[cmd.index("--hostname") + 1] == dev.BIND_HOST == "127.0.0.1"


def test_dev_logs_and_storage_keep_owner_only(monkeypatch, tmp_path) -> None:
    import stat

    monkeypatch.setattr(dev, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev, "_dev_dir", lambda: tmp_path / ".abi" / "dev")
    previous = os.umask(0o022)
    try:
        dev._ensure_storage_layout()
    finally:
        os.umask(previous)
    for folder in (
        tmp_path / "storage",
        tmp_path / ".abi/dev",
        tmp_path / ".abi/dev/logs",
    ):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
