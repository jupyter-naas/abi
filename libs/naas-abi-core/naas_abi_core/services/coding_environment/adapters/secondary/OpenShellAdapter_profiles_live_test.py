"""ABI's provider profiles after a change of host, against a real OpenShell
gateway: the gateway takes the new host, and a sandbox that runs uses it.

Skipped unless ``SANDBOX_POLICY_LIVE_TEST=1``. It uses the short-lived gateway
of ``agent_session_sandbox_policy_live_test`` (Docker, the network to
``example.com`` and ``example.org``, and ``OPENSHELL_LIVE_IMAGE``), which
removes all that the test makes. Run one live test at a time: two gateways
that start in the same second use one container name, and one of them stops.

1. ABI with a forge at ``example.com`` makes a sandbox with a git credential.
   ``git`` in it reaches ``example.com`` and is denied ``example.org`` (on the
   path that the profile allows: a repository opens by the sandbox's own rule).
2. ABI starts again with its forge at ``example.org``. Its reconcile run
   writes the profile, while another writer changes the same profile between
   ABI's read and its update: the gateway answers ``ABORTED``, ABI reads again.
3. The same sandbox, with no restart, reaches ``example.org``.
4. The process with the old forge writes its profile again: the next reconcile
   run of the same ABI process puts the new one back. A run with no difference
   writes nothing.
5. A profile that is gone from the gateway is there again at its next grant.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from naas_abi_core.services.agent_session.tests.agent_session_sandbox_policy_live_test import (
    LIVE,
    TLS_KEYS,
    Gateway,
    _wait,
    gateway,  # noqa: F401 - the fixture
)

pytestmark = pytest.mark.skipif(
    not LIVE,
    reason="set SANDBOX_POLICY_LIVE_TEST=1 (Docker and a real OpenShell gateway)",
)

OLD, NEW = "example.com", "example.org"
GONE = "abi-claude-code"  # a profile that no provider of the sandbox uses


def _abi(running: Gateway, host: str) -> Any:
    """ABI's adapter after a start, with its forge at ``host``."""
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )

    tls: Path = running.tls
    return OpenShellAdapter(
        gateway=f"127.0.0.1:{running.port}",
        server_name="127.0.0.1",
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        secret_reader=lambda key: (tls / TLS_KEYS[key]).read_text(),
        templates=[{"id": "agents", "image": os.environ["OPENSHELL_LIVE_IMAGE"]}],
        git_url=f"https://{host}",
    )


def test_live_a_running_sandbox_uses_the_new_host_of_a_profile(
    gateway: tuple[Gateway, str],  # noqa: F811 - the fixture
):
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        GIT_CLOSED,
        GIT_PROFILE,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        SandboxRequest,
    )
    from naas_abi_sdk.openshell.client import OpenShellError, stubs

    found, _token = gateway
    before = _abi(found, OLD)

    def up() -> bool:
        try:
            before.client.workspaces("")
        except OpenShellError as exc:  # the gateway starts
            print(f"not yet: {exc.code}")
            return False
        return True

    _wait(up, "the gateway answers")
    sandbox = before.provision_sandbox(
        SandboxRequest(
            owner="alice",
            organization="org-1",
            workspace="ws-1",
            template_id="agents",
            name="profiles",
        )
    )
    workspace, name = sandbox.id.split(".")
    try:
        before.grant_credential(
            workspace_id=sandbox.id,
            profile=GIT_PROFILE,
            value="a-token-of-this-test",
            label="git",
        )

        def reached(host: str) -> bool:
            """A program that ``git`` starts asks for the one path of the
            profile (``GIT_CLOSED``): the host says itself that it is not there.
            In a sandbox that may not go there, it gets no connection, or the
            proxy's 403."""
            ask = f"!curl -s -o /dev/null -w %{{http_code}} -m 20 https://{host}"
            _code, out, err = before.client.exec(
                workspace,
                name,
                ["git", "-c", f"alias.ask={ask}{GIT_CLOSED[1]}", "ask"],
                env={},
                timeout=30,
            )
            assert out in (b"404", b"403", b"000"), (out, err)
            return out == b"404"

        _wait(lambda: reached(OLD), f"{OLD} reached")
        assert not reached(NEW)

        after = _abi(found, NEW)
        client = after.client
        read = client.provider_profile
        conflicts: list[int] = []

        def read_then_another_writes(where: str, profile: str) -> Any:
            held = read(where, profile)
            if profile == GIT_PROFILE and not conflicts:
                conflicts.append(held.resource_version)
                _write_again(before, where, profile)
            return held

        client.provider_profile = read_then_another_writes  # type: ignore[method-assign]
        assert after.sandbox_policy_writer().refresh_backend() == 0
        assert len(conflicts) == 1
        held = read(workspace, GIT_PROFILE)
        assert [e.host for e in held.endpoints] == [NEW]
        # The other writer's update, then ABI's.
        assert held.resource_version == conflicts[0] + 2

        started = time.monotonic()
        _wait(lambda: reached(NEW), f"{NEW} reached")
        print(f"{NEW} reached after {time.monotonic() - started:.0f} s, no restart")

        def host_and_version() -> tuple[str, int]:
            held = read(workspace, GIT_PROFILE)
            (endpoint,) = held.endpoints
            return endpoint.host, held.resource_version

        _host, version = host_and_version()
        assert before.sandbox_policy_writer().refresh_backend() == 0
        assert host_and_version() == (OLD, version + 1)
        assert after.sandbox_policy_writer().refresh_backend() == 0
        assert host_and_version() == (NEW, version + 2)
        assert after.sandbox_policy_writer().refresh_backend() == 0
        assert host_and_version() == (NEW, version + 2)
        print(f"{OLD} written by the old process, {NEW} put back by the next run")

        client.rpc(
            "DeleteProviderProfile",
            stubs()[1].DeleteProviderProfileRequest(
                workspace_scope=client.selector(workspace), id=GONE
            ),
        )
        with pytest.raises(OpenShellError) as gone:
            read(workspace, GONE)
        assert gone.value.code == "NOT_FOUND"
        grant = after.grant_credential(
            workspace_id=sandbox.id,
            profile=GONE,
            value="a-key-of-this-test",
            label="key",
        )
        assert grant.profile == GONE and read(workspace, GONE).id == GONE
        print(f"{GONE} deleted on the gateway, granted again")
    finally:
        before.delete(workspace_id=sandbox.id)


def _write_again(adapter: Any, workspace: str, profile: str) -> None:
    """Another writer's update of the same profile: a new version of it."""
    from naas_abi_sdk.openshell.client import profile_message, stubs

    pb, spb = stubs()[1], stubs()[4]
    client = adapter.client
    (data,) = [p for p in adapter._profiles if p["id"] == profile]
    answer = client.rpc(
        "UpdateProviderProfiles",
        pb.UpdateProviderProfilesRequest(
            workspace_scope=client.selector(workspace),
            profile=pb.ProviderProfileImportItem(
                profile=profile_message(pb, spb, data), source="another"
            ),
            id=profile,
            expected_resource_version=client.provider_profile(
                workspace, profile
            ).resource_version,
        ),
    )
    assert answer.updated
