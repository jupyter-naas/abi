"""The OpenShell adapter against a gateway in the test process (no Docker)."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Iterator
from typing import Any

import grpc
import pytest
from naas_abi_core import logger
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    AGENT_BINARIES,
    GIT_PROFILE,
    GIT_TOKEN_ENV,
    MCP_KEY_ENV,
    MCP_PROFILE,
    OpenShellAdapter,
    _port_error,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_RUNNING,
    CodingEnvironmentError,
    GitCredential,
    InvalidRequestError,
    ProvisionFailedError,
    SandboxRequest,
    TemplateNotFoundError,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.tests.coding_environment__secondary_adapter__generic_test import (
    GenericSandboxAdapterTest,
)
from naas_abi_sdk.openshell.client import GIT_ROUTES
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

IMAGE = "registry.example.com/agents@sha256:" + "b" * 64
SECRET_VALUE = "sk-test-value-that-must-stay-hidden"
TOKEN_VALUE = "forge-token-value-that-must-stay-hidden"


def _adapter(address: str, **overrides) -> OpenShellAdapter:
    options: dict[str, Any] = {
        "gateway": address,
        "ca_cert_secret": "OPENSHELL_CA_CERT",
        "client_cert_secret": "OPENSHELL_CLIENT_CERT",
        "client_key_secret": "OPENSHELL_CLIENT_KEY",
        "templates": [{"id": "agents", "image": IMAGE, "name": "Agents"}],
        "egress": [{"host": "example.com", "binaries": ["/usr/bin/curl"]}],
        "git_url": "http://forge.test:3000",
        "channel_factory": lambda: grpc.insecure_channel(address),
        "aio_channel_factory": lambda: grpc.aio.insecure_channel(address),
        "sleep": lambda _s: time.sleep(0.01),
        "ready_timeout_seconds": 5.0,
    }
    options.update(overrides)
    return OpenShellAdapter(**options)


@pytest.fixture
def gateway() -> Iterator[tuple[str, FakeState]]:
    with fake_gateway() as running:
        yield running


def _request(name: str = "dev", **kw) -> SandboxRequest:
    fields: dict[str, Any] = {
        "owner": "alice",
        "organization": "org-1",
        "workspace": "ws-1",
        "template_id": "agents",
        "name": name,
    }
    fields.update(kw)
    return SandboxRequest(**fields)


class TestOpenShellAdapter(GenericSandboxAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return OpenShellAdapter


# -- configuration ---------------------------------------------------------------


def test_an_image_without_a_digest_is_refused():
    with pytest.raises(InvalidRequestError, match="digest"):
        _adapter("127.0.0.1:1", templates=[{"id": "x", "image": "agents:latest"}])


def test_the_tls_material_is_named_never_given():
    with pytest.raises(InvalidRequestError):
        _adapter("127.0.0.1:1", ca_cert_secret="-----BEGIN CERTIFICATE-----\nMII")


def test_a_forge_on_a_sub_path_is_refused():
    with pytest.raises(InvalidRequestError, match="sub-path"):
        _adapter("127.0.0.1:1", git_url="https://forge.example.com/git")


def test_the_tls_material_is_read_from_secrets_by_name():
    read: list[str] = []
    pem = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"
    import base64

    values = {
        "OPENSHELL_CA_CERT": pem,
        "OPENSHELL_CLIENT_CERT": base64.b64encode(pem.encode()).decode(),
    }

    def reader(key: str) -> str | None:
        read.append(key)
        return values.get(key)

    adapter = _adapter("127.0.0.1:1", secret_reader=reader)
    assert adapter._pem("OPENSHELL_CA_CERT").startswith(b"-----BEGIN")
    assert adapter._pem("OPENSHELL_CLIENT_CERT").startswith(b"-----BEGIN")
    with pytest.raises(CodingEnvironmentError, match="OPENSHELL_CLIENT_KEY is missing"):
        adapter._pem("OPENSHELL_CLIENT_KEY")
    assert read == [
        "OPENSHELL_CA_CERT",
        "OPENSHELL_CLIENT_CERT",
        "OPENSHELL_CLIENT_KEY",
    ]


# -- workspaces, policy, provision --------------------------------------------------


def test_an_operator_gets_no_membership_and_still_provisions(gateway):
    """On a gateway with OIDC, the engine is an mTLS operator (OU=operator): an
    admin of every workspace. The adapter adds no member, which a token with
    the same subject would hold."""
    address, state = gateway
    state.roles = ["operator"]
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    assert status.phase == PHASE_RUNNING
    workspace, _sandbox = status.id.split(".")
    assert workspace in state.workspaces
    assert state.members == set()
    assert "AddWorkspaceMember" not in state.calls
    adapter.provision_sandbox(_request(name="second"))
    assert state.members == set()


def test_an_mtls_client_that_is_not_an_operator_is_made_a_member(gateway):
    """On a gateway without OIDC (the Docker driver), the client certificate
    is an ordinary mTLS user: the adapter adds it as the workspace's admin."""
    address, state = gateway
    state.roles = ["openshell-user"]
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    workspace, _sandbox = status.id.split(".")
    assert state.members == {(workspace, "abi-test-client")}


