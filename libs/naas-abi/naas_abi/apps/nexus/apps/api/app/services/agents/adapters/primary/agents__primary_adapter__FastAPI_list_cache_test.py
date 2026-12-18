"""The agents listing under load (#1818): discovery is read from its snapshot, and
the workspace lock is taken only to reconcile."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.agents.adapters.primary import (
    agents__primary_adapter__FastAPI as adapter,
)
from naas_abi.apps.nexus.apps.api.app.services.agents.port import AgentRecord
from naas_abi.apps.nexus.apps.api.app.services.agents.remote.port import (
    REMOTE_PROVIDER,
    RemoteAgent,
)

RESEARCHER = RemoteAgent("acme.research", "Researcher")
WRITER = RemoteAgent("acme.writing", "Writer")


def _record(agent_id: str, class_name: str, *, provider: str = "abi") -> AgentRecord:
    now = datetime(2026, 10, 1)
    return AgentRecord(
        id=agent_id,
        workspace_id="ws",
        name=agent_id,
        description="",
        class_name=class_name,
        module_path=None,
        system_prompt=None,
        model_id=None,
        provider=provider,
        logo_url=None,
        created_at=now,
        updated_at=now,
    )


LOCAL = _record("zen", "zen.agents.ZenAgent/ZenAgent")
RESEARCHER_ROW = _record("r", RESEARCHER.key, provider=REMOTE_PROVIDER)
WRITER_ROW = _record("w", WRITER.key, provider=REMOTE_PROVIDER)
ROSTER = [LOCAL, RESEARCHER_ROW, WRITER_ROW]


@pytest.fixture
def directory(monkeypatch):
    """NATS discovery, counted: ``reads`` grows by one per ``list_agents``."""
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote import factory

    class _Directory:
        def __init__(self) -> None:
            self.reads = 0
            self.agents: list[RemoteAgent] = [RESEARCHER]
            self.broken = False
            self.gate: asyncio.Event | None = None

        async def list_agents(self):
            self.reads += 1
            if self.gate is not None:
                await self.gate.wait()
            if self.broken:
                raise ConnectionError("nats down")
            return list(self.agents)

    found = _Directory()
    monkeypatch.setattr(factory, "get_remote_agent_directory", lambda: found)
    monkeypatch.setattr(adapter, "_remote_presentation", None)
    return found


def _ids(agents: list[AgentRecord]) -> list[str]:
    return [agent.id for agent in agents]


# -- served_agents reads the discovery snapshot ------------------------------------------


@pytest.mark.asyncio
async def test_two_listings_within_the_ttl_read_discovery_once(directory) -> None:
    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r"]
    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r"]
    assert directory.reads == 1


@pytest.mark.asyncio
async def test_the_presentation_and_the_listing_share_one_snapshot(directory) -> None:
    await adapter.served_agents(ROSTER)
    assert await adapter._remote_agents_by_key(ROSTER) == {RESEARCHER.key: RESEARCHER}
    assert directory.reads == 1


@pytest.mark.asyncio
async def test_a_stale_snapshot_is_read_again(directory) -> None:
    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r"]
    directory.agents = [RESEARCHER, WRITER]
    stamp, snapshot = adapter._remote_presentation
    adapter._remote_presentation = (
        stamp - adapter.REMOTE_PRESENTATION_SECONDS - 1,
        snapshot,
    )

    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r", "w"]
    assert directory.reads == 2


@pytest.mark.asyncio
async def test_unreadable_discovery_lists_every_agent_even_after_a_snapshot(directory) -> None:
    directory.broken = True
    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r", "w"]

    directory.broken = False
    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r"]
    directory.broken = True
    adapter._remote_presentation = (time.monotonic() - 3600, {RESEARCHER.key: RESEARCHER})
    # Stale and unreadable: every row, as before the snapshot was shared.
    assert _ids(await adapter.served_agents(ROSTER)) == ["zen", "r", "w"]


@pytest.mark.asyncio
async def test_a_roster_without_remote_rows_never_reads_discovery(directory) -> None:
    assert await adapter.served_agents([LOCAL]) == [LOCAL]
    assert directory.reads == 0


@pytest.mark.asyncio
async def test_concurrent_listings_on_a_stale_snapshot_read_discovery_once(directory) -> None:
    directory.gate = asyncio.Event()
    listings = [asyncio.create_task(adapter.served_agents(ROSTER)) for _ in range(20)]
    await asyncio.sleep(0)
    directory.gate.set()

    for served in await asyncio.gather(*listings):
        assert _ids(served) == ["zen", "r"]
    assert directory.reads == 1


@pytest.mark.asyncio
async def test_a_cancelled_listing_does_not_cancel_the_shared_read(directory) -> None:
    directory.gate = asyncio.Event()
    first = asyncio.create_task(adapter.served_agents(ROSTER))
    second = asyncio.create_task(adapter.served_agents(ROSTER))
    await asyncio.sleep(0)
    first.cancel()
    await asyncio.sleep(0)
    directory.gate.set()

    assert _ids(await second) == ["zen", "r"]
    assert first.cancelled()
    assert directory.reads == 1


def test_the_snapshot_serves_listings_on_another_event_loop(directory) -> None:
    """Each API worker thread or test runs its own loop: the snapshot is the
    process's, the in-flight read is the loop's."""
    assert _ids(asyncio.run(adapter.served_agents(ROSTER))) == ["zen", "r"]
    assert _ids(asyncio.run(adapter.served_agents(ROSTER))) == ["zen", "r"]
    adapter._remote_presentation = None
    assert _ids(asyncio.run(adapter.served_agents(ROSTER))) == ["zen", "r"]
    assert directory.reads == 2


# -- The workspace lock guards the reconcile only ----------------------------------------


class _Roster:
    """``list_workspace_agents`` that waits on ``gate`` and counts readers in it."""

    def __init__(self, rows: list[AgentRecord]) -> None:
        self.rows = list(rows)
        self.reads = 0
        self.inside = 0
        self.most_inside = 0
        self.gate: asyncio.Event | None = None

    async def list_workspace_agents(self, workspace_id):
        self.reads += 1
        self.inside += 1
        self.most_inside = max(self.most_inside, self.inside)
        try:
            if self.gate is not None:
                await self.gate.wait()
            return list(self.rows)
        finally:
            self.inside -= 1


@pytest.fixture
def listing(monkeypatch):
    """``_enriched_workspace_agents`` with IAM, models and enrichment passed through;
    ``reconciles`` records each reconcile and how many ran at once."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import workspace_models

    state = {"reconciles": 0, "inside": 0, "most_inside": 0}

    async def reconcile(*, agent_service, workspace_id, agent_list, **_):
        state["reconciles"] += 1
        state["inside"] += 1
        state["most_inside"] = max(state["most_inside"], state["inside"])
        try:
            for _ in range(5):
                await asyncio.sleep(0)
            if not agent_service.rows:
                agent_service.rows = [LOCAL]
            return list(agent_service.rows)
        finally:
            state["inside"] -= 1

    async def visible(agents, current_user, workspace_id):
        return agents

    async def no_remote():
        return []

    async def models(workspace_id):
        return None

    monkeypatch.setattr(adapter, "_workspace_sync_locks", {})
    monkeypatch.setattr(adapter, "_get_agent_class_registry", lambda: {})
    monkeypatch.setattr(adapter, "_reconcile_workspace_agents", reconcile)
    monkeypatch.setattr(adapter, "_visible_to_caller", visible)
    monkeypatch.setattr(adapter, "_discovered_remote_agents", no_remote)
    monkeypatch.setattr(adapter, "_enrich_agent", lambda agent, *_: agent)
    monkeypatch.setattr(adapter, "kept_to_models", lambda agent, _models: agent)
    monkeypatch.setattr(workspace_models, "models_in_workspace", models)

    def call(roster: _Roster, *, may_sync: bool, always_reconcile: bool):
        return adapter._enriched_workspace_agents(
            workspace_id="ws",
            current_user=object(),
            agent_service=roster,
            may_sync=may_sync,
            always_reconcile=always_reconcile,
        )

    return call, state


