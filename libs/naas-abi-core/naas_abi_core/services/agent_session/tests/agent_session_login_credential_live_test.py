"""A session on its owner's own Claude subscription login, against a real
OpenShell gateway and the vendor: Claude Code answers, the sandbox sees only a
placeholder, another person cannot use the login, and the close deletes its
provider.

Skipped unless ``AGENT_LOGIN_SESSION_LIVE_TEST=1``. It needs Docker on this
host (as ``agent_session_sandbox_policy_live_test.py``: the same short-lived
gateway, its images by digest), the network to api.anthropic.com, and:

- ``OPENSHELL_LIVE_IMAGE``: the agent sandbox image, ``<name>@sha256:<digest>``;
- ``CLAUDE_SUBSCRIPTION_TEST_TOKEN``: a token made with ``claude setup-token``
  (read from the environment only: never printed, never written to a file);
- ``AGENT_LOGIN_SESSION_LIVE_PREFIX``: the name prefix of what it makes
  (default ``login-live-``); ``AGENT_LOGIN_SESSION_LIVE_MODEL``: the model
  (default ``claude-haiku-4-5``);
- ``AGENT_LOGIN_SESSION_LIVE_USAGE``: ``vendor`` (default) checks the token
  with the vendor's usage read when Alice adds it; ``static`` does not (the
  usage read answers HTTP 429 when it was called often). The session, the
  grant, Claude Code's answer and the token search are the same.

It prints booleans, counts and short texts only. Its asserts compare
booleans: pytest prints both sides of a failed comparison.
"""

from __future__ import annotations

import asyncio
import io
import os
import secrets
import shutil
import subprocess
import tarfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from naas_abi_core.services.agent_session.tests import (
    agent_session_sandbox_policy_live_test as policy_live,
)

LIVE = os.environ.get("AGENT_LOGIN_SESSION_LIVE_TEST") == "1"
pytestmark = pytest.mark.skipif(
    not LIVE, reason="AGENT_LOGIN_SESSION_LIVE_TEST is not 1"
)

PREFIX = os.environ.get("AGENT_LOGIN_SESSION_LIVE_PREFIX", "login-live-")
MODEL = os.environ.get("AGENT_LOGIN_SESSION_LIVE_MODEL", "claude-haiku-4-5")
USAGE = os.environ.get("AGENT_LOGIN_SESSION_LIVE_USAGE", "vendor")
LOGIN_PROVIDER = "abi-claude-code-subscription"
LOGIN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
PLACEHOLDER = "openshell:resolve:env:"
START_SECONDS = 600.0


def _say(what: str) -> None:
    print(f"[login-live] {what}", flush=True)


class _Finder:
    """The count of a needle in a byte stream read in chunks."""

    def __init__(self, needle: bytes) -> None:
        self.needle, self.tail, self.hits, self.bytes = needle, b"", 0, 0

    def feed(self, chunk: bytes) -> None:
        data = self.tail + chunk
        self.hits += data.count(self.needle)
        self.bytes += len(chunk)
        self.tail = data[-(len(self.needle) - 1) :]


