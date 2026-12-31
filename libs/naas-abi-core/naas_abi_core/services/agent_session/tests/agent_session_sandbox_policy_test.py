"""Sandbox policies through ``AgentSessionService``, with a real IAM: who
reads and changes which document, the writes to the live sandboxes (counts,
lost compare-and-sets, failures), the reconcile run, a start, and the
activity log."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.services.activity_log.ActivityLogService import (
    ActivityLogService,
)
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
    ActivityLogSqliteAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
    SandboxPolicyWriterInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidContentError,
    SandboxPolicyConflictError,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    SandboxPolicyUpdated,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyComposer import (
    BLOCKED,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    SOURCE_ABI,
    SOURCE_PLATFORM,
    AllowedHost,
    HostPattern,
    Placement,
    PolicyBase,
    PolicyRule,
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
    UPDATED_EVENT,
    WRITE_FAILED_EVENT,
)
from naas_abi_core.services.agent_session.tests.machine_support import RecordedEvents
from naas_abi_core.services.agent_session.tests.support import build
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.roles import ADMIN, MEMBER
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    IAMHarness,
    below,
    org,
)

BASE = PolicyBase(
    rules=(
        PolicyRule(
            name="abi_egress_0",
            host="pypi.org",
            port=443,
            binaries=("/usr/bin/python3",),
            source=SOURCE_PLATFORM,
        ),
        PolicyRule(
            name="abi_git",
            host="forge.example.org",
            port=443,
            binaries=("/usr/bin/git",),
            source=SOURCE_ABI,
        ),
    )
)


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.iam = contract_iam()
        self.h = IAMHarness(self.iam)
        self.iam._register_catalog(NEXUS)
        self.ws_1 = self.h.register("ws-1")
        self.ws_2 = self.h.register("ws-2")
        self.org = org("org-1")
        # An organisation's role reaches it and its workspaces.
        self.org_scope = below("org-1")
        with as_service_account("engine"):
            self.project = self.iam.register_container(
                "work", "project", "p-1", parent=self.ws_1
            ).name
        self.writer = SandboxPolicyWriterInMemoryAdapter(BASE)
        self.store = SandboxPolicyStoreInMemoryAdapter()
        self.log = ActivityLogService(ActivityLogSqliteAdapter(str(tmp_path / "log")))
        wire(self.log, self.iam)
        self.audit = RecordedEvents()
        self.service = wire(
            build(
                tmp_path,
                sandbox_policies=self.store,
                sandbox_policy_writer=self.writer,
            ),
            self.iam,
            activity_log=self.log,
            events=self.audit,
        )

    def call(self, container: str | None, who: Any):
        """A call of Nexus (``api``) for ``who``, in ``container``."""
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=self.h.context(who).principal,
                container=container,
            )
        )

    def entries(self, actor_id: str, event_type: str) -> list[Any]:
        with as_service_account("engine"):
            return [e for e in self.log.query(actor_id) if e.event_type == event_type]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def floor(**fields: Any) -> SandboxPolicyDocument:
    return SandboxPolicyDocument(container="", **fields)


# -- who reads and changes what -----------------------------------------------------------


def test_an_organisation_admin_edits_the_floor(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.org_scope)
    with world.call(world.org, admin):
        assert world.service.get_sandbox_policy().version == 0
        saved = world.service.update_sandbox_policy(
            floor(
                blocked=(HostPattern("*.bad.example"),),
                may_allow=(HostPattern("*.example.com"),),
                access_requests=False,
            ),
            if_version=0,
        )
        assert saved.document.container == world.org
        assert saved.document.version == 1
        assert saved.document.updated_by == admin.id
        got = world.service.get_sandbox_policy()
        assert got.blocked == (HostPattern("*.bad.example"),)
        assert got.access_requests is False
    # An organisation admin edits its workspaces' documents too.
    with world.call(world.ws_1, admin):
        world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("a.example.com"),))
        )


def test_a_workspace_admin_edits_the_workspace_and_not_the_floor(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with world.call(world.ws_1, admin):
        saved = world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("a.example.com"),))
        )
        assert saved.document.container == world.ws_1
        # The floor's container named from the workspace: refused as a request.
        with pytest.raises(InvalidContentError, match="container"):
            world.service.update_sandbox_policy(floor(), container=world.org)
    with (
        world.call(world.org, admin),
        pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
    ):
        world.service.update_sandbox_policy(floor(blocked=(HostPattern("x.example"),)))
    assert world.store.get(world.org) is None


def test_a_member_reads_and_does_not_write(world):
    member = world.h.user("cora")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    with world.call(world.ws_1, member):
        assert world.service.get_sandbox_policy().container == world.ws_1
        effective = world.service.effective_sandbox_policy()
        assert {r.name for r in effective.policy.rules} == {"abi_egress_0", "abi_git"}
        with pytest.raises(PermissionDeniedError):
            world.service.update_sandbox_policy(
                floor(allowed=(AllowedHost("a.example.com"),))
            )
    assert world.store.get(world.ws_1) is None


def test_iam_checks_before_the_arguments(world):
    """A caller with no right gets a permission error, not the answer about
    a container it names."""
    member = world.h.user("cora")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    with world.call(world.ws_1, member):
        with pytest.raises(PermissionDeniedError):
            world.service.update_sandbox_policy(
                SandboxPolicyDocument(container=world.ws_2)
            )
        with pytest.raises(PermissionDeniedError):
            world.service.update_sandbox_policy(floor(), container=world.org)
    outsider = world.h.user("eve")
    with world.call(world.ws_1, outsider):
        with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
            world.service.get_sandbox_policy(container=world.ws_2)
        with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
            world.service.effective_sandbox_policy(container=world.ws_2)
    # With the right, the other container is a bad request.
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with world.call(world.ws_1, admin):
        with pytest.raises(InvalidContentError, match="container"):
            world.service.update_sandbox_policy(
                SandboxPolicyDocument(container=world.ws_2)
            )
        with pytest.raises(InvalidContentError, match="container"):
            world.service.get_sandbox_policy(container=world.ws_2)


def test_someone_of_another_workspace_sees_nothing(world):
    outsider = world.h.user("eve")
    world.h.attach(ADMIN, outsider.id, scope=world.ws_2)
    with world.call(world.ws_1, outsider):
        with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
            world.service.get_sandbox_policy()
        with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
            world.service.update_sandbox_policy(floor())


def test_the_floor_and_the_boundary_bind_a_workspace(world):
    owner, admin = world.h.user("ada"), world.h.user("bob")
    world.h.attach(ADMIN, owner.id, scope=world.org_scope)
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with world.call(world.org, owner):
        world.service.update_sandbox_policy(
            floor(
                blocked=(HostPattern("*.bad.example"),),
                may_allow=(HostPattern("*.example.com"),),
            )
        )
    with world.call(world.ws_1, admin):
        with pytest.raises(InvalidContentError, match=r"may_allow: \*\.example\.com"):
            world.service.update_sandbox_policy(
                floor(allowed=(AllowedHost("evil.test"),))
            )
        with pytest.raises(InvalidContentError, match="blocked by the organization"):
            world.service.update_sandbox_policy(
                floor(allowed=(AllowedHost("x.bad.example"),))
            )
        with pytest.raises(InvalidContentError, match="may_allow"):
            world.service.update_sandbox_policy(
                floor(may_allow=(HostPattern("*.example.com"),))
            )
        # A workspace blocks the platform's rule, never ABI's own.
        world.service.update_sandbox_policy(
            floor(blocked=(HostPattern("pypi.org"), HostPattern("forge.example.org")))
        )
        effective = world.service.effective_sandbox_policy()
    assert [r.name for r in effective.policy.rules] == ["abi_git"]
    assert [(i.rule.name, i.reason) for i in effective.policy.inactive] == [
        ("abi_egress_0", BLOCKED)
    ]


def test_an_entry_the_organisation_blocks_later_stays_and_does_not_stop_a_save(world):
    """The workspace allows a host, then the organisation blocks it: the
    entry stays, inactive, and the workspace saves other changes. A new or
    changed entry that the organisation blocks is still refused."""
    owner, admin = world.h.user("ada"), world.h.user("bob")
    world.h.attach(ADMIN, owner.id, scope=world.org_scope)
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    kept = AllowedHost("example.org", binaries=("/usr/bin/curl",))
    with world.call(world.ws_1, admin):
        world.service.update_sandbox_policy(floor(allowed=(kept,)))
    with world.call(world.org, owner):
        world.service.update_sandbox_policy(
            floor(blocked=(HostPattern("example.org"),))
        )
    added = AllowedHost("pypi.org")
    with world.call(world.ws_1, admin):
        saved = world.service.update_sandbox_policy(floor(allowed=(kept, added)))
        assert [e.host for e in saved.document.allowed] == ["example.org", "pypi.org"]
        # A new note does not change what the entry allows: it is kept too.
        noted = AllowedHost("example.org", binaries=("/usr/bin/curl",), note="CI")
        world.service.update_sandbox_policy(floor(allowed=(noted, added)))
        effective = world.service.effective_sandbox_policy().policy
        # Changed (another binary) or new: checked against the organisation.
        for blocked in (
            AllowedHost("example.org", binaries=("/usr/bin/python3",)),
            AllowedHost("example.org", port=8443),
        ):
            with pytest.raises(
                InvalidContentError, match="blocked by the organization"
            ):
                world.service.update_sandbox_policy(
                    floor(allowed=(kept, added, blocked))
                )
    assert "pypi.org" in {r.host for r in effective.rules}
    assert "example.org" not in {r.host for r in effective.rules}
    assert [(i.rule.host, i.reason) for i in effective.inactive] == [
        ("example.org", BLOCKED)
    ]


def test_a_stale_version_is_a_conflict(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with world.call(world.ws_1, admin):
        world.service.update_sandbox_policy(floor(), if_version=0)
        with pytest.raises(SandboxPolicyConflictError):
            world.service.update_sandbox_policy(floor(), if_version=0)
        assert (
            world.service.update_sandbox_policy(floor(), if_version=1).document.version
            == 2
        )


def test_a_project_has_its_own_document(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with world.call(world.project, admin):
        saved = world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("p.example.com"),))
        )
        assert saved.document.container == world.project
        hosts = {r.host for r in world.service.effective_sandbox_policy().policy.rules}
    assert "p.example.com" in hosts
    with world.call(world.ws_1, admin):
        hosts = {r.host for r in world.service.effective_sandbox_policy().policy.rules}
    assert "p.example.com" not in hosts


# -- the writes ---------------------------------------------------------------------------------


def _sandboxes(world: World) -> None:
    world.writer.add("w1.a", Placement("org-1", "ws-1"), owner="u1")
    world.writer.add("w1.p", Placement("org-1", "ws-1", "p-1"), owner="u1")
    world.writer.add("w2.b", Placement("org-1", "ws-2"), owner="u2")
    world.writer.add("x.c", Placement("org-2", "ws-9"), owner="u3")


def test_a_save_writes_each_live_sandbox_of_its_container(world):
    _sandboxes(world)
    owner = world.h.user("ada")
    world.h.attach(ADMIN, owner.id, scope=world.org_scope)
    with world.call(world.ws_1, owner):
        saved = world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("a.example.com"),))
        )
    assert (saved.updated, saved.failed) == (2, 0)
    assert {s for s, _ in world.writer.writes} == {"w1.a", "w1.p"}
    assert any(r.host == "a.example.com" for r in world.writer.policies["w1.p"].rules)
    with world.call(world.org, owner):
        saved = world.service.update_sandbox_policy(
            floor(blocked=(HostPattern("a.example.com"),))
        )
    # The organisation's: each of its workspaces, not another organisation's.
    assert (saved.updated, saved.failed) == (3, 0)
    assert "x.c" not in world.writer.policies
    assert not any(
        r.host == "a.example.com" for r in world.writer.policies["w1.a"].rules
    )


def test_a_lost_compare_and_set_reads_and_writes_again(world):
    _sandboxes(world)
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_2)
    world.writer.conflicts["w2.b"] = 2
    with world.call(world.ws_2, admin):
        saved = world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("b.example.com"),))
        )
    assert (saved.updated, saved.failed) == (1, 0)
    assert (
        world.writer.sandboxes["w2.b"].policy_hash == world.writer.policies["w2.b"].hash
    )


def test_a_sandbox_that_keeps_changing_fails_and_is_recorded_once(world):
    _sandboxes(world)
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_2)
    world.writer.conflicts["w2.b"] = 100
    with world.call(world.ws_2, admin):
        saved = world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("b.example.com"),))
        )
    assert (saved.updated, saved.failed) == (0, 1)
    # The reconcile tries again with the same policy: no second record.
    assert world.service.reconcile_sandbox_policies()["failed"] == 1
    failures = world.entries("engine", WRITE_FAILED_EVENT)
    assert len(failures) == 1
    assert failures[0].attributes["sandbox"] == "w2.b"
    assert failures[0].attributes["container"] == world.ws_2


def test_a_failing_backend_does_not_stop_the_save(world):
    _sandboxes(world)
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    world.writer.failing.add("w1.a")
    with world.call(world.ws_1, admin):
        saved = world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("a.example.com"),))
        )
    assert (saved.updated, saved.failed) == (1, 1)
    assert world.store.get(world.ws_1).version == 1


class SlowWriter(SandboxPolicyWriterInMemoryAdapter):
    """Writes ``slow`` sandboxes only once ``release`` is set; counts the
    writes at the same time."""

    def __init__(self, base: PolicyBase, slow: set[str]) -> None:
        super().__init__(base)
        self.slow = slow
        self.release = threading.Event()
        self.running = self.most = 0
        self._count = threading.Lock()

    def write(self, sandbox, policy):
        with self._count:
            self.running += 1
            self.most = max(self.most, self.running)
        try:
            if sandbox.id in self.slow:
                assert self.release.wait(10)
            else:
                time.sleep(0.01)
            return super().write(sandbox, policy)
        finally:
            with self._count:
                self.running -= 1


def test_a_save_answers_within_its_budget_and_the_slow_writes_go_on(tmp_path):
    world = World(tmp_path)
    writer = SlowWriter(BASE, slow={"w1.s0", "w1.s1"})
    world.writer = writer
    world.service.policy_ops.writer = writer
    writer.bind_source(world.service.policy_ops)
    world.service.policy_ops.apply_seconds = 0.5
    world.service.policy_ops.write_workers = 3
    for n in range(2):
        writer.add(f"w1.s{n}", Placement("org-1", "ws-1"))
    for n in range(6):
        writer.add(f"w1.f{n}", Placement("org-1", "ws-1"))
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    began = time.monotonic()
    try:
        with world.call(world.ws_1, admin):
            saved = world.service.update_sandbox_policy(
                floor(allowed=(AllowedHost("a.example.com"),))
            )
        took = time.monotonic() - began
    finally:
        writer.release.set()
    assert took < 2
    # Two writers wait; the third writes the six others, one at a time.
    assert (saved.updated, saved.failed, saved.pending) == (6, 0, 2)
    assert writer.most <= 3
    (entry,) = world.entries(admin.id, UPDATED_EVENT)
    assert entry.attributes["sandboxes_pending"] == 2
    # The pending writes go on after the answer.
    deadline = time.monotonic() + 5
    while len(writer.policies) < 8 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert set(writer.policies) == set(writer.sandboxes)
    want = world.service.policy_ops.policy_for(Placement("org-1", "ws-1")).hash
    assert {s.policy_hash for s in writer.sandboxes.values()} == {want}


def test_a_compose_failure_is_recorded_once_for_each_error_type(world):
    world.writer.add("w1.a", Placement("org-1", "ws-1"))
    errors: list[Exception] = [KeyError("k"), KeyError("k"), ValueError("v")]

    def grants(sandbox):
        raise errors.pop(0)

    world.service.policy_ops._grants = grants
    for _ in range(3):
        assert world.service.reconcile_sandbox_policies()["failed"] == 1
    failures = world.entries("engine", WRITE_FAILED_EVENT)
    assert [f.attributes["error"].split(":")[0] for f in failures] == [
        "KeyError",
        "ValueError",
    ]
    assert {f.attributes["policy_hash"] for f in failures} == {""}


def test_the_reconcile_forgets_the_failures_of_gone_sandboxes(world):
    world.writer.add("w1.a", Placement("org-1", "ws-1"))
    world.writer.add("w1.b", Placement("org-1", "ws-1"))
    world.writer.failing.update({"w1.a", "w1.b"})
    world.service.reconcile_sandbox_policies()
    assert len(world.entries("engine", WRITE_FAILED_EVENT)) == 2
    world.writer.remove("w1.a")
    world.service.reconcile_sandbox_policies()
    # w1.b's failure is kept (no second record); w1.a's is forgotten.
    assert len(world.entries("engine", WRITE_FAILED_EVENT)) == 2
    assert world.store.forget_failures({"w1.b"}) == 0
    world.writer.add("w1.a", Placement("org-1", "ws-1"))
    world.service.reconcile_sandbox_policies()
    assert len(world.entries("engine", WRITE_FAILED_EVENT)) == 3


def test_the_reconcile_repairs_an_old_hash(world):
    world.writer.add("w1.a", Placement("org-1", "ws-1"), policy_hash="old")
    world.writer.add("w2.b", Placement("org-1", "ws-2"))
    first = world.service.reconcile_sandbox_policies()
    assert first == {"checked": 2, "repaired": 2, "failed": 0, "backend_failed": 0}
    composed = world.writer.policies["w1.a"]
    assert world.writer.sandboxes["w1.a"].policy_hash == composed.hash
    assert world.service.reconcile_sandbox_policies() == {
        "checked": 2,
        "repaired": 0,
        "failed": 0,
        "backend_failed": 0,
    }
    # A document the sandboxes missed (a write when they were down).
    world.store.put(
        SandboxPolicyDocument(container=world.ws_1, blocked=(HostPattern("pypi.org"),))
    )
    assert world.service.reconcile_sandbox_policies()["repaired"] == 1
    assert {r.name for r in world.writer.policies["w1.a"].rules} == {"abi_git"}


def _until(check: Any, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


def test_without_a_job_host_a_thread_runs_the_reconcile(world):
    from naas_abi_core.services.agent_session.AgentSessionJobs import (
        InProcessReconcile,
    )

    world.writer.add("w1.a", Placement("org-1", "ws-1"), policy_hash="old")
    reconcile = InProcessReconcile(world.service, 0.02)
    reconcile.start()
    try:
        assert _until(lambda: "w1.a" in world.writer.policies)
        assert (
            world.writer.sandboxes["w1.a"].policy_hash
            == world.writer.policies["w1.a"].hash
        )
    finally:
        reconcile.stop()
    assert not reconcile.running


def test_the_reconcile_tells_what_the_backend_did_not_take(world, monkeypatch):
    """The parts of the backend that keep old settings (OpenShell's provider
    profiles) are in the job's result and in its log line, and stop no write."""
    from naas_abi_core.services.agent_session.AgentSessionJobs import AgentSessionJobs

    class Context:
        lines: list[str] = []

        def log(self, line: str) -> None:
            self.lines.append(line)

    def broken() -> int:
        raise RuntimeError("the gateway is down")

    world.writer.add("w1.a", Placement("org-1", "ws-1"), policy_hash="old")
    jobs, context = AgentSessionJobs(world.service, 300), Context()
    monkeypatch.setattr(world.writer, "refresh_backend", lambda: 2)
    counts = jobs.reconcile(context)
    assert counts == {"checked": 1, "repaired": 1, "failed": 0, "backend_failed": 2}
    # Nothing else to say: the failure alone has its line.
    assert jobs.reconcile(context)["repaired"] == 0
    monkeypatch.setattr(world.writer, "refresh_backend", broken)
    assert jobs.reconcile(context)["backend_failed"] == 1
    first, second, third = context.lines
    assert "1 repaired" in first and "2 parts of the sandbox backend" in first
    assert "0 repaired" in second and "2 parts of the sandbox backend" in second
    assert "1 parts of the sandbox backend" in third
    monkeypatch.setattr(world.writer, "refresh_backend", lambda: 0)
    jobs.reconcile(context)
    assert len(context.lines) == 3