def test_a_sandbox_is_made_in_the_workspace_of_its_abi_workspace(gateway):
    address, state = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    assert status.phase == PHASE_RUNNING and status.agent_ready
    assert (
        status.owner == "alice" and status.name == "dev" and status.template == "agents"
    )
    workspace, sandbox = status.id.split(".")
    labels = dict(state.workspaces[workspace].metadata.labels)
    assert labels == {
        "abi.managed": "true",
        "abi.org": "org-1",
        "abi.workspace": "ws-1",
    }
    # The adapter's own identity is a member of the workspace.
    assert (workspace, "abi-test-client") in state.members
    assert {p for (w, p) in state.profiles if w == workspace} == {
        "abi-claude-code",
        "abi-claude-code-subscription",
        "abi-codex",
        "abi-opencode",
        "abi-opencode-anthropic",
        GIT_PROFILE,
    }
    made = state.sandboxes[(workspace, sandbox)]
    assert dict(made.metadata.labels) == {
        "abi.managed": "true",
        "abi.org": "org-1",
        "abi.workspace": "ws-1",
        "abi.owner": "alice",
        "abi.environment": "dev",
    }
    assert made.spec.template.image == IMAGE


def test_the_sandbox_policy_is_whole_and_denies_by_default(gateway):
    address, state = gateway
    status = _adapter(address).provision_sandbox(_request())
    policy = state.sandboxes[tuple(status.id.split("."))].spec.policy
    read_write = ["/sandbox", "/tmp", "/dev/null"]  # nosec B108 - in the sandbox
    assert list(policy.filesystem.read_write) == read_write
    rules = dict(policy.network_policies)
    assert sorted(rules) == ["abi_egress_0", "abi_git"]
    assert [(e.host, e.port) for e in rules["abi_egress_0"].endpoints] == [
        ("example.com", 443)
    ]
    assert [b.path for b in rules["abi_egress_0"].binaries] == ["/usr/bin/curl"]
    assert [(e.host, e.port) for e in rules["abi_git"].endpoints] == [
        ("forge.test", 3000)
    ]
    assert [b.path for b in rules["abi_git"].binaries] == ["/usr/bin/git"]


def _routes(endpoint) -> set[tuple[str, str]]:
    return {(rule.allow.method, rule.allow.path) for rule in endpoint.rules}


