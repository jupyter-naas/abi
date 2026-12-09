"""The OpenShell sandbox policy writer against a gateway in the test process:
the composed policy at create, ``UpdateConfig`` after a save (with its
compare-and-set), the reconcile run and a start."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import SystemClock
from naas_abi_core.services.agent_session.iam_catalog import CATALOG
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    PUBLIC_ADDRESSES,
    AllowedHost,
    HostPattern,
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
    SandboxPolicyService,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    ANNOTATION_POLICY_HASH,
    ANNOTATION_PROJECT,
    LABEL_PROJECT,
    OpenShellAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
    _request,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    ProvisionFailedError,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_sdk.openshell.client import OpenShellError
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

ORG = "abi:nexus:organization/org-1"
WS_1 = ORG + "/nexus:workspace/ws-1"
WS_2 = ORG + "/nexus:workspace/ws-2"
PROJECT = WS_1 + "/work:project/p-1"


class Setup:
    def __init__(self, address: str, state: FakeState) -> None:
        self.state = state
        self.adapter: OpenShellAdapter = _adapter(address)
        self.store = SandboxPolicyStoreInMemoryAdapter()
        self.records: list[tuple[str, dict[str, Any]]] = []
        self.writer = self.adapter.sandbox_policy_writer()
        self.policies = SandboxPolicyService(
            store=self.store,
            writer=self.writer,
            # No IAM: the agent_session tests check who may call.
            guard=ServiceGuard(CATALOG, lambda: None),
            clock=SystemClock(),
            record=lambda kind, data: self.records.append((kind, data)),
        )
        self.writer.bind_source(self.policies)

    def provision(self, name: str, **kw: Any) -> str:
        return self.adapter.provision_sandbox(_request(name, **kw)).id

    def sandbox(self, environment_id: str) -> Any:
        return self.state.sandboxes[self.adapter.parse_environment(environment_id)]

    def rules(self, environment_id: str) -> dict[str, Any]:
        return dict(self.sandbox(environment_id).spec.policy.network_policies)

    def hosts(self, environment_id: str) -> set[str]:
        return {
            endpoint.host
            for rule in self.rules(environment_id).values()
            for endpoint in rule.endpoints
        }

    def save(self, container: str, **fields: Any):
        current = self.store.get(container)
        return self.policies.update(
            SandboxPolicyDocument(container=container, **fields),
            container,
            current.version if current else 0,
        )


@pytest.fixture
def setup() -> Iterator[Setup]:
    with fake_gateway() as (address, state):
        made = Setup(address, state)
        yield made
        made.adapter.close()


def test_with_no_document_a_sandbox_gets_the_policy_it_had_before(setup):
    env = setup.provision("dev")
    sandbox = setup.sandbox(env)
    assert sandbox.spec.policy == setup.adapter.policy()
    assert set(setup.rules(env)) == {"abi_egress_0", "abi_git"}
    assert sandbox.metadata.annotations[ANNOTATION_POLICY_HASH] == (
        setup.policies.effective(WS_1).policy.hash
    )


def test_a_new_sandbox_gets_its_composed_policy_and_project_label(setup):
    setup.save(WS_1, allowed=(AllowedHost("ws.example.org"),))
    setup.save(PROJECT, allowed=(AllowedHost("p.example.org", port=8443),))
    in_project = setup.provision("in-project", project="p-1")
    in_workspace = setup.provision("in-workspace")
    sandbox = setup.sandbox(in_project)
    assert sandbox.metadata.labels[LABEL_PROJECT] == "p-1"
    assert sandbox.metadata.annotations[ANNOTATION_PROJECT] == "p-1"
    assert {"ws.example.org", "p.example.org"} <= setup.hosts(in_project)
    assert "p.example.org" not in setup.hosts(in_workspace)
    assert LABEL_PROJECT not in setup.sandbox(in_workspace).metadata.labels
    assert sandbox.metadata.annotations[ANNOTATION_POLICY_HASH] == (
        setup.policies.effective(PROJECT).policy.hash
    )


def test_a_sandbox_of_one_project_is_never_taken_again_in_another(setup):
    """The same owner and name in project A, in project B and at workspace
    level: three sandboxes, each with its own policy. Project B's block
    applies, and project A's allowed host stays out of B."""
    other = WS_1 + "/work:project/p-2"
    setup.save(PROJECT, allowed=(AllowedHost("a-only.example.org"),))
    setup.save(WS_1, allowed=(AllowedHost("ws.example.org"),))
    setup.save(
        other,
        blocked=(HostPattern("a-only.example.org"), HostPattern("ws.example.org")),
    )
    in_a = setup.provision("dev", project="p-1")
    assert setup.adapter.find_sandbox(_request("dev", project="p-2")) is None
    assert setup.adapter.find_sandbox(_request("dev")) is None
    assert setup.adapter.find_sandbox(_request("dev", project="p-1")).id == in_a
    in_b = setup.provision("dev", project="p-2")
    at_workspace = setup.provision("dev")
    assert len({in_a, in_b, at_workspace}) == 3
    assert {"a-only.example.org", "ws.example.org"} <= setup.hosts(in_a)
    assert "a-only.example.org" not in setup.hosts(in_b)
    assert "ws.example.org" not in setup.hosts(in_b)
    assert setup.sandbox(in_b).metadata.annotations[ANNOTATION_PROJECT] == "p-2"
    assert "a-only.example.org" not in setup.hosts(at_workspace)
    assert setup.adapter.find_sandbox(_request("dev", project="p-2")).id == in_b


