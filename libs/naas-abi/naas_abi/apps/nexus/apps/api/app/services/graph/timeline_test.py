"""The temporal inventory and the timeline's pages (#2028), on an RDFLib dataset."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.graph import timeline as timeline_module
from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import graph_snapshot, overview
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphInfoData,
    GraphPackData,
    GraphQuerySpecError,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.timeline import (
    PlacedDate,
    TimelineSearch,
    date_kind,
    date_span,
    known_dates,
    merge_inventories,
    place,
    temporal_inventory,
    temporal_links,
    timeline,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from rdflib import OWL, RDF, RDFS, XSD, Dataset, Literal, Namespace, URIRef

ABI = Namespace("http://ontology.naas.ai/abi/")
NEXUS = Namespace("http://ontology.naas.ai/nexus/")
DCT = Namespace("http://purl.org/dc/terms/")
EX = Namespace("urn:")
G1, G2, SCHEMA = "urn:g1", "urn:g2", "urn:schema"


class Store:
    def __init__(self) -> None:
        self.data = Dataset()

    def add(self, *triple: Any, graph: str = G1) -> None:
        self.data.graph(URIRef(graph)).add(triple)

    def individual(self, name: str, cls: str, graph: str = G1, **dates: str) -> URIRef:
        """``name``, of ``cls``, with literal dates of the ``abi`` namespace."""
        uri = EX[name]
        self.add(uri, RDF.type, EX[cls], graph=graph)
        self.add(uri, RDF.type, OWL.NamedIndividual, graph=graph)
        self.add(uri, RDFS.label, Literal(name), graph=graph)
        for prop, value in dates.items():
            self.add(uri, ABI[prop], Literal(value, datatype=XSD.date), graph=graph)
        return uri

    def process(self, name: str, first: str = "", last: str = "", graph: str = G1) -> URIRef:
        """A process, its region and the instants that bound it."""
        uri = self.individual(name, "Working", graph)
        region = EX[f"{name}-region"]
        self.add(uri, ABI.occupiesTemporalRegion, region, graph=graph)
        self.add(region, RDF.type, ABI.TemporalRegion, graph=graph)
        for prop, value in ((ABI.hasFirstInstant, first), (ABI.hasLastInstant, last)):
            if value:
                instant = EX[f"{name}-{value}"]
                self.add(region, prop, instant, graph=graph)
                self.add(instant, RDF.type, ABI.TemporalInstant, graph=graph)
                self.add(instant, RDFS.label, Literal("an instant"), graph=graph)
                self.add(instant, ABI.instant_date, Literal(value, datatype=XSD.date), graph=graph)
        return uri

    def query(self, query: str) -> Any:
        return self.data.query(query)


@pytest.fixture
def store() -> Store:
    return Store()


def read(store: Store, graphs: list[str] | None = None, **options: Any) -> dict[str, Any]:
    known = options.pop("known", ())
    for side in ("since", "until"):
        if isinstance(options.get(side), str):
            options[side] = date.fromisoformat(options[side])
    for many in ("class_uris", "instance_uris"):
        options[many] = tuple(f"urn:{name}" for name in options.get(many, ()))
    return timeline(store, graphs or [G1], TimelineSearch(**options), SCHEMA, known)


def names(result: dict[str, Any]) -> list[str]:
    return [item["label"] for item in result["items"]]


def statuses(result: dict[str, Any]) -> dict[str, str | None]:
    return {item["label"]: item["status"] for item in result["items"]}


# ── What a property and a value say ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("uri", "kind"),
    [
        (ABI.hire_date, "start"),
        (ABI.enrollment_date, "start"),
        ("http://www.w3.org/ns/prov#startedAtTime", "start"),
        ("http://schema.org/validFrom", "start"),
        (ABI.issue_date, "start"),
        (ABI.termination_date, "end"),
        (ABI.completion_date, "end"),
        (ABI.expiry_date, "end"),
        ("http://schema.org/validThrough", "end"),
        (ABI.recommendation_date, "event"),
        (ABI.publishedDate, "event"),
        # The date of the event the entry logs, whatever its name reads.
        (ABI.createdAt, "event"),
        (DCT.created, "recorded"),
        (DCT.modified, "recorded"),
        (ABI.extracted_at, "recorded"),
        ("http://purl.org/dc/elements/1.1/date", "recorded"),
        ("urn:lastModifiedDate", "recorded"),
    ],
)
def test_a_date_property_is_of_one_kind(uri: str, kind: str) -> None:
    assert date_kind(str(uri)) == kind


def test_a_written_date_covers_all_it_may_mean() -> None:
    end = timedelta(microseconds=1)
    assert date_span("2020") == (
        datetime(2020, 1, 1, tzinfo=UTC),
        datetime(2021, 1, 1, tzinfo=UTC) - end,
    )
    assert date_span("2020-02") == (
        datetime(2020, 2, 1, tzinfo=UTC),
        datetime(2020, 3, 1, tzinfo=UTC) - end,
    )
    noon = datetime(2020, 2, 1, 12, tzinfo=UTC)
    assert date_span("2020-02-01T12:00:00") == (noon, noon)
    assert date_span("2020-02-01T14:00:00.000+02:00") == (noon, noon)
    assert date_span("2020-02-01T07:00-0500") == (noon, noon)
    assert date_span("2020-13-01") is None
    assert date_span("01/10/2019") is None


# ── Against a period ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("dates", "status"),
    [
        ({}, None),
        ({"start": "2019-01-01", "end": "2020-06-30"}, "in"),
        ({"start": "2018-01-01", "end": "2019-12-31"}, "out"),
        ({"start": "2021-01-01", "end": "2021-02-01"}, "out"),
        # No end stated: still going on, or not. It was at its start.
        ({"start": "2019-01-01"}, "maybe"),
        ({"start": "2020-05-01"}, "in"),
        ({"start": "2021-01-01"}, "out"),
        ({"end": "2021-01-01"}, "maybe"),
        ({"end": "2020-05-01"}, "in"),
        ({"end": "2019-12-31"}, "out"),
        # A year for a date: it ended some day of 2020, or some day of 2019 or 2020.
        ({"start": "2019", "end": "2020"}, "in"),
        ({"start": "2018", "end": "2019"}, "out"),
        ({"start": "2019", "end": "2021"}, "in"),
        ({"event": "2020"}, "in"),
        ({"event": "2020-07-14"}, "in"),
        ({"event": "2021"}, "out"),
        # It ends before it starts: neither is trusted.
        ({"start": "2030-01-01", "end": "2010-01-01"}, "maybe"),
        ({"event": "not a date"}, None),
    ],
)
def test_a_period_says_no_more_than_the_dates(dates: dict[str, str], status: str | None) -> None:
    placed = [PlacedDate(value, kind, "urn:p", G1) for kind, value in dates.items()]
    assert place(placed, date(2020, 1, 1), date(2020, 12, 31)).status == status
    assert place(placed).status is None


def test_an_imprecise_event_may_be_out_of_a_shorter_period() -> None:
    event = [PlacedDate("2020", "event", "urn:p", G1)]
    assert place(event, date(2020, 6, 1), date(2020, 6, 30)).status == "maybe"
    ended = [PlacedDate("2019", "start", "urn:p", G1), PlacedDate("2020", "end", "urn:p", G1)]
    assert place(ended, date(2020, 6, 1), date(2020, 6, 30)).status == "maybe"
    assert place(event, since=date(2020, 1, 1)).status == "in"
    assert place(event, until=date(2019, 12, 31)).status == "out"


# ── The pages ────────────────────────────────────────────────────────────────


def test_individuals_are_dated_by_their_region_and_by_their_own_dates(store: Store) -> None:
    store.process("job", "2019-10-01", "2021-03-15")
    store.individual("record", "Employment", hire_date="2022-01-01")
    store.individual("alice", "Person")
    result = read(store)
    assert names(result) == ["record", "job"]
    record, job = result["items"]
    assert (job["start"], job["end"], job["contradictory"]) == ("2019-10-01", "2021-03-15", False)
    assert [(d["kind"], d["property"], d["graph_uri"]) for d in job["dates"]] == [
        ("start", str(ABI.hasFirstInstant), G1),
        ("end", str(ABI.hasLastInstant), G1),
    ]
    assert (record["start"], record["end"], record["status"]) == ("2022-01-01", None, None)
    assert record["class_uri"] == "urn:Employment"
    assert result["properties"][str(ABI.hire_date)] == "hire_date"
    assert result["next_offset"] is None


def test_a_recording_date_never_places_an_individual(store: Store) -> None:
    alice = store.individual("alice", "Person")
    store.add(alice, DCT.created, Literal("2026-01-01T00:00:00", datatype=XSD.dateTime))
    assert read(store)["items"] == []
    assert names(read(store, undated=True)) == ["alice"]
    assert read(store, undated=True)["items"][0]["status"] is None
    assert read(store, undated=True)["items"][0]["recorded"] is None


def test_the_undated_say_when_they_were_first_recorded_if_asked(store: Store) -> None:
    alice = store.individual("alice", "Person")
    for prop, value in (
        (DCT.modified, "2026-03-01T00:00:00"),
        (DCT.created, "2026-01-01T00:00:00"),
        (DCT.title, "2020-01-01"),
    ):
        store.add(alice, prop, Literal(value))
    store.add(alice, DCT.created, Literal("2025-01-01"), graph=G2)
    store.individual("bob", "Person")
    job = store.process("job", "2020-01-01")
    store.add(job, DCT.created, Literal("2026-01-01"))
    result = read(store, undated=True, recorded=True, since="2020-01-01", until="2020-12-31")
    # What was recorded is no date of theirs: the period says nothing of them.
    assert [
        (item["label"], item["status"], item["dates"], item["recorded"]) for item in result["items"]
    ] == [
        (
            "alice",
            None,
            [],
            {
                "value": "2026-01-01T00:00:00",
                "kind": "recorded",
                "property": str(DCT.created),
                "graph_uri": G1,
            },
        ),
        ("bob", None, [], None),
    ]
    assert result["properties"] == {str(DCT.created): "created"}
    # The dated ones have better.
    assert read(store, recorded=True)["items"][0]["recorded"] is None


def test_the_dates_of_the_regions_alone(store: Store) -> None:
    job = store.process("job", "2020-01-01")
    store.add(job, ABI.review_date, Literal("2020-06-01", datatype=XSD.date))
    store.individual("record", "Employment", hire_date="2022-01-01")
    store.individual("bob", "Person")
    result = read(store, own_dates=False)
    assert names(result) == ["job"]
    assert [d["property"] for d in result["items"][0]["dates"]] == [str(ABI.hasFirstInstant)]
    assert names(read(store)) == ["record", "job"]
    # A date left out is not a missing one.
    assert names(read(store, own_dates=False, undated=True)) == ["bob"]
    assert names(read(store, own_dates=False, graphs=[G2])) == []
    # The individuals picked by hand (the network's neighbours) follow the same rule.
    picked: dict[str, Any] = {"instance_uris": ["job", "record"], "until": "2020-03-01"}
    assert statuses(read(store, **picked)) == {"job": "in", "record": "out"}
    assert statuses(read(store, own_dates=False, **picked)) == {"job": "in", "record": None}


def test_an_instant_is_dated_by_its_iso_label_when_it_has_no_date(store: Store) -> None:
    """As Nexus writes its own processes: the instant's label is its timestamp."""
    made = store.individual("made", "GraphCreation")
    store.add(made, NEXUS.createdAt, EX.now)
    store.add(EX.now, RDF.type, ABI.TemporalInstant)
    store.add(EX.now, RDFS.label, Literal("2026-07-07T14:00:00+00:00"))
    item = read(store)["items"][0]
    assert item["dates"] == [
        {
            "value": "2026-07-07T14:00:00+00:00",
            "kind": "event",
            "property": str(NEXUS.createdAt),
            "graph_uri": G1,
        }
    ]
    # Its date, when it has one, wins over its label; a label that is no ISO date is none.
    store.add(EX.now, ABI.instant_date, Literal("2026-07-08", datatype=XSD.date))
    assert [d["value"] for d in read(store)["items"][0]["dates"]] == ["2026-07-08"]
    other = store.individual("other", "GraphCreation")
    store.add(other, NEXUS.createdAt, EX.then)
    store.add(EX.then, RDFS.label, Literal("07/07/2026"))
    assert names(read(store)) == ["made"]
    assert names(read(store, undated=True)) == ["other"]


