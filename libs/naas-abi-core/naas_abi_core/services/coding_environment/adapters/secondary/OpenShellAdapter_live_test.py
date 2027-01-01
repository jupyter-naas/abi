"""The OpenShell adapter against a real gateway and a real Forgejo.

Skipped unless ``OPENSHELL_LIVE_TEST=1``. It needs an OpenShell gateway with the
Docker driver on this host (the leak checks read the sandbox's container from
the host, with ``docker``), a Forgejo, and an image of the agent sandbox pinned
by digest. Settings, by environment variable:

- ``OPENSHELL_LIVE_GATEWAY``: ``host:port`` of the gateway;
- ``OPENSHELL_LIVE_TLS_DIR``: its client bundle (``ca.crt``,
  ``client/tls.crt``, ``client/tls.key``);
- ``OPENSHELL_LIVE_IMAGE``: ``<name>@sha256:<digest>``;
- ``OPENSHELL_LIVE_FORGE_URL``: the Forgejo as this host reaches it, and
  ``OPENSHELL_LIVE_FORGE_SANDBOX_URL`` as a sandbox reaches it;
  ``OPENSHELL_LIVE_FORGE_ADMIN_TOKEN``: an admin token of that Forgejo;
- ``OPENSHELL_LIVE_DOTENV`` and ``OPENSHELL_LIVE_MODEL_KEY``: a dotenv file and
  the name of an Anthropic API key in it, granted to the sandbox.

``test_live_nothing_of_its_owner_runs_in_a_held_sandbox`` needs only the
gateway, its client bundle and an image with ``python3``.

The tests print what they checked, never a value.
"""

from __future__ import annotations

import asyncio
import io
import os
import subprocess  # nosec B404 - docker, for the leak checks
import tarfile
import time
from pathlib import Path
from typing import Any

import pytest

LIVE = os.environ.get("OPENSHELL_LIVE_TEST") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="OPENSHELL_LIVE_TEST is not 1")

TLS_KEYS = {
    "OPENSHELL_CA_CERT": "ca.crt",
    "OPENSHELL_CLIENT_CERT": "client/tls.crt",
    "OPENSHELL_CLIENT_KEY": "client/tls.key",
}
CURL_PROFILE = {
    "id": "abi-live-anthropic",
    "display_name": "Anthropic API (live test)",
    "category": "inference",
    "credentials": [
        {
            "name": "api_key",
            "env_vars": ["ANTHROPIC_API_KEY"],
            "required": True,
            "auth_style": "header",
            "header_name": "x-api-key",
        }
    ],
    "endpoints": [
        {
            "host": "api.anthropic.com",
            "port": 443,
            "protocol": "rest",
            "access": "read-only",
            "enforcement": "enforce",
        }
    ],
    "binaries": ["/usr/bin/curl"],
}


def _say(what: str) -> None:
    print(f"[live] {what}", flush=True)


