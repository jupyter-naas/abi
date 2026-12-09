"""The node of an enrolled machine (``abi-node``): each command and each refusal,
with no broker and no Docker. ``test_node_server.py`` runs the node against a
real nats-server and the fake gateway."""

from __future__ import annotations

import io
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.version_info < (3, 11):
    pytest.skip(
        "the node needs Python 3.11 (test_node_python.py)", allow_module_level=True
    )
pytest.importorskip("yaml", reason="the node extra: naas-abi-sdk[node]")

from naas_abi_sdk.node import cli, commands, enrol, gateway, policy, state
from naas_abi_sdk.node.state import (
    NodePaths,
    NodeRecord,
    NodeState,
    UnsafeFileError,
)

SDK = Path(__file__).resolve().parents[1] / "naas_abi_sdk"


def fake_key() -> str:
    # Made at run time: no key-shaped literal in the source.
    return "abi_sk_" + "k" + secrets.token_hex(8) + "_" + secrets.token_urlsafe(24)


@pytest.fixture
def paths(tmp_path: Path) -> NodePaths:
    return NodePaths(tmp_path / "config" / "abi-node", tmp_path / "state" / "abi-node")


def record(**changes: object) -> NodeRecord:
    values: dict[str, object] = {
        "api_url": "https://api.example.test",
        "nats_url": "wss://api.example.test/nats",
        "machine_id": "mch_01",
        "name": "laptop",
        "account_id": "sa_01ABC",
        "account_name": "machine/laptop-abc123",
        "subject_prefix": "abi.node.01ABC",
        "key_id": "k01",
        "owner": "usr_1",
    }
    values.update(changes)
    return NodeRecord(**values)  # type: ignore[arg-type]


def enrolled(paths: NodePaths) -> tuple[NodeState, str]:
    node = NodeState(paths)
    key = fake_key()
    node.save_key(key)
    node.save_record(record())
    return node, key


class FakeGateway:
    """A LocalGateway stand-in: never running, Docker answers."""

    container = "abi-node-gateway"
    address = "127.0.0.1:17680"

    def __init__(self, running: bool = False) -> None:
        self._running = running
        self.stopped = False
        self.removed: list[str] | None = None

    def check_docker(self) -> str:
        return "27.0"

    def running(self) -> bool:
        return self._running

    def stop(self) -> bool:
        self.stopped = True
        return True

    def remove(self, used=()) -> str:
        self.removed = list(used)
        return "0 sandbox container(s), 1 volume(s), 3 image(s)"


def context(paths: NodePaths, stdin: str = "", gw: FakeGateway | None = None, **kw):
    out, err = io.StringIO(), io.StringIO()
    the_gateway = gw or FakeGateway()
    ctx = commands.Context(
        paths,
        out,
        err,
        io.StringIO(stdin),
        gateway_factory=lambda p, r: the_gateway,  # type: ignore[arg-type,return-value]
        **kw,
    )
    return ctx, out, err


# -- files and modes ----------------------------------------------------------------


def test_default_folders_follow_xdg_on_linux_and_application_support_on_macos(tmp_path):
    home = tmp_path / "home"
    linux = state.default_paths({}, "linux", home)
    assert linux.config_dir == home / ".config" / "abi-node"
    assert linux.state_dir == home / ".local" / "state" / "abi-node"
    xdg = state.default_paths(
        {"XDG_CONFIG_HOME": "/c", "XDG_STATE_HOME": "/s"}, "linux", home
    )
    assert (xdg.config_dir, xdg.state_dir) == (Path("/c/abi-node"), Path("/s/abi-node"))
    mac = state.default_paths({"XDG_CONFIG_HOME": "/c"}, "darwin", home)
    folder = home / "Library" / "Application Support" / "abi-node"
    assert (mac.config_dir, mac.state_dir) == (folder, folder)


def test_every_file_is_0600_and_every_folder_0700(paths):
    node, _ = enrolled(paths)
    node.save_credential(
        "ANTHROPIC_API_KEY",
        "v-" + secrets.token_hex(8),
        "abi-claude-code",
        "ANTHROPIC_API_KEY",
    )
    for path in paths.private_files():
        assert path.stat().st_mode & 0o777 == 0o600, path
    for folder in (paths.config_dir, paths.credentials_dir):
        assert folder.stat().st_mode & 0o777 == 0o700, folder
    node.check()


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660])
def test_a_key_another_user_may_read_is_refused(paths, mode):
    node, _ = enrolled(paths)
    os.chmod(paths.key_file, mode)
    with pytest.raises(UnsafeFileError, match="chmod 600"):
        node.check()
    with pytest.raises(UnsafeFileError):
        node.key()