@pytest.fixture
def gateway(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    """The policy live test's gateway, with this test's names."""
    saved = (policy_live.PREFIX, policy_live.LABEL_VALUE)
    policy_live.PREFIX = PREFIX
    policy_live.LABEL_VALUE = PREFIX.rstrip("-")
    run_id = secrets.token_hex(3)
    base = tmp_path_factory.mktemp(f"{PREFIX}{run_id}")
    found = policy_live.Gateway(
        run_id=run_id,
        folder=base / "gateway",
        port=policy_live._free_port(),
        otlp_port=policy_live._free_port(),
    )
    try:
        found.ensure_images(os.environ["OPENSHELL_LIVE_IMAGE"])
        found.start(secrets.token_urlsafe(32))
        _say(f"gateway {found.container} on 127.0.0.1:{found.port}")
        yield found
    finally:
        found.remove()
        shutil.rmtree(base, ignore_errors=True)
        left = found.left()
        _say(
            "removed: "
            + ", ".join(f"{len(v)} {k} left" for k, v in left.items())
            + f"; images pulled by this run: {len(found.pulled)}"
        )
        policy_live.PREFIX, policy_live.LABEL_VALUE = saved
        assert not any(left.values()), left


async def _out(ce: Any, environment_id: str, script: str) -> bytes:
    process = await ce.open_process(
        workspace_id=environment_id, argv=["/bin/sh", "-c", script]
    )
    out = bytearray()
    while (item := await process.read()) is not None:
        if item.stream == "stdout":
            out += item.data
    return bytes(out)


def _wait_state(service: Any, session_id: str, *states: str) -> Any:
    deadline = time.monotonic() + START_SECONDS
    while True:
        stored = service.store.get_session(session_id)
        if stored.state.value in states:
            return stored
        assert time.monotonic() < deadline, f"state {stored.state.value}"
        time.sleep(2)


@contextmanager
def _world(gateway: Any, clock: Any = None) -> Iterator[SimpleNamespace]:
    """The service on the live gateway, with Alice and Bob; its runner stops
    at the end."""
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
        AgentProgramConfiguration,
    )
    from naas_abi_core.services.agent_session.adapters.secondary import (
        OpenShellSandboxAdapters_live_test as sandbox_live,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
        LivePublisherInMemoryAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
        LoginSealerAesGcmAdapter,
        SealingKeyInMemory,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
        LoginStoreInMemoryAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
        LoginUsageReaderAnthropicAdapter,
        LoginUsageReaderStaticAdapter,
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
    from naas_abi_core.services.secret.Secret import Secret
    from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

    # The edges of a pasted value: a line break at its end is not part of it.
    token = os.environ.get("CLAUDE_SUBSCRIPTION_TEST_TOKEN", "").strip()
    has_token = bool(token)
    assert has_token, "CLAUDE_SUBSCRIPTION_TEST_TOKEN is not set"
    needle = token.encode()

    iam = contract_iam()
    h = IAMHarness(iam)
    tls = MemorySecrets()
    for key, path in policy_live.TLS_KEYS.items():
        tls.values[key] = (gateway.tls / path).read_text()
    secret = wire(Secret([tls]), iam)
    adapter = OpenShellAdapter(
        gateway=f"127.0.0.1:{gateway.port}",
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        server_name="127.0.0.1",
        templates=[{"id": "agents", "image": os.environ["OPENSHELL_LIVE_IMAGE"]}],
    )
    ce = wire(CodingEnvironmentService(adapter), iam, secret=secret)
    program = AgentProgramConfiguration(
        **{
            **CLAUDE_CODE,
            "image": os.environ["OPENSHELL_LIVE_IMAGE"],
            "models": {"live-model": MODEL},
        }
    ).program()
    # No organisation key: the profile runs on its owner's login only.
    catalog = ProfileCatalog(
        programs=[program],
        builtins=[
            (
                "claude-code",
                ProfileSpec(
                    name="Claude Code", program="claude-code", model="live-model"
                ),
            )
        ],
    )
    service = AgentSessionService(
        store=SessionStoreInMemoryAdapter(),
        clock=clock,
        transport=AgentTransportOpenShellAdapter(),
        publisher=LivePublisherInMemoryAdapter(),
        waits=WaitNotifierRecordingAdapter(),
        profiles=catalog,
        settings=RunnerSettings(idle_check_seconds=0),
        offers=OfferCheckStaticAdapter(),
        credentials=CredentialDeliveryOpenShellAdapter(),
        sandboxes=SessionSandboxesOpenShellAdapter(
            template="agents", name_prefix=PREFIX
        ),
        login_store=LoginStoreInMemoryAdapter(),
        login_sealer=LoginSealerAesGcmAdapter(SealingKeyInMemory()),
        login_usage=(
            LoginUsageReaderStaticAdapter()
            if USAGE == "static"
            else LoginUsageReaderAnthropicAdapter()
        ),
    )
    _say(f"the token's usage read: {USAGE}")
    service.set_services(cast(Any, sandbox_live._Services(ce)))
    people = {}
    for name in ("alice", "bob"):
        person = h.user(f"{PREFIX}{name}")
        h.grant(
            person.id,
            statement(
                "Allow",
                ["coding_environment:*"],
                anywhere(f"coding_environment:environment/{person.id}/*"),
            ),
        )
        people[name] = person
    as_alice = h.context(actor="api", on_behalf_of=people["alice"])
    as_bob = h.context(actor="api", on_behalf_of=people["bob"])
    as_engine = h.context(actor="engine", on_behalf_of=people["alice"])
    service.start_runner(f"{PREFIX}engine")
    try:
        yield SimpleNamespace(
            service=service,
            ce=ce,
            h=h,
            alice=people["alice"],
            token=token,
            needle=needle,
            as_alice=as_alice,
            as_bob=as_bob,
            as_engine=as_engine,
        )
    finally:
        service.stop_runner()


def test_live_a_session_runs_on_its_owners_login_and_nobody_elses(gateway):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.agent_session.adapters.secondary import (
        OpenShellSandboxAdapters_live_test as sandbox_live,
    )
    from naas_abi_core.services.agent_session.LoginPorts import (
        ACKNOWLEDGEMENT_VERSION,
        CLAUDE_CODE_TOKEN,
        LoginNotFoundError,
    )

    alices = None
    with _world(gateway) as world:
        service, ce, token, needle = (
            world.service,
            world.ce,
            world.token,
            world.needle,
        )
        as_alice, as_bob, as_engine = world.as_alice, world.as_bob, world.as_engine
        # Alice adds her login (checked with the vendor, sealed).
        with use_call_context(as_alice):
            login = service.logins.add_login(
                CLAUDE_CODE_TOKEN, "Live", token, acknowledged=ACKNOWLEDGEMENT_VERSION
            )
            alices = service.start(
                workspace_id="ws-1", profile_id="claude-code", credential=login.id
            )
        stored = _wait_state(service, alices.id, "idle", "failed")
        _say(
            f"Alice's session: {stored.state.value}; credential is her login: "
            f"{stored.credential == login.id}"
        )
        assert stored.state.value == "idle", sandbox_live._errors(service, alices.id)
        with use_call_context(as_alice):
            turn = service.prompt(alices.id, "Reply with the single word: PONG")
        end = sandbox_live._wait_turn(service, alices.id, turn)
        reply = sandbox_live._text(service, alices.id)
        pong = "PONG" in reply.upper()
        _say(f"turn ended {end.data.get('stop_reason')}; PONG: {pong}")
        assert pong, sandbox_live._errors(service, alices.id)

        # What the sandbox sees: a placeholder, no key, the token nowhere.
        environment = stored.environment_id
        with use_call_context(as_engine):
            env = asyncio.run(_out(ce, environment, "env"))
            environs = asyncio.run(
                _out(
                    ce,
                    environment,
                    "n=0; r=0; for f in /proc/[0-9]*/environ; do n=$((n+1)); "
                    'if cat "$f" 2>/dev/null; then r=$((r+1)); fi; printf "\\n"; '
                    'done; echo "COUNT $n $r"',
                )
            )
            tarred = asyncio.run(
                _out(
                    ce,
                    environment,
                    "cd / && tar -cf - --ignore-failed-read --one-file-system "
                    "sandbox tmp home root etc var run opt dev/shm 2>/dev/null; true",
                )
            )
            grants = ce.credential_grants(workspace_id=environment)
        values = dict(
            line.split("=", 1)
            for line in env.decode(errors="replace").splitlines()
            if "=" in line
        )
        placeholder = values.get(LOGIN_ENV, "").startswith(PLACEHOLDER)
        no_key = "ANTHROPIC_API_KEY" not in values
        token_in_env = needle in env
        _say(
            f"{LOGIN_ENV} a placeholder: {placeholder}; no ANTHROPIC_API_KEY: "
            f"{no_key}; token in env: {token_in_env}"
        )
        assert placeholder and no_key and not token_in_env
        count = environs.decode(errors="replace").strip().splitlines()[-1]
        token_in_environ = needle in environs
        _say(
            f"/proc/*/environ {count} (all, readable); token in them: "
            f"{token_in_environ}"
        )
        assert not token_in_environ
        files = hits = 0
        with tarfile.open(fileobj=io.BytesIO(tarred), mode="r:") as archive:
            for member in archive:
                if member.isfile():
                    files += 1
                    data = archive.extractfile(member)
                    if data is not None and needle in data.read():
                        hits += 1
        in_stream = needle in tarred
        _say(
            f"sandbox files: {files}; with the token: {hits}; in the stream: {in_stream}"
        )
        assert hits == 0 and not in_stream
        containers = policy_live._docker(
            "ps", "-q", "--filter", gateway.namespace_filter()
        ).split()
        exported = 0
        for container in containers:
            finder = _Finder(needle)
            process = subprocess.Popen(
                ["docker", "export", container], stdout=subprocess.PIPE
            )
            assert process.stdout is not None
            while chunk := process.stdout.read(1 << 20):
                finder.feed(chunk)
            process.wait()
            exported += finder.hits
        _say(f"sandbox containers exported: {len(containers)}; token hits: {exported}")
        assert exported == 0
        providers = sorted(g.profile for g in grants)
        _say(f"the sandbox's grants: {providers}")
        assert LOGIN_PROVIDER in providers and "abi-claude-code" not in providers

        # Bob cannot use Alice's login: not found, and nothing starts.
        bob_refused = False
        with use_call_context(as_bob):
            try:
                service.start(
                    workspace_id="ws-1", profile_id="claude-code", credential=login.id
                )
            except LoginNotFoundError:
                bob_refused = True
            bobs = service.start(workspace_id="ws-1", profile_id="claude-code")
        bobs_end = _wait_state(service, bobs.id, "failed", "stopped", "idle")
        codes = [
            e.data.get("code")
            for e in service.store.read_events(bobs.id)
            if e.kind.value == "error"
        ]
        _say(
            f"Bob with Alice's login refused: {bob_refused}; Bob's own session: "
            f"{bobs_end.state.value} {codes}; it has a sandbox: "
            f"{bool(bobs_end.environment_id)}"
        )
        assert bob_refused and codes == ["no_credential"]
        assert not bobs_end.environment_id

        # The close deletes the login's provider.
        with use_call_context(as_alice):
            service.close(alices.id)
        with use_call_context(as_engine):
            try:
                after = ce.credential_grants(workspace_id=environment)
            except Exception:  # noqa: BLE001 - the sandbox itself is gone
                after = []
        _say(f"grants after the close: {len(after)}")
        assert after == []
        texts = repr([e.data for e in service.store.read_events(alices.id)]) + repr(
            service.store.get_session(alices.id)
        )
        token_in_records = token in texts
        _say(f"token in the events and the session: {token_in_records}")
        assert not token_in_records
        with use_call_context(as_alice):
            service.logins.remove_login(login.id)


def test_live_the_reading_while_in_use_reads_the_sessions_login(gateway):
    """The 5-minute reading of a login that a live agent runs on (the
    runner's clock moved past it): the vendor's usage read for that login,
    its check time written, and the agent still answers on it."""
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.agent_session.adapters.secondary import (
        OpenShellSandboxAdapters_live_test as sandbox_live,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
        FakeClock,
    )
    from naas_abi_core.services.agent_session.LoginPorts import (
        ACKNOWLEDGEMENT_VERSION,
        CLAUDE_CODE_TOKEN,
        USAGE_WATCH_SECONDS,
    )

    clock = FakeClock(datetime.now(UTC))
    with _world(gateway, clock=clock) as world:
        service = world.service
        with use_call_context(world.as_alice):
            login = service.logins.add_login(
                CLAUDE_CODE_TOKEN,
                "Live",
                world.token,
                acknowledged=ACKNOWLEDGEMENT_VERSION,
            )
            session = service.start(
                workspace_id="ws-1", profile_id="claude-code", credential=login.id
            )
        stored = _wait_state(service, session.id, "idle", "failed")
        _say(
            f"the session: {stored.state.value}; on the login: {stored.credential == login.id}"
        )
        assert stored.state.value == "idle", sandbox_live._errors(service, session.id)
        before = service.logins.store.get_login(login.id)
        early = service.runner.check_usage()
        clock.advance(USAGE_WATCH_SECONDS + 1)
        read = service.runner.check_usage()
        after = service.logins.store.get_login(login.id)
        checked = after.usage_checked_at == clock.now()
        moved = after.usage_checked_at != before.usage_checked_at
        _say(
            f"read before it is due: {len(early)}; read when due: {read == [login.id]}; "
            f"check time written: {checked and moved}; state: {after.state.value}; "
            f"usage available: {after.usage_available}; a reading: {after.reading is not None}"
        )
        assert early == [] and read == [login.id] and checked and moved
        assert after.state.value == "ok"
        assert service.runner.check_usage() == []  # not due again yet
        with use_call_context(world.as_alice):
            turn = service.prompt(session.id, "Reply with the single word: PONG")
        end = sandbox_live._wait_turn(service, session.id, turn)
        pong = "PONG" in sandbox_live._text(service, session.id).upper()
        _say(f"turn ended {end.data.get('stop_reason')}; PONG: {pong}")
        assert pong, sandbox_live._errors(service, session.id)
        texts = repr([e.data for e in service.store.read_events(session.id)]) + repr(
            service.store.get_session(session.id)
        )
        token_in_records = world.token in texts
        _say(f"token in the events and the session: {token_in_records}")
        assert not token_in_records
        with use_call_context(world.as_alice):
            service.close(session.id)
            service.logins.remove_login(login.id)