def test_a_failed_reconcile_run_does_not_stop_the_thread(world, monkeypatch):
    from naas_abi_core.services.agent_session.AgentSessionJobs import (
        InProcessReconcile,
    )

    calls: list[str] = []

    def reconcile() -> dict[str, int]:
        calls.append("run")
        if len(calls) == 1:
            raise RuntimeError("the gateway is down")
        return {"checked": 0, "repaired": 0, "failed": 0, "backend_failed": 0}

    monkeypatch.setattr(world.service, "reconcile_sandbox_policies", reconcile)
    thread = InProcessReconcile(world.service, 0.02)
    thread.start()
    try:
        assert _until(lambda: len(calls) >= 2)
    finally:
        thread.stop()


def test_the_runner_runs_the_reconcile_only_when_the_engine_says_so(world):
    world.service.sandbox_policy_reconcile_seconds = 300
    world.service.start_runner("engine-1")
    try:
        assert world.service.in_process_reconcile is None
    finally:
        world.service.stop_runner()
    world.service.start_runner("engine-1", reconcile=True)
    try:
        assert world.service.in_process_reconcile.running
    finally:
        world.service.stop_runner()
    assert not world.service.in_process_reconcile.running


def test_the_runner_runs_no_reconcile_without_an_interval(world):
    world.service.sandbox_policy_reconcile_seconds = None
    world.service.start_runner("engine-1", reconcile=True)
    try:
        assert world.service.in_process_reconcile is None
    finally:
        world.service.stop_runner()