def test_a_folder_another_user_may_open_is_refused(paths):
    node, _ = enrolled(paths)
    os.chmod(paths.config_dir, 0o755)
    with pytest.raises(UnsafeFileError, match="chmod 700"):
        node.check()


def test_a_symbolic_link_in_place_of_the_key_is_refused(paths, tmp_path):
    node, _ = enrolled(paths)
    target = tmp_path / "elsewhere"
    target.write_text("x")
    os.chmod(target, 0o600)
    paths.key_file.unlink()
    paths.key_file.symlink_to(target)
    with pytest.raises(UnsafeFileError, match="symbolic link"):
        node.check()


def test_up_stops_on_a_bad_file_mode_before_anything_starts(paths):
    enrolled(paths)
    os.chmod(paths.node_file, 0o644)
    ctx, _out, err = context(paths)
    assert commands.main(["up"], ctx) == cli.EXIT_FAILED
    assert "chmod 600" in err.getvalue()
    assert not paths.lock_file.exists()


def test_a_second_node_on_the_same_folders_stops(paths):
    with state.single_node(paths):
        assert state.running_node(paths) == os.getpid()
        with (
            pytest.raises(state.NodeStateError, match="Another abi-node"),
            state.single_node(paths),
        ):
            pass
    assert state.running_node(paths) is None


# -- enrol ------------------------------------------------------------------------


def answer(key: str) -> dict[str, object]:
    return {
        "key": key,
        "key_id": "k01",
        "machine_id": "mch_01",
        "account_name": "machine/laptop-abc123",
        "nats_url": "wss://api.example.test/nats",
        "subject_prefix": "abi.node.01ABC",
        "machine": {
            "id": "mch_01",
            "owner": "usr_1",
            "name": "laptop",
            "account_id": "sa_01ABC",
            "account_name": "machine/laptop-abc123",
            "subject_prefix": "abi.node.01ABC",
        },
    }


def test_enrol_keeps_the_key_0600_and_never_prints_it(paths, monkeypatch):
    key = fake_key()
    sent: list[tuple[str, dict[str, object]]] = []

    def post(url: str, body: bytes) -> tuple[int, bytes]:
        sent.append((url, json.loads(body)))
        return 201, json.dumps(answer(key)).encode()

    monkeypatch.setattr(enrol, "_post", post)
    monkeypatch.setattr(
        commands, "enrol", lambda *a, **k: enrol.enrol(*a, **k, post=post)
    )
    ctx, out, err = context(paths)
    code = commands.main(
        [
            "enrol",
            "https://api.example.test/",
            "--code",
            "ab12cd34",
            "--name",
            "laptop",
        ],
        ctx,
    )
    assert code == 0, err.getvalue()
    url, body = sent[0]
    assert url == "https://api.example.test/api/machines/enrol"
    assert body["code"] == "AB12-CD34" and body["name"] == "laptop"
    assert set(body) == {"code", "name", "os", "arch", "node_version"}
    assert key not in out.getvalue() + err.getvalue()
    assert paths.key_file.read_text().strip() == key
    assert paths.key_file.stat().st_mode & 0o777 == 0o600
    saved = NodeState(paths).record()
    assert saved.account_id == "sa_01ABC" and saved.subject_token == "01ABC"
    assert key.encode() not in paths.node_file.read_bytes()


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (429, b"{}", "Too many attempts"),
        (404, b"{}", "no machine enrolment"),
        (
            400,
            b'{"detail": {"code": "ENROL_REFUSED", "message": "Bad or used code"}}',
            "Bad or used code",
        ),
    ],
)
def test_enrol_refusals_say_why(paths, status, body, message):
    with pytest.raises(enrol.EnrolError, match=message):
        enrol.enrol(
            NodeState(paths),
            "https://api.example.test",
            "AB12-CD34",
            name="laptop",
            post=lambda url, data: (status, body),
        )
    assert not paths.key_file.exists()


@pytest.mark.parametrize("code", ["", "ABC", "AB12-CD3!", "AB12-CD345"])
def test_enrol_refuses_a_bad_code_before_any_call(paths, code):
    with pytest.raises(enrol.EnrolError, match="XXXX-XXXX"):
        enrol.enrol(
            NodeState(paths), "https://api.example.test", code, post=pytest.fail
        )


