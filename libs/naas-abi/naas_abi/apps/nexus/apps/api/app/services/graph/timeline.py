"""The dates the graphs carry, and the individuals they place in time (#2028).

Four kinds of dates, never mixed: ``start`` and ``end`` bound an interval (a process, or how
long a role or a certification is valid), ``event`` dates something that happened, and
``recorded`` says when a triple or a record was made, imported or changed. A recording date
is counted in the inventory and never places an individual in time; a page of undated ones
gives it apart, on demand (``TimelineSearch.recorded``).

An individual is dated in two ways: by a literal of its own (``abi:hire_date``), or by the
temporal region it occupies (``abi:occupiesTemporalRegion``), itself dated or bounded by its
first and last instants. An instant's date is its ``abi:instant_date``, else its label when
it is an ISO date, as Nexus writes its own.

A missing date is said, not guessed: against a period, an individual is ``in`` when its dates
prove it, ``maybe`` when they leave it open (an end not stated, a year for a date, an end
before its start), ``out`` when they rule it out, and without a status when it has none.
"""

from __future__ import annotations

import calendar
import logging
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple

from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
    _DEFINITION_PREDICATES,
    _EXAMPLE_PREDICATES,
    _LABEL,
    _NAME,
    _NOT_THERE,
    _SCHEMA_TYPE_URIS,
    NAMED,
    SCHEMA_TYPES,
    QueryStore,
    _defining_graphs,
    _instance_class_filter,
    _last,
    instances,
    local_name,
    rows,
    term_labels,
    values,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import GraphQuerySpecError
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri

logger = logging.getLogger(__name__)

EVENT, START, END, RECORDED = "event", "start", "end", "recorded"
IN, MAYBE, OUT = "in", "maybe", "out"

MAX_ITEMS = 200
MAX_PICKED = 500
# (property, class) pairs an inventory keeps, the most used first.
INVENTORY_LIMIT = 500
# Dates of one individual in an answer: past it the earliest and the latest are kept.
MAX_DATES = 20
# (graph, individual) pairs one query lists.
MAX_PAIRS = 2000
# Ways to a date one query reads: Nexus parses each query first, in a time that follows its length.
MAX_WAYS = 200

_ABI = "http://ontology.naas.ai/abi/"
_NEXUS = "http://ontology.naas.ai/nexus/"
_X = "http://ontology.naas.ai/x/"
_BFO = "http://purl.obolibrary.org/obo/"
_CCO = "https://www.commoncoreontologies.org/"
_DCT = "http://purl.org/dc/terms/"
_DC = "http://purl.org/dc/elements/1.1/"

# The properties that lead to a temporal region, and to its first and last instants, with
# the sub-properties this repository's ontologies declare: an organization's admin does not
# read the schema graph that says so (#2235). Others are found in it (``temporal_links``).
OCCUPIES, FIRST, LAST = "occupies", "first", "last"
TEMPORAL_LINKS: dict[str, tuple[str, ...]] = {
    OCCUPIES: (
        f"{_ABI}occupiesTemporalRegion",
        f"{_BFO}BFO_0000199",
        f"{_NEXUS}createdAt",
        f"{_NEXUS}viewedAt",
        f"{_NEXUS}hasSessionInterval",
        f"{_X}hasSearchInterval",
        f"{_X}executedAt",
        f"{_X}hasCountInterval",
        f"{_X}tweetedAt",
    ),
    FIRST: (
        f"{_ABI}hasFirstInstant",
        f"{_BFO}BFO_0000222",
        f"{_NEXUS}startedAt",
        f"{_X}searchStartedAt",
    ),
    LAST: (
        f"{_ABI}hasLastInstant",
        f"{_BFO}BFO_0000224",
        f"{_NEXUS}endedAt",
        f"{_X}searchEndedAt",
    ),
}
# The date of an instant: a property of the instant, not of what happened then.
_INSTANT_DATES = (f"{_ABI}instant_date", f"{_CCO}ont00001767")

