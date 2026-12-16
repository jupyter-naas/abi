"""A person's files in real OpenShell sandboxes.

Skipped unless ``AGENT_SANDBOX_LIVE_TEST=1``. It needs an OpenShell gateway
with the Docker driver on this host and an image pinned by digest. Settings,
by environment variable (as ``OpenShellSandboxAdapters_live_test.py``):

- ``OPENSHELL_LIVE_GATEWAY``: ``host:port`` of the gateway;
- ``OPENSHELL_LIVE_TLS_DIR``: its client bundle (``ca.crt``,
  ``client/tls.crt``, ``client/tls.key``);
- ``OPENSHELL_LIVE_IMAGE``: ``<name>@sha256:<digest>``. The file checks need
  only ``sh`` and coreutils in it; the agent checks need ABI's agent image;
- ``AGENT_SANDBOX_LIVE_PREFIX``: the sandboxes' name prefix (default
  ``ose-live-``);
- for the agent checks only: ``OPENSHELL_LIVE_DOTENV`` and
  ``OPENSHELL_LIVE_MODEL_KEY`` (a dotenv file and the name of an Anthropic API
  key in it), and ``AGENT_SANDBOX_LIVE_MODEL``.

What it checks:

- ``add_file`` on a stopped session makes its sandbox ready, with no agent,
  and writes a 5 MB file: the sha256 in the sandbox is the sha256 sent, the
  file is in the paste folder (outside any clone), its mode is 0600;
- a name with spaces and ``../`` lands cleaned, in the paste folder;
- ``remove_files`` removes the paste folder, and a second call does no harm;
- ``read_file`` on a stopped session makes its sandbox ready, with no agent,
  and gives back a 3 MB file of ``/sandbox`` and one of ``/tmp`` whole (the
  sha256 in the sandbox), and a symlink to one of them; it refuses a relative
  path, a path outside ``/sandbox`` and ``/tmp``, a symlink that leads out, a
  folder, a missing file and a file over its most bytes;
- with a model key: Claude Code and OpenCode each answer with a word that only
  a linked file holds.

It prints what it checked, never a value.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import shlex
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlparse

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters_live_test import (
    TLS_KEYS,
    TURN_SECONDS,
    _errors,
    _say,
    _Services,
    _text,
    _wait_turn,
)

LIVE = os.environ.get("AGENT_SANDBOX_LIVE_TEST") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="AGENT_SANDBOX_LIVE_TEST is not 1")

MB = 1024 * 1024
T0 = datetime(2026, 12, 7, tzinfo=UTC)


class _World:
    """The agent session service on a real gateway, as an engine wires it,
    and a user who owns the sessions."""

    def __init__(self) -> None:
        from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
            CLAUDE_CODE,
            OPENCODE,
            AgentProgramConfiguration,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
            LivePublisherInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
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
        from naas_abi_core.services.agent_session.AgentSessionRunner import (
            RunnerSettings,
        )
        from naas_abi_core.services.agent_session.AgentSessionService import (
            AgentSessionService,
        )
        from naas_abi_core.services.agent_session.ProfilePorts import ProfileSpec
        from naas_abi_core.services.agent_session.ProfileService import (
            ProfileCatalog,
        )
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
        from naas_abi_core.services.iam.tests.iam_harness import (
            IAMHarness,
            statement,
        )
        from naas_abi_core.services.secret.adaptors.secondary.dotenv_secret_secondaryadaptor import (
            DotenvSecretSecondaryAdaptor,
        )
        from naas_abi_core.services.secret.Secret import Secret
        from naas_abi_core.services.secret.Secret_authorization_test import (
            MemorySecrets,
        )

        env = os.environ
        self.prefix = env.get("AGENT_SANDBOX_LIVE_PREFIX", "ose-live-")
        self.model_key = env.get("OPENSHELL_LIVE_MODEL_KEY", "")
        image = env["OPENSHELL_LIVE_IMAGE"]
        tls_dir = Path(env["OPENSHELL_LIVE_TLS_DIR"])

        iam = contract_iam()
        self.h = IAMHarness(iam)
        tls = MemorySecrets()
        for key, path in TLS_KEYS.items():
            tls.values[key] = (tls_dir / path).read_text()
        stores: list[Any] = [tls]
        self.model_value = ""
        if env.get("OPENSHELL_LIVE_DOTENV"):
            dotenv = DotenvSecretSecondaryAdaptor(
                path=env["OPENSHELL_LIVE_DOTENV"], read_only=True
            )
            self.model_value = str(dotenv.get(self.model_key) or "")
            stores.append(dotenv)
        secret = wire(Secret(stores), iam)
        adapter = OpenShellAdapter(
            gateway=env["OPENSHELL_LIVE_GATEWAY"],
            ca_cert_secret="OPENSHELL_CA_CERT",
            client_cert_secret="OPENSHELL_CLIENT_CERT",
            client_key_secret="OPENSHELL_CLIENT_KEY",
            server_name="127.0.0.1",
            templates=[{"id": "agents", "image": image}],
        )
        self.ce = wire(CodingEnvironmentService(adapter), iam, secret=secret)
        model = env.get("AGENT_SANDBOX_LIVE_MODEL", "claude-haiku-4-5")

        def program(example: dict[str, Any], own_model: str) -> Any:
            return AgentProgramConfiguration(
                **{**example, "image": image, "models": {"live-model": own_model}}
            ).program()

        catalog = ProfileCatalog(
            programs=[
                program(CLAUDE_CODE, model),
                program(OPENCODE, f"anthropic/{model}"),
            ],
            builtins=[
                (
                    pid,
                    ProfileSpec(
                        name=pid,
                        program=pid,
                        model="live-model",
                        secrets={"model_key": self.model_key or "NO_MODEL_KEY"},
                    ),
                )
                for pid in ("claude-code", "opencode")
            ],
        )
        self.sandboxes = SessionSandboxesOpenShellAdapter(
            template="agents", name_prefix=self.prefix
        )
        self.transport = AgentTransportOpenShellAdapter()
        self.service = AgentSessionService(
            store=SessionStoreInMemoryAdapter(),
            transport=self.transport,
            publisher=LivePublisherInMemoryAdapter(),
            waits=WaitNotifierRecordingAdapter(),
            profiles=catalog,
            settings=RunnerSettings(idle_check_seconds=0),
            offers=OfferCheckStaticAdapter(),
            credentials=CredentialDeliveryOpenShellAdapter(),
            sandboxes=self.sandboxes,
        )
        self.service.set_services(cast(Any, _Services(self.ce)))
        self.alice = self.h.user("alice-files-live")
        grants = [
            statement(
                "Allow",
                ["coding_environment:*"],
                anywhere(f"coding_environment:environment/{self.alice.id}/*"),
            ),
            statement(
                "Allow",
                ["agent_session:*"],
                [
                    *anywhere(f"agent_session:session/{self.alice.id}/*"),
                    *anywhere("agent_session:profile/*"),
                ],
            ),
        ]
        if self.model_key:
            grants.append(
                statement(
                    "Allow", ["secret:Use"], [f"abi:secret:secret/{self.model_key}"]
                )
            )
        self.h.grant(self.alice.id, *grants)
        self.as_alice = self.h.context(actor="api", on_behalf_of=self.alice)
        self.as_engine = self.h.context(actor="engine", on_behalf_of=self.alice)

    def run(self, environment_id: str, script: str, *args: str) -> tuple[int, str]:
        """``sh -c script`` in the sandbox, as the engine for alice: its exit
        status and its stdout."""
        from naas_abi_core.engine.call_context import use_call_context

        async def go() -> tuple[int, str]:
            process = await self.ce.open_process(
                workspace_id=environment_id,
                argv=["sh", "-c", script, "sh", *args],
                workdir="/sandbox",
            )
            out, status = b"", -1
            while (item := await process.read()) is not None:
                if item.stream == "stdout":
                    out += item.data
                elif item.stream == "exit":
                    status = int(item.exit_code)
            return status, out.decode(errors="replace")

        with use_call_context(self.as_engine):
            return asyncio.run(go())

    def environment_of(self, session_id: str) -> str:
        from naas_abi_core.engine.call_context import use_call_context

        name = self.sandboxes.name_of(session_id)
        with use_call_context(self.as_engine):
            found = [e.id for e in self.ce.list_environments() if e.name == name]
        assert len(found) == 1, f"one sandbox named {name}: {found}"
        return found[0]

    def clean_up(self) -> list[str]:
        """Delete every sandbox of the prefix that is left; their ids."""
        from naas_abi_core.engine.call_context import use_call_context

        with use_call_context(self.as_engine):
            left = [
                e.id
                for e in self.ce.list_environments()
                if e.name.startswith(self.prefix)
            ]
            for environment_id in left:
                self.ce.delete(workspace_id=environment_id)
        return left


def _path(link: dict[str, Any]) -> str:
    return unquote(urlparse(link["uri"]).path)


def _pieces(data: bytes, size: int = MB) -> Any:
    return (data[i : i + size] for i in range(0, len(data), size))


def test_live_files_in_a_sandbox() -> None:
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        PLACEMENT_ENVIRONMENT,
        FileTarget,
        Session,
        SessionState,
    )

    world = _World()
    service = world.service
    session_id = "f" + secrets.token_hex(8)
    service.store.create_session(
        Session(
            id=session_id,
            owner=world.alice.id,
            workspace_id="ws-1",
            profile_id="claude-code",
            state=SessionState.STOPPED,
            created_at=T0,
            updated_at=T0,
            last_activity_at=T0,
        )
    )
    service.start_runner("live-engine")
    left: list[str] = ["(not run)"]
    try:
        data = os.urandom(5 * MB)
        sent = hashlib.sha256(data).hexdigest()
        started = time.monotonic()
        with use_call_context(world.as_alice):
            link = service.add_file(
                session_id,
                name="Q3 data (final).bin",
                content_type="application/octet-stream",
                data=_pieces(data),
                size=len(data),
            )
        _say(
            f"add_file: 5 MB in {time.monotonic() - started:.1f} s, "
            f"link {link['name']} ({link['size']} bytes)"
        )
        assert link["name"] == "Q3-data--final-.bin" and link["size"] == len(data)
        assert not service.runner.is_live(session_id)  # no agent started
        assert service.store.get_session(session_id).state == SessionState.STOPPED
        path = _path(link)
        folder = f"/sandbox/.pastes/{session_id}"
        assert path.startswith(folder + "/")
        # Outside a clone: a session with a repository clones into its workdir.
        clone = world.sandboxes.workdir(
            service.store.get_session(session_id).but(repository="owner/repo")
        )
        assert not path.startswith(clone + "/") and path != clone
        environment_id = world.environment_of(session_id)
        status, out = world.run(
            environment_id,
            'sha256sum -- "$1" && stat -c "%a %s" -- "$1" && realpath -- "$1"',
            path,
        )
        assert status == 0, out
        lines = out.splitlines()
        in_sandbox, mode_size, real = lines[0].split()[0], lines[1], lines[2]
        _say(f"in the sandbox: sha256 {in_sandbox[:16]}…, mode and size {mode_size}")
        assert in_sandbox == sent, "the sha256 in the sandbox is not the one sent"
        assert mode_size == f"600 {len(data)}"
        assert real == path

        with use_call_context(world.as_alice):
            odd = service.add_file(
                session_id,
                name="../../etc/my notes $(id).txt",
                content_type="text/plain",
                data=b"a few words\n",
            )
        _say(f"a name with spaces and ../ lands as {odd['name']}")
        assert odd["name"] == "etc-my-notes---id-.txt"
        status, out = world.run(environment_id, 'find "$1" -type f | sort', folder)
        assert status == 0, out
        files = out.split()
        assert sorted(files) == sorted([path, _path(odd)]), files
        # The sandbox writes only to /sandbox and /tmp: the file is nowhere else.
        status, out = world.run(environment_id, "find /sandbox /tmp -name '*notes*'")
        assert out.split() == [_path(odd)], "a file left the paste folder"

        target = FileTarget(
            owner=world.alice.id,
            session_id=session_id,
            placement={PLACEMENT_ENVIRONMENT: environment_id},
        )
        with use_call_context(world.as_engine):
            asyncio.run(world.transport.remove_files(target))
            asyncio.run(world.transport.remove_files(target))
        status, out = world.run(
            environment_id, 'test -e "$1" && echo there || echo gone', folder
        )
        _say(f"remove_files, twice: the paste folder is {out.strip()}")
        assert out.strip() == "gone"

        with use_call_context(world.as_alice):
            assert service.close(session_id).state == SessionState.CLOSED
    finally:
        service.stop_runner()
        left = world.clean_up()
        _say(f"sandboxes left after the close: {left}")
    assert not left


def test_live_read_a_file_from_a_sandbox() -> None:
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        FileTooBigError,
        InvalidContentError,
        Session,
        SessionState,
    )

    world = _World()
    service = world.service
    session_id = "r" + secrets.token_hex(8)
    service.store.create_session(
        Session(
            id=session_id,
            owner=world.alice.id,
            workspace_id="ws-1",
            profile_id="claude-code",
            state=SessionState.STOPPED,
            created_at=T0,
            updated_at=T0,
            last_activity_at=T0,
        )
    )
    service.start_runner("live-engine")
    left: list[str] = ["(not run)"]
    try:
        # The first read makes the sandbox ready: no file there yet.
        with use_call_context(world.as_alice), pytest.raises(InvalidContentError):
            service.read_file(session_id, "/sandbox/work/report.bin", max_bytes=MB)
        assert not service.runner.is_live(session_id)  # no agent started
        assert service.store.get_session(session_id).state == SessionState.STOPPED
        environment_id = world.environment_of(session_id)
        status, out = world.run(
            environment_id,
            "mkdir -p /sandbox/work && "
            "head -c 3145728 /dev/urandom > /sandbox/work/report.bin && "
            "printf 'in tmp' > /tmp/note.txt && "
            "ln -s report.bin /sandbox/work/in && "
            "ln -s /etc/hostname /sandbox/work/out && "
            "sha256sum /sandbox/work/report.bin",
        )
        assert status == 0, out
        in_sandbox = out.split()[0]

        def read(path: str, most: int = 4 * MB) -> tuple[str, int, str, bytes]:
            with (
                use_call_context(world.as_alice),
                service.read_file(session_id, path, max_bytes=most) as file,
            ):
                return file.name, file.size, file.sha256, file.read()

        started = time.monotonic()
        name, size, sha, data = read("/sandbox/work/report.bin")
        _say(
            f"read_file: 3 MB in {time.monotonic() - started:.1f} s, sha256 {sha[:16]}…"
        )
        assert (name, size) == ("report.bin", 3 * MB)
        assert sha == in_sandbox == hashlib.sha256(data).hexdigest()
        assert read("/sandbox/work/in")[1:3] == (3 * MB, in_sandbox)
        assert read("/tmp/note.txt") == (  # nosec B108 - in the sandbox
            "note.txt",
            6,
            hashlib.sha256(b"in tmp").hexdigest(),
            b"in tmp",
        )
        refused = {
            "relative": "work/report.bin",
            "outside": "/etc/hostname",
            "a symlink out": "/sandbox/work/out",
            "a folder": "/sandbox/work",
            "missing": "/sandbox/work/none.bin",
            "with ..": "/sandbox/work/../work/report.bin",
        }
        for what, path in refused.items():
            with pytest.raises(InvalidContentError):
                read(path)
            _say(f"read_file refuses {what}")
        with pytest.raises(FileTooBigError):
            read("/sandbox/work/report.bin", 3 * MB - 1)
        _say("read_file refuses a file over its most bytes")

        with use_call_context(world.as_alice):
            assert service.close(session_id).state == SessionState.CLOSED
    finally:
        service.stop_runner()
        left = world.clean_up()
        _say(f"sandboxes left after the close: {left}")
    assert not left


@pytest.mark.skipif(
    not os.environ.get("OPENSHELL_LIVE_DOTENV"),
    reason="no model key (OPENSHELL_LIVE_DOTENV) for the agent checks",
)
def test_live_agents_read_a_linked_file() -> None:
    from naas_abi_core.engine.call_context import use_call_context

    world = _World()
    found = bool(world.model_value)
    assert found, "the model key is not in the dotenv file"
    service = world.service
    service.start_runner("live-engine")
    sessions: list[str] = []
    left: list[str] = ["(not run)"]
    try:
        for profile_id in ("claude-code", "opencode"):
            with use_call_context(world.as_alice):
                session = service.start(workspace_id="ws-1", profile_id=profile_id)
            sessions.append(session.id)
            deadline = time.monotonic() + TURN_SECONDS
            while service.store.get_session(session.id).state.value == "starting":
                assert time.monotonic() < deadline, f"{profile_id} did not start"
                time.sleep(1)
            assert service.store.get_session(session.id).state.value == "idle", _errors(
                service, session.id
            )
            word = "word" + secrets.token_hex(4)
            with use_call_context(world.as_alice):
                link = service.add_file(
                    session.id,
                    name="secret word.txt",
                    content_type="text/plain",
                    data=f"The word is: {word}\n".encode(),
                )
                turn = service.prompt(
                    session.id,
                    [
                        {
                            "type": "text",
                            "text": "Read the linked file, then reply with only "
                            "the word that follows 'The word is:'.",
                        },
                        link,
                    ],
                )
            end = _wait_turn(service, session.id, turn)
            reply = _text(service, session.id)
            _say(
                f"{profile_id}: turn ended {end.data.get('stop_reason')}; said "
                f"{shlex.quote(reply[-80:])}"
            )
            assert word in reply, _errors(service, session.id)
    finally:
        for session_id in sessions:
            with use_call_context(world.as_alice):
                try:
                    service.close(session_id)
                except Exception as exc:  # noqa: BLE001 - the others still close
                    _say(f"close of {session_id[:8]} failed: {type(exc).__name__}")
        service.stop_runner()
        left = world.clean_up()
        _say(f"sandboxes left after the close: {left}")
    assert not left
