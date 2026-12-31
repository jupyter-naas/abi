"""The ``LivePublisher`` contract: each adapter's test subclasses
``GenericLivePublisherTest`` and gives ``publisher``. The bus adapter runs over
the in-process bus and over a local ``nats-server``."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    LivePublisher,
    SessionEvent,
)
from naas_abi_core.services.agent_session.tests.port_support import T0
from naas_abi_core.services.agent_session.tests.support import wait_for
from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
    NATSJetStreamAdapter,
)
from naas_abi_core.services.bus.adapters.secondary.PythonQueueAdapter import (
    PythonQueueAdapter,
)
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.iam.tests.authorization_contract import nats_server


def live(publisher: LivePublisher) -> LivePublisher:
    """``publisher`` once its messages arrive. A bus subscription starts in the
    background, and live messages are best effort: what is sent before it is up
    is lost (the session's stream reads the store again)."""
    probes: list[SessionEvent] = []
    subscription = publisher.subscribe("probe", probes.append)

    def arrived() -> bool:
        publisher.publish(an_event(0, "probe"))
        return bool(probes)

    wait_for(arrived, what="the bus subscription")
    subscription.close()
    return publisher


def an_event(seq: int, session_id: str = "s-1", text: str = "Hello") -> SessionEvent:
    return SessionEvent(
        session_id=session_id,
        seq=seq,
        at=T0,
        kind=EventKind.TEXT,
        data={"role": "agent", "text": text},
        turn_id="turn-1",
    )


class GenericLivePublisherTest:
    @pytest.fixture
    def publisher(self) -> LivePublisher:
        raise NotImplementedError

    def test_a_subscriber_gets_the_events_of_its_session_as_they_are(self, publisher):
        mine: list[SessionEvent] = []
        theirs: list[SessionEvent] = []
        with_mine = publisher.subscribe("s-1", mine.append)
        with_theirs = publisher.subscribe("s-2", theirs.append)
        sent = [an_event(seq, text="é" * seq) for seq in range(1, 6)]
        for event in sent:
            publisher.publish(event)
        publisher.publish(an_event(1, "s-2"))
        wait_for(lambda: len(mine) == 5 and len(theirs) == 1, what="the events")
        assert mine == sent  # each field, in order
        assert theirs == [an_event(1, "s-2")]
        with_mine.close()
        with_theirs.close()

    def test_each_subscriber_of_a_session_gets_each_event(self, publisher):
        first: list[SessionEvent] = []
        second: list[SessionEvent] = []
        publisher.subscribe("s-1", first.append)
        publisher.subscribe("s-1", second.append)
        publisher.publish(an_event(1))
        wait_for(lambda: first and second, what="both subscribers")
        assert first == second == [an_event(1)]

    def test_a_closed_subscription_gets_nothing_more(self, publisher):
        closed: list[SessionEvent] = []
        open_: list[SessionEvent] = []
        subscription = publisher.subscribe("s-1", closed.append)
        publisher.subscribe("s-1", open_.append)
        publisher.publish(an_event(1))
        wait_for(lambda: closed and open_, what="the first event")
        subscription.close()
        subscription.close()  # again: no harm
        publisher.publish(an_event(2))
        wait_for(lambda: len(open_) == 2, what="the second event")
        assert [e.seq for e in closed] == [1]

    def test_a_subscriber_that_fails_stops_no_other(self, publisher):
        got: list[SessionEvent] = []

        def fails(event: SessionEvent) -> None:
            raise RuntimeError("this subscriber is broken")

        publisher.subscribe("s-1", fails)
        publisher.subscribe("s-1", got.append)
        publisher.publish(an_event(1))
        publisher.publish(an_event(2))
        wait_for(lambda: len(got) == 2, what="both events")

    def test_a_publish_with_no_subscriber_does_nothing(self, publisher):
        publisher.publish(an_event(1))


class TestLivePublisherInMemory(GenericLivePublisherTest):
    @pytest.fixture
    def publisher(self) -> LivePublisher:
        return LivePublisherInMemoryAdapter()


class TestLivePublisherBus(GenericLivePublisherTest):
    @pytest.fixture
    def publisher(self) -> LivePublisher:
        return live(LivePublisherBusAdapter(BusService(PythonQueueAdapter())))


class TestLivePublisherBusOverNATS(GenericLivePublisherTest):
    @pytest.fixture(scope="class")
    def nats_url(self) -> Iterator[str]:
        with nats_server() as url:
            yield url

    @pytest.fixture
    def publisher(self, nats_url: str) -> Iterator[LivePublisher]:
        bus = NATSJetStreamAdapter(nats_url)
        try:
            yield live(LivePublisherBusAdapter(BusService(bus)))
        finally:
            bus.close()