# What a property's name alone would say wrong, or not at all.
_KNOWN_KINDS = {
    # The certification is valid from its issue date to its expiry date.
    f"{_ABI}issue_date": START,
    # When the logged event occurred (EventOntology), not when its record was written.
    f"{_ABI}createdAt": EVENT,
    f"{_X}tweet_created_at": EVENT,
    f"{_DC}date": RECORDED,
    f"{_DCT}date": RECORDED,
}
_RECORDED_WORDS = frozenset(
    "created modified updated changed extracted imported ingested retrieved fetched scraped "
    "accessed synced loaded indexed generated recorded asserted".split()
)
_END_WORDS = frozenset(
    "end ended ends until to through termination terminated completion completed expiry "
    "expires expired expiration".split()
)
_START_WORDS = frozenset(
    "start started starts begin began from since hire hired enrollment".split()
)
_LABEL_PROPERTY = "http://www.w3.org/2000/01/rdf-schema#label"
# Text that may look like a date and dates nothing.
_TEXT_PROPERTIES = (
    _LABEL_PROPERTY,
    *_DEFINITION_PREDICATES,
    *_EXAMPLE_PREDICATES,
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "http://www.w3.org/2004/02/skos/core#altLabel",
    f"{_DC}title",
    f"{_DCT}title",
    f"{_DC}identifier",
    f"{_DCT}identifier",
)

_DAY = "[0-9]{4}-[0-9]{2}-[0-9]{2}"
# A whole ISO date or date and time, or a year or a month typed as one.
_IS_DATE = f"""(isLiteral(?raw) && (REGEX(STR(?raw), "^{_DAY}([T ][0-9:.]+)?(Z|[+-][0-9:]+)?$")
      || (DATATYPE(?raw) IN (xsd:gYear, xsd:gYearMonth) && REGEX(STR(?raw), "^[0-9]{{4}}"))))"""
_PARTS = re.compile(
    r"^(\d{4})(?:-(\d{2})(?:-(\d{2})([T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?)?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?$"
)
_XSD = "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\n"


def date_kind(property_uri: str) -> str:
    """What a date property says: its known meaning, else what its name reads."""
    known = _KNOWN_KINDS.get(property_uri)
    if known:
        return known
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", local_name(property_uri)).lower()
    words = set(re.split(r"[^a-z]+", name))
    for kind, names in ((RECORDED, _RECORDED_WORDS), (END, _END_WORDS), (START, _START_WORDS)):
        if words & names:
            return kind
    return EVENT


class Span(NamedTuple):
    """The first and the last moment a written date may mean: a day is all of that day."""

    low: datetime
    high: datetime


def date_span(value: str) -> Span | None:
    """``None`` for what is no date (a 13th month). A time without a zone is read in UTC."""
    found = _PARTS.match(value.strip())
    if not found:
        return None
    year, month, day, clock = found.groups()
    try:
        if clock:
            moment = datetime.fromisoformat(value.strip())
            moment = moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)
            return Span(moment, moment)
        first = date(int(year), int(month or 1), int(day or 1))
        last_month = int(month or 12)
        last = date(
            int(year), last_month, int(day or calendar.monthrange(int(year), last_month)[1])
        )
        return Span(*day_bounds(first, last))
    except (ValueError, OverflowError):
        return None


def day_bounds(first: date, last: date) -> tuple[datetime, datetime]:
    return (
        datetime(first.year, first.month, first.day, tzinfo=UTC),
        datetime(last.year, last.month, last.day, 23, 59, 59, 999999, tzinfo=UTC),
    )


class PlacedDate(NamedTuple):
    value: str
    kind: str
    property: str
    graph_uri: str


class Way(NamedTuple):
    """How a date reaches an individual in one graph: by a literal of its own (``date``
    alone), by a date of the region it occupies, or by an instant that bounds it."""

    occupies: str
    bound: str
    date: str

    @property
    def of_instant(self) -> bool:
        return self.date in _INSTANT_DATES or self.date == _LABEL_PROPERTY

    @property
    def property(self) -> str:
        """The property a person reads the date by: the link when an instant holds it."""
        return self.bound or (self.occupies if self.of_instant else self.date)

    def kind(self, last: Iterable[str]) -> str:
        """``last``: the links to a last instant."""
        if self.bound:
            return END if self.bound in last else START
        return EVENT if self.of_instant else date_kind(self.date)


@dataclass(frozen=True)
class GraphDates:
    """The ways the individuals of one graph are dated, with the kind of each."""

    graph: str
    ways: tuple[tuple[Way, str], ...]

    @property
    def links(self) -> set[str]:
        """The links to the regions and instants that date the graph."""
        return {link for way, _ in self.ways for link in way[:2]} - {""}

    @property
    def by_region(self) -> GraphDates:
        """The ways through a temporal region alone, without the individuals' own dates."""
        return replace(self, ways=tuple((way, kind) for way, kind in self.ways if way.occupies))