@pytest.mark.parametrize(
    "url", ["ftp://x", "api.example.test", "https://u:p@x", "https://x?a=1"]
)
def test_enrol_refuses_a_bad_api_url(paths, url):
    with pytest.raises(enrol.EnrolError):
        enrol.enrol(NodeState(paths), url, "AB12-CD34", post=pytest.fail)


def test_enrol_takes_plain_http_only_to_this_machine(paths):
    with pytest.raises(enrol.EnrolError, match="only for this machine"):
        enrol.enrol(
            NodeState(paths), "http://api.example.test", "AB12-CD34", post=pytest.fail
        )
    for url in (
        "http://127.0.0.1:9879",
        "http://localhost:8000/",
        "http://[::1]:8000",
        "http://api.localhost",
    ):
        assert enrol.api_base(url) == url.rstrip("/")


@pytest.mark.parametrize(
    ("nats_url", "kept"),
    [
        ("ws://api.example.test/nats", False),
        ("nats://api.example.test:4222", False),
        ("ws://127.0.0.1:8443/nats", True),
        ("wss://api.example.test/nats", True),
    ],
)
def test_enrol_refuses_a_broker_url_in_clear_to_another_host(paths, nats_url, kept):
    key = fake_key()
    body = json.dumps({**answer(key), "nats_url": nats_url}).encode()

    def go() -> object:
        return enrol.enrol(
            NodeState(paths),
            "https://api.example.test",
            "AB12-CD34",
            name="laptop",
            post=lambda url, data: (201, body),
        )

    if kept:
        assert go().nats_url == nats_url  # type: ignore[attr-defined]
        assert paths.key_file.exists()
    else:
        with pytest.raises(enrol.EnrolError, match="in clear"):
            go()
        assert not paths.key_file.exists()


class GatewayDown(Exception):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (GatewayDown("gateway not ready", "UNAVAILABLE"), "UNAVAILABLE: gateway"),
        (RuntimeError("nats: no servers available"), "RuntimeError: nats: no"),
    ],
)
def test_an_unexpected_error_is_one_line_not_a_traceback(
    paths, monkeypatch, error, shown
):
    def fails(ctx, args):
        raise error

    monkeypatch.setitem(commands.COMMANDS, "status", fails)
    ctx, _out, err = context(paths)
    assert commands.main(["status"], ctx) == cli.EXIT_FAILED
    assert err.getvalue().startswith("abi-node: ")
    assert shown in err.getvalue()
    assert "Traceback" not in err.getvalue()


def test_enrol_twice_is_refused(paths):
    enrolled(paths)
    with pytest.raises(enrol.EnrolError, match="enrolled already"):
        enrol.enrol(NodeState(paths), "https://x.test", "AB12-CD34", post=pytest.fail)


def test_a_host_name_becomes_a_machine_name():
    assert enrol.clean_name("Adas-MacBook-Pro.local") == "adas-macbook-pro"
    assert enrol.clean_name("__") == "machine"
    with pytest.raises(enrol.EnrolError):
        enrol.check_name("Bad Name")


# -- credentials -------------------------------------------------------------------


def test_credential_add_reads_stdin_keeps_it_0600_and_lists_names_only(paths):
    enrolled(paths)
    value = "sk-" + secrets.token_urlsafe(24)
    ctx, out, err = context(paths, stdin=value + "\n")
    assert commands.main(["credential", "add", "ANTHROPIC_API_KEY"], ctx) == 0, (
        err.getvalue()
    )
    stored = paths.credentials_dir / "ANTHROPIC_API_KEY"
    assert stored.read_text() == value
    assert stored.stat().st_mode & 0o777 == 0o600
    index = NodeState(paths).credentials()
    assert index == {
        "ANTHROPIC_API_KEY": {
            "profile": "abi-claude-code",
            "env_var": "ANTHROPIC_API_KEY",
            "registered": "no",
        }
    }
    ctx2, out2, err2 = context(paths)
    assert commands.main(["credential", "list"], ctx2) == 0
    listed = out2.getvalue()
    assert "ANTHROPIC_API_KEY" in listed and "abi-claude-code" in listed
    for text in (out.getvalue(), err.getvalue(), listed, err2.getvalue()):
        assert value not in text
    assert value not in paths.credentials_index.read_text()