def test_a_region_may_hold_its_bounds_itself(store: Store) -> None:
    count = store.individual("count", "Counting")
    store.add(count, ABI.occupiesTemporalRegion, EX.bucket)
    store.add(EX.bucket, RDF.type, ABI.TemporalRegion)
    for name, value in (("bucket_start", "T14:00:00+00:00"), ("bucket_end", "T15:00:00+00:00")):
        store.add(
            EX.bucket,
            URIRef(f"http://ontology.naas.ai/x/{name}"),
            Literal(f"2026-07-07{value}", datatype=XSD.dateTime),
        )
    result = read(store)
    # The region places its process in time, and is no individual of its own.
    assert names(result) == ["count"]
    assert result["items"][0]["start"] == "2026-07-07T14:00:00+00:00"
    assert result["items"][0]["end"] == "2026-07-07T15:00:00+00:00"


def test_a_period_keeps_what_it_does_not_rule_out(store: Store) -> None:
    store.process("before", "2018-01-01", "2018-12-31")
    store.process("during", "2019-01-01", "2020-06-30")
    store.process("open", "2019-01-01")
    store.process("after", "2022-01-01")
    store.process("undated")
    store.process("reversed", "2030-01-01", "2010-01-01")
    store.individual("letter", "Letter", recommendation_date="2020-07-14")
    store.individual("old letter".replace(" ", "-"), "Letter", recommendation_date="2010-07-14")
    result = read(store, since="2020-01-01", until="2020-12-31")
    assert statuses(result) == {
        "reversed": "maybe",
        "letter": "in",
        "during": "in",
        "open": "maybe",
    }
    assert result["items"][0]["contradictory"] is True
    # What a period does not know of is asked apart: never taken as in, nor as out.
    assert names(read(store, undated=True, class_uris=["Working"])) == ["undated"]