# ── The properties and the inventory ─────────────────────────────────────────


def temporal_links(store: QueryStore, graphs: list[str], schema_uri: str) -> dict[str, list[str]]:
    """The links to temporal regions and instants: those known here, and the
    sub-properties and equivalents the ontologies declare. Best effort: a schema graph the
    caller does not read adds none."""
    found = {role: set(uris) for role, uris in TEMPORAL_LINKS.items()}
    step = "(rdfs:subPropertyOf|owl:equivalentProperty|^owl:equivalentProperty)"
    for graph in _defining_graphs(graphs, schema_uri):
        for role, uris in TEMPORAL_LINKS.items():
            try:
                declared = rows(
                    store,
                    f"""SELECT DISTINCT ?p WHERE {{
                        VALUES ?base {{ {" ".join(map(sparql_iri, uris))} }}
                        GRAPH {sparql_iri(graph)} {{ ?p {step}+ ?base . FILTER(isIRI(?p)) }}
                    }}""",
                )
            except _NOT_THERE:
                break
            except Exception as exc:  # noqa: BLE001 - the known ones still date the graphs
                logger.warning("The temporal properties of %s were not read: %r", graph, exc)
                break
            found[role] |= {str(row["p"]) for row in declared}
    return {role: sorted(uris) for role, uris in found.items()}


def _candidates(
    store: QueryStore, graphs: list[str], schema_uri: str
) -> tuple[dict[str, list[tuple[Way, str]]], dict[str, set[str]]]:
    """Every way the properties of each graph may date an individual, and the date
    properties of each. Each graph is scanned once for its literals."""
    skipped = ", ".join(map(sparql_iri, _TEXT_PROPERTIES))
    literals: dict[str, set[str]] = {graph: set() for graph in graphs}
    for row in rows(
        store,
        f"""{_XSD}SELECT DISTINCT ?g ?p WHERE {{ {values(graphs)} GRAPH ?g {{
            ?s ?p ?raw . FILTER({_IS_DATE} && ?p NOT IN ({skipped})) }} }}""",
    ):
        literals[str(row["g"])].add(str(row["p"]))
    links = temporal_links(store, graphs, schema_uri)
    wanted = " ".join(sparql_iri(uri) for uris in links.values() for uri in uris)
    used: dict[str, set[str]] = {graph: set() for graph in graphs}
    for row in rows(
        store,
        f"""SELECT ?g ?p WHERE {{ {values(graphs)} VALUES ?p {{ {wanted} }}
            FILTER EXISTS {{ GRAPH ?g {{ ?s ?p ?o }} }} }}""",
    ):
        used[str(row["g"])].add(str(row["p"]))
    found: dict[str, list[tuple[Way, str]]] = {}
    for graph in graphs:
        of = {role: [uri for uri in uris if uri in used[graph]] for role, uris in links.items()}
        own = sorted(literals[graph] - {*_INSTANT_DATES})
        instants = [uri for uri in _INSTANT_DATES if uri in literals[graph]] + [_LABEL_PROPERTY]
        ways = [Way("", "", date) for date in own]
        for occupies in of[OCCUPIES]:
            ways += [Way(occupies, "", date) for date in (*own, *instants)]
            ways += [
                Way(occupies, bound, date) for bound in (*of[FIRST], *of[LAST]) for date in instants
            ]
        kinds = [(way, way.kind(links[LAST])) for way in ways]
        found[graph] = [(way, kind) for way, kind in kinds if kind != RECORDED]
    return found, literals


def graph_dates(store: QueryStore, graphs: list[str], schema_uri: str) -> list[GraphDates]:
    """How each of ``graphs`` dates its individuals, read from the graphs: what their
    inventories say when they have one (``known_dates``)."""
    if not graphs:
        return []
    ways, _ = _candidates(store, graphs, schema_uri)
    return [GraphDates(graph, tuple(ways[graph])) for graph in graphs]


def known_dates(graph_uri: str, inventory: Mapping[str, Any]) -> GraphDates:
    """How a graph dates its individuals, from its inventory."""
    return GraphDates(
        graph_uri,
        tuple((Way(*item["way"]), item["kind"]) for item in inventory["ways"]),
    )


def _any(uris: Iterable[str]) -> str:
    return "|".join(sparql_iri(uri) for uri in uris)


def _among(variable: str, uris: Iterable[str]) -> str:
    return f"FILTER({variable} IN ({', '.join(map(sparql_iri, sorted({*uris})))}))"


