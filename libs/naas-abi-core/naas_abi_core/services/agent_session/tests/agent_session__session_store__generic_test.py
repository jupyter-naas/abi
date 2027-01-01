"""The ``SessionStore`` contract: each adapter's test subclasses
``GenericSessionStoreTest`` and gives a ``store`` fixture on an empty store."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    LIVE_STATES,
    AgentInfo,
    AgentsStop,
    EventKind,
    McpKeyRef,
    Profile,
    Session,
    SessionEvent,
    SessionState,
    SessionStore,
    SessionUsage,
    StartedFor,
    StopReason,
    StoreConflict,
    StoredSessionNotFound,
    UsageWait,
)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def a_session(
    id: str,
    *,
    owner: str = "alice",
    workspace: str = "ws-1",
    state: SessionState = SessionState.IDLE,
    minute: int = 0,
    repository: str | None = None,
    branch: str | None = None,
) -> Session:
    at = T0 + timedelta(minutes=minute)
    return Session(
        id=id,
        owner=owner,
        workspace_id=workspace,
        profile_id="fake",
        state=state,
        created_at=at,
        updated_at=at,
        last_activity_at=at,
        repository=repository,
        branch=branch,
    )


def an_event(
    session_id: str, seq: int, kind: EventKind = EventKind.TEXT
) -> SessionEvent:
    return SessionEvent(
        session_id=session_id,
        seq=seq,
        at=T0 + timedelta(seconds=seq),
        kind=kind,
        data={
            "role": "agent",
            "text": f"chunk {seq}",
            "nested": {"list": [1, "two", None]},
        },
        turn_id="turn-1",
    )


class GenericSessionStoreTest:
    @pytest.fixture
    def store(self) -> SessionStore:
        raise NotImplementedError

    # -- sessions -----------------------------------------------------------------

    def test_a_session_keeps_its_profile_copy(self, store: SessionStore):
        """The profile resolved at the start, whole: secret key names, no value."""
        profile = Profile(
            id="reviewer",
            command="/usr/local/bin/agent",
            args=("acp",),
            env={"AGENT_MODEL": "own-model-a", "AGENT_SETTING": "on"},
            mode="default",
            placement={"image": "registry.example/agent@sha256:" + "0" * 64},
            name="Reviewer",
            program="fake",
            model="model-a",
            tools=("list_agents", "ask"),
            prompt="Be brief.",
            prompt_method="acp_meta",
            runs="sandbox",
            secrets=(("AGENT_KEY", "vendor", "FAKE_MODEL_KEY"),),
            builtin=False,
            version=3,
        )
        stored = store.create_session(a_session("s1").but(profile=profile))
        assert store.get_session("s1").profile == profile
        assert store.get_session("s1") == stored
        assert store.create_session(a_session("s2")).profile is None

    def test_a_session_round_trips(self, store: SessionStore):
        session = a_session("s1").but(
            container="abi:nexus:organization/o/nexus:workspace/ws-1",
            title="A title",
            acp_session_id="acp-1",
            agent=AgentInfo(
                name="fake", version="1", protocol_version=1, load_session=True
            ),
            mode="default",
            current_turn_id="turn-1",
            open_requests=(("r1", "permission"), ("r2", "question")),
            last_seq=0,
            runner="engine-1",
        )
        created = store.create_session(session)
        assert created.version >= 1
        read = store.get_session("s1")
        assert read == created
        assert read.open_request_ids == ("r1", "r2")

    def test_a_session_keeps_its_key_record_and_clears_it(self, store: SessionStore):
        """The session key's id, reference and expiry, and the previous key
        during its grace: never a value."""
        key = McpKeyRef(key_id="key_1", ref="ref_1", expires_at=T0 + timedelta(hours=8))
        created = store.create_session(a_session("s1").but(mcp_key=key))
        assert store.get_session("s1").mcp_key == key
        old = McpKeyRef(
            key_id="key_0", ref="ref_0", expires_at=T0 + timedelta(minutes=1)
        )
        renewed = McpKeyRef(
            key_id="key_2",
            ref="ref_2",
            expires_at=T0 + timedelta(hours=9),
            previous=old,
        )
        created = store.put_session(created.but(mcp_key=renewed))
        assert store.get_session("s1").mcp_key == renewed  # the key in its grace too
        cleared = store.put_session(created.but(mcp_key=None))
        assert store.get_session("s1").mcp_key is None
        assert cleared.mcp_key is None
        assert store.create_session(a_session("s2")).mcp_key is None

    def test_create_is_create_only(self, store: SessionStore):
        store.create_session(a_session("s1"))
        with pytest.raises(StoreConflict):
            store.create_session(a_session("s1"))

    def test_put_uses_the_version(self, store: SessionStore):
        created = store.create_session(a_session("s1"))
        moved = store.put_session(created.but(state=SessionState.RUNNING))
        assert moved.version > created.version
        assert store.get_session("s1").state == SessionState.RUNNING
        with pytest.raises(StoreConflict):  # a stale version loses
            store.put_session(created.but(state=SessionState.STOPPED))
        assert store.get_session("s1").state == SessionState.RUNNING
        with pytest.raises(StoreConflict):  # never stored
            store.put_session(a_session("s2"))

    def test_a_missing_session(self, store: SessionStore):
        with pytest.raises(StoredSessionNotFound):
            store.get_session("nope")

    def test_lists_are_newest_first_and_filtered(self, store: SessionStore):
        store.create_session(a_session("a1", minute=1))
        store.create_session(a_session("a2", minute=2, workspace="ws-2"))
        store.create_session(a_session("a3", minute=3, state=SessionState.STOPPED))
        store.create_session(a_session("b1", minute=4, owner="bob"))
        assert [s.id for s in store.list_sessions(owner="alice").items] == [
            "a3",
            "a2",
            "a1",
        ]
        assert [s.id for s in store.list_sessions().items] == ["b1", "a3", "a2", "a1"]
        assert [
            s.id for s in store.list_sessions(owner="alice", workspace_id="ws-2").items
        ] == ["a2"]
        assert [
            s.id for s in store.list_sessions(state=SessionState.STOPPED).items
        ] == ["a3"]
        first = store.list_sessions(owner="alice", limit=2)
        assert [s.id for s in first.items] == ["a3", "a2"] and first.cursor is not None
        rest = store.list_sessions(owner="alice", limit=2, cursor=first.cursor)
        assert [s.id for s in rest.items] == ["a1"] and rest.cursor is None

    def test_a_list_of_one_repository_and_one_branch(self, store: SessionStore):
        web: dict[str, Any] = {"repository": "acme/web"}
        store.create_session(a_session("w1", minute=1, branch="main", **web))
        store.create_session(a_session("w2", minute=2, branch="feat/x", **web))
        store.create_session(a_session("w3", minute=3, **web))
        store.create_session(a_session("api", minute=4, repository="acme/api"))
        store.create_session(a_session("none", minute=5))
        store.create_session(a_session("ws2", minute=6, workspace="ws-2", **web))
        store.create_session(a_session("bob", minute=7, owner="bob", **web))

        def ids(**filters) -> list[str]:
            return [s.id for s in store.list_sessions(**filters).items]

        mine: dict[str, Any] = {
            "owner": "alice",
            "workspace_id": "ws-1",
            "repository": "acme/web",
        }
        assert ids(**mine) == ["w3", "w2", "w1"]
        assert ids(**mine, branch="feat/x") == ["w2"]
        assert ids(**mine, state=SessionState.STOPPED) == []
        assert ids(repository="acme/web") == ["bob", "ws2", "w3", "w2", "w1"]
        # Letter for letter, and a part of the name is another repository.
        assert ids(repository="Acme/web") == ids(repository="acme/we") == []
        first = store.list_sessions(**mine, limit=2)
        assert [s.id for s in first.items] == ["w3", "w2"] and first.cursor
        assert ids(**mine, limit=2, cursor=first.cursor) == ["w1"]

    def test_sessions_in_states(self, store: SessionStore):
        store.create_session(a_session("s1", state=SessionState.RUNNING))
        store.create_session(a_session("s2", state=SessionState.STOPPED))
        store.create_session(a_session("s3", state=SessionState.STARTING))
        store.create_session(a_session("s4", state=SessionState.CLOSED))
        assert {s.id for s in store.sessions_in_states(LIVE_STATES)} == {"s1", "s3"}

    # -- events -------------------------------------------------------------------

    def test_events_come_back_in_seq_order(self, store: SessionStore):
        for seq in range(1, 13):  # past 9, so that a text order would differ
            store.append_event(an_event("s1", seq))
        store.append_event(an_event("s2", 1))
        events = store.read_events("s1")
        assert [e.seq for e in events] == list(range(1, 13))
        assert events[0] == an_event("s1", 1)
        assert [e.seq for e in store.read_events("s1", after_seq=10)] == [11, 12]
        assert [e.seq for e in store.read_events("s1", after_seq=3, limit=2)] == [4, 5]
        assert [e.seq for e in store.read_events("s2")] == [1]

    def test_events_are_create_only(self, store: SessionStore):
        store.append_event(an_event("s1", 1))
        with pytest.raises(StoreConflict):
            store.append_event(an_event("s1", 1, EventKind.STATUS))
        assert store.read_events("s1")[0].kind == EventKind.TEXT

    def test_events_have_no_gap(self, store: SessionStore):
        with pytest.raises(StoreConflict):
            store.append_event(an_event("s1", 2))
        with pytest.raises(StoreConflict):
            store.append_event(an_event("s1", 0))
        store.append_event(an_event("s1", 1))
        with pytest.raises(StoreConflict):
            store.append_event(an_event("s1", 3))
        store.append_event(an_event("s1", 2))
        assert [e.seq for e in store.read_events("s1")] == [1, 2]

    def test_a_usage_wait_round_trips_and_lists_once_due(self, store: SessionStore):
        later = T0 + timedelta(hours=2)
        waiting = store.create_session(
            a_session("s1", state=SessionState.STOPPED).but(
                usage_wait=UsageWait(
                    until=later, continue_turn=True, groups=("grp_1", "grp_2")
                )
            )
        )
        store.create_session(
            a_session("s2", state=SessionState.STOPPED).but(
                usage_wait=UsageWait(until=T0 + timedelta(hours=1), resend_turn="t-9")
            )
        )
        store.create_session(a_session("s3", state=SessionState.STOPPED))
        assert store.get_session("s1").usage_wait == UsageWait(
            until=later, continue_turn=True, groups=("grp_1", "grp_2")
        )
        assert store.get_session("s3").usage_wait is None
        assert list(store.sessions_waiting(T0)) == []
        due = store.sessions_waiting(T0 + timedelta(hours=1))
        assert [s.id for s in due] == ["s2"]
        assert sorted(s.id for s in store.sessions_waiting(later)) == ["s1", "s2"]
        # A cleared wait leaves the list.
        store.put_session(waiting.but(usage_wait=None))
        assert [s.id for s in store.sessions_waiting(later)] == ["s2"]

    def test_the_record_of_the_events_and_the_task_round_trip(
        self, store: SessionStore
    ):
        full = a_session("s1").but(
            usage=SessionUsage(24_000, 200_000, 0.84, "USD"),
            last_stop_reason=StopReason.ERROR,
            started_for=StartedFor(7, stage="In progress", agent="Build"),
        )
        store.create_session(full)
        store.create_session(a_session("s2").but(usage=SessionUsage(cost=0.0)))
        read = store.get_session("s1")
        assert read.usage == full.usage
        assert read.last_stop_reason is StopReason.ERROR
        assert read.started_for == full.started_for
        read = store.get_session("s2")
        assert read.usage == SessionUsage(cost=0.0)
        assert read.last_stop_reason is None and read.started_for is None

    def test_newest_seq_reads_past_a_lagging_session(self, store: SessionStore):
        session = store.create_session(a_session("s1").but(last_seq=1))
        for seq in (1, 2, 3):
            store.append_event(an_event("s1", seq))
        assert store.event_exists("s1", 3) and not store.event_exists("s1", 4)
        assert store.newest_seq(session) == 3

    def test_the_stop_of_all_agents_round_trips_at_its_version(
        self, store: SessionStore
    ):
        assert store.get_agents_stop() == AgentsStop()  # never used: agents may run
        stop = AgentsStop(True, by="usr_1", at=T0, reason="A leaked key", ended=2)
        stored = store.put_agents_stop(stop)
        assert stored == replace(stop, version=1) == store.get_agents_stop()
        with pytest.raises(StoreConflict):
            store.put_agents_stop(AgentsStop(False))  # at the version before
        assert store.get_agents_stop() == stored
        again = store.put_agents_stop(replace(stored, stopped=False, ended=0))
        assert (again.stopped, again.version) == (False, 2)
        assert store.get_agents_stop() == again


class TestSessionStoreInMemory(GenericSessionStoreTest):
    @pytest.fixture
    def store(self) -> SessionStore:
        return SessionStoreInMemoryAdapter()