def test_a_day_of_margin_is_not_shown(store: Store) -> None:
    store.individual("eve", "Letter", recommendation_date="2019-12-31")
    assert read(store, since="2020-01-01")["items"] == []


def test_a_time_zone_is_read(store: Store) -> None:
    letter = store.individual("letter", "Letter")
    late = Literal("2019-12-31T22:00:00-05:00", datatype=XSD.dateTime)
    store.add(letter, ABI.recommendation_date, late)
    assert statuses(read(store, since="2020-01-01")) == {"letter": "in"}


def test_picked_individuals_all_answer(store: Store) -> None:
    """What the temporal network asks of the neighbours it draws."""
    store.process("job", "2018-01-01", "2018-12-31")
    store.individual("alice", "Person")
    result = read(store, instance_uris=["job", "alice"], since="2020-01-01", until="2020-01-01")
    assert statuses(result) == {"job": "out", "alice": None}


def test_pages_and_classes(store: Store) -> None:
    for year in range(2010, 2015):
        store.process(f"job-{year}", f"{year}-01-01")
    store.individual("letter", "Letter", recommendation_date="2020-07-14")
    first = read(store, class_uris=["Working"], limit=2)
    assert names(first) == ["job-2014", "job-2013"]
    assert first["next_offset"] == 2
    last = read(store, class_uris=["Working"], limit=2, offset=4)
    assert (names(last), last["next_offset"]) == (["job-2010"], None)