def _apart(links: Iterable[str]) -> str:
    """A region or an instant dates the individual that occupies it, and is not one."""
    path = _any(sorted({*links}))
    return f"FILTER NOT EXISTS {{ ?whole ({path}) ?s }}" if path else ""


# An instant's label dates it when nothing else does.
_UNDATED_INSTANT = f"NOT EXISTS {{ ?i ({_any(_INSTANT_DATES)}) ?dated }}"
# What a branch leaves to say of ``?s`` and ``?raw``: once for all of them, since each is
# checked by a lookup, and a query is parsed before it runs.
_KEPT = f"""FILTER(isIRI(?s) && {_IS_DATE})
      FILTER NOT EXISTS {{ GRAPH ?g {{ {SCHEMA_TYPES} ?s a ?schemaType }} }}"""


def _branch(dates: GraphDates, way: Way, kind: str, inside: str) -> str:
    """``?s`` to ``?raw`` (its date as written, or a text: see ``_KEPT``) by one way in one
    graph, with its ``?kind`` and its ``?g``.

    The graph and the properties are written out: with a ``GRAPH ?g``, or a join on ``?s``
    around the ``UNION``, Oxigraph compares every process with every instant (10 s instead
    of 0.05 s for 8,000 of them)."""
    if not way.occupies:
        chain = f"?s {sparql_iri(way.date)} ?raw . {_apart(dates.links)}"
    else:
        node = "?i" if way.of_instant else "?r"
        chain = f"?s {sparql_iri(way.occupies)} {'?r' if way.bound else node} . "
        if way.bound:
            chain += f"?r {sparql_iri(way.bound)} ?i . "
        chain += f"{node} {sparql_iri(way.date)} ?raw . "
        if way.date == _LABEL_PROPERTY:
            chain += f"FILTER({_UNDATED_INSTANT})"
    return f"""{{ GRAPH {sparql_iri(dates.graph)} {{ {chain} {inside} }}
        BIND({sparql_iri(dates.graph)} AS ?g) BIND("{kind}" AS ?kind) }}"""


def _every_date(dated: Iterable[GraphDates], inside: str = "") -> str:
    """Every dated ``?s`` of the graphs, once per date, or nothing. ``inside`` narrows or
    joins ``?s`` in its graph."""
    branches = [_branch(dates, way, kind, inside) for dates in dated for way, kind in dates.ways]
    if len(branches) > MAX_WAYS:
        raise GraphQuerySpecError("Too many graphs or date properties at once: select fewer graphs")
    return f"{{ {' UNION '.join(branches)} }} {_KEPT}" if branches else ""


def _lookups(dates: GraphDates) -> list[str]:
    """The dates of a ``?s`` already known: ``?raw``, by ``?p`` (``Way.property``). It reads
    the triples of that individual alone, so the ways of one shape are one pattern."""
    shapes: dict[tuple[bool, bool, bool], list[Way]] = {}
    for way, _ in dates.ways:
        shapes.setdefault((bool(way.occupies), bool(way.bound), way.of_instant), []).append(way)
    found = []
    for (occupies, bound, of_instant), ways in shapes.items():
        if not occupies:
            chain = f"?s ?p ?raw . {_among('?p', (way.date for way in ways))} {_apart(dates.links)}"
        elif not of_instant:
            chain = f"""?s ?o ?r . {_among("?o", (way.occupies for way in ways))}
                ?r ?p ?raw . {_among("?p", (way.date for way in ways))}"""
        else:
            chain = (
                f"""?s ?o ?r . {_among("?o", (way.occupies for way in ways))}
                ?r ?p ?i . {_among("?p", (way.bound for way in ways))}"""
                if bound
                else f"?s ?p ?i . {_among('?p', (way.occupies for way in ways))}"
            )
            chain += f""" ?i ?d ?raw . {_among("?d", (way.date for way in ways))}
                FILTER(?d != rdfs:label || {_UNDATED_INSTANT})"""
        found.append(f"{chain} FILTER({_IS_DATE})")
    return found


