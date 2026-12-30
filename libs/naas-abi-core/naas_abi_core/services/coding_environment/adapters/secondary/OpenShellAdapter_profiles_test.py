"""ABI's provider profiles on a gateway that holds old ones: the update carries
the version that the gateway has, a conflict is tried again, a refusal is
logged and raised, and the profiles are put right at the next sandbox, grant,
start or reconcile run."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    MCP_KEY_ENV,
    MCP_PROFILE,
    OpenShellAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
    _request,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_RUNNING,
    CodingEnvironmentError,
)
from naas_abi_sdk.openshell.client import PROFILE_TRIES, OpenShellError
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

GIT = "abi-forgejo-git"
OLD, NEW = "http://old-forge.test:3000", "http://new-forge.test:3000"
OLD_API = "https://old-api.test/mcp"
NEW_API = "https://new-api.test/mcp"


@pytest.fixture
def gateway() -> Iterator[tuple[str, FakeState]]:
    with fake_gateway() as (address, state):
        yield address, state


def _abi(address: str, git_url: str = NEW, mcp: str = NEW_API) -> OpenShellAdapter:
    """ABI after a start, with these host names in its configuration."""
    adapter = _adapter(address, git_url=git_url, sleep=lambda seconds: None)
    adapter.use_mcp_endpoint(mcp)
    return adapter


def _host(state: FakeState, workspace: str, profile: str) -> str:
    (endpoint,) = state.profiles[(workspace, profile)].endpoints
    return endpoint.host


@pytest.fixture
def old(gateway) -> tuple[str, FakeState, str, str]:
    """A workspace that an earlier configuration made: the address, the
    gateway's state, the workspace and its sandbox's id."""
    address, state = gateway
    status = _abi(address, OLD, OLD_API).provision_sandbox(_request())
    workspace, _ = status.id.split(".")
    assert _host(state, workspace, GIT) == "old-forge.test"
    assert _host(state, workspace, MCP_PROFILE) == "old-api.test"
    return address, state, workspace, status.id


def test_a_new_sandbox_gets_the_changed_hosts(old):
    address, state, workspace, _ = old
    _abi(address).provision_sandbox(_request("second"))
    assert _host(state, workspace, GIT) == "new-forge.test"
    assert _host(state, workspace, MCP_PROFILE) == "new-api.test"
    # Only the profiles that changed, once each, at the next version.
    assert sorted(state.profile_updates) == sorted([GIT, MCP_PROFILE])
    assert state.profiles[(workspace, GIT)].resource_version == 2


def test_the_same_profiles_are_not_written_again(old):
    """A profile written again would reload the policy of each sandbox."""
    address, state, _, _ = old
    _abi(address, OLD, OLD_API).provision_sandbox(_request("second"))
    assert state.profile_updates == []


def test_an_update_that_meets_another_writer_is_tried_again(old):
    address, state, workspace, _ = old
    state.profile_conflicts[GIT] = 2
    _abi(address).provision_sandbox(_request("second"))
    assert _host(state, workspace, GIT) == "new-forge.test"
    assert state.profile_conflicts[GIT] == 0
    # Version 1, moved twice by the other writer, then ABI's update.
    assert state.profiles[(workspace, GIT)].resource_version == 4


def test_a_profile_that_never_stays_is_refused(old, caplog):
    address, state, workspace, _ = old
    state.profile_conflicts[GIT] = PROFILE_TRIES
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(CodingEnvironmentError, match=GIT),
    ):
        _abi(address).provision_sandbox(_request("second"))
    assert _host(state, workspace, GIT) == "old-forge.test"
    assert GIT in caplog.text


def test_a_refused_update_is_logged_and_told(old, caplog):
    """``updated: false`` with a reason: the caller knows, the log names the
    profile and the reason, and the other profiles are written."""
    address, state, workspace, _ = old
    state.refused_profiles[GIT] = "the host is not allowed here"
    adapter = _abi(address)
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(CodingEnvironmentError, match="the host is not allowed here"),
    ):
        adapter.provision_sandbox(_request("second"))
    (line,) = [r.getMessage() for r in caplog.records if GIT in r.getMessage()]
    assert workspace in line and "the host is not allowed here" in line
    assert _host(state, workspace, GIT) == "old-forge.test"
    assert _host(state, workspace, MCP_PROFILE) == "new-api.test"
    # Not remembered as done: the next use writes it.
    state.refused_profiles.clear()
    adapter.provision_sandbox(_request("second"))
    assert _host(state, workspace, GIT) == "new-forge.test"


def test_a_profile_removed_meanwhile_is_imported(old):
    address, state, workspace, _ = old
    client = _abi(address).client
    real, seen = client.provider_profile, []

    def gone(name: str, profile: str) -> Any:
        if not seen:
            seen.append(profile)
            del state.profiles[(name, profile)]
        return real(name, profile)

    client.provider_profile = gone  # type: ignore[method-assign]
    written = client.import_profiles(workspace, _abi(address)._profiles)
    assert seen[0] in written and GIT in written
    assert (workspace, seen[0]) in state.profiles


def _grant_mcp(adapter: OpenShellAdapter, environment: str) -> Any:
    return adapter.grant_credential(
        workspace_id=environment,
        profile=MCP_PROFILE,
        env_var=MCP_KEY_ENV,
        value="a-value-of-this-test",
        label="test",
    )


def test_a_grant_in_a_sandbox_made_before_gets_the_new_host(old):
    address, state, workspace, environment = old
    _grant_mcp(_abi(address), environment)
    assert _host(state, workspace, MCP_PROFILE) == "new-api.test"


@pytest.mark.parametrize("use", ["grant", "start", "sandbox", "reconcile"])
def test_a_profile_gone_from_the_gateway_comes_back(gateway, use):
    """The gateway loses a profile that this process wrote (a restore from an
    older backup): the next use writes it again, with no restart of ABI."""
    address, state = gateway
    adapter = _abi(address)
    environment = adapter.provision_sandbox(_request()).id
    workspace, _ = environment.split(".")
    del state.profiles[(workspace, MCP_PROFILE)]
    if use == "grant":
        assert _grant_mcp(adapter, environment).env_vars == (MCP_KEY_ENV,)
    elif use == "start":
        adapter.stop(workspace_id=environment)
        adapter.start(workspace_id=environment)
    elif use == "sandbox":
        adapter.provision_sandbox(_request("second"))
    else:
        assert adapter.sandbox_policy_writer().refresh_backend() == 0
    assert _host(state, workspace, MCP_PROFILE) == "new-api.test"


@pytest.mark.parametrize("use", ["grant", "reconcile"])
def test_an_old_profile_that_comes_back_is_put_right(gateway, use):
    """A process that still runs with the old hosts writes them after this one
    wrote the new ones: the next use of this one corrects them."""
    address, state = gateway
    adapter = _abi(address)
    environment = adapter.provision_sandbox(_request()).id
    workspace, _ = environment.split(".")
    earlier = _abi(address, OLD, OLD_API).sandbox_policy_writer()
    assert earlier.refresh_backend() == 0
    assert _host(state, workspace, GIT) == "old-forge.test"
    assert _host(state, workspace, MCP_PROFILE) == "old-api.test"
    if use == "grant":
        _grant_mcp(adapter, environment)
    else:
        assert adapter.sandbox_policy_writer().refresh_backend() == 0
        assert _host(state, workspace, GIT) == "new-forge.test"
    assert _host(state, workspace, MCP_PROFILE) == "new-api.test"


def test_a_refused_profile_stops_only_its_own_grant(old):
    """The forge's profile is refused: a key for ABI's API is still granted."""
    address, state, workspace, environment = old
    state.refused_profiles[GIT] = "the host is not allowed here"
    adapter = _abi(address)
    assert _grant_mcp(adapter, environment).env_vars == (MCP_KEY_ENV,)
    assert _host(state, workspace, MCP_PROFILE) == "new-api.test"
    state.refused_profiles[MCP_PROFILE] = "not this one"
    adapter.use_mcp_endpoint("https://third-api.test/mcp")
    with pytest.raises(CodingEnvironmentError, match="not this one"):
        _grant_mcp(adapter, environment)


def test_a_start_puts_the_profiles_right(old):
    address, state, workspace, environment = old
    adapter = _abi(address)
    adapter.stop(workspace_id=environment)
    assert adapter.start(workspace_id=environment).phase == PHASE_RUNNING
    assert _host(state, workspace, GIT) == "new-forge.test"


def test_a_refused_profile_does_not_stop_a_start(old, caplog):
    address, state, _, environment = old
    state.refused_profiles[GIT] = "the host is not allowed here"
    adapter = _abi(address)
    adapter.stop(workspace_id=environment)
    with caplog.at_level(logging.WARNING):
        assert adapter.start(workspace_id=environment).phase == PHASE_RUNNING
    assert "the host is not allowed here" in caplog.text


def test_a_reconcile_run_puts_each_workspace_right_with_no_use(old):
    address, state, workspace, _ = old
    other = _abi(address, OLD, OLD_API).provision_sandbox(
        _request("dev", workspace="ws-2")
    )
    writer = _abi(address).sandbox_policy_writer()
    assert writer.refresh_backend() == 0
    for name in (workspace, other.id.split(".")[0]):
        assert _host(state, name, GIT) == "new-forge.test"
        assert _host(state, name, MCP_PROFILE) == "new-api.test"
    # A run that finds no difference writes nothing.
    done = list(state.profile_updates)
    versions = {k: p.resource_version for k, p in state.profiles.items()}
    state.calls.clear()
    assert writer.refresh_backend() == 0
    assert state.profile_updates == done
    assert {k: p.resource_version for k, p in state.profiles.items()} == versions
    assert "GetProviderProfile" in state.calls
    assert not {"ImportProviderProfiles", "UpdateProviderProfiles"} & set(state.calls)
    # One that something else changed is written again, alone.
    state.profiles[(workspace, GIT)].endpoints[0].host = "changed-later.test"
    assert writer.refresh_backend() == 0
    assert _host(state, workspace, GIT) == "new-forge.test"
    assert state.profile_updates == [*done, GIT]


def test_a_reconcile_run_tries_a_refused_workspace_again(old):
    address, state, workspace, _ = old
    writer = _abi(address).sandbox_policy_writer()
    state.refused_profiles[GIT] = "not now"
    assert writer.refresh_backend() == 1
    state.refused_profiles.clear()
    assert writer.refresh_backend() == 0
    assert _host(state, workspace, GIT) == "new-forge.test"


def test_an_update_with_no_version_is_refused_by_the_gateway(old):
    """What the gateway does with an update that has no version (the fake has
    the real gateway's answer): nothing changes, and only the answer says so."""
    from naas_abi_sdk.openshell.client import profile_message, stubs

    address, state, workspace, _ = old
    client = _abi(address).client
    pb, spb = stubs()[1], stubs()[4]
    (data,) = [p for p in _abi(address)._profiles if p["id"] == GIT]

    def update(version: int) -> Any:
        return client.rpc(
            "UpdateProviderProfiles",
            pb.UpdateProviderProfilesRequest(
                workspace_scope=client.selector(workspace),
                profile=pb.ProviderProfileImportItem(
                    profile=profile_message(pb, spb, data), source="abi"
                ),
                id=GIT,
                expected_resource_version=version,
            ),
        )

    answer = update(0)
    assert not answer.updated and "resource_version" in answer.diagnostics[0].field
    with pytest.raises(OpenShellError) as stale:
        update(7)
    assert stale.value.code == "ABORTED"
    assert _host(state, workspace, GIT) == "old-forge.test"