def test_a_store_error_at_create_is_a_provision_error(setup):
    class Broken(SandboxPolicyStoreInMemoryAdapter):
        def get(self, container):
            raise OSError("the document store is down")

    setup.policies.store = Broken()
    with pytest.raises(ProvisionFailedError, match="not composed"):
        setup.provision("dev")
    assert setup.state.sandboxes == {}


def test_a_save_reaches_the_live_sandboxes_of_its_container(setup):
    ws_1 = setup.provision("a")
    project = setup.provision("b", project="p-1")
    ws_2 = setup.provision("c", workspace="ws-2")
    elsewhere = setup.provision("d", organization="org-2", workspace="ws-9")
    saved = setup.save(WS_1, allowed=(AllowedHost("new.example.org"),))
    assert (saved.updated, saved.failed) == (2, 0)
    assert "new.example.org" in setup.hosts(ws_1)
    assert "new.example.org" in setup.hosts(project)
    assert "new.example.org" not in setup.hosts(ws_2)
    updated = {name for _ws, name in setup.state.policy_updates}
    assert updated == {setup.adapter.parse_environment(e)[1] for e in (ws_1, project)}
    hash_1 = setup.sandbox(ws_1).metadata.annotations[ANNOTATION_POLICY_HASH]
    assert hash_1 == setup.policies.effective(WS_1).policy.hash
    # The organisation's floor reaches each of its workspaces, no other.
    saved = setup.save(ORG, blocked=(HostPattern("example.com"),))
    assert (saved.updated, saved.failed) == (3, 0)
    for env in (ws_1, project, ws_2):
        assert "example.com" not in setup.hosts(env)
        assert "forge.test" in setup.hosts(env)  # ABI's own forge stays
    assert "example.com" in setup.hosts(elsewhere)


def test_a_save_that_meets_another_writer_composes_and_writes_again(setup):
    env = setup.provision("a")
    name = setup.adapter.parse_environment(env)[1]
    setup.state.conflicts[name] = 2
    saved = setup.save(WS_1, allowed=(AllowedHost("new.example.org"),))
    assert (saved.updated, saved.failed) == (1, 0)
    assert "new.example.org" in setup.hosts(env)
    setup.state.conflicts[name] = 50
    saved = setup.save(WS_1, allowed=(AllowedHost("other.example.org"),))
    assert (saved.updated, saved.failed) == (0, 1)
    assert "other.example.org" not in setup.hosts(env)
    # The reconcile writes it once the sandbox holds still.
    setup.state.conflicts[name] = 0
    assert setup.policies.reconcile()["repaired"] == 1
    assert "other.example.org" in setup.hosts(env)


def test_the_reconcile_repairs_an_old_hash(setup):
    env = setup.provision("a")
    sandbox = setup.sandbox(env)
    sandbox.metadata.annotations[ANNOTATION_POLICY_HASH] = "old"
    assert setup.policies.reconcile() == {"checked": 1, "repaired": 1, "failed": 0}
    assert sandbox.metadata.annotations[ANNOTATION_POLICY_HASH] == (
        setup.policies.effective(WS_1).policy.hash
    )
    assert setup.policies.reconcile() == {"checked": 1, "repaired": 0, "failed": 0}