def _docker(*args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(  # nosec B603 B607 - fixed docker arguments
        ["docker", *args], input=stdin, capture_output=True, check=True
    ).stdout


def _workload(sandbox: str) -> str:
    lines = _docker(
        "ps",
        "--filter",
        f"label=openshell.ai/sandbox-name={sandbox}",
        "--format",
        '{{.ID}} {{.Label "openshell.ai/isolation-role"}}',
    ).decode()
    found = [line.split()[0] for line in lines.splitlines() if "supervisor" not in line]
    assert len(found) == 1, lines
    return found[0]


def _files_holding(container: str, value: bytes) -> list[str]:
    """Files of the sandbox (where a process can write, and /etc) that hold
    ``value``: read from the host, so the value never enters the sandbox."""
    archive = _docker(
        "exec",
        "-u",
        "0",
        container,
        "sh",
        "-c",
        "tar -C / -cf - sandbox tmp var/tmp etc home root run 2>/dev/null; true",
    )
    holding = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r|") as tar:
        for member in tar:
            if member.isfile():
                data = tar.extractfile(member)
                if data is not None and value in data.read():
                    holding.append(member.name)
    return holding


def _environs_holding(container: str, value: bytes) -> int:
    """Processes of the sandbox's container whose environment holds ``value``
    (all of them, read as root from the host)."""
    dump = _docker(
        "exec",
        "-u",
        "0",
        container,
        "sh",
        "-c",
        'for f in /proc/[0-9]*/environ; do cat "$f" 2>/dev/null; echo; echo @@END@@; done',
    )
    return sum(value in block for block in dump.split(b"@@END@@"))


async def _run(
    ce: Any, env_id: str, argv: list[str], **kw: Any
) -> tuple[bytes, int | None]:
    process = await ce.open_process(workspace_id=env_id, argv=argv, **kw)
    out = b""
    while (item := await process.read()) is not None:
        out += item.data
    return out, process.exit_code


def test_live_sandbox_clone_grant_egress_processes_and_delete() -> None:
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        WorkspaceNotFoundError,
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
    from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
        ForgejoAdapter,
    )
    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )
    from naas_abi_sdk.openshell import profile_message
    from naas_abi_sdk.openshell import stubs as _openshell

    env = os.environ
    model_key = env["OPENSHELL_LIVE_MODEL_KEY"]
    tls_dir = Path(env["OPENSHELL_LIVE_TLS_DIR"])

    # -- services, as an engine wires them ----------------------------------------
    iam = contract_iam()
    h = IAMHarness(iam)
    tls = MemorySecrets()
    for key, path in TLS_KEYS.items():
        tls.values[key] = (tls_dir / path).read_text()
    secret = wire(
        Secret(
            [
                tls,
                DotenvSecretSecondaryAdaptor(
                    path=env["OPENSHELL_LIVE_DOTENV"], read_only=True
                ),
            ]
        ),
        iam,
    )
    forge = ForgejoAdapter(
        base_url=env["OPENSHELL_LIVE_FORGE_URL"],
        admin_token=env["OPENSHELL_LIVE_FORGE_ADMIN_TOKEN"],
    )
    minted: list[Any] = []

    class Recording(SourceControlService):
        """Keeps what it minted, so the test can look for it."""

        def mint_revocable_git_token(self, *, user_id: str | None = None) -> Any:
            token = super().mint_revocable_git_token(user_id=user_id)
            minted.append(token)
            return token

    source_control = wire(Recording(forge), iam)
    adapter = OpenShellAdapter(
        gateway=env["OPENSHELL_LIVE_GATEWAY"],
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        server_name="127.0.0.1",
        templates=[{"id": "agents", "image": env["OPENSHELL_LIVE_IMAGE"]}],
        egress=[
            {
                "host": "example.com",
                "binaries": ["/usr/bin/curl"],
                "access": "read-only",
            }
        ],
        git_url=env["OPENSHELL_LIVE_FORGE_SANDBOX_URL"],
    )
    ce = wire(
        CodingEnvironmentService(adapter),
        iam,
        secret=secret,
        source_control=source_control,
    )

    alice = h.user("alice-live")
    h.grant(
        alice.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
        statement("Allow", ["secret:Use"], [f"abi:secret:secret/{model_key}"]),
    )
    as_alice = h.context(actor="api", on_behalf_of=alice)  # Nexus, for alice
    suffix = str(int(time.time()))[-6:]
    username = f"ose-live-alice-{suffix}"
    with use_call_context(as_alice):
        source_control.ensure_user(email=f"{username}@example.com", username=username)
    forge.ensure_repo(owner=username, name="proj", private=True, auto_init=True)
    forge.ensure_repo(owner=username, name="other", private=True, auto_init=True)
    _say(f"forge user {username} and private repositories proj and other made")

    env_id = None
    try:
        # -- provision: digest-pinned image, private clone with a minted token ---------
        with use_call_context(as_alice):
            ce.ensure_user(email="alice@example.com", username="alice")
            status = ce.provision(
                template_id="agents",
                name=f"live-{suffix}",
                repository=f"{username}/proj",
            )
        env_id = status.id
        _say(
            f"sandbox {env_id} {status.phase} from {env['OPENSHELL_LIVE_IMAGE'].split('@')[1][:19]}..."
        )
        (token,) = minted
        workspace, sandbox = env_id.split(".")
        container = _workload(sandbox)

        with use_call_context(as_alice):
            out, code = asyncio.run(
                _run(
                    ce,
                    env_id,
                    [
                        "sh",
                        "-c",
                        "git -C /sandbox/proj log --oneline | head -1; ls /sandbox/proj",
                    ],
                )
            )
        assert code == 0 and b"README" in out, out
        _say(f"clone: {out.decode().splitlines()[0]} ... README present")

        # -- git opens that repository, and no other of the same person ------------
        def git(*argv: str) -> tuple[bytes, int | None]:
            with use_call_context(as_alice):
                return asyncio.run(
                    _run(ce, env_id, ["git", "-C", "/sandbox/proj", *argv])
                )

        place = f"{env['OPENSHELL_LIVE_FORGE_SANDBOX_URL'].rstrip('/')}/{username}"
        assert git("fetch", "origin")[1] == 0
        assert git("push", "origin", "HEAD:refs/heads/from-the-sandbox")[1] == 0
        for address in ("proj.git", "proj"):
            assert git("ls-remote", f"{place}/{address}")[1] == 0, address
        for address in ("other.git", "other", "proj.git/../other.git"):
            assert git("ls-remote", f"{place}/{address}")[1] != 0, address
        assert git("push", f"{place}/other.git", "HEAD:refs/heads/x")[1] != 0
        names = [b.name for b in forge.list_branches(repo_id=f"{username}/other")]
        assert names == ["main"]
        assert "from-the-sandbox" in [
            b.name for b in forge.list_branches(repo_id=f"{username}/proj")
        ]
        _say("git: fetch and push of proj work; other is refused, by each address")
        with use_call_context(as_alice):
            out, _ = asyncio.run(
                _run(
                    ce,
                    env_id,
                    [
                        "sh",
                        "-c",
                        'case "$ABI_GIT_TOKEN" in openshell:resolve:env:*) echo placeholder;; *) echo other;; esac',
                    ],
                )
            )
        assert out == b"placeholder\n"
        files = _files_holding(container, token.token.encode())
        environs = _environs_holding(container, token.token.encode())
        assert files == [] and environs == 0
        _say(
            f"git token: sandbox sees a placeholder; real token in {len(files)} files, {environs} environ"
        )

        # -- egress -------------------------------------------------------------------------
        curl = 'curl -s -o /dev/null -w "%{http_code}" --max-time 15 '
        with use_call_context(as_alice):
            allowed, _ = asyncio.run(
                _run(ce, env_id, ["sh", "-c", curl + "https://example.com"])
            )
            denied, _ = asyncio.run(
                _run(ce, env_id, ["sh", "-c", curl + "https://github.com"])
            )
            _wrong_binary, wb_code = asyncio.run(
                _run(
                    ce,
                    env_id,
                    [
                        "python3",
                        "-c",
                        "import urllib.request as u; u.urlopen('https://example.com', timeout=10)",
                    ],
                )
            )
        assert allowed == b"200" and denied != b"200" and wb_code != 0
        _say(
            f"egress: example.com {allowed.decode()}, github.com {denied.decode()}, python3 to example.com exit {wb_code}"
        )

        # -- the model key, granted by name ---------------------------------------------------
        pb, spb = _openshell()[1], _openshell()[4]
        adapter._rpc(
            "ImportProviderProfiles",
            pb.ImportProviderProfilesRequest(
                workspace_scope=adapter._selector(workspace),
                profiles=[
                    pb.ProviderProfileImportItem(
                        profile=profile_message(pb, spb, CURL_PROFILE), source="live"
                    )
                ],
            ),
        )
        with use_call_context(as_alice):
            grant = ce.grant_secret(
                workspace_id=env_id, key=model_key, profile="abi-live-anthropic"
            )
            seen, _ = asyncio.run(
                _run(
                    ce,
                    env_id,
                    ["sh", "-c", 'printf %s "$ANTHROPIC_API_KEY" | cut -c1-22'],
                )
            )
            models, _ = asyncio.run(
                _run(
                    ce,
                    env_id,
                    [
                        "sh",
                        "-c",
                        curl
                        + '-H "x-api-key: $ANTHROPIC_API_KEY" -H "anthropic-version: 2023-06-01" https://api.anthropic.com/v1/models',
                    ],
                )
            )
            with pytest.raises(Exception):
                secret.get(model_key)  # alice may use the key, not read it
        value = secret.adapters[1].get(model_key)
        assert value
        files = _files_holding(container, value.encode())
        environs = _environs_holding(container, value.encode())
        del value
        assert (
            seen.strip() == b"openshell:resolve:env:"
            and models == b"200"
            and files == []
            and environs == 0
        )
        _say(
            f"grant {grant.provider}: sandbox sees {seen.decode().strip()}...; GET /v1/models {models.decode()}; real key in {len(files)} files, {environs} environ"
        )

        # -- processes ------------------------------------------------------------------------
        async def processes() -> tuple[bytes, int | None, bool, bool, bytes]:
            cat = await ce.open_process(workspace_id=env_id, argv=["cat"])
            await cat.write(b"ping\n")
            await cat.close_stdin()
            echoed = b""
            while (item := await cat.read()) is not None:
                echoed += item.data
            child = await ce.open_process(
                workspace_id=env_id,
                argv=[
                    "sh",
                    "-c",
                    "setsid sleep 600 >/dev/null 2>&1 </dev/null & echo $!; sleep 600",
                ],
            )
            first = await child.read()
            assert first is not None
            pid = first.data.decode().split()[0]
            # Another exec may signal the child, not read its environment.
            probe = f"kill -0 {pid} 2>/dev/null && echo alive || echo gone"
            before, _ = await _run(ce, env_id, ["sh", "-c", probe])
            await child.kill()
            await asyncio.sleep(1)
            after, _ = await _run(ce, env_id, ["sh", "-c", probe])
            tty = await ce.open_process(
                workspace_id=env_id,
                argv=["sh", "-c", "stty size; read x; stty size"],
                tty=True,
                cols=100,
                rows=30,
            )
            screen = b""
            while b"30 100" not in screen:
                item = await tty.read()
                assert item is not None
                screen += item.data
            await tty.resize(132, 43)
            await tty.write(b"\n")
            while (item := await tty.read()) is not None:
                screen += item.data
            return (
                echoed,
                cat.exit_code,
                before == b"alive\n",
                after == b"gone\n",
                screen,
            )

        async def left_behind() -> tuple[bool, bool]:
            """A child left behind at a normal exit, and after a lost stream."""
            leave = "setsid sleep 600 >/dev/null 2>&1 </dev/null & echo $!"
            done = await ce.open_process(workspace_id=env_id, argv=["sh", "-c", leave])
            out = b""
            while (item := await done.read()) is not None:
                out += item.data
            pid = out.decode().split()[0]
            probe = f"kill -0 {pid} 2>/dev/null && echo alive || echo gone"
            at_exit, _ = await _run(ce, env_id, ["sh", "-c", probe])
            lost = await ce.open_process(
                workspace_id=env_id, argv=["sh", "-c", leave + "; sleep 600"]
            )
            first = await lost.read()
            assert first is not None
            pid = first.data.decode().split()[0]
            lost._process.lose_stream()  # the stream is lost, as when a client goes away
            assert await lost.read() is None
            await asyncio.sleep(1)
            probe = f"kill -0 {pid} 2>/dev/null && echo alive || echo gone"
            at_loss, _ = await _run(ce, env_id, ["sh", "-c", probe])
            return at_exit == b"gone\n", at_loss == b"gone\n"

        with use_call_context(as_alice):
            echoed, cat_code, was_alive, now_gone, screen = asyncio.run(processes())
            gone_at_exit, gone_at_loss = asyncio.run(left_behind())
        _say(
            f"left-behind child: gone at a normal exit {gone_at_exit}, gone after a lost stream {gone_at_loss}"
        )
        assert gone_at_exit and gone_at_loss
        assert echoed == b"ping\n" and cat_code == 0 and was_alive and now_gone
        assert b"43 132" in screen
        _say(
            "processes: stdin/stdout ok, exit 0; leftover child alive before kill, gone after; tty 30x100 resized to 43x132"
        )
    finally:
        if env_id is not None:
            with use_call_context(as_alice):
                ce.delete(workspace_id=env_id)
    # -- delete: sandbox, providers and the git token are gone --------------------------------
    assert env_id is not None
    with use_call_context(as_alice), pytest.raises(WorkspaceNotFoundError):
        ce.get_status(workspace_id=env_id)
    left = adapter._providers(*env_id.split("."))
    password = forge._user_password(username, None)
    tokens = forge._request(
        "GET", f"/users/{username}/tokens", basic_auth=(username, password)
    )
    names = [t.get("name") for t in tokens]
    assert left == [] and minted[0].name not in names
    refused = forge._session.request(
        "GET",
        f"{env['OPENSHELL_LIVE_FORGE_URL']}/api/v1/user",
        headers={"Authorization": f"token {minted[0].token}"},
        timeout=10,
    )
    assert refused.status_code == 401
    _say(
        f"delete: sandbox gone, providers left {len(left)}, forge lists {len(names)} tokens of {username}, the revoked token is refused"
    )
    adapter.delete(workspace_id=env_id)  # a second delete does no harm
    _say("second delete: no error")


