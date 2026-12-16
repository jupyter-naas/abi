"""The search index answers what the scan answered, only faster (#2035).

A directory held in memory is searched through its index; a SQL-backed one is
still scanned. Each test here holds the two side by side on the same rows.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any

import pytest
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.config_loader import (
    load_config,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    search_index,
    search_payload,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.text import (
    search_text,
)

CONFIG = load_config()

FIRST = ["Cédric", "Zoë", "Jean-Luc", "Anne", "Ann", "Annabel", "Ö", "Marie", "Audrey"]
LAST = ["O'Brien", "Dupont", "Martin", "Audit", "Brun", "Lefèvre", "Ng", "de la Tour"]
TITLES = ["Head of Audit", "Auditor", "Risk Partner", "Tax Manager", "C++ Engineer"]
ORGS = ["Axa", "EDF", "Acme Audit", "Banque de France", "Société Générale"]
SKILLS = ["Audit", "Auditing", "Risk", "C++", "Python", "Tax", "IFRS 17", "Écologie"]
PLACES = [
    ("Paris", "France"),
    ("Lyon", "France"),
    ("Bruxelles", "Belgium"),
    (None, None),
]


def _directory(size: int, seed: int = 7) -> dict[str, list[dict[str, Any]]]:
    """People shaped as the exporter writes them: varied, accented, with gaps."""
    rng = random.Random(seed)
    tables: dict[str, list[dict[str, Any]]] = {
        name: []
        for name in (
            "people",
            "skills",
            "experience",
            "education",
            "certifications",
            "languages",
            "interests",
            "connections",
        )
    }
    for i in range(size):
        slug = f"p{i}"
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        city, country = rng.choice(PLACES)
        title = rng.choice(TITLES)
        org = rng.choice(ORGS)
        skills = rng.sample(SKILLS, rng.randint(0, 3))
        about = (
            f"I lead {rng.choice(SKILLS).lower()} work at {org}. "
            f"Before that, {rng.choice(TITLES).lower()} for {rng.choice(ORGS)}!"
            if rng.random() < 0.6
            else None
        )
        person = {
            "slug": slug,
            "full_name": name,
            "profile_name": rng.choice([None, name, f"{name} (LinkedIn)"]),
            "headline": f"{title} at {org}" if rng.random() < 0.8 else None,
            "about": about,
            "office": city,
            "city": city,
            "country": country,
            "photo_url": None,
            "organization": org,
        }
        searchable = {
            "name": [name, person["profile_name"] or ""],
            "headline": [person["headline"] or ""],
            "about": [about or ""],
            "place": [city or "", country or ""],
            "skills": skills,
            "experience": [title, org, "Audit of audits", "Risk review", "EDF", "Axa"],
            "more": ["HEC", "MSc", "Français", "Tennis", "CISA", "ISACA"],
        }
        # A few people the exporter wrote before a field was searchable: the
        # column gates who is a candidate, whatever their fields say.
        person["search_text"] = (
            search_text({"name": [name]}) if i % 17 == 0 else search_text(searchable)
        )
        tables["people"].append(person)
        for skill in skills:
            tables["skills"].append({"slug": slug, "skill_name": skill})
        tables["experience"].append(
            {
                "slug": slug,
                "seq": 0,
                "title": title,
                "organization": org,
                "client": rng.choice([None, "EDF", "Axa"]),
                "description": rng.choice([None, "Audit of audits.", "Risk review"]),
            }
        )
        if rng.random() < 0.5:
            tables["education"].append(
                {
                    "slug": slug,
                    "seq": 0,
                    "school": "HEC",
                    "degree": "MSc",
                    "field_of_study": "Audit",
                }
            )
        if rng.random() < 0.3:
            tables["languages"].append({"slug": slug, "seq": 0, "name": "Français"})
        if rng.random() < 0.2:
            tables["interests"].append({"slug": slug, "seq": 0, "name": "Tennis"})
        if rng.random() < 0.2:
            tables["certifications"].append(
                {"slug": slug, "seq": 0, "name": "CISA", "issuer": "ISACA"}
            )
        if i and rng.random() < 0.5:
            peer = f"p{rng.randrange(i)}"
            tables["connections"].append({"slug": slug, "peer_slug": peer})
            tables["connections"].append({"slug": peer, "peer_slug": slug})
    # The same slug twice (two datasets naming one person): listed once.
    twin = dict(tables["people"][3])
    twin["full_name"] = "Aaron Twin"
    tables["people"].append(twin)
    return tables


QUERIES = [
    "",
    "a",
    "audit",
    "aud",
    "AUDIT",
    "cedric",
    "Cédric",
    "zoe",
    "c++",
    "risk audit",
    "head of audit",
    "jean luc",
    "ann",
    "annabel martin",
    "audit zzz",
    "zzz",
    "de",
    "edf",
    "ifrs 17",
    "tennis",
    "francais",
    "o brien",
    "linkedin",
    "aaron",
]


def _indexed_store(size: int) -> MemoryPeopleStore:
    store = MemoryPeopleStore(_directory(size), CONFIG)
    search_index.index_of(store, search_payload.field_words)
    return store


def _no_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    def scan(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("scanned, though the index is built")

    monkeypatch.setattr(search_payload, "_scored_by_scan", scan)


def _scanned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    monkeypatch.setattr(search_payload, "_index", lambda service: None)


@pytest.mark.parametrize("query", QUERIES)
def test_the_index_answers_what_the_scan_answered(
    query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _indexed_store(400)
    _no_scan(monkeypatch)
    variants: list[dict[str, Any]] = [
        {},
        {"page": 2},
        {"page": 99},
        {"facet": "France"},
        {"facet": CONFIG["search"]["unspecified_facet_label"]},
        {"sort": "connections"},
    ]
    indexed = [
        search_payload.search(store, CONFIG, query=query, **kw) for kw in variants
    ]
    indexed_suggest = search_payload.suggest(store, CONFIG, query=query)
    _scanned(monkeypatch)
    scanned = [
        search_payload.search(store, CONFIG, query=query, **kw) for kw in variants
    ]
    assert indexed == scanned
    assert indexed_suggest == search_payload.suggest(store, CONFIG, query=query)
    assert any(page["total"] for page in indexed) or query in {"zzz", "aaron"}


def _wait_for_index(store: MemoryPeopleStore) -> None:
    deadline = time.monotonic() + 10
    while store._search_index is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert store._search_index is not None


def test_no_search_waits_for_the_index(monkeypatch: pytest.MonkeyPatch) -> None:
    """Until a store's index is built, search scans: the answer is the same."""
    release = threading.Event()
    build = search_index.SearchIndex.build

    def slow(tables: Any, field_words: Any) -> search_index.SearchIndex:
        assert release.wait(10)
        return build(tables, field_words)

    monkeypatch.setattr(search_index.SearchIndex, "build", staticmethod(slow))
    store = MemoryPeopleStore(_directory(50), CONFIG)
    scanned = search_payload.search(store, CONFIG, query="audit")
    assert scanned["total"]
    assert store._search_index is None
    release.set()
    _wait_for_index(store)
    _no_scan(monkeypatch)
    assert search_payload.search(store, CONFIG, query="audit") == scanned