def test_credential_add_takes_no_value_from_the_command_line(paths):
    enrolled(paths)
    ctx, _, err = context(paths)
    with pytest.raises(SystemExit):
        commands.main(["credential", "add", "ANTHROPIC_API_KEY", "--value", "x"], ctx)
    assert commands.main(["credential", "add", "ANTHROPIC_API_KEY"], ctx) == 1
    assert "No value on stdin" in err.getvalue()


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["credential", "add", "my key"], "Bad credential name"),
        (["credential", "add", "GITHUB_TOKEN"], "No default profile"),
        (
            ["credential", "add", "work", "--profile", "abi-claude-code"],
            "reads ANTHROPIC_API_KEY, not work",
        ),
        (["credential", "add", "w", "--env-var", "1BAD"], "not a variable name"),
        (
            [
                "credential",
                "add",
                "X",
                "--env-var",
                "OPENAI_API_KEY",
                "--profile",
                "abi-claude-code",
            ],
            "reads ANTHROPIC_API_KEY",
        ),
        (
            [
                "credential",
                "add",
                "X",
                "--env-var",
                "OPENAI_API_KEY",
                "--profile",
                "nope",
            ],
            "Unknown profile",
        ),
    ],
)
def test_credential_add_refusals(paths, argv, message):
    enrolled(paths)
    ctx, _, err = context(paths, stdin="value\n")
    assert commands.main(argv, ctx) == 1
    assert message in err.getvalue()
    assert not paths.credentials_dir.exists() or not any(
        paths.credentials_dir.iterdir()
    )


def test_credential_with_its_own_name_and_variable(paths):
    enrolled(paths)
    ctx, _, err = context(paths, stdin="v\n")
    argv = ["credential", "add", "work-openrouter", "--env-var", "OPENROUTER_API_KEY"]
    assert commands.main(argv, ctx) == 0, err.getvalue()
    assert (
        NodeState(paths).credentials()["work-openrouter"]["profile"] == "abi-opencode"
    )


def test_credential_remove(paths):
    node, _ = enrolled(paths)
    node.save_credential(
        "ANTHROPIC_API_KEY", "v", "abi-claude-code", "ANTHROPIC_API_KEY"
    )
    ctx, _out, _ = context(paths)
    assert commands.main(["credential", "remove", "ANTHROPIC_API_KEY"], ctx) == 0
    assert NodeState(paths).credentials() == {}
    assert not (paths.credentials_dir / "ANTHROPIC_API_KEY").exists()
    assert commands.main(["credential", "remove", "ANTHROPIC_API_KEY"], ctx) == 1


def test_direct_credentials_are_the_named_ones_by_their_variable(paths):
    node, _ = enrolled(paths)
    node.save_credential("work", "v1", "abi-opencode", "OPENROUTER_API_KEY")
    env = commands.credential_env(node)
    assert env(["work"]) == {"OPENROUTER_API_KEY": "v1"}
    with pytest.raises(LookupError, match="other"):
        env(["work", "other"])


# -- status, down, remove -------------------------------------------------------------


def test_status_never_shows_the_key(paths):
    _, key = enrolled(paths)
    ctx, out, _ = context(paths)
    assert commands.main(["status"], ctx) == 0
    text = out.getvalue()
    assert "laptop" in text and "machine/laptop-abc123" in text and "stopped" in text
    assert key not in text


def test_status_when_not_enrolled(paths):
    ctx, out, _ = context(paths)
    assert commands.main(["status"], ctx) == 1
    assert "Not enrolled" in out.getvalue()


def test_down_stops_the_gateway(paths):
    enrolled(paths)
    gw = FakeGateway(running=True)
    ctx, _out, _ = context(paths, gw=gw)
    assert commands.main(["down"], ctx) == 0
    assert gw.stopped


def test_down_stops_a_running_node(paths, tmp_path):
    enrolled(paths)
    script = (
        "import signal, sys, time\n"
        "from pathlib import Path\n"
        "from naas_abi_sdk.node.state import NodePaths, single_node\n"
        f"paths = NodePaths(Path({str(paths.config_dir)!r}), Path({str(paths.state_dir)!r}))\n"
        "signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
        "with single_node(paths):\n"
        "    print('ready', flush=True)\n"
        "    time.sleep(60)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True
    )
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
        assert state.running_node(paths) == child.pid
        gw = FakeGateway(running=True)
        ctx, out, _ = context(paths, gw=gw)
        assert commands.main(["down"], ctx) == 0
        assert "Node stopped" in out.getvalue()
        assert child.wait(timeout=10) == 0
    finally:
        child.kill()


def test_remove_asks_to_confirm_without_a_terminal(paths):
    enrolled(paths)
    ctx, _, err = context(paths)
    assert commands.main(["remove"], ctx) == 1
    assert "--yes" in err.getvalue()
    assert paths.key_file.exists()