def test_a_start_writes_the_composed_policy(world):
    world.store.put(
        SandboxPolicyDocument(
            container=world.ws_1, allowed=(AllowedHost("a.example.com"),)
        )
    )
    world.writer.add("w1.a", Placement("org-1", "ws-1"))
    world.writer.source.sandbox_started("w1.a")
    assert any(r.host == "a.example.com" for r in world.writer.policies["w1.a"].rules)
    world.writer.source.sandbox_started("gone")  # never raises
    assert world.writer.source.policy_for(Placement("org-1", "ws-1")).hash == (
        world.writer.policies["w1.a"].hash
    )


# -- the activity log -------------------------------------------------------------------------


def test_a_save_is_in_the_activity_log_by_the_admin(world):
    _sandboxes(world)
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with world.call(world.ws_1, admin):
        world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("a.example.com"),))
        )
        world.service.update_sandbox_policy(
            floor(
                allowed=(AllowedHost("b.example.com"),),
                blocked=(HostPattern("c.example.com"),),
            )
        )
    entries = world.entries(admin.id, UPDATED_EVENT)
    assert [e.actor_id for e in entries] == [admin.id, admin.id]
    last = entries[-1].attributes
    assert last["container"] == world.ws_1
    assert last["level"] == "workspace"
    assert (last["previous_version"], last["version"]) == (1, 2)
    assert last["summary"] == {
        "allowed": {"added": ["b.example.com:443"], "removed": ["a.example.com:443"]},
        "blocked": {"added": ["c.example.com"], "removed": []},
    }
    assert (
        last["sandboxes_updated"],
        last["sandboxes_failed"],
        last["sandboxes_pending"],
    ) == (2, 0, 0)