def test_an_individual_of_two_graphs_is_one_and_dated_by_either(store: Store) -> None:
    store.individual("record", "Employment", hire_date="2020-01-01")
    store.individual("record", "Employment", graph=G2, termination_date="2021-01-01")
    store.individual("bob", "Person")
    store.individual("bob", "Person", graph=G2, date_of_birth="1980-01-01")
    result = read(store, graphs=[G1, G2])
    assert names(result) == ["record", "bob"]
    record = result["items"][0]
    assert [(d["value"], d["graph_uri"]) for d in record["dates"]] == [
        ("2020-01-01", G1),
        ("2021-01-01", G2),
    ]
    assert read(store, graphs=[G1, G2], undated=True)["items"] == []
    # Without the second graph, its dates are not known and not hinted at.
    assert names(read(store, undated=True)) == ["bob"]


def test_many_dates_keep_the_first_and_the_last(store: Store, monkeypatch) -> None:
    monkeypatch.setattr(timeline_module, "MAX_DATES", 3)
    log = store.individual("log", "Log")
    for day in range(1, 8):
        store.add(log, ABI.recommendation_date, Literal(f"2020-01-0{day}", datatype=XSD.date))
    item = read(store)["items"][0]
    assert [d["value"][-1] for d in item["dates"]] == ["1", "2", "7"]
    assert item["date_count"] == 7