def test_remove_revokes_the_key_and_deletes_everything(paths):
    node, key = enrolled(paths)
    node.save_credential(
        "ANTHROPIC_API_KEY", "v", "abi-claude-code", "ANTHROPIC_API_KEY"
    )
    image = "ghcr.io/example/agent@sha256:" + "b" * 64
    node.note_image(image)
    revoked: list[str] = []

    class Transport:
        def __init__(self, record: NodeRecord, used: str, **options: object) -> None:
            assert used == key
            self.record = record

        async def connect(self) -> None:
            return None

        async def call(self, method: str, request, response_type):
            assert method == "abi.iam.v1.revoke_key"
            assert request.principal_id == "sa_01ABC"
            revoked.append(request.key_id)
            return response_type()

        async def close(self) -> None:
            return None

    gw = FakeGateway()
    ctx, out, err = context(paths, gw=gw, transport_factory=Transport)
    assert commands.main(["remove", "--yes"], ctx) == 0, err.getvalue()
    assert revoked == ["k01"]
    assert gw.removed == [image]  # the images its sandboxes used go too
    assert not paths.config_dir.exists() and not paths.state_dir.exists()
    assert key not in out.getvalue() + err.getvalue()


def test_remove_refuses_while_the_node_runs(paths):
    enrolled(paths)
    ctx, _, err = context(paths)
    with state.single_node(paths):
        assert commands.main(["remove", "--yes"], ctx) == 1
    assert "abi-node down" in err.getvalue()


# -- the gateway ----------------------------------------------------------------------


class Docker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[0] == "inspect" or (args[0] == "volume" and args[1] == "inspect"):
            return SimpleNamespace(returncode=1, stdout="", stderr="no such object")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_the_gateway_runs_pinned_on_loopback_with_no_telemetry(paths, monkeypatch):
    docker = Docker()
    gw = gateway.LocalGateway(
        paths, "mch_01", port=17999, prefix="t-abi-node-", run=docker, platform="linux"
    )
    monkeypatch.setattr(gw, "ensure_tls", lambda: None)
    assert gw.start()
    run = next(c for c in docker.calls if c[0] == "run")
    assert gateway.GATEWAY_IMAGE in run and "@sha256:" in gateway.GATEWAY_IMAGE
    assert "127.0.0.1:17999:17999" in run
    assert "OPENSHELL_TELEMETRY_ENABLED=false" in run
    assert "abi.node.machine=mch_01" in run
    assert "t-abi-node-gateway-state:/var/lib/abi-node" in run
    volume = next(c for c in docker.calls if c[:2] == ["volume", "create"])
    assert "abi.node=true" in volume
    config = paths.gateway_dir / "gateway.toml"
    assert config.stat().st_mode & 0o777 == 0o600
    text = config.read_text()
    assert "17999" in text and "mtls_auth" in text
    # Its SQLite database is under XDG_STATE_HOME: on the named volume.
    assert "XDG_STATE_HOME=/var/lib/abi-node/state" in run
    for image in (gateway.SUPERVISOR_IMAGE, gateway.SANDBOX_RUNTIME_IMAGE):
        assert "@sha256:" in image


def test_docker_missing_is_a_clear_error(paths):
    gw = gateway.LocalGateway(
        paths,
        "mch_01",
        run=lambda a: SimpleNamespace(returncode=1, stdout="", stderr="Cannot connect"),
    )
    with pytest.raises(gateway.GatewayError, match="start Docker"):
        gw.check_docker()


@pytest.mark.parametrize(
    ("settings", "outcome"),
    [
        ({"HostNetworkingEnabled": False}, "refused"),
        ({"HostNetworkingEnabled": True}, None),
        ({}, "refused"),
    ],
)
def test_macos_needs_docker_desktop_host_networking(
    paths, tmp_path, monkeypatch, settings, outcome
):
    monkeypatch.delenv("ABI_NODE_SKIP_HOST_NETWORK_CHECK", raising=False)
    home = tmp_path / "home"
    store = (
        home
        / "Library"
        / "Group Containers"
        / "group.com.docker"
        / "settings-store.json"
    )
    store.parent.mkdir(parents=True)
    store.write_text(json.dumps(settings))
    gw = gateway.LocalGateway(
        paths, "mch_01", run=Docker(), platform="darwin", home=home
    )
    if outcome == "refused":
        with pytest.raises(gateway.GatewayError, match="host networking"):
            gw.check_host_networking()
    else:
        assert gw.check_host_networking() is None