# -- enrolled machines: the organisation's switch and a machine's policy --------------------


def test_the_direct_mode_switch_is_the_organisations_off_by_default_and_audited(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.org_scope)
    member = world.h.user("cora")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    switch = world.service.direct_switch
    with world.call(world.ws_1, member):
        assert world.service.direct_mode(workspace_id="ws-1") is False
    assert switch.allows_direct(workspace_id="ws-1", container=world.ws_1) is False
    with world.call(world.org, admin):
        assert world.service.get_sandbox_policy().direct_on_machines is False
        saved = world.service.update_sandbox_policy(
            floor(direct_on_machines=True), if_version=0
        )
        assert saved.document.direct_on_machines is True
        assert world.service.get_sandbox_policy().direct_on_machines is True
    # Each workspace of the organisation, and its projects.
    assert switch.allows_direct(workspace_id="ws-1", container=world.ws_1) is True
    assert switch.allows_direct(workspace_id="ws-2", container=world.ws_2) is True
    assert switch.allows_direct(workspace_id="ws-1", container=world.project) is True
    with world.call(world.ws_1, member):
        assert world.service.direct_mode(workspace_id="ws-1") is True
    # Another save that leaves it out turns it off again.
    with world.call(world.org, admin):
        world.service.update_sandbox_policy(
            floor(blocked=(HostPattern("x.example.com"),))
        )
    assert switch.allows_direct(workspace_id="ws-1", container=world.ws_1) is False
    summaries = [
        e.attributes["summary"] for e in world.entries(admin.id, UPDATED_EVENT)
    ]
    assert summaries[0] == {"direct_on_machines": {"from": False, "to": True}}
    assert summaries[1]["direct_on_machines"] == {"from": True, "to": False}
    # A save that does not change it says nothing of it.
    with world.call(world.org, admin):
        world.service.update_sandbox_policy(floor())
    last = world.entries(admin.id, UPDATED_EVENT)[-1].attributes["summary"]
    assert "direct_on_machines" not in last