def test_a_gateway_that_fails_is_counted_and_recorded_once(setup):
    env = setup.provision("a")
    name = setup.adapter.parse_environment(env)[1]
    setup.state.failing_updates.add(name)
    saved = setup.save(WS_1, allowed=(AllowedHost("new.example.org"),))
    assert (saved.updated, saved.failed) == (0, 1)
    setup.policies.reconcile()
    failures = [d for kind, d in setup.records if kind == "sandbox_policy.write_failed"]
    assert len(failures) == 1 and failures[0]["sandbox"] == env


def test_a_start_writes_the_composed_policy(setup):
    env = setup.provision("a")
    # A document saved while no writer reached the sandbox.
    setup.store.put(
        SandboxPolicyDocument(
            container=WS_1, allowed=(AllowedHost("late.example.org"),)
        )
    )
    setup.adapter.sandbox_started(workspace_id=env)
    assert "late.example.org" in setup.hosts(env)


def test_the_service_writes_the_policy_of_a_sandbox_it_takes_again(setup):
    from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
        CodingEnvironmentService,
    )

    env = setup.provision("a")
    setup.store.put(
        SandboxPolicyDocument(
            container=WS_1, allowed=(AllowedHost("late.example.org"),)
        )
    )
    service = CodingEnvironmentService(setup.adapter)
    service._adopt_sandbox(setup.adapter.get_status(workspace_id=env))
    assert "late.example.org" in setup.hosts(env)


def test_the_writer_reads_only_abi_sandboxes(setup):
    env = setup.provision("a")
    assert [s.id for s in setup.writer.live_sandboxes(WS_1)] == [env]
    assert setup.writer.live_sandboxes(ORG + "/nexus:workspace/ws-none") == []
    assert setup.writer.sandbox("not-an-id") is None
    sandbox = setup.sandbox(env)
    sandbox.metadata.labels["abi.managed"] = "false"
    assert setup.writer.live_sandboxes(WS_1) == []
    assert setup.writer.sandbox(env) is None


def test_the_gateway_refuses_a_change_of_the_fixed_part(setup):
    env = setup.provision("a")
    workspace, name = setup.adapter.parse_environment(env)
    policy = setup.adapter.policy()
    policy.filesystem.read_write.append("/etc")
    with pytest.raises(OpenShellError) as refused:
        setup.adapter.client.update_policy(
            workspace, name, policy, expected_resource_version=0
        )
    assert refused.value.code == "FAILED_PRECONDITION"


# -- drafts: the connections a sandbox denied --------------------------------------------


def _wait(check: Any, timeout: float = 5.0) -> Any:
    import time

    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {check}")
        time.sleep(0.02)


def test_the_pending_chunks_of_a_sandbox(setup):
    env = setup.provision("dev")
    names = setup.adapter.parse_environment(env)
    setup.state.propose(*names, host="api.example.com", binary="/usr/bin/python3")
    setup.state.propose(*names, host="db.example.com", port=5432, protocol="tcp")
    setup.state.propose(*names, host="old.example.com", status="rejected")
    (first, second) = setup.writer.drafts(env)
    assert (first.host, first.port, first.protocol, first.access) == (
        "api.example.com",
        443,
        "rest",
        "read-write",
    )
    assert first.binary == "/usr/bin/python3"
    assert first.binaries == ("/usr/bin/python3",)
    assert first.rule_name == "allow_api_example_com_443"
    assert first.review_token
    assert (second.port, second.protocol, second.access) == (5432, "tcp", "full")
    assert setup.writer.drafts("not-abis") == []
    assert setup.writer.drafts("ws.gone") == []


