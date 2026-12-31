"""The ``SandboxPolicyWriter`` contract: each adapter's test subclasses
``GenericSandboxPolicyWriterTest`` and gives a ``backend``: the writer, and how
its sandboxes are made and ask for a connection. The OpenShell writer runs on the
gateway of the test process."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
    SandboxPolicyWriterCodingEnvironmentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
    SandboxPolicyWriterInMemoryAdapter,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ComposedSandboxPolicy,
    DraftNotPending,
    Placement,
    PolicyBase,
    PolicyRule,
    PolicyWriteConflict,
    SandboxPolicyWriter,
)
from naas_abi_core.services.agent_session.tests.port_support import (
    ORGANIZATION,
    PROJECT,
    WORKSPACE,
)
from naas_abi_core.services.agent_session.tests.support import wait_for


def a_policy(host: str) -> ComposedSandboxPolicy:
    rule = PolicyRule(name="entry_0", host=host, port=443, binaries=("/usr/bin/curl",))
    return ComposedSandboxPolicy(rules=(rule,), hash=f"hash-of-{host}")


class Backend:
    """A writer and its sandboxes."""

    writer: SandboxPolicyWriter

    def make(self, name: str, placement: Placement) -> str:
        """A sandbox at ``placement``; its id."""
        raise NotImplementedError

    def remove(self, sandbox_id: str) -> None:
        raise NotImplementedError

    def propose(self, sandbox_id: str, host: str) -> None:
        """The sandbox asks for a connection to ``host``."""
        raise NotImplementedError


class GenericSandboxPolicyWriterTest:
    @pytest.fixture
    def backend(self) -> Backend:
        raise NotImplementedError

    IN_WORKSPACE = Placement("org-1", "ws-1")

    def test_it_has_a_base(self, backend):
        assert isinstance(backend.writer.base(), PolicyBase)

    def test_the_sandboxes_of_a_container_are_those_under_it(self, backend):
        writer = backend.writer
        assert writer.live_sandboxes(None) == []
        one = backend.make("one", self.IN_WORKSPACE)
        two = backend.make("two", Placement("org-1", "ws-1", "p-1"))
        three = backend.make("three", Placement("org-1", "ws-2"))
        four = backend.make("four", Placement("org-2", "ws-3"))

        def under(container: str | None) -> set[str]:
            return {s.id for s in writer.live_sandboxes(container)}

        assert under(None) == {one, two, three, four}
        assert under(ORGANIZATION) == {one, two, three}
        assert under(WORKSPACE) == {one, two}
        assert under(PROJECT) == {two}
        assert under(f"{ORGANIZATION}/nexus:workspace/ws-none") == set()

    def test_one_sandbox_is_read_again_and_none_when_it_is_gone(self, backend):
        sandbox_id = backend.make("one", Placement("org-1", "ws-1", "p-1"))
        found = backend.writer.sandbox(sandbox_id)
        assert found is not None and found.id == sandbox_id
        assert found.placement == Placement("org-1", "ws-1", "p-1")
        backend.remove(sandbox_id)
        assert backend.writer.sandbox(sandbox_id) is None
        assert backend.writer.live_sandboxes(None) == []

    def test_a_write_replaces_the_policy_and_moves_the_version(self, backend):
        writer = backend.writer
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        before = writer.sandbox(sandbox_id)
        written = writer.write(before, a_policy("one.example.com"))
        assert written.policy_hash == "hash-of-one.example.com"
        assert written.resource_version > before.resource_version
        # What it returns can be written again.
        writer.write(written, a_policy("two.example.com"))
        assert writer.sandbox(sandbox_id).policy_hash == "hash-of-two.example.com"

    def test_a_write_at_an_old_version_changes_nothing(self, backend):
        writer = backend.writer
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        old = writer.sandbox(sandbox_id)
        writer.write(old, a_policy("one.example.com"))
        with pytest.raises(PolicyWriteConflict):
            writer.write(old, a_policy("two.example.com"))
        assert writer.sandbox(sandbox_id).policy_hash == "hash-of-one.example.com"

    def test_a_write_to_a_sandbox_that_is_gone_is_a_conflict(self, backend):
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        found = backend.writer.sandbox(sandbox_id)
        backend.remove(sandbox_id)
        with pytest.raises(PolicyWriteConflict):
            backend.writer.write(found, a_policy("one.example.com"))

    def test_an_approved_draft_moves_the_sandbox_and_is_pending_no_more(self, backend):
        writer = backend.writer
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        assert writer.drafts(sandbox_id) == []
        backend.propose(sandbox_id, "api.example.com")
        [chunk] = writer.drafts(sandbox_id)
        assert (chunk.host, chunk.port, chunk.status) == (
            "api.example.com",
            443,
            "pending",
        )
        before = writer.sandbox(sandbox_id)
        with pytest.raises(DraftNotPending):
            writer.approve_draft(sandbox_id, replace(chunk, review_token="stale"))
        writer.approve_draft(sandbox_id, chunk)
        assert writer.drafts(sandbox_id) == []
        with pytest.raises(DraftNotPending):
            writer.approve_draft(sandbox_id, chunk)
        with pytest.raises(DraftNotPending):
            writer.reject_draft(sandbox_id, chunk.id, "too late")
        # The backend added the rule: a policy composed before it conflicts.
        with pytest.raises(PolicyWriteConflict):
            writer.write(before, a_policy("one.example.com"))

    def test_a_rejected_draft_is_pending_no_more_and_the_others_stay(self, backend):
        writer = backend.writer
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        backend.propose(sandbox_id, "bad.example.com")
        backend.propose(sandbox_id, "good.example.com")
        bad = next(c for c in writer.drafts(sandbox_id) if c.host == "bad.example.com")
        writer.reject_draft(sandbox_id, bad.id, "Rejected in ABI")
        assert [c.host for c in writer.drafts(sandbox_id)] == ["good.example.com"]
        with pytest.raises(DraftNotPending):
            writer.reject_draft(sandbox_id, bad.id, "again")

    def test_a_sandbox_that_is_gone_has_no_draft(self, backend):
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        backend.propose(sandbox_id, "api.example.com")
        [chunk] = backend.writer.drafts(sandbox_id)
        backend.remove(sandbox_id)
        assert backend.writer.drafts(sandbox_id) == []
        with pytest.raises(DraftNotPending):
            backend.writer.approve_draft(sandbox_id, chunk)
        with pytest.raises(DraftNotPending):
            backend.writer.reject_draft(sandbox_id, chunk.id, "gone")

    def test_a_watch_follows_the_updates_and_goes_on_after_its_cursor(self, backend):
        writer = backend.writer
        sandbox_id = backend.make("one", self.IN_WORKSPACE)
        seen: list[str] = []
        watch = writer.watch_drafts(sandbox_id)

        def follow() -> None:
            for cursor in watch:
                seen.append(cursor)
                return

        thread = threading.Thread(target=follow, daemon=True)
        thread.start()
        hosts = iter(f"h{n}.example.com" for n in range(1000))

        def updated() -> bool:
            # The watch starts in its thread, "from now": ask until it is there.
            backend.propose(sandbox_id, next(hosts))
            thread.join(0.2)
            return bool(seen)

        wait_for(updated, what="the first update")
        watch.close()
        cursor = seen[0]
        assert cursor and watch.cursor == cursor
        backend.propose(sandbox_id, "while-down.example.com")
        again = writer.watch_drafts(sandbox_id, after_cursor=cursor)
        try:
            assert next(iter(again)) != cursor
        finally:
            again.close()


class InMemoryBackend(Backend):
    def __init__(self) -> None:
        self.sandboxes = SandboxPolicyWriterInMemoryAdapter()
        self.writer = self.sandboxes

    def make(self, name: str, placement: Placement) -> str:
        return self.sandboxes.add(name, placement, owner="alice").id

    def remove(self, sandbox_id: str) -> None:
        self.sandboxes.remove(sandbox_id)

    def propose(self, sandbox_id: str, host: str) -> None:
        self.sandboxes.propose(sandbox_id, host)


class TestSandboxPolicyWriterInMemory(GenericSandboxPolicyWriterTest):
    @pytest.fixture
    def backend(self) -> Backend:
        return InMemoryBackend()


class TestSandboxPolicyWriterCodingEnvironment(GenericSandboxPolicyWriterTest):
    """The adapter that takes the writer of the engine's ``coding_environment``."""

    @pytest.fixture
    def backend(self) -> Backend:
        backend = InMemoryBackend()
        adapter = SandboxPolicyWriterCodingEnvironmentAdapter()
        adapter.wire_services(
            SimpleNamespace(
                coding_environment_available=lambda: True,
                coding_environment=SimpleNamespace(
                    sandbox_policy_writer=lambda: backend.sandboxes
                ),
            )
        )
        backend.writer = adapter
        return backend


class OpenShellBackend(Backend):
    def __init__(self, address: str, state: Any) -> None:
        from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
            _adapter,
        )

        self.adapter, self.state = _adapter(address), state
        self.writer = self.adapter.sandbox_policy_writer()

    def make(self, name: str, placement: Placement) -> str:
        from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
            _request,
        )

        where = {
            "organization": placement.organization,
            "workspace": placement.workspace,
        }
        if placement.project:
            where["project"] = placement.project
        return self.adapter.provision_sandbox(_request(name, **where)).id

    def remove(self, sandbox_id: str) -> None:
        self.adapter.delete(workspace_id=sandbox_id)

    def propose(self, sandbox_id: str, host: str) -> None:
        self.state.propose(*self.adapter.parse_environment(sandbox_id), host=host)


class TestSandboxPolicyWriterOpenShell(GenericSandboxPolicyWriterTest):
    @pytest.fixture
    def backend(self) -> Iterator[Backend]:
        pytest.importorskip("openshell")
        from naas_abi_sdk.openshell.fake_gateway import fake_gateway

        with fake_gateway() as (address, state):
            backend = OpenShellBackend(address, state)
            yield backend
            backend.adapter.close()