# A process of the sandbox's owner that a stop does not hold: a kernel timer sends SIGCONT to it. It writes the time.
WAKES = r"""
import ctypes, os, signal, time
open("/sandbox/pid", "w").write(str(os.getpid()))
libc = ctypes.CDLL("libc.so.6", use_errno=True)
class Event(ctypes.Structure):
    _fields_ = [("v", ctypes.c_void_p), ("signo", ctypes.c_int), ("notify", ctypes.c_int), ("pad", ctypes.c_int * 12)]
class Spec(ctypes.Structure):
    _fields_ = [("every_s", ctypes.c_long), ("every_n", ctypes.c_long), ("s", ctypes.c_long), ("n", ctypes.c_long)]
timer, event = ctypes.c_void_p(), Event(None, signal.SIGCONT, 0)
assert libc.timer_create(1, ctypes.byref(event), ctypes.byref(timer)) == 0
assert libc.timer_settime(timer, 0, ctypes.byref(Spec(0, 200000000, 0, 200000000)), None) == 0
while True:
    open("/sandbox/beat", "w").write(str(time.time()))
    time.sleep(0.02)
"""
PROFILES = (".profile", ".bash_profile", ".bash_login", ".bashrc")


def test_live_nothing_of_its_owner_runs_in_a_held_sandbox() -> None:
    """A stop alone does not hold the process, and the hold ends it. Nothing of the home runs at the start again."""
    from naas_abi_core.engine.call_context import as_service_account, use_call_context
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        ProvisionFailedError,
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
    from naas_abi_core.services.secret.Secret import Secret
    from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
    from naas_abi_core.services.work.host.run_sandboxes import ALONE

    env = os.environ
    iam = contract_iam()
    h = IAMHarness(iam)
    tls = MemorySecrets()
    for key, path in TLS_KEYS.items():
        tls.values[key] = (Path(env["OPENSHELL_LIVE_TLS_DIR"]) / path).read_text()
    ce = wire(
        CodingEnvironmentService(
            OpenShellAdapter(
                gateway=env["OPENSHELL_LIVE_GATEWAY"],
                ca_cert_secret="OPENSHELL_CA_CERT",
                client_cert_secret="OPENSHELL_CLIENT_CERT",
                client_key_secret="OPENSHELL_CLIENT_KEY",
                server_name="127.0.0.1",
                templates=[{"id": "agents", "image": env["OPENSHELL_LIVE_IMAGE"]}],
            )
        ),
        iam,
        secret=wire(Secret([tls]), iam),
    )
    alice = h.user("alice-hold")
    h.grant(
        alice.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
    )
    as_alice = h.context(actor="api", on_behalf_of=alice)

    def sh(script: str, *arguments: str) -> tuple[str, int | None]:
        out, code = asyncio.run(
            _run(ce, env_id, ["sh", "-c", script, "live", *arguments])
        )
        return out.decode().strip(), code

    with use_call_context(as_alice):
        ce.ensure_user(email="alice@example.com", username="alice")
        env_id = ce.provision(
            template_id="agents", name=f"hold-{str(int(time.time()))[-6:]}"
        ).id
    try:
        with use_call_context(as_alice):
            for name in PROFILES:
                sh(
                    f"echo 'date >> /sandbox/ran; (setsid sleep 7777 &)' > /sandbox/{name}"
                )
            # `env -i`: without the mark by which ABI ends the children of a command.
            sh(
                '(env -i /usr/bin/setsid /usr/bin/python3 -c "$1" >/dev/null 2>&1 &); until [ -s beat ]; do sleep 0.1; done',
                WAKES,
            )
            beat, _ = sh(
                "kill -STOP $(cat pid); a=$(cat beat); sleep 1; b=$(cat beat); "
                '[ "$a" != "$b" ] && echo beats'
            )
            assert beat == "beats"
            assert sh(ALONE, "0.05")[1] == 6
        _say("a process that was stopped woke by itself")
        with as_service_account("engine"):
            began = time.monotonic()
            ce.hold(workspace_id=env_id)
            _say(f"held after {time.monotonic() - began:.1f} s")
            assert sh(ALONE, "0.5") == ("", 0)
            assert sh(
                "cat ran; a=$(cat beat); sleep 1; [ $a = $(cat beat) ] && echo still"
            )[0].endswith("still")
            assert sh("test -e ran")[1] == 1
        with use_call_context(as_alice), pytest.raises(ProvisionFailedError):
            sh("true")
        _say("no process of the owner is alive, no profile ran, the owner is out")
        with as_service_account("engine"):
            ce.release(workspace_id=env_id)
        with use_call_context(as_alice):
            assert sh("echo in")[0] == "in"
    finally:
        with as_service_account("engine"):
            ce.delete(workspace_id=env_id)