def test_only_the_organisation_sets_direct_mode(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.org_scope)
    for container in (world.ws_1, world.project):
        with (
            world.call(container, admin),
            pytest.raises(InvalidContentError, match="direct_on_machines"),
        ):
            world.service.update_sandbox_policy(floor(direct_on_machines=True))
        assert world.store.get(container) is None


def test_a_switch_that_cannot_be_read_is_off(world, monkeypatch):
    world.store.put(SandboxPolicyDocument(container=world.org, direct_on_machines=True))
    switch = world.service.direct_switch
    assert switch.allows_direct(workspace_id="ws-1", container=world.ws_1) is True

    def broken(container: str) -> SandboxPolicyDocument | None:
        raise OSError("the store is away")

    monkeypatch.setattr(world.store, "get", broken)
    assert switch.allows_direct(workspace_id="ws-1", container=world.ws_1) is False
    # A session with no organisation (a workspace at the platform), or no container.
    monkeypatch.undo()
    assert switch.allows_direct(workspace_id="ws-1", container=None) is False


def test_direct_mode_needs_the_use_of_agent_sessions_in_the_workspace(world):
    # The workspace's offer says who may use agent sessions there (Nexus checks
    # nexus:UseFeature): a caller it refuses learns nothing.
    stranger = world.h.user("eve")
    world.service.offers.usable = False
    with (
        world.call(world.ws_1, stranger),
        pytest.raises(PermissionDeniedError),
    ):
        world.service.direct_mode(workspace_id="ws-1")
    world.service.offers.usable = True
    member = world.h.user("cora")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    # The workspace of the call's container, never another one.
    with (
        world.call(world.ws_1, member),
        pytest.raises(InvalidContentError, match="workspace"),
    ):
        world.service.direct_mode(workspace_id="ws-2")