def temporal_inventory(store: QueryStore, graph_uri: str, schema_uri: str) -> dict[str, Any]:
    """What dates one graph carries, for its snapshot: per property and class, how many
    individuals it dates and its first and last dates; per class, how many are placed in
    time by any date but a recording one, and by the region they occupy alone; and the ways
    that do date something, which the pages then read. It scans the graph: the read model
    computes it in the background, a page never does."""
    candidates, literals = _candidates(store, [graph_uri], schema_uri)
    aggregate = "(COUNT(DISTINCT ?s) AS ?n) (MIN(STR(?raw)) AS ?first) (MAX(STR(?raw)) AS ?last)"
    found: dict[_EntryKey, dict[str, Any]] = {}

    def add(prop: str, kind: str, region: bool, query: str) -> bool:
        """Count what ``query`` dates per class, through a ``region`` or by a date of its own;
        whether it dates anything."""
        some = False
        for row in rows(store, query):
            cls = row.get("cls")
            if cls is None or str(cls) in _SCHEMA_TYPE_URIS:
                continue
            some = True
            if str(cls) == NAMED:
                continue
            item = {
                "property": prop,
                "kind": kind,
                "region": region,
                "class": str(cls),
                "count": int(row["n"]),
                "first": str(row["first"]),
                "last": str(row["last"]),
            }
            _add_entry(found, item)
        return some

    ways = []
    possible = GraphDates(graph_uri, tuple(candidates[graph_uri]))
    for way, kind in candidates[graph_uri]:
        branch = _branch(possible, way, kind, "?s a ?cls .")
        query = f"{_XSD}SELECT ?cls {aggregate} WHERE {{ {branch} {_KEPT} }} GROUP BY ?cls"
        if add(way.property, kind, bool(way.occupies), query):
            ways.append((way, kind))
    for prop in sorted(literals[graph_uri]):
        if date_kind(prop) == RECORDED:
            add(
                prop,
                RECORDED,
                False,
                f"""{_XSD}SELECT ?cls {aggregate} WHERE {{ GRAPH {sparql_iri(graph_uri)} {{
                    ?s {sparql_iri(prop)} ?raw . FILTER(isIRI(?s) && {_IS_DATE}) ?s a ?cls
                }} }} GROUP BY ?cls""",
            )

    def placed(dates: GraphDates) -> dict[str, int]:
        """Per class, how many individuals ``dates`` place in time."""
        every_date = _every_date([dates], "?s a ?cls .")
        if not every_date:
            return {}
        query = (
            f"{_XSD}SELECT ?cls (COUNT(DISTINCT ?s) AS ?n) WHERE {{ {every_date} }} GROUP BY ?cls"
        )
        return {
            str(row["cls"]): int(row["n"])
            for row in rows(store, query)
            if row.get("cls") is not None and str(row["cls"]) != NAMED
        }

    found_ways = GraphDates(graph_uri, tuple(ways))
    dated = placed(found_ways)
    by_region = found_ways.by_region
    return {
        "ways": [{"way": list(way), "kind": kind} for way, kind in ways],
        "properties": _ranked(found),
        "dated": dated,
        "by_region": dated if by_region == found_ways else placed(by_region),
    }


_EntryKey = tuple[str, str, bool, str]


def _add_entry(found: dict[_EntryKey, dict[str, Any]], item: dict[str, Any]) -> None:
    """Sum the dates of one property and one class: read another way, or in another graph."""
    key = item["property"], item["kind"], item["region"], item["class"]
    entry = found.get(key)
    if entry is None:
        found[key] = {**item}
        return
    entry["count"] += item["count"]
    entry["first"] = min(entry["first"], item["first"])
    entry["last"] = max(entry["last"], item["last"])