def test_git_reaches_its_own_routes_of_the_forge_and_not_the_forges_api(gateway):
    # The token is the person's: with the whole host, a program that git starts
    # could merge or approve with it. What a sandbox may do is what its own rule
    # or the provider's profile allows, so both must hold the limit.
    address, state = gateway
    status = _adapter(address).provision_sandbox(_request())
    workspace, sandbox = status.id.split(".")
    policy = state.sandboxes[(workspace, sandbox)].spec.policy
    (own,) = dict(policy.network_policies)["abi_git"].endpoints
    (profile,) = state.profiles[(workspace, GIT_PROFILE)].endpoints
    for endpoint in (own, profile):
        assert endpoint.access == 0  # no preset: a preset opens every path
        assert endpoint.protocol == "rest" and endpoint.enforcement != 0
        assert _routes(endpoint) == set(GIT_ROUTES)
    assert not [path for _, path in GIT_ROUTES if "api" in path or path == "/**"]


def test_ownership_and_lists_come_from_the_gateway(gateway):
    address, _state = gateway
    made = _adapter(address).provision_sandbox(_request())
    _adapter(address).provision_sandbox(_request("other", owner="bob"))
    # Another process (a restart) finds them, and imports the profiles again.
    again = _adapter(address)
    assert [e.id for e in again.list_environments(user_id="alice")] == [made.id]
    assert {e.owner for e in again.list_all_environments()} == {"alice", "bob"}
    assert again.get_status(workspace_id=made.id).owner == "alice"
    again.provision_sandbox(_request("third"))
    assert again.get_logs(workspace_id=made.id) == ["INFO supervisor: ready"]