@pytest.mark.parametrize(
    "options",
    [
        {"since": "2021-01-01", "until": "2020-01-01"},
        {"limit": 0},
        {"limit": 1000},
        {"offset": -1},
        {"instance_uris": [str(i) for i in range(501)]},
        {"class_uris": ["bad> <iri"]},
    ],
)
def test_bad_requests_are_refused(store: Store, options: dict[str, Any]) -> None:
    with pytest.raises((GraphQuerySpecError, ValueError)):
        read(store, **options)


def test_no_graph_reads_nothing(store: Store) -> None:
    result = timeline(store, [], TimelineSearch(), SCHEMA)
    assert result == {"items": [], "next_offset": None, "properties": {}}


# ── The inventory ────────────────────────────────────────────────────────────


def test_the_inventory_counts_each_kind_apart(store: Store) -> None:
    store.process("job", "2019-10-01", "2021-03-15")
    store.process("open", "2020-10-01")
    store.process("undated")
    record = store.individual("record", "Employment", hire_date="2022-01-01")
    store.add(record, DCT.created, Literal("2026-01-01T00:00:00", datatype=XSD.dateTime))
    alice = store.individual("alice", "Person")
    store.add(alice, DCT.created, Literal("2026-01-02T00:00:00", datatype=XSD.dateTime))
    found = temporal_inventory(store, G1, SCHEMA)
    counts = {
        (item["property"].rsplit("/")[-1], item["class"], item["kind"]): (
            item["count"],
            item["first"][:10],
            item["last"][:10],
        )
        for item in found["properties"]
    }
    assert counts == {
        ("hasFirstInstant", "urn:Working", "start"): (2, "2019-10-01", "2020-10-01"),
        ("hasLastInstant", "urn:Working", "end"): (1, "2021-03-15", "2021-03-15"),
        ("hire_date", "urn:Employment", "start"): (1, "2022-01-01", "2022-01-01"),
        ("created", "urn:Employment", "recorded"): (1, "2026-01-01", "2026-01-01"),
        ("created", "urn:Person", "recorded"): (1, "2026-01-02", "2026-01-02"),
    }
    regions = {item["property"].rsplit("/")[-1] for item in found["properties"] if item["region"]}
    assert regions == {"hasFirstInstant", "hasLastInstant"}
    # Placed in time by any date but a recording one: neither ``undated`` nor Alice.
    assert found["dated"] == {"urn:Working": 2, "urn:Employment": 1}
    assert found["by_region"] == {"urn:Working": 2}
    # The ways that date something, which the pages read: no region is dated by itself.
    assert [item["way"] for item in found["ways"]] == [
        ["", "", str(ABI.hire_date)],
        [str(ABI.occupiesTemporalRegion), str(ABI.hasFirstInstant), str(ABI.instant_date)],
        [str(ABI.occupiesTemporalRegion), str(ABI.hasLastInstant), str(ABI.instant_date)],
    ]


