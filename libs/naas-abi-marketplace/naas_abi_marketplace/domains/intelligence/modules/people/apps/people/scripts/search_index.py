"""The search index of an in-memory directory: each person's words, folded once.

``search_payload.search`` matches a query against every person's searchable
fields. Folding those fields (Unicode normalization, lowercase) on every request
cost most of a search: about 200-320 ms at 13,600 people. A directory held in
memory (``MemoryPeopleStore``, what a workspace reads) does not change while
it is held, so its words are folded once, here, and kept with the store:

    field -> sorted words -> (people, occurrences)
    search_text words -> people

A query then reads only the words its tokens start, not every person. Ranking is
the same as the scan in ``search_payload`` (``score``, ``hit_count``), result
for result; ``search_index_test`` holds the two side by side.
"""

from __future__ import annotations

import threading
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from naas_abi_core import logger

# The child tables a person's searchable words come from (search_payload.field_words).
CHILD_TABLES = (
    "skills",
    "experience",
    "education",
    "certifications",
    "languages",
    "interests",
)
# Above every character a folded word holds ([a-z0-9+]): the end of a prefix range.
_PAST_PREFIX = "\x7f"
_build_lock = threading.Lock()


@dataclass(frozen=True)
class _Postings:
    """One field's words, sorted, each with the people using it and how often."""

    vocabulary: list[str]
    people: list[np.ndarray]
    counts: list[np.ndarray]

    def starting_with(self, token: str) -> range:
        low = bisect_left(self.vocabulary, token)
        high = bisect_left(self.vocabulary, token + _PAST_PREFIX, low)
        return range(low, high)


def _postings(by_word: dict[str, dict[int, int]]) -> _Postings:
    vocabulary = sorted(by_word)
    people: list[np.ndarray] = []
    counts: list[np.ndarray] = []
    for word in vocabulary:
        entries = by_word[word]
        people.append(np.fromiter(entries.keys(), dtype=np.int32, count=len(entries)))
        counts.append(np.fromiter(entries.values(), dtype=np.int32, count=len(entries)))
    return _Postings(vocabulary, people, counts)