def _ranked(found: Mapping[Any, dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        found.values(),
        key=lambda item: (-item["count"], item["property"], item["class"], item["region"]),
    )[:INVENTORY_LIMIT]


def merge_inventories(snapshots: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The selection's inventory from its graphs' snapshots, ``None`` when none has one (each
    was computed before it existed)."""
    known = [snap for snap in snapshots if snap.get("temporal") is not None]
    if not known:
        return None
    merged: dict[_EntryKey, dict[str, Any]] = {}
    counts: dict[str, Counter[str]] = {"dated": Counter(), "by_region": Counter()}
    for snap in known:
        for item in snap["temporal"]["properties"]:
            _add_entry(merged, {**item, "label": local_name(item["property"])})
        for part, total in counts.items():
            total.update(snap["temporal"][part])
    return {"properties": _ranked(merged), **counts}


# ── Against a period ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Placement:
    status: str | None
    start: str | None
    end: str | None
    contradictory: bool


def place(
    dates: Iterable[PlacedDate], since: date | None = None, until: date | None = None
) -> Placement:
    """Where an individual's dates put it against the days ``since`` to ``until`` (both
    included; ``None`` leaves that side open). Its interval runs from its earliest start to
    its latest end. No status without a period, or without a date that can be read."""
    spans = [(item, span) for item in dates if (span := date_span(item.value))]
    starts = [pair for pair in spans if pair[0].kind == START]
    ends = [pair for pair in spans if pair[0].kind == END]
    start = min(starts, key=lambda pair: pair[1]) if starts else None
    end = max(ends, key=lambda pair: (pair[1].high, pair[1].low)) if ends else None
    contradictory = bool(start and end and start[1].low > end[1].high)

    def placed(status: str | None) -> Placement:
        return Placement(
            status, start[0].value if start else None, end[0].value if end else None, contradictory
        )

    if not spans or (since is None and until is None):
        return placed(None)
    low, high = day_bounds(since or date.min, until or date.max)
    found = {
        IN if span.low >= low and span.high <= high else MAYBE
        for item, span in spans
        if item.kind == EVENT and span.low <= high and span.high >= low
    }
    if contradictory:
        found.add(MAYBE)
    elif known := start or end:
        # It was under way at its start, and still at its end, whatever is not stated.
        latest_start = (start or known)[1].high
        earliest_end = (end or known)[1].low
        if latest_start <= high and earliest_end >= low:
            found.add(IN)
        elif (not start or start[1].low <= high) and (not end or end[1].high >= low):
            found.add(MAYBE)
    return placed(IN if IN in found else MAYBE if found else OUT)


# ── One page of the timeline ─────────────────────────────────────────────────


@dataclass(frozen=True)
class TimelineSearch:
    class_uris: tuple[str, ...] = ()
    since: date | None = None
    until: date | None = None
    # With the dates the individuals hold themselves (``abi:hire_date``), whose kind is read from
    # a name; without, those of the region they occupy alone. ``undated`` looks at all of them
    # either way: an individual with a date of its own is not one of those without.
    own_dates: bool = True
    # The individuals without a date instead of those with one.
    undated: bool = False
    # With them, when each was recorded: a last resort, that places none of them.
    recorded: bool = False
    # These individuals, all of them, with what the period says of each.
    instance_uris: tuple[str, ...] = ()
    offset: int = 0
    limit: int = 50


def _check(search: TimelineSearch) -> None:
    if search.since and search.until and search.since > search.until:
        raise GraphQuerySpecError("The period ends before it starts")
    if search.offset < 0 or not 1 <= search.limit <= MAX_ITEMS:
        raise GraphQuerySpecError(f"limit must be between 1 and {MAX_ITEMS}")
    if len(search.instance_uris) > MAX_PICKED:
        raise GraphQuerySpecError(f"At most {MAX_PICKED} individuals at once")
    for iri in (*search.class_uris, *search.instance_uris):
        sparql_iri(iri)


def _period(search: TimelineSearch) -> tuple[str, str]:
    """The conditions a period puts on the dates as written: the one that counts an event in
    it, the one that keeps an individual it does not rule out. A longer date sorts after its
    prefix, and ``~`` after anything a date holds. A day of margin each side covers the time
    zones; ``place`` then decides."""
    day = timedelta(days=1)
    low = (search.since - day if search.since and search.since > date.min else date.min).isoformat()
    high = (
        search.until + day if search.until and search.until < date.max else date.max
    ).isoformat()
    happened = f'STR(?raw) <= "{high}~" && CONCAT(STR(?raw), "~") >= "{low}"'
    kept = f"""?happened > 0
        || ((?start != "~" || ?end != "") && (?start = "~" || ?start <= "{high}~")
          && (?end = "" || CONCAT(?end, "~") >= "{low}"))
        || (?start != "~" && ?end != "" && ?start > CONCAT(?end, "~"))"""
    return happened, kept


def _dated_page(
    store: QueryStore, dated: list[GraphDates], search: TimelineSearch
) -> dict[str, list[str]]:
    """The IRIs of a page of dated individuals, the latest first, and one more if any, with
    the graphs that date each. An individual dated in two graphs is one."""
    classes = _among("?instanceType", search.class_uris)
    narrow = f"FILTER EXISTS {{ ?s a ?instanceType . {classes} }}" if search.class_uris else ""
    placed = _every_date(dated, narrow)
    if not placed:
        return {}
    happened, kept = _period(search) if search.since or search.until else ("false", "true")
    found = rows(
        store,
        f"""{_XSD}SELECT ?s ?graphs WHERE {{
          {{ SELECT ?s (MAX(STR(?raw)) AS ?latest)
              (MIN(IF(?kind = "{START}", STR(?raw), "~")) AS ?start)
              (MAX(IF(?kind = "{END}", STR(?raw), "")) AS ?end)
              (SUM(IF(?kind = "{EVENT}" && {happened}, 1, 0)) AS ?happened)
              (GROUP_CONCAT(DISTINCT STR(?g); separator=" ") AS ?graphs)
            WHERE {{ {placed} }} GROUP BY ?s }}
          FILTER({kept})
        }} ORDER BY DESC(?latest) ?s LIMIT {search.limit + 1} OFFSET {search.offset}""",
    )
    return {str(row["s"]): str(row["graphs"]).split(" ") for row in found}


def _undated_page(
    store: QueryStore, graphs: list[str], dated: list[GraphDates], search: TimelineSearch
) -> list[str]:
    """The IRIs of a page of the individuals no graph read dates, A-Z, and one more if any."""
    apart = _apart(link for dates in dated for link in dates.links)
    every_date = _every_date(dated)
    placed = f"MINUS {{ SELECT DISTINCT ?s WHERE {{ {every_date} }} }}" if every_date else ""
    classes = _instance_class_filter([*search.class_uris])
    found = rows(
        store,
        f"""{_XSD}SELECT ?s {_NAME} WHERE {{
          {{ SELECT DISTINCT ?g ?s WHERE {{
            {values(graphs)} GRAPH ?g {{
              {classes} ?s a ?instanceType . FILTER(isIRI(?s))
              FILTER NOT EXISTS {{ {SCHEMA_TYPES} ?s a ?schemaType }} {apart}
            }}
            {placed}
          }} }}
          OPTIONAL {{ GRAPH ?g {{ {_LABEL} }} }}
        }} GROUP BY ?s ORDER BY {_last(graphs)} ?name ?s
        LIMIT {search.limit + 1} OFFSET {search.offset}""",
    )
    return [str(row["s"]) for row in found]


def _dates_of(
    store: QueryStore, dated: list[GraphDates], wanted: Mapping[str, Iterable[str]]
) -> dict[str, list[PlacedDate]]:
    """The dates of individuals, each read in the graphs ``wanted`` gives for it."""
    picked: dict[str, list[str]] = {}
    for uri, graphs in wanted.items():
        for graph in graphs:
            picked.setdefault(graph, []).append(sparql_iri(uri))
    branches = " UNION ".join(
        f"""{{ GRAPH {sparql_iri(dates.graph)} {{
            VALUES ?s {{ {" ".join(picked[dates.graph])} }} {lookup} }}
            BIND({sparql_iri(dates.graph)} AS ?g) }}"""
        for dates in dated
        if dates.graph in picked
        for lookup in _lookups(dates)
    )
    if not branches:
        return {}
    kinds = {(dates.graph, way.property): kind for dates in dated for way, kind in dates.ways}
    found: dict[str, set[PlacedDate]] = {}
    for row in rows(
        store, f"{_XSD}SELECT DISTINCT ?g ?s ?p (STR(?raw) AS ?value) WHERE {{ {branches} }}"
    ):
        graph, prop = str(row["g"]), str(row["p"])
        found.setdefault(str(row["s"]), set()).add(
            PlacedDate(str(row["value"]), kinds[graph, prop], prop, graph)
        )
    return {uri: sorted(dates) for uri, dates in found.items()}


def _of_each(graphs: list[str], uris: list[str], pattern: str) -> str:
    """``pattern``, on ``?s``, for each individual in each graph."""
    individuals = [*map(sparql_iri, uris)]
    if len(graphs) * len(uris) <= MAX_PAIRS:
        # Listed as pairs, each is an index lookup (see ``paths.BATCH_PAIRS``).
        pairs = " ".join(f"({sparql_iri(graph)} {uri})" for graph in graphs for uri in individuals)
        return f"VALUES (?g ?s) {{ {pairs} }} GRAPH ?g {{ {pattern} }}"
    return f"{values(graphs)} GRAPH ?g {{ VALUES ?s {{ {' '.join(individuals)} }} {pattern} }}"


def _recorded_of(store: QueryStore, graphs: list[str], uris: list[str]) -> dict[str, PlacedDate]:
    """When each individual was first recorded, for those that say it."""
    if not uris:
        return {}
    where = _of_each(graphs, uris, f"?s ?p ?raw . FILTER({_IS_DATE})")
    found: dict[str, list[tuple[Span, PlacedDate]]] = {}
    for row in rows(
        store, f"{_XSD}SELECT DISTINCT ?g ?s ?p (STR(?raw) AS ?value) WHERE {{ {where} }}"
    ):
        one = PlacedDate(str(row["value"]), RECORDED, str(row["p"]), str(row["g"]))
        if date_kind(one.property) == RECORDED and (span := date_span(one.value)):
            found.setdefault(str(row["s"]), []).append((span, one))
    return {uri: min(dates)[1] for uri, dates in found.items()}


def _graph_of(store: QueryStore, graphs: list[str], uris: list[str]) -> dict[str, str]:
    """A graph that types each individual, for its name and its class."""
    if not uris:
        return {}
    where = _of_each(graphs, uris, "?s a ?type")
    return {
        str(row["s"]): str(row["graph"])
        for row in rows(
            store, f"SELECT ?s (MIN(STR(?g)) AS ?graph) WHERE {{ {where} }} GROUP BY ?s"
        )
    }


def timeline(
    store: QueryStore,
    graphs: list[str],
    search: TimelineSearch,
    schema_uri: str,
    known: Iterable[GraphDates] = (),
) -> dict[str, Any]:
    """One page of the individuals of ``graphs`` (the caller's readable ones) with the dates
    that place them in time, each with its property and its graph.

    With a period, the individuals it rules out are left out and each other carries its
    ``status``; ``instance_uris`` asks for the status of those very individuals, the ones
    ruled out included. ``undated`` lists the individuals no date places, with ``recorded``
    when each was. ``known`` are the graphs whose dates an inventory already says; the others
    are looked into."""
    _check(search)
    result: dict[str, Any] = {"items": [], "next_offset": None, "properties": {}}
    if not graphs:
        return result
    dated = [dates for dates in known if dates.graph in graphs]
    ready = {dates.graph for dates in dated}
    dated += graph_dates(store, [graph for graph in graphs if graph not in ready], schema_uri)
    if not (search.own_dates or search.undated):
        dated = [dates.by_region for dates in dated]
    wanted: Mapping[str, Iterable[str]] = {}
    if search.instance_uris:
        uris = list(dict.fromkeys(search.instance_uris))
        wanted = dict.fromkeys(uris, graphs)
    else:
        if search.undated:
            uris = _undated_page(store, graphs, dated, search)
        else:
            wanted = _dated_page(store, dated, search)
            uris = list(wanted)
        if len(uris) > search.limit:
            result["next_offset"] = search.offset + search.limit
            uris = uris[: search.limit]
            wanted = {uri: wanted[uri] for uri in uris if uri in wanted}
    dates = _dates_of(store, dated, wanted)
    asked = search.undated and search.recorded and not search.instance_uris
    recorded = _recorded_of(store, graphs, uris) if asked else {}
    if len(graphs) == 1 and not search.instance_uris:
        graph_of = dict.fromkeys(uris, graphs[0])
    else:
        graph_of = {uri: found[0].graph_uri for uri, found in dates.items()}
        graph_of |= _graph_of(store, graphs, uris)
    described = instances(
        store,
        graphs,
        [*search.class_uris],
        "",
        0,
        max(1, len(uris)),
        schema_uri,
        include_counts=False,
        page=([(graph_of[uri], uri) for uri in uris if uri in graph_of], False),
    )
    for item in described["items"]:
        found = dates.get(item["uri"], [])
        placement = place(found, search.since, search.until)
        # The page was read with a margin, and an unreadable date dates nothing.
        if placement.status == OUT and not search.instance_uris:
            continue
        shown = found if len(found) <= MAX_DATES else [*found[: MAX_DATES - 1], found[-1]]
        entry = {
            key: item[key]
            for key in ("uri", "graph_uri", "label", "class_uri", "class_label", "image")
            if key in item
        }
        result["items"].append(
            {
                **entry,
                **asdict(placement),
                "dates": [one._asdict() for one in shown],
                "date_count": len(found),
                "recorded": when._asdict() if (when := recorded.get(item["uri"])) else None,
            }
        )
    used = {
        one["property"]
        for item in result["items"]
        for one in (*item["dates"], item["recorded"])
        if one
    }
    names = term_labels(store, used, graphs, schema_uri)
    result["properties"] = {uri: names.get(uri, local_name(uri)) for uri in sorted(used)}
    return result