def test_an_approval_adds_the_rule_and_a_rejection_does_not(setup):
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        DraftNotPending,
    )

    env = setup.provision("dev")
    names = setup.adapter.parse_environment(env)
    setup.state.propose(*names, host="api.example.com")
    setup.state.propose(*names, host="bad.example.com")
    approve, reject = setup.writer.drafts(env)
    stale = approve.__class__(**{**approve.__dict__, "review_token": "stale"})
    with pytest.raises(DraftNotPending):
        setup.writer.approve_draft(env, stale)
    setup.writer.approve_draft(env, approve)
    setup.writer.reject_draft(env, reject.id, "Rejected in ABI")
    assert "api.example.com" in setup.hosts(env)
    assert "bad.example.com" not in setup.hosts(env)
    # The approval limits the chunk's rule to the public addresses first.
    assert setup.state.draft_answers == [
        ("edit", names[1], approve.id),
        ("approve", names[1], approve.id),
        ("reject", names[1], reject.id),
    ]
    (endpoint,) = setup.rules(env)[approve.rule_name].endpoints
    assert list(endpoint.allowed_ips) == list(PUBLIC_ADDRESSES)
    assert setup.writer.drafts(env) == []
    # Answered already: not pending.
    with pytest.raises(DraftNotPending):
        setup.writer.reject_draft(env, approve.id, "again")
    with pytest.raises(DraftNotPending):
        setup.writer.approve_draft(env, approve)


def test_an_approval_adds_a_rule_limited_to_the_public_addresses(setup):
    """Any name may resolve to a private address: the rule that an approval
    adds reaches only a public one, as the composed rules of entries and
    grants do. A chunk edited so (an approval that failed after the edit) is
    not too wide, and is not edited again."""
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellSandboxPolicyWriter import (
        too_wide,
    )

    env = setup.provision("dev")
    names = setup.adapter.parse_environment(env)
    chunk = setup.state.propose(
        *names, host="10-0-0-1.nip.io", port=5432, protocol="tcp"
    )
    (draft,) = setup.writer.drafts(env)
    token = setup.writer._limit_to_public(names, draft)
    edited = setup.state.chunk(*names, chunk.id)
    assert list(edited.proposed_rule.endpoints[0].allowed_ips) == list(PUBLIC_ADDRESSES)
    assert token == edited.review_token != draft.review_token
    assert too_wide(edited) == ""
    (again,) = setup.writer.drafts(env)
    assert again.too_wide == ""
    setup.writer.approve_draft(env, again)
    assert [a for a, *_ in setup.state.draft_answers] == ["edit", "approve"]
    (endpoint,) = setup.rules(env)[draft.rule_name].endpoints
    assert list(endpoint.allowed_ips) == list(PUBLIC_ADDRESSES)
    assert "10.0.0.0/8" not in endpoint.allowed_ips


def test_an_approval_refuses_a_chunk_whose_proposal_changed(setup):
    """The chunk read is the one approved: a new review token (its proposal
    changed) or another connection after the edit is DraftNotPending."""
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        DraftNotPending,
    )

    env = setup.provision("dev")
    names = setup.adapter.parse_environment(env)
    chunk = setup.state.propose(*names, host="api.example.com")
    (draft,) = setup.writer.drafts(env)
    setup.state.chunk(*names, chunk.id).review_token = "moved"
    with pytest.raises(DraftNotPending):
        setup.writer.approve_draft(env, draft)
    (draft,) = setup.writer.drafts(env)
    real_edit = setup.writer._client.edit_draft

    def widen(workspace, name, chunk_id, rule):
        rule.endpoints[0].host = "other.example.com"
        real_edit(workspace, name, chunk_id, rule)

    setup.writer._client.edit_draft = widen
    with pytest.raises(DraftNotPending):
        setup.writer.approve_draft(env, draft)
    assert "other.example.com" not in setup.hosts(env)


def test_a_watch_gives_the_draft_updates_and_resumes_after_its_cursor(setup):
    import threading

    env = setup.provision("dev")
    names = setup.adapter.parse_environment(env)
    seen: list[str] = []
    errors: list[BaseException] = []
    watch = setup.writer.watch_drafts(env)

    def follow(w: Any) -> None:
        try:
            for cursor in w:
                seen.append(cursor)
        except BaseException as exc:  # noqa: BLE001 - checked below
            errors.append(exc)

    thread = threading.Thread(target=follow, args=(watch,), daemon=True)
    thread.start()
    _wait(lambda: setup.state.watching == 1)
    setup.state.propose(*names, host="a.example.com")
    _wait(lambda: len(seen) == 1)
    # A dropped stream ends the iteration with an error.
    setup.state.cut_watches = 1
    thread.join(5)
    assert errors and watch.cursor == seen[0]
    # Two updates while it is down; the next watch resumes after the cursor.
    setup.state.propose(*names, host="b.example.com")
    setup.state.propose(*names, host="c.example.com")
    again = setup.writer.watch_drafts(env, after_cursor=watch.cursor)
    resumed: list[str] = []
    for cursor in again:
        resumed.append(cursor)
        if len(resumed) == 2:
            break
    again.close()
    assert len(resumed) == 2 and resumed[0] != seen[0]
    with pytest.raises(ValueError):
        setup.writer.watch_drafts("not-abis")