@dataclass(frozen=True)
class SearchIndex:
    # Everyone, in the order fetch_people answers them (by name, stable). A
    # person's position here is their id in every array below.
    people: list[dict[str, Any]]
    # The first row of each slug in table order: a matching query lists no slug twice.
    first_of_slug: np.ndarray
    fields: dict[str, _Postings]
    text: _Postings
    # How many listed people each person is connected to
    # (connections_payload.connection_counts, for everyone at once).
    connections: np.ndarray
    # facet_codes, by (field, label for no value): computed once each.
    _facets: dict[tuple[str, str], tuple[np.ndarray, list[str]]] = field(
        default_factory=dict, compare=False, repr=False
    )

    @classmethod
    def build(
        cls,
        tables: dict[str, list[dict[str, Any]]],
        field_words: Callable[..., dict[str, list[str]]],
    ) -> SearchIndex:
        rows = list(tables.get("people", []))
        first: dict[str, int] = {}
        for position, row in enumerate(rows):
            first.setdefault(str(row.get("slug") or ""), position)
        order = sorted(
            range(len(rows)), key=lambda i: str(rows[i].get("full_name") or "")
        )
        people = [rows[i] for i in order]
        first_of_slug = np.fromiter(
            (first[str(rows[i].get("slug") or "")] == i for i in order),
            dtype=bool,
            count=len(order),
        )
        children: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for logical in CHILD_TABLES:
            grouped: dict[str, list[dict[str, Any]]] = {}
            for row in tables.get(logical, []):
                grouped.setdefault(str(row.get("slug")), []).append(row)
            children[logical] = grouped

        by_field: dict[str, dict[str, dict[int, int]]] = {}
        by_text: dict[str, dict[int, int]] = {}
        for pid, person in enumerate(people):
            slug = str(person.get("slug"))
            fields = field_words(
                person,
                {logical: children[logical].get(slug, []) for logical in CHILD_TABLES},
            )
            for name, field_word_list in fields.items():
                postings = by_field.setdefault(name, {})
                for word in field_word_list:
                    entry = postings.setdefault(word, {})
                    entry[pid] = entry.get(pid, 0) + 1
            for word in str(person.get("search_text") or "").split():
                by_text.setdefault(word, {})[pid] = 1
        listed = {row.get("slug") for row in rows}
        peers: dict[str, set[Any]] = {}
        for row in tables.get("connections", []):
            peer = row.get("peer_slug")
            if peer in listed:
                peers.setdefault(str(row.get("slug")), set()).add(peer)
        connections = np.fromiter(
            (len(peers.get(str(person.get("slug")), ())) for person in people),
            dtype=np.int64,
            count=len(people),
        )
        return cls(
            people=people,
            first_of_slug=first_of_slug,
            connections=connections,
            fields={field: _postings(found) for field, found in by_field.items()},
            text=_postings(by_text),
        )

    def facet_codes(
        self, facet_field: str, unspecified: str
    ) -> tuple[np.ndarray, list[str]]:
        """Each person's tab (search_payload.facet_value) as a code into the labels."""
        key = (facet_field, unspecified)
        cached = self._facets.get(key)
        if cached is None:
            labels: list[str] = []
            code_of: dict[str, int] = {}
            codes = np.empty(len(self.people), dtype=np.int32)
            for pid, person in enumerate(self.people):
                value = person.get(facet_field)
                label = str(value) if value else unspecified
                code = code_of.get(label)
                if code is None:
                    code = code_of[label] = len(labels)
                    labels.append(label)
                codes[pid] = code
            cached = self._facets[key] = (codes, labels)
        return cached

    def candidates(self, tokens: list[str]) -> np.ndarray:
        """Who ``search_text LIKE 'token%' OR LIKE '% token%'`` returns, as a mask."""
        found = np.zeros(len(self.people), dtype=bool)
        for token in tokens:
            for k in self.text.starting_with(token):
                found[self.text.people[k]] = True
        return found & self.first_of_slug

    def rank(
        self, tokens: list[str], weights: dict[str, float], exact_bonus: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """Each token's best score per person (tokens x people), and hits per person.

        As ``search_payload.score`` and ``hit_count``: a token scores once, in
        the field and word that rate it highest (an exact word beats a prefix);
        a hit is any occurrence, in a weighted field, of a word any token starts.
        """
        best = np.zeros((len(tokens), len(self.people)), dtype=np.float64)
        hits = np.zeros(len(self.people), dtype=np.int64)
        for name, postings in self.fields.items():
            weight = weights.get(name, 0.0)
            if not weight:
                continue
            counted: set[int] = set()
            for position, token in enumerate(tokens):
                row = best[position]
                for k in postings.starting_with(token):
                    people = postings.people[k]
                    candidate = (
                        weight * exact_bonus
                        if postings.vocabulary[k] == token
                        else weight
                    )
                    # A word lists a person once: plain indexing is exact here.
                    row[people] = np.maximum(row[people], candidate)
                    if k not in counted:
                        counted.add(k)
                        hits[people] += postings.counts[k]
        return best, hits


def index_of(
    store: Any, field_words: Callable[..., dict[str, list[str]]]
) -> SearchIndex:
    """*store*'s index, built now if it is not yet, and kept with the store.

    A store's tables do not change once it is built (a sync or a curation makes
    a new store), so the index lives exactly as long as the store.
    """
    index = getattr(store, "_search_index", None)
    if index is None:
        index = SearchIndex.build(store.tables, field_words)
        store._search_index = index
    return index


def ready_index(
    store: Any, field_words: Callable[..., dict[str, list[str]]]
) -> SearchIndex | None:
    """*store*'s index if it is built; otherwise None, and it is being built.

    Building takes about half a second at 13,600 people, once per store: after a
    worker starts, a sync or a curation change. No request waits for it: until
    it is there, search scans as it did before the index (about 200-300 ms).
    """
    index = getattr(store, "_search_index", None)
    if index is not None:
        return index
    with _build_lock:
        if getattr(store, "_search_index_started", False):
            return None
        store._search_index_started = True
    threading.Thread(
        target=_build_quietly,
        args=(store, field_words),
        name="people-search-index",
        daemon=True,
    ).start()
    return None


def _build_quietly(
    store: Any, field_words: Callable[..., dict[str, list[str]]]
) -> None:
    try:
        index_of(store, field_words)
    except Exception:  # noqa: BLE001 - the store is still searched, by scanning
        # Nothing is retried for this store: the next sync or curation makes a new one.
        logger.exception("People search: building the search index failed")
