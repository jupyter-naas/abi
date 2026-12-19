"""Each facet's store filter keeps exactly the events the page reads as having it."""

from __future__ import annotations

import json

import pytest
from naas_abi.apps.nexus.apps.api.app.services.event_log.facets import (
    Facet,
    Facets,
    event_workspace,
    facet_filter,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import actor_of, service_of
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventFilter import matches

ABI = "http://ontology.naas.ai/abi/"
BUS = ABI + "bus/BusError"
KV = ABI + "keyvalue/KeyValueSet"
LOG = ABI + "LogProcess"
OTHER = "http://example.org/things/Thing"
IN_ORG = "abi:nexus:organization/o1/nexus:workspace/"

EVENTS: list[tuple[str, dict[str, str]]] = [
    (BUS, {"actor_user_id": "u1", "actor_container": IN_ORG + "w1"}),
    (KV, {"user_id": "u1", "actor_container": "abi:nexus:workspace/w2"}),
    (KV, {"actor_user_id": "u2", "user_id": "u1", "target_workspace_id": "w2"}),
    (LOG, {"user_id": "u2", "actor_workspace_id": "w1"}),
    # The container names no workspace: the old id stands.
    (
        OTHER,
        {
            "actor_user_id": "",
            "user_id": "u3",
            "actor_container": "abi:nexus:organization/o1",
            "actor_workspace_id": "w2",
        },
    ),
    # The container's workspace wins over the old ids.
    (KV, {"actor_container": IN_ORG + "w1", "actor_workspace_id": "w2", "workspace_id": "w2"}),
    (BUS, {"workspace_id": "w1"}),
    (ABI + "keyXvalue/Wild", {"target_workspace_id": "", "workspace_id": "w2"}),
    (LOG, {}),
    # #1864: the principal id names the actor, a service account included.
    (KV, {"actor_id": "engine"}),
    (BUS, {"actor_id": "u2", "actor_user_id": "u2", "user_id": "u1"}),
    (KV, {"actor_id": "", "actor_user_id": "u3"}),
    (LOG, {"actor_id": "api", "actor_user_id": "email-sha256:abc"}),
    # #1865: IAM's action records belong to the iam service, beside its own types.
    (ABI + "ActionDenied", {"actor_id": "u1"}),
    (ABI + "ActionPerformed", {"actor_id": "u2"}),
    (ABI + "iam/PolicyChanged", {"actor_id": "u1"}),
]
KNOWN = sorted({t for t, _ in EVENTS})


def truth(facets: Facets) -> list[int]:
    """The events having ``facets``, read as the page reads them."""

    def keeps(facet: Facet, value: str | None) -> bool:
        if facet.any and value not in facet.any:
            return False
        return not (facet.none and value in facet.none)

    return [
        i
        for i, (event_type, payload) in enumerate(EVENTS)
        if keeps(facets.actor, actor_of(payload))
        and keeps(facets.service, service_of(event_type))
        and keeps(facets.workspace, event_workspace(payload))
        and keeps(facets.type, event_type)
    ]


CASES = [
    Facets(actor=Facet.of(["u1"])),
    Facets(actor=Facet.of(["u2", "u3"])),
    Facets(actor=Facet.of(none=["u1"])),
    Facets(actor=Facet.of(["engine", "api"])),
    Facets(actor=Facet.of(none=["u2", "engine"])),
    Facets(service=Facet.of(["keyvalue"])),
    Facets(service=Facet.of(["platform"])),
    Facets(service=Facet.of(["bus", "platform"])),
    Facets(service=Facet.of(none=["platform"])),
    Facets(service=Facet.of(["iam"])),
    Facets(service=Facet.of(none=["iam"])),
    Facets(service=Facet.of(["iam", "platform"])),
    Facets(workspace=Facet.of(["w1"])),
    Facets(workspace=Facet.of(["w2"])),
    Facets(workspace=Facet.of(none=["w2"])),
    Facets(type=Facet.of([KV, LOG])),
    Facets(type=Facet.of(none=[KV])),
    Facets(actor=Facet.of(["u1"]), workspace=Facet.of(["w2"])),
    Facets(
        actor=Facet.of(none=["u2"]),
        service=Facet.of(["keyvalue", "bus"]),
        workspace=Facet.of(none=["w1"]),
    ),
]


@pytest.fixture
def store(tmp_path):
    adapter = EventSQLiteAdapter(str(tmp_path / "events.sqlite"))
    for i, (event_type, payload) in enumerate(EVENTS):
        adapter.append(
            f"urn:e{i}", event_type, f"2026-12-08T10:00:0{i}", json.dumps(payload).encode()
        )
    yield adapter
    adapter.close()


@pytest.mark.parametrize("facets", CASES)
def test_the_store_and_the_live_matcher_keep_the_events_with_the_facets(store, facets):
    expected = truth(facets)
    assert expected, "every case keeps some event"
    assert len(expected) < len(EVENTS), "every case drops some event"

    json_filter = facet_filter(facets, KNOWN)

    assert [int(r.id[5:]) for r in store.query(json_filter=json_filter)] == expected
    assert [
        i for i, (t, p) in enumerate(EVENTS) if matches(p, json_filter, event_type=t)
    ] == expected


def test_no_facet_is_no_filter_and_blank_values_are_dropped():
    assert facet_filter(Facets()) is None
    assert Facet.of(["", "  ", "u1", "u1 "]) == Facet(("u1",), ())
    assert not Facets(actor=Facet.of([""]))


def test_the_workspace_of_an_event_follows_the_order_the_inspector_reads():
    assert [event_workspace(p) for _, p in EVENTS] == [
        "w1",
        "w2",
        "w2",
        "w1",
        "w2",
        "w1",
        "w1",
        "w2",
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    ]