def test_a_store_is_indexed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[int] = []
    build = search_index.SearchIndex.build

    def counting(tables: Any, field_words: Any) -> search_index.SearchIndex:
        built.append(1)
        return build(tables, field_words)

    monkeypatch.setattr(search_index.SearchIndex, "build", staticmethod(counting))
    store = MemoryPeopleStore(_directory(50), CONFIG)
    for query in ("audit", "risk", "", "cedric"):
        search_payload.search(store, CONFIG, query=query)
    _wait_for_index(store)
    for query in ("audit", "risk", "", "cedric"):
        search_payload.search(store, CONFIG, query=query)
    search_payload.suggest(store, CONFIG, query="aud")
    assert built == [1]
    # A new store (a sync, a curation) is a new index.
    other = MemoryPeopleStore(_directory(50), CONFIG)
    search_payload.search(other, CONFIG, query="a")
    _wait_for_index(other)
    assert built == [1, 1]


def test_a_store_whose_index_fails_is_still_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(tables: Any, field_words: Any) -> search_index.SearchIndex:
        raise RuntimeError("no index")

    monkeypatch.setattr(search_index.SearchIndex, "build", staticmethod(broken))
    store = MemoryPeopleStore(_directory(50), CONFIG)
    first = search_payload.search(store, CONFIG, query="audit")
    time.sleep(0.1)
    assert search_payload.search(store, CONFIG, query="audit") == first
    assert first["total"]


def test_searching_a_large_directory_is_fast() -> None:
    """The issue's size: 13,600 people. A search took 200-320 ms by scanning."""
    store = _indexed_store(13_600)
    search_payload.search(store, CONFIG, query="warm")
    slowest = 0.0
    for query in ("audit", "jean", "risk partner axa", "", "a", "c++ python"):
        started = time.perf_counter()
        search_payload.search(store, CONFIG, query=query)
        slowest = max(slowest, time.perf_counter() - started)
    # Generous for a busy CI runner: locally the slowest takes under 10 ms.
    assert slowest < 0.05, f"slowest query took {slowest * 1000:.0f} ms"