def _certificate(common_name: str) -> str:
    """A self-signed certificate made for the test (PEM)."""
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


def test_a_live_sandbox_has_the_gateway_s_id(setup):
    env = setup.provision("dev")
    (live,) = setup.writer.live_sandboxes(WS_1)
    assert live.id == env
    assert live.backend_id == setup.sandbox(env).metadata.id
    assert live.backend_id


def test_abi_s_gateway_identity_is_its_certificate_s_subject():
    """As the gateway's records name ABI: an ``Admin`` when it is an mTLS
    operator (a gateway with OIDC), else a ``User`` (``user:``: the Docker
    driver, no OIDC)."""
    pem = _certificate("abi-gateway-client")
    with fake_gateway() as (address, state):
        for roles, identities in (
            (["operator"], ("abi-gateway-client",)),
            (["openshell-user"], ("user:abi-gateway-client",)),
        ):
            state.roles = roles
            adapter = _adapter(
                address,
                secret_reader=lambda key: (
                    pem if key == "OPENSHELL_CLIENT_CERT" else None
                ),
            )
            assert adapter.sandbox_policy_writer().gateway_identities() == identities
            adapter.close()
        # No certificate: no identity, and a warning without it.
        unread = _adapter(address, secret_reader=lambda key: None)
        assert unread.sandbox_policy_writer().gateway_identities() == ()
        unread.close()


def test_a_subject_that_was_not_read_is_read_again():
    pem = _certificate("abi-gateway-client")
    secrets: dict[str, str] = {}
    with fake_gateway() as (address, state):
        state.roles = ["operator"]
        adapter = _adapter(address, secret_reader=lambda key: secrets.get(key))
        writer = adapter.sandbox_policy_writer()
        # The secret is not there yet (or its read failed): no identity, not kept.
        assert writer.gateway_identities() == ()
        secrets["OPENSHELL_CLIENT_CERT"] = pem
        assert writer.gateway_identities() == ("abi-gateway-client",)
        adapter.close()


def _chunk(
    *endpoints: Any,
    binaries: tuple[str, ...] = ("/usr/bin/curl",),
    binary: str = "/usr/bin/curl",
) -> Any:
    from naas_abi_sdk.openshell.client import stubs

    _, pb, _, _, spb = stubs()
    return pb.PolicyChunk(
        id="chunk-1",
        status="pending",
        rule_name="allow_api",
        proposed_rule=spb.NetworkPolicyRule(
            name="allow_api",
            endpoints=[spb.NetworkEndpoint(**e) for e in endpoints],
            binaries=[spb.NetworkBinary(path=b) for b in binaries],
        ),
        binary=binary,
        review_token="token",
    )


API = {"host": "api.example.com", "port": 443, "protocol": "rest"}


@pytest.mark.parametrize(
    ("chunk", "why"),
    [
        # The sandbox's own chunk: one endpoint, one port, one binary.
        (_chunk(API), ""),
        (_chunk({**API, "port": 0, "ports": [443]}), ""),
        (_chunk({**API, "ports": [443]}), ""),
        (
            _chunk(API, {**API, "host": "other.example.com"}),
            "more than one endpoint",
        ),
        (_chunk({**API, "ports": [443, 8443]}), "more than one port"),
        (_chunk({**API, "port": 0, "ports": [443, 80]}), "more than one port"),
        (
            _chunk(API, binaries=("/usr/bin/curl", "/usr/bin/python3")),
            "more than one binary",
        ),
        (
            _chunk(API, binaries=("/usr/bin/python3",), binary="/usr/bin/curl"),
            "another binary",
        ),
        (_chunk({**API, "allowed_ips": ["10.0.0.0/8"]}), "allowed_ips"),
    ],
)
def test_a_chunk_whose_rule_asks_for_more_than_one_connection_is_too_wide(chunk, why):
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellSandboxPolicyWriter import (
        draft_of,
    )

    draft = draft_of(chunk)
    assert (draft.host, draft.port) == ("api.example.com", 443)
    if why:
        assert why in draft.too_wide
    else:
        assert draft.too_wide == ""