def test_a_machines_network_policy_is_the_composed_one_with_public_addresses_only(
    world,
):
    import json

    from naas_abi_core.services.agent_session.adapters.secondary.MachinePolicyAdapters import (
        MachineNetworkPolicySandboxPolicyAdapter,
    )
    from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        PUBLIC_ADDRESSES,
    )

    policy = MachineNetworkPolicySandboxPolicyAdapter(world.service.policy_ops)
    spec = LaunchSpec(command="agent", workspace_id="ws-1", container=world.ws_1)
    world.store.put(
        SandboxPolicyDocument(
            container=world.org,
            blocked=(
                HostPattern("*.bad.example"),
                HostPattern("pypi.org", port=80),  # another port: not a provider's
                HostPattern("api.vendor.example", port=443),
            ),
        )
    )
    world.store.put(
        SandboxPolicyDocument(
            container=world.ws_1,
            allowed=(
                AllowedHost("docs.example.com", binaries=("/usr/bin/curl",)),
                AllowedHost("*.cdn.example.com", access="read-only"),
                AllowedHost("x.bad.example"),  # stored, blocked by the floor
            ),
        )
    )
    data = json.loads(policy.for_session(spec))
    assert set(data) == {"allowed", "blocked", "allowed_ips"}
    hosts = {e["host"] for e in data["allowed"]}
    # The platform's rule and the workspace's entries; not ABI's own (the
    # forge, the MCP route), not the blocked one.
    assert hosts == {"pypi.org", "docs.example.com", "*.cdn.example.com"}
    docs = next(e for e in data["allowed"] if e["host"] == "docs.example.com")
    assert docs["binaries"] == ["/usr/bin/curl"]
    assert docs["port"] == 443 and docs["name"].startswith("abi_ws_")
    assert data["blocked"] == ["*.bad.example", "api.vendor.example"]
    assert data["allowed_ips"] == list(PUBLIC_ADDRESSES)
    assert "10.0.0.0/8" not in data["allowed_ips"]
    # The same inputs give the same bytes.
    assert policy.for_session(spec) == policy.for_session(spec)

    # The node reads it: every rule limited to the public addresses.
    from naas_abi_sdk.node.policy import parse_policy

    parsed = parse_policy(policy.for_session(spec))
    assert {r.host for r in parsed.rules()} == hosts
    assert all(r.allowed_ips == PUBLIC_ADDRESSES for r in parsed.rules())
    assert parsed.blocks("api.vendor.example")

    # A project's sandbox gets the project's entries too.
    world.store.put(
        SandboxPolicyDocument(
            container=world.project, allowed=(AllowedHost("p.example.com"),)
        )
    )
    in_project = json.loads(
        policy.for_session(
            LaunchSpec(command="agent", workspace_id="ws-1", container=world.project)
        )
    )
    assert "p.example.com" in {e["host"] for e in in_project["allowed"]}
    # Another organisation's workspace gets none of these.
    other = json.loads(
        policy.for_session(
            LaunchSpec(
                command="agent",
                workspace_id="ws-9",
                container=world.h.register("ws-9", org_id="org-2"),
            )
        )
    )
    assert {e["host"] for e in other["allowed"]} == {"pypi.org"}
    assert other["blocked"] == []