@pytest.mark.asyncio
@pytest.mark.parametrize("may_sync", [False, True])
async def test_concurrent_plain_reads_in_one_workspace_do_not_serialize(listing, may_sync) -> None:
    call, state = listing
    roster = _Roster([LOCAL])
    roster.gate = asyncio.Event()
    reads = [
        asyncio.create_task(call(roster, may_sync=may_sync, always_reconcile=False))
        for _ in range(5)
    ]
    for _ in range(5):
        await asyncio.sleep(0)

    # Every listing is inside the roster read at once: none waits on a lock.
    assert roster.most_inside == 5
    roster.gate.set()
    for listed in await asyncio.wait_for(asyncio.gather(*reads), timeout=5):
        assert listed == [LOCAL]
    assert state["reconciles"] == 0


@pytest.mark.asyncio
async def test_concurrent_reconciles_in_one_workspace_still_serialize(listing) -> None:
    call, state = listing
    roster = _Roster([LOCAL])
    syncs = [
        asyncio.create_task(call(roster, may_sync=True, always_reconcile=True)) for _ in range(4)
    ]

    await asyncio.wait_for(asyncio.gather(*syncs), timeout=5)
    assert state["reconciles"] == 4
    assert state["most_inside"] == 1


@pytest.mark.asyncio
async def test_an_empty_roster_is_seeded_once_and_reread_under_the_lock(listing) -> None:
    call, state = listing
    roster = _Roster([])
    listings = [
        asyncio.create_task(call(roster, may_sync=True, always_reconcile=False)) for _ in range(4)
    ]

    for listed in await asyncio.wait_for(asyncio.gather(*listings), timeout=5):
        assert listed == [LOCAL]
    # One seeds it; the others read it again under the lock and find it seeded.
    assert state["reconciles"] == 1
    assert state["most_inside"] == 1


@pytest.mark.asyncio
async def test_a_reader_without_sync_rights_never_seeds_an_empty_roster(listing) -> None:
    call, state = listing
    assert await call(_Roster([]), may_sync=False, always_reconcile=True) == []
    assert state["reconciles"] == 0