def test_a_page_reads_the_dates_an_inventory_already_found(store: Store) -> None:
    store.process("job", "2019-10-01")
    store.individual("record", "Employment", hire_date="2022-01-01")
    store.individual("letter", "Letter", graph=G2, recommendation_date="2020-07-14")
    known = [known_dates(G1, temporal_inventory(store, G1, SCHEMA))]
    looked = []
    query = store.query
    store.query = lambda text: (looked.append(text), query(text))[1]  # type: ignore[method-assign]
    found = read(store, known=known)
    assert not [text for text in looked if "NOT IN" in text and "?p" in text]
    store.query = query  # type: ignore[method-assign]
    assert found == read(store)
    # A graph without an inventory is looked into: its dates are not left out.
    assert names(read(store, graphs=[G1, G2], known=known)) == ["record", "letter", "job"]


def test_a_declared_sub_property_dates_as_its_parent(store: Store) -> None:
    store.add(EX.ranDuring, RDFS.subPropertyOf, ABI.occupiesTemporalRegion, graph=SCHEMA)
    run = store.individual("run", "Run")
    store.add(run, EX.ranDuring, EX.slot)
    store.add(EX.slot, ABI.hasFirstInstant, EX.t0)
    store.add(EX.t0, ABI.instant_date, Literal("2020-01-01", datatype=XSD.date))
    assert "urn:ranDuring" in temporal_links(store, [G1], SCHEMA)["occupies"]
    assert names(read(store)) == ["run"]


def test_a_schema_graph_the_caller_does_not_read_adds_no_property(store: Store) -> None:
    store.process("job", "2019-10-01")

    class Private(Store):
        def query(self, query: str) -> Any:
            if f"<{SCHEMA}>" in query and "VALUES ?g" not in query:
                raise PermissionDeniedError("no")
            return store.query(query)

    assert names(read(Private())) == ["job"]


def test_the_overview_carries_the_inventory(store: Store) -> None:
    store.process("job", "2019-10-01")
    store.process("job-2", "2018-10-01", graph=G2)
    packs = [
        GraphPackData(
            role_label="data",
            graphs=[GraphInfoData(id=u, uri=u, label=u, role_label="data") for u in (G1, G2)],
        )
    ]
    found = overview(store, packs, [G1, G2], SCHEMA)["temporal"]
    assert found["dated"] == found["by_region"] == {"urn:Working": 2}
    assert found["properties"] == [
        {
            "property": str(ABI.hasFirstInstant),
            "label": "hasFirstInstant",
            "class": "urn:Working",
            "kind": "start",
            "region": True,
            "count": 2,
            "first": "2018-10-01",
            "last": "2019-10-01",
        }
    ]

    def older(_: Any, uri: str) -> dict[str, Any]:
        """A snapshot of G1 taken before the inventory existed."""
        snap = graph_snapshot(store, uri)
        return snap if uri == G2 else {k: v for k, v in snap.items() if k != "temporal"}

    partly = overview(store, packs, [G1, G2], SCHEMA, snapshot=older)["temporal"]
    assert partly["dated"] == {"urn:Working": 1}
    assert overview(store, packs, [G1], SCHEMA, snapshot=older)["temporal"] is None
    assert merge_inventories([]) is None


def test_a_failed_inventory_leaves_the_figures(store: Store, monkeypatch) -> None:
    store.process("job", "2019-10-01")

    def broken(*_: Any) -> Any:
        raise ValueError("unreadable node")

    monkeypatch.setattr(timeline_module, "temporal_inventory", broken)
    snap = graph_snapshot(store, G1)
    assert snap["temporal"] is None
    assert snap["composition_unavailable"] == ["temporal"]
    assert snap["unavailable"] == []
    assert snap["instances"]


def test_a_read_over_too_many_ways_is_refused_before_it_is_parsed(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.process("job", "2020-01-01", "2021-01-01")
    monkeypatch.setattr(timeline_module, "MAX_WAYS", 1)
    with pytest.raises(GraphQuerySpecError, match="fewer graphs"):
        read(store)