def test_a_second_provision_of_a_name_conflicts(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    adapter.provision_sandbox(_request())
    with pytest.raises(WorkspaceNameConflictError):
        adapter.provision_sandbox(_request())


def test_an_unknown_template_is_not_found(gateway):
    address, _ = gateway
    with pytest.raises(TemplateNotFoundError):
        _adapter(address).provision_sandbox(_request(template_id="nope"))


def test_a_failed_provision_leaves_nothing(gateway):
    address, state = gateway
    state.fail_ready = True
    git = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    with pytest.raises(ProvisionFailedError):
        _adapter(address).provision_sandbox(_request(repository="acme/proj", git=git))
    assert state.sandboxes == {} and state.providers == {}


def test_a_failed_clone_leaves_nothing(gateway):
    address, state = gateway
    state.clone_exit_code = 128
    git = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    with pytest.raises(ProvisionFailedError, match="Clone of acme/proj failed"):
        _adapter(address).provision_sandbox(_request(repository="acme/proj", git=git))
    assert state.sandboxes == {} and state.providers == {}


def test_the_git_token_is_a_credential_of_the_forge_and_the_clone_sees_a_placeholder(
    gateway,
):
    address, state = gateway
    adapter = _adapter(address)
    git = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    status = adapter.provision_sandbox(_request(repository="acme/proj", git=git))
    workspace, sandbox = status.id.split(".")
    (provider,) = [p for (w, _n), p in state.providers.items() if w == workspace]
    assert provider.type == GIT_PROFILE
    assert dict(provider.credentials) == {GIT_TOKEN_ENV: TOKEN_VALUE}
    assert provider.metadata.annotations["abi.git-token"] == "abi-alice-1"
    assert state.attached[(workspace, sandbox)] == [provider.metadata.name]
    (clone,) = state.clones
    assert clone[-3:] == ["http://forge.test:3000/acme/proj.git", "/sandbox/proj", ""]
    assert TOKEN_VALUE not in " ".join(clone)
    assert "$ABI_GIT_TOKEN" in clone[5]  # the helper reads the placeholder
    assert adapter.git_token_names(workspace_id=status.id) == ["abi-alice-1"]
    assert TOKEN_VALUE not in repr(git)


def test_the_clone_takes_the_branch_after_the_repository(gateway):
    address, state = gateway
    git = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    _adapter(address).provision_sandbox(
        _request(repository="acme/proj", git=git, branch="feat/one")
    )
    (clone,) = state.clones
    assert clone[-3:] == [
        "http://forge.test:3000/acme/proj.git",
        "/sandbox/proj",
        "feat/one",
    ]
    # The script checks the branch out, or makes it, after "--": its runs are
    # in OpenShellAdapter_forges_test.py (test_the_clone_script_*).
    assert 'checkout --quiet -b "$branch" --' in clone[2]


@pytest.mark.parametrize(
    "branch", ["-b", "a..b", "x y", "x;rm", "feat/.hidden", "x.lock", "", "a/"]
)
def test_a_bad_branch_is_refused_before_anything_is_made(gateway, branch):
    address, state = gateway
    git = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    with pytest.raises(InvalidRequestError):
        _adapter(address).provision_sandbox(
            _request(repository="acme/proj", git=git, branch=branch)
        )
    assert state.sandboxes == {} and state.providers == {}


def test_a_branch_needs_a_repository(gateway):
    address, state = gateway
    with pytest.raises(InvalidRequestError):
        _adapter(address).provision_sandbox(_request(branch="main"))
    assert state.sandboxes == {}


def _profile(state: FakeState, workspace: str, profile_id: str) -> Any:
    return state.profiles[(workspace, profile_id)]


def test_the_mcp_endpoint_is_on_the_allow_list_with_its_own_profile(gateway):
    address, state = gateway
    adapter = _adapter(address)
    adapter.use_mcp_endpoint("https://api.example.com/api/agent-sessions/mcp")
    status = adapter.provision_sandbox(_request())
    workspace, sandbox = status.id.split(".")
    profile = _profile(state, workspace, MCP_PROFILE)
    (endpoint,) = profile.endpoints
    assert (endpoint.host, endpoint.port) == ("api.example.com", 443)
    (credential,) = profile.credentials
    assert list(credential.env_vars) == [MCP_KEY_ENV]
    assert credential.stable_placeholder and credential.auth_style == "bearer"
    assert sorted(b.path for b in profile.binaries) == sorted(AGENT_BINARIES)
    rules = state.sandboxes[(workspace, sandbox)].spec.policy.network_policies
    rule = rules["abi_mcp"]
    assert [(e.host, e.port) for e in rule.endpoints] == [("api.example.com", 443)]
    assert sorted(b.path for b in rule.binaries) == sorted(AGENT_BINARIES)


def test_without_an_mcp_endpoint_there_is_no_mcp_profile_or_rule(gateway):
    address, state = gateway
    status = _adapter(address).provision_sandbox(_request())
    workspace, sandbox = status.id.split(".")
    assert (workspace, MCP_PROFILE) not in state.profiles
    rules = state.sandboxes[(workspace, sandbox)].spec.policy.network_policies
    assert "abi_mcp" not in rules


@pytest.mark.parametrize(
    "url", ["ftp://host/mcp", "https://user:pw@host/mcp", "not a url", "https:///mcp"]
)
def test_a_bad_mcp_endpoint_is_refused(gateway, url):
    address, _ = gateway
    with pytest.raises(InvalidRequestError):
        _adapter(address).use_mcp_endpoint(url)


def test_a_workspace_made_before_the_mcp_endpoint_gets_its_profile_at_the_grant(
    gateway,
):
    address, state = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    workspace, _ = status.id.split(".")
    assert (workspace, MCP_PROFILE) not in state.profiles
    adapter.use_mcp_endpoint("http://host.openshell.internal:9879/mcp")
    grant = adapter.grant_credential(
        workspace_id=status.id,
        profile=MCP_PROFILE,
        value=SECRET_VALUE,
        label="agent_session/s1",
        env_var=MCP_KEY_ENV,
    )
    assert grant.env_vars == (MCP_KEY_ENV,)
    (endpoint,) = _profile(state, workspace, MCP_PROFILE).endpoints
    assert (endpoint.host, endpoint.port) == ("host.openshell.internal", 9879)


def test_a_credential_gets_a_new_value_under_the_same_stable_placeholder(
    gateway, log_lines
):
    address, state = gateway
    adapter = _adapter(address)
    adapter.use_mcp_endpoint("https://api.example.com/mcp")
    status = adapter.provision_sandbox(_request())
    grant = adapter.grant_credential(
        workspace_id=status.id,
        profile=MCP_PROFILE,
        value="first-key-value",
        label="agent_session/s1",
        env_var=MCP_KEY_ENV,
    )
    before = adapter.credential_placeholder(workspace_id=status.id, env_var=MCP_KEY_ENV)
    assert before.startswith("openshell:resolve:env:s") and before.endswith(MCP_KEY_ENV)
    adapter.update_credential(
        workspace_id=status.id, provider=grant.provider, value="second-key-value"
    )
    workspace, _ = status.id.split(".")
    provider = state.providers[(workspace, grant.provider)]
    assert dict(provider.credentials) == {MCP_KEY_ENV: "second-key-value"}
    assert state.updates == [grant.provider]
    after = adapter.credential_placeholder(workspace_id=status.id, env_var=MCP_KEY_ENV)
    assert after == before
    assert not any("key-value" in line for line in log_lines)


def test_a_placeholder_is_read_only_when_it_is_one(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    with pytest.raises(CodingEnvironmentError, match="no placeholder") as caught:
        adapter.credential_placeholder(workspace_id=status.id, env_var="PATH")
    assert "/usr" not in str(caught.value)  # never what the variable holds
    with pytest.raises(InvalidRequestError):
        adapter.credential_placeholder(workspace_id=status.id, env_var="A;B")


def test_a_credential_of_another_sandbox_is_neither_changed_nor_revoked(gateway):
    address, state = gateway
    adapter = _adapter(address)
    mine = adapter.provision_sandbox(_request())
    other = adapter.provision_sandbox(_request("other"))
    grant = adapter.grant_credential(
        workspace_id=other.id, profile="abi-claude-code", value=SECRET_VALUE, label="K"
    )
    with pytest.raises(WorkspaceNotFoundError):
        adapter.update_credential(
            workspace_id=mine.id, provider=grant.provider, value="x"
        )
    adapter.revoke_credential(workspace_id=mine.id, provider=grant.provider)
    workspace, sandbox = other.id.split(".")
    assert state.attached[(workspace, sandbox)] == [grant.provider]
    assert state.updates == []


def test_revoke_detaches_and_deletes_a_credential_and_does_no_harm_twice(gateway):
    address, state = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    grant = adapter.grant_credential(
        workspace_id=status.id, profile="abi-claude-code", value=SECRET_VALUE, label="K"
    )
    assert adapter.revoke_credential(workspace_id=status.id, provider=grant.provider)
    workspace, sandbox = status.id.split(".")
    assert state.attached[(workspace, sandbox)] == []
    assert (workspace, grant.provider) not in state.providers
    # Done again, or on no sandbox: nothing was there.
    assert not adapter.revoke_credential(
        workspace_id=status.id, provider=grant.provider
    )
    assert not adapter.revoke_credential(
        workspace_id="not-an-id", provider=grant.provider
    )


def test_delete_removes_the_sandbox_and_its_providers_and_does_no_harm_twice(gateway):
    address, state = gateway
    adapter = _adapter(address)
    git = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    status = adapter.provision_sandbox(_request(repository="acme/proj", git=git))
    adapter.grant_credential(
        workspace_id=status.id,
        profile="abi-claude-code",
        value=SECRET_VALUE,
        label="KEY",
    )
    adapter.delete(workspace_id=status.id)
    assert state.sandboxes == {} and state.providers == {}
    adapter.delete(workspace_id=status.id)
    adapter.delete(workspace_id="not-an-id")
    assert adapter.git_token_names(workspace_id=status.id) == []
    with pytest.raises(WorkspaceNotFoundError):
        adapter.get_status(workspace_id=status.id)


def test_access_is_not_an_editor_url(gateway):
    address, _ = gateway
    with pytest.raises(NotImplementedError):
        _adapter(address).get_access(
            workspace_id="x.y", user_id="alice", app_slug="code"
        )


# -- credentials ------------------------------------------------------------------------


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    yield lines
    logger.remove(sink)


def test_a_granted_secret_reaches_one_sandbox_as_a_placeholder(gateway, log_lines):
    address, state = gateway
    adapter = _adapter(address)
    mine = adapter.provision_sandbox(_request())
    other = adapter.provision_sandbox(_request("other"))
    grant = adapter.grant_credential(
        workspace_id=mine.id, profile="abi-claude-code", value=SECRET_VALUE, label="KEY"
    )
    assert grant.env_vars == ("ANTHROPIC_API_KEY",)
    assert SECRET_VALUE not in repr(grant)
    workspace, sandbox = mine.id.split(".")
    provider = state.providers[(workspace, grant.provider)]
    assert dict(provider.credentials) == {"ANTHROPIC_API_KEY": SECRET_VALUE}
    assert state.attached[(workspace, sandbox)] == [grant.provider]
    assert state.attached[tuple(other.id.split("."))] == []
    assert not any(SECRET_VALUE in line for line in log_lines)

    async def env_of(env_id: str) -> str:
        process = await adapter.open_process(
            workspace_id=env_id, argv=["sh", "-c", 'printf %s "$ANTHROPIC_API_KEY"']
        )
        out = b""
        while (item := await process.read()) is not None:
            out += item.data
        return out.decode()

    assert asyncio.run(env_of(mine.id)).startswith("openshell:resolve:env:")
    assert asyncio.run(env_of(other.id)) == ""


def test_a_second_grant_of_a_variable_replaces_the_first(gateway):
    address, state = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    first = adapter.grant_credential(
        workspace_id=status.id, profile="abi-claude-code", value="one", label="KEY"
    )
    second = adapter.grant_credential(
        workspace_id=status.id, profile="abi-claude-code", value="two", label="KEY"
    )
    workspace, sandbox = status.id.split(".")
    assert state.attached[(workspace, sandbox)] == [second.provider]
    assert (workspace, first.provider) not in state.providers


def test_a_failed_re_grant_keeps_the_earlier_credential(gateway):
    address, state = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    first = adapter.grant_credential(
        workspace_id=status.id, profile="abi-claude-code", value="one", label="KEY"
    )
    state.fail_next_attach = True
    with pytest.raises(CodingEnvironmentError):
        adapter.grant_credential(
            workspace_id=status.id, profile="abi-claude-code", value="two", label="KEY"
        )
    workspace, sandbox = status.id.split(".")
    assert state.attached[(workspace, sandbox)] == [first.provider]
    assert [name for (w, name) in state.providers if w == workspace] == [first.provider]


def test_a_grant_names_a_known_profile_and_variable(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())
    with pytest.raises(InvalidRequestError, match="Unknown provider profile"):
        adapter.grant_credential(
            workspace_id=status.id, profile="nope", value=SECRET_VALUE, label="KEY"
        )
    with pytest.raises(InvalidRequestError, match="name the variable"):
        # OpenCode requires none of its three keys: the grant names one.
        adapter.grant_credential(
            workspace_id=status.id,
            profile="abi-opencode",
            value=SECRET_VALUE,
            label="KEY",
        )
    grant = adapter.grant_credential(
        workspace_id=status.id,
        profile="abi-opencode",
        value=SECRET_VALUE,
        label="KEY",
        env_var="OPENROUTER_API_KEY",
    )
    assert grant.env_vars == ("OPENROUTER_API_KEY",)
    with pytest.raises(WorkspaceNotFoundError):
        adapter.grant_credential(
            workspace_id="w000000000000000000.e000000000000000000",
            profile="abi-claude-code",
            value=SECRET_VALUE,
            label="KEY",
        )


def test_a_gateway_error_never_holds_the_value():
    class Refused(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.INVALID_ARGUMENT

        def details(self):
            return f"credential {SECRET_VALUE} is malformed"

    error = _port_error("CreateProvider", Refused(), SECRET_VALUE)
    assert isinstance(error, InvalidRequestError)
    assert SECRET_VALUE not in str(error)


def test_a_value_that_crosses_the_cut_of_an_error_text_leaves_no_part():
    class Long(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.INVALID_ARGUMENT

        def details(self):
            # The value starts at character 280 and crosses character 300.
            return "x" * 280 + SECRET_VALUE + " y"

    error = str(_port_error("CreateProvider", Long(), SECRET_VALUE))
    assert SECRET_VALUE[:10] not in error and "***" in error


# -- processes ---------------------------------------------------------------------------


async def _drain(process) -> tuple[bytes, bytes, int | None]:
    out, err = b"", b""
    while (item := await process.read()) is not None:
        if item.stream == "stdout":
            out += item.data
        elif item.stream == "stderr":
            err += item.data
    return out, err, process.exit_code


def test_a_process_streams_stdin_stdout_stderr_and_its_exit_code(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run():
        cat = await adapter.open_process(workspace_id=status.id, argv=["cat"])
        await cat.write(b"line one\n")
        await cat.write(b"line two\n")
        await cat.close_stdin()
        assert await _drain(cat) == (b"line one\nline two\n", b"", 0)
        failing = await adapter.open_process(
            workspace_id=status.id, argv=["sh", "-c", "echo out; echo err >&2; exit 3"]
        )
        assert await _drain(failing) == (b"out\n", b"err\n", 3)
        assert await failing.read() is None

    asyncio.run(run())


def test_a_process_gets_the_default_environment_with_the_callers_on_top(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run():
        process = await adapter.open_process(
            workspace_id=status.id,
            argv=["sh", "-c", 'echo "$TMPDIR $DISABLE_AUTOUPDATER $MODE"'],
            env={"MODE": "default", "TMPDIR": "/tmp"},  # nosec B108 - in the sandbox
        )
        return await _drain(process)

    assert asyncio.run(run())[0] == b"/tmp 1 default\n"
    with pytest.raises(InvalidRequestError):
        asyncio.run(adapter.open_process(workspace_id=status.id, argv=[]))
    with pytest.raises(InvalidRequestError):
        asyncio.run(
            adapter.open_process(
                workspace_id=status.id, argv=["true"], env={"A=B": "x"}
            )
        )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie is not alive.
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().split()[2] != "Z"
    except FileNotFoundError:
        return False


_LEAVE_A_CHILD = "setsid sleep 300 >/dev/null 2>&1 </dev/null & echo $!"


def test_kill_stops_the_children_that_left_the_process_group(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run() -> int:
        process = await adapter.open_process(
            workspace_id=status.id, argv=["sh", "-c", _LEAVE_A_CHILD + "; sleep 300"]
        )
        item = await process.read()
        assert item is not None and item.stream == "stdout"
        child = int(item.data.decode().split()[0])
        assert _alive(child)  # the reaper has something to do
        await process.kill()
        await process.kill()  # safe twice
        return child

    child = asyncio.run(run())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)


def test_the_end_of_the_stream_stops_the_children_left_behind(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run() -> int:
        process = await adapter.open_process(
            workspace_id=status.id, argv=["sh", "-c", _LEAVE_A_CHILD]
        )
        out, _err, code = await _drain(process)
        assert code == 0
        return int(out.decode().split()[0])

    child = asyncio.run(run())
    assert not _alive(child)


def test_a_tty_process_is_resized(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run() -> bytes:
        process = await adapter.open_process(
            workspace_id=status.id,
            argv=["sh", "-c", "stty size; read line; stty size"],
            tty=True,
            cols=100,
            rows=30,
        )
        out = b""
        while b"30 100" not in out:
            item = await process.read()
            assert item is not None
            out += item.data
        await process.resize(132, 43)
        await process.write(b"go\n")
        while (item := await process.read()) is not None:
            out += item.data
        assert process.exit_code == 0
        return out

    out = asyncio.run(run())
    assert b"30 100" in out and b"43 132" in out


def test_an_exec_of_an_unknown_sandbox_ends_with_no_exit(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    adapter.provision_sandbox(_request())

    async def run():
        process = await adapter.open_process(
            workspace_id="w000000000000000000.e000000000000000000", argv=["true"]
        )
        assert await process.read() is None
        assert process.exit_code is None

    asyncio.run(run())


def test_a_lost_stream_stops_the_children_left_behind(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run() -> int:
        process = await adapter.open_process(
            workspace_id=status.id, argv=["sh", "-c", _LEAVE_A_CHILD + "; sleep 300"]
        )
        item = await process.read()
        assert item is not None
        child = int(item.data.decode().split()[0])
        assert _alive(child)
        process._process.lose_stream()  # type: ignore[attr-defined]  # a client gone away
        assert await process.read() is None
        return child

    child = asyncio.run(run())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)


def test_a_read_cancelled_by_a_timeout_keeps_the_process(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run():
        process = await adapter.open_process(
            workspace_id=status.id, argv=["sh", "-c", 'read x; echo "got $x"']
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(process.read(), 0.3)
        await process.write(b"a\n")
        return await _drain(process)

    assert asyncio.run(run()) == (b"got a\n", b"", 0)


def test_a_kill_from_another_task_leaves_the_exit_to_the_reader(gateway):
    address, _ = gateway
    adapter = _adapter(address)
    status = adapter.provision_sandbox(_request())

    async def run():
        process = await adapter.open_process(
            workspace_id=status.id, argv=["sh", "-c", "echo start; sleep 300"]
        )
        items = []
        started = asyncio.Event()

        async def reader():
            while (item := await process.read()) is not None:
                items.append(item)
                started.set()

        task = asyncio.create_task(reader())
        await started.wait()
        await process.kill()
        await asyncio.wait_for(task, 10)
        return items, process.exit_code

    items, code = asyncio.run(run())
    assert items[0].data == b"start\n"
    assert items[-1].stream == "exit" and items[-1].exit_code == 143 == code


def test_a_public_only_rule_gets_the_public_addresses():
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        PUBLIC_ADDRESSES,
        ComposedSandboxPolicy,
        PolicyRule,
    )

    message = OpenShellAdapter.policy_message(
        ComposedSandboxPolicy(
            rules=(
                PolicyRule(
                    "abi_ws_1",
                    "a.example.com",
                    443,
                    ("/usr/bin/curl",),
                    public_only=True,
                ),
                PolicyRule("abi_git", "forge.example.org", 443, ("/usr/bin/git",)),
            )
        )
    )
    (limited,) = message.network_policies["abi_ws_1"].endpoints
    (forge,) = message.network_policies["abi_git"].endpoints
    assert list(limited.allowed_ips) == list(PUBLIC_ADDRESSES)
    assert list(forge.allowed_ips) == []


# -- the platform's blocks ------------------------------------------------------------


def test_the_configured_blocks_are_in_the_policy_base():
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        HostPattern,
    )

    adapter = _adapter(
        "127.0.0.1:1",
        blocked=[
            {"host": "HOST.openshell.internal"},
            {"host": "localhost", "port": 5432},
            {"host": "host.openshell.internal"},
        ],
    )
    base = adapter.policy_base()
    assert base.blocked == (
        HostPattern("host.openshell.internal"),
        HostPattern("localhost", 5432),
    )
    assert _adapter("127.0.0.1:1").policy_base().blocked == ()


@pytest.mark.parametrize(
    "item",
    [
        {"host": "10.0.0.1"},
        {"host": "*.com"},
        {"host": "example.com", "port": 0},
        {"host": "example.com", "binaries": ["/usr/bin/curl"]},
        "example.com",
    ],
)
def test_a_bad_block_is_refused_at_start(item):
    with pytest.raises(InvalidRequestError):
        _adapter("127.0.0.1:1", blocked=[item])