def test_macos_without_docker_desktop_settings_warns(paths, tmp_path, monkeypatch):
    monkeypatch.delenv("ABI_NODE_SKIP_HOST_NETWORK_CHECK", raising=False)
    gw = gateway.LocalGateway(
        paths, "mch_01", run=Docker(), platform="darwin", home=tmp_path
    )
    assert "host networking" in (gw.check_host_networking() or "")


# -- the network policy -----------------------------------------------------------


def test_no_policy_is_no_egress():
    assert policy.parse_policy(b"").rules() == []


def test_the_allowed_rules_are_the_engines_and_blocked_names_provider_hosts():
    # The engine composed "allowed" with its blocks and their ports (a block
    # on :443 keeps a rule on :22): the node does not filter it again.
    raw = {
        "allowed": [
            {"host": "pypi.org", "binaries": ["/usr/bin/python3"]},
            {
                "host": "git.example.org",
                "port": 22,
                "protocol": "tcp",
                "access": "full",
                "binaries": ["/usr/bin/ssh"],
            },
        ],
        "blocked": ["*.example.org"],
    }
    parsed = policy.parse_policy(json.dumps(raw).encode())
    assert [(r.host, r.port) for r in parsed.rules()] == [
        ("pypi.org", 443),
        ("git.example.org", 22),
    ]
    assert parsed.blocks("api.example.org") and not parsed.blocks("example.org")


def test_the_address_ranges_limit_every_rule_and_a_wildcard_host_is_kept():
    raw = {
        "allowed": [
            {"host": "*.cdn.example.com", "binaries": ["/**"], "name": "abi_ws_1"},
            {
                "host": "pypi.org",
                "binaries": ["/usr/bin/python3"],
                "allowed_ips": ["151.101.0.0/16"],
            },
        ],
        "blocked": [],
        "allowed_ips": ["8.0.0.0/7", "2000::/3"],
    }
    parsed = policy.parse_policy(json.dumps(raw).encode())
    wildcard, pypi = parsed.rules()
    assert wildcard.host == "*.cdn.example.com"
    assert wildcard.allowed_ips == ("8.0.0.0/7", "2000::/3")
    assert pypi.allowed_ips == ("151.101.0.0/16",)  # its own


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"[]",
        b'{"allow": []}',
        b'{"blocked": ["bad host"]}',
        b'{"allowed": [{"host": "x"}]}',
        # A limit the node does not know is never left out in silence.
        b'{"allowed": [{"host": "x", "binaries": ["/b"], "public_only": true}]}',
        b'{"allowed_ips": ["not a range"]}',
        b'{"allowed_ips": "8.0.0.0/7"}',
        b'{"allowed": [{"host": "x", "binaries": ["/b"], "allowed_ips": ["999.0.0.0/8"]}]}',
    ],
)
def test_a_policy_the_node_cannot_read_is_refused(data):
    with pytest.raises(policy.PolicyError):
        policy.parse_policy(data)


# -- no core ------------------------------------------------------------------------


def test_the_sdk_imports_no_naas_abi_core():
    for path in SDK.rglob("*.py"):
        for line in path.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith(("import ", "from ")):
                assert "naas_abi_core" not in stripped, f"{path}: {stripped}"
    script = (
        "import sys\n"
        "import naas_abi_sdk.node.commands, naas_abi_sdk.node.server\n"
        "import naas_abi_sdk.node.jailed, naas_abi_sdk.node.direct\n"
        "import naas_abi_sdk.openshell\n"
        "bad = sorted(m for m in sys.modules if m.split('.')[0] == 'naas_abi_core')\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", script], check=True)


def test_a_running_gateway_is_kept_unless_its_tls_or_configuration_changed(
    paths, monkeypatch
):
    class Running(Docker):
        def __call__(self, args):
            self.calls.append(list(args))
            if args[0] == "inspect":
                return SimpleNamespace(returncode=0, stdout="true", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

    docker = Running()
    gw = gateway.LocalGateway(paths, "mch_01", run=docker, platform="linux")
    made = iter([True, False, False])
    monkeypatch.setattr(gw, "ensure_tls", lambda: next(made))
    assert gw.start()  # new TLS material: started again
    assert ["rm", "-f", gw.container] in docker.calls
    docker.calls.clear()
    assert not gw.start()  # nothing changed: kept
    assert not any(c[0] in ("rm", "run") for c in docker.calls)
    gw.port = 17999
    assert gw.start()  # a new configuration: started again