def test_a_machines_network_policy_has_the_size_limit_of_the_node():
    from naas_abi_core.services.agent_session.adapters.secondary.MachinePolicyAdapters import (
        NODE_MAX_POLICY_BYTES,
        NetworkPolicyTooLargeError,
        policy_json,
    )
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        ComposedSandboxPolicy,
        PolicyRule,
    )

    node_policy = pytest.importorskip("naas_abi_sdk.node.policy")
    assert NODE_MAX_POLICY_BYTES == node_policy.MAX_POLICY_BYTES

    def rules(count: int) -> ComposedSandboxPolicy:
        path = "/opt/" + "tools/" * 60 + "bin"
        return ComposedSandboxPolicy(
            rules=tuple(
                PolicyRule(
                    name=f"r{i}",
                    host=f"h{i}.example.com",
                    port=443,
                    binaries=tuple(f"{path}/b{j}" for j in range(4)),
                )
                for i in range(count)
            )
        )

    small = policy_json(rules(10), ())
    assert len(small) <= NODE_MAX_POLICY_BYTES
    node_policy.parse_policy(small)  # the node reads it
    with pytest.raises(NetworkPolicyTooLargeError) as raised:
        policy_json(rules(250), ())
    assert raised.value.size > NODE_MAX_POLICY_BYTES
    assert "262144 bytes (256 KiB)" in str(raised.value)


def test_a_machines_network_policy_with_nothing_allowed_is_empty(tmp_path):
    from naas_abi_core.services.agent_session.adapters.secondary.MachinePolicyAdapters import (
        MachineNetworkPolicySandboxPolicyAdapter,
    )
    from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec

    service = build(tmp_path)  # no base rule, no document
    policy = MachineNetworkPolicySandboxPolicyAdapter(service.policy_ops)
    assert policy.for_session(LaunchSpec(command="agent", workspace_id="ws-1")) == b""
    with pytest.raises(InvalidContentError):
        policy.for_session(
            LaunchSpec(command="agent", workspace_id="ws-1", container="not a name")
        )


def test_a_save_is_recorded_and_a_refused_one_is_not(world):
    admin = world.h.user("ada")
    world.h.attach(ADMIN, admin.id, scope=world.ws_1)
    with (
        world.call(world.org, admin),
        pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
    ):
        world.service.update_sandbox_policy(floor(access_requests=False))
    assert world.audit.of(SandboxPolicyUpdated) == []
    with world.call(world.ws_1, admin):
        world.service.update_sandbox_policy(
            floor(allowed=(AllowedHost("a.example.com"),)), if_version=0
        )
    (saved,) = world.audit.of(SandboxPolicyUpdated)
    assert (saved.user, saved.container) == (admin.id, world.ws_1)
    assert (saved.version, saved.previous_version) == (1, 0)
