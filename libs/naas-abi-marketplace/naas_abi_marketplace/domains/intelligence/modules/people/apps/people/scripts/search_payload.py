"""Search: candidate rows from SQL, ranked and summarised here.

Two steps, on purpose. ``people.search_text`` answers *whether* someone matches
in SQL, over the whole directory, without sending it to the browser. Ranking and
the snippet then run over the candidates alone, where field-level weights and
the sentence that actually contains the match are available.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.search_index import (
    CHILD_TABLES,
    SearchIndex,
    ready_index,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.text import (
    query_tokens,
    truncate,
    words,
)

# How many people a query may rank. This is a guard against a runaway table, not
# a page size: people are fetched in name order and ranked afterwards, so a cap
# below the size of the directory silently drops everyone after it (at 500, the
# 847-person Forvis Mazars directory lost a third of its people from every
# result, and its facet counts).
CANDIDATE_LIMIT = 20_000
# An exact word beats a prefix: searching "audit" should put an auditor above an
# "audited" mention.
EXACT_MATCH_BONUS = 2.0


def _like_clause(tokens: list[str]) -> str:
    """Rows whose search_text contains a word starting with any token.

    search_text is single-space separated, so a word start is either the start
    of the column or a preceding space.
    """
    parts = []
    for token in tokens:
        escaped = ds.sql_literal(token + "%")
        prefixed = ds.sql_literal("% " + token + "%")
        parts.append(f"(search_text LIKE {escaped} OR search_text LIKE {prefixed})")
    return " OR ".join(parts)


def field_words(
    person: dict[str, Any], children: dict[str, list[dict[str, Any]]]
) -> dict[str, list[str]]:
    """The searchable words of one person, kept apart by field so they can be weighted."""
    return {
        # The name a person is shown under and the one their source gave are
        # one field: searching either finds them, ranked as a name.
        "full_name": words(person.get("full_name")) + words(person.get("profile_name")),
        "headline": words(person.get("headline")),
        "about": words(person.get("about")),
        "office": words(person.get("office")) + words(person.get("city")),
        "country": words(person.get("country")),
        "skills": [
            word
            for row in children.get("skills", [])
            for word in words(row.get("skill_name"))
        ],
        "experience": [
            word
            for row in children.get("experience", [])
            for value in (
                row.get("title"),
                row.get("organization"),
                row.get("client"),
                row.get("description"),
            )
            for word in words(value)
        ],
        "education": [
            word
            for row in children.get("education", [])
            for value in (
                row.get("school"),
                row.get("degree"),
                row.get("field_of_study"),
            )
            for word in words(value)
        ],
        "certifications": [
            word
            for row in children.get("certifications", [])
            for value in (row.get("name"), row.get("issuer"))
            for word in words(value)
        ],
        "languages": [
            word
            for row in children.get("languages", [])
            for word in words(row.get("name"))
        ],
        "interests": [
            word
            for row in children.get("interests", [])
            for word in words(row.get("name"))
        ],
    }


def score(
    fields: dict[str, list[str]], tokens: list[str], weights: dict[str, float]
) -> tuple[float, int, list[str]]:
    """Rank one person against the query.

    Each token scores once, in whichever field it matches best, so repeating a
    skill across jobs does not outrank having the right name. Returns the score,
    how many tokens matched at all, and the fields that carried them.
    """
    total = 0.0
    matched = 0
    hit_fields: list[str] = []
    for token in tokens:
        best = 0.0
        best_field = None
        for field, field_word_list in fields.items():
            weight = weights.get(field, 0.0)
            if not weight:
                continue
            for word in field_word_list:
                if word == token:
                    candidate = weight * EXACT_MATCH_BONUS
                elif word.startswith(token):
                    candidate = weight
                else:
                    continue
                if candidate > best:
                    best = candidate
                    best_field = field
        if best:
            matched += 1
            total += best
            if best_field and best_field not in hit_fields:
                hit_fields.append(best_field)
    return total, matched, hit_fields


def hit_count(
    fields: dict[str, list[str]], tokens: list[str], weights: dict[str, float]
) -> int:
    """How many times the query's words occur in a person's searchable fields.

    Every occurrence counts, in every field the search weighs: someone whose
    summary, jobs and clients all mention EDF has more hits than someone who
    mentions it once.
    """
    return sum(
        1
        for field, field_word_list in fields.items()
        if weights.get(field, 0.0)
        for word in field_word_list
        if any(word.startswith(token) for token in tokens)
    )


def _index(service: Any) -> SearchIndex | None:
    """The word index of a directory held in memory, once it is built.

    None for a SQL-backed directory, and for one whose index is still being built
    (search_index.ready_index): both are scanned.
    """
    if isinstance(service, MemoryPeopleStore):
        return ready_index(service, field_words)
    return None


def _ranks(
    index: SearchIndex, tokens: list[str], weights: dict[str, float]
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The candidates that match a token, and everyone's score, matches and hits.

    What the scan gives person by person (score, hit_count over the people
    _like_clause returns), for everyone at once.
    """
    best, hits = index.rank(tokens, weights, EXACT_MATCH_BONUS)
    # Token by token, in query order, as score() adds them.
    totals = best[0].copy()
    for row in best[1:]:
        totals += row
    matched = np.count_nonzero(best, axis=0)
    candidates = np.flatnonzero(index.candidates(tokens))[:CANDIDATE_LIMIT]
    return candidates[matched[candidates] > 0], totals, matched, hits


def _select_from_index(
    service: Any,
    config: dict[str, Any],
    index: SearchIndex,
    tokens: list[str],
    *,
    facet: str,
    sort: str,
) -> tuple[str, list[dict[str, Any]], np.ndarray, np.ndarray]:
    """``_select_by_scan`` over the index: mode, facets, the people kept in order
    (ids into index.people) and everyone's hits. No dict is built per person.
    """
    search_config = config["search"]
    mode = "all"
    if tokens:
        kept, totals, matched, hits = _ranks(index, tokens, search_config["weights"])
        complete = kept[matched[kept] == len(tokens)]
        if complete.size or len(tokens) == 1:
            kept = complete
        else:
            mode = "any"
        # The scan's sort, with the id standing for the name: ids are in name order.
        kept = kept[np.lexsort((kept, -totals[kept], -hits[kept], -matched[kept]))]
    else:
        kept = np.arange(min(len(index.people), CANDIDATE_LIMIT))
        hits = np.zeros(len(index.people), dtype=np.int64)

    if sort == "connections":
        counts = index.connections[kept]
        kept, counts = kept[counts > 0], counts[counts > 0]
        # Stable: people with as many connections keep their search order.
        kept = kept[np.argsort(-counts, kind="stable")]

    unspecified = search_config["unspecified_facet_label"]
    codes, labels = index.facet_codes(search_config["facet_field"], unspecified)
    tally = np.bincount(codes[kept], minlength=len(labels))
    facets = [
        {"value": labels[code], "count": int(tally[code])}
        for code in sorted(
            np.flatnonzero(tally).tolist(),
            key=lambda code: (
                labels[code] == unspecified,
                -int(tally[code]),
                labels[code],
            ),
        )
    ]
    if facet:
        wanted = labels.index(facet) if facet in labels else -1
        kept = kept[codes[kept] == wanted]
    return mode, facets, kept, hits


def _children_by_table(
    service: Any, config: dict[str, Any], slugs: list[str]
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    data = config["data"]
    return {
        logical: ds.fetch_children(
            service,
            namespace=data["namespace"],
            table=data["tables"][logical],
            slugs=slugs,
            order_by="skill_name" if logical == "skills" else "seq",
        )
        for logical in CHILD_TABLES
    }


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    current = ""
    for char in str(text or ""):
        current += char
        if char in ".!?":
            out.append(current.strip())
            current = ""
    if current.strip():
        out.append(current.strip())
    return out


def snippet(
    person: dict[str, Any],
    children: dict[str, list[dict[str, Any]]],
    tokens: list[str],
    *,
    length: int,
) -> dict[str, str]:
    """The line under a result: whichever part of the profile answers the query.

    Tokens already visible in the title line (name and headline) are discounted,
    so a search for "partner" does not produce a snippet repeating the job title
    the reader is looking at.
    """
    candidates: list[tuple[str, str]] = []
    for sentence in _sentences(person.get("about") or ""):
        candidates.append(("", sentence))
    if person.get("quote"):
        candidates.append(("", f"“{person['quote']}”"))
    skills = [
        row["skill_name"] for row in children.get("skills", []) if row.get("skill_name")
    ]
    if skills:
        candidates.append(("Skills", ", ".join(skills)))
    for row in children.get("experience", []):
        line = " · ".join(
            str(value) for value in (row.get("title"), row.get("organization")) if value
        )
        if line:
            candidates.append(("Experience", line))
    for row in children.get("education", []):
        line = ", ".join(
            str(value)
            for value in (
                row.get("school"),
                row.get("degree"),
                row.get("field_of_study"),
            )
            if value
        )
        if line:
            candidates.append(("Education", line))
    for row in children.get("certifications", []):
        line = ", ".join(
            str(value) for value in (row.get("name"), row.get("issuer")) if value
        )
        if line:
            candidates.append(("Certification", line))
    languages = [
        row["name"] for row in children.get("languages", []) if row.get("name")
    ]
    if languages:
        candidates.append(("Languages", ", ".join(languages)))
    for row in children.get("interests", []):
        if row.get("name"):
            candidates.append(("Interests", str(row["name"])))

    shown = set(words(person.get("full_name")) + words(person.get("headline")))
    residual = [
        token for token in tokens if not any(word.startswith(token) for word in shown)
    ]

    best: tuple[str, str] | None = None
    best_hits = 0
    if residual:
        for label, text in candidates:
            text_words = words(text)
            hits = sum(
                1
                for token in residual
                if any(word.startswith(token) for word in text_words)
            )
            if hits > best_hits:
                best = (label, text)
                best_hits = hits

    if best is None:
        lead = " ".join(_sentences(person.get("about") or "")[:2]).strip()
        return (
            {"label": "", "text": truncate(lead, length)}
            if lead
            else {"label": "", "text": ""}
        )
    return {"label": best[0], "text": truncate(best[1], length)}


def _result(
    person: dict[str, Any],
    snippet_value: dict[str, str],
    hits: int = 0,
    *,
    contact: bool = False,
    connections_count: int = 0,
) -> dict[str, Any]:
    place = [person.get("country"), person.get("office") or person.get("city")]
    return {
        "hits": hits,
        # A contact detail: only where the instance publishes them
        # (privacy.publish_contact_details), as on the profile header.
        "linkedin_url": person.get("linkedin_url") if contact else None,
        "slug": person.get("slug"),
        "full_name": person.get("full_name"),
        "headline": person.get("headline"),
        "photo_url": person.get("photo_url"),
        "organization": person.get("organization"),
        "organization_logo": person.get("organization_logo"),
        "country_code": person.get("country_code"),
        "place": [value for value in place if value],
        "snippet": snippet_value,
        # How many listed people they are connected to (connections_payload).
        "connections_count": connections_count,
    }


def facet_value(person: dict[str, Any], facet_field: str, unspecified: str) -> str:
    """The tab a person falls under. Someone the source does not place still counts."""
    value = person.get(facet_field)
    return str(value) if value else unspecified


def facet_counts(
    hits: list[dict[str, Any]], facet_field: str, unspecified: str
) -> list[dict[str, Any]]:
    """One tab per value, plus ``unspecified`` for everyone without one.

    Every hit lands in exactly one tab, so the counts add up to the matched set:
    the "All" tab is their sum. Counting only people who have a value would make
    "All" the size of the best-described subset, not of the directory.
    """
    counts: dict[str, int] = {}
    for hit in hits:
        value = facet_value(hit["person"], facet_field, unspecified)
        counts[value] = counts.get(value, 0) + 1
    # Ranked by size, but the catch-all goes last: it is not a category.
    return [
        {"value": value, "count": count}
        for value, count in sorted(
            counts.items(), key=lambda item: (item[0] == unspecified, -item[1], item[0])
        )
    ]


def search(
    service: DatasetService,
    config: dict[str, Any],
    *,
    query: str = "",
    facet: str = "",
    page: int = 1,
    sort: str = "",
) -> dict[str, Any]:
    """Ranked results, facet counts and the tokens the browser should highlight.

    ``sort="connections"`` keeps only people with a connection, most connected first.
    """
    search_config = config["search"]
    page_size = search_config["page_size"]
    facet_field = search_config["facet_field"]

    tokens = query_tokens(query)
    index = _index(service)
    if index is not None:
        # A directory in memory: its words were folded once, when it was loaded,
        # and people are only made into results for the page shown.
        mode, facets, kept, hit_counts = _select_from_index(
            service, config, index, tokens, facet=facet, sort=sort
        )
        total_hits = int(kept.size)
    else:
        mode, facets, hits = _select_by_scan(
            service, config, tokens, facet=facet, sort=sort
        )
        total_hits = len(hits)

    pages = max(1, -(-total_hits // page_size))
    # A page past the end is the last page: a stale link should still show people.
    page = min(max(1, int(page)), pages)
    start = (page - 1) * page_size
    if index is not None:
        window_ids = kept[start : start + page_size].tolist()
        shown = _children_by_table(
            service, config, [index.people[pid]["slug"] for pid in window_ids]
        )
        window = [
            {
                "person": index.people[pid],
                "children": {
                    logical: grouped.get(index.people[pid]["slug"], [])
                    for logical, grouped in shown.items()
                },
                "hits": int(hit_counts[pid]),
            }
            for pid in window_ids
        ]
    else:
        window = hits[start : start + page_size]

    # Imported here: connections_payload draws its network with
    # network_payload, which imports this module.
    from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.connections_payload import (
        connection_counts,
    )

    if index is not None:
        counts = {
            index.people[pid]["slug"]: int(index.connections[pid]) for pid in window_ids
        }
    else:
        counts = connection_counts(
            service, config, [hit["person"]["slug"] for hit in window]
        )

    return {
        "query": query,
        "tokens": tokens,
        "mode": mode,
        "facet": facet,
        "facet_field": facet_field,
        "facets": facets,
        "total": total_hits,
        "page": page,
        "pages": pages,
        "page_size": page_size,
        "results": [
            _result(
                hit["person"],
                snippet(
                    hit["person"],
                    hit["children"],
                    tokens,
                    length=search_config["snippet_length"],
                ),
                hit["hits"],
                contact=bool(config["privacy"].get("publish_contact_details")),
                connections_count=counts.get(hit["person"]["slug"], 0),
            )
            for hit in window
        ],
    }


def _select_by_scan(
    service: Any,
    config: dict[str, Any],
    tokens: list[str],
    *,
    facet: str,
    sort: str,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Mode, facets and the hits in order, by scoring every candidate SQL returns."""
    search_config = config["search"]
    facet_field = search_config["facet_field"]
    scored = _scored_by_scan(service, config, tokens, search_config["weights"])

    mode = "all"
    if tokens:
        complete = [hit for hit in scored if hit["matched"] == len(tokens)]
        if complete or len(tokens) == 1:
            hits = complete
        else:
            # Nobody matches every word. Showing the partial matches with a
            # notice beats an empty page that looks like nobody works here.
            hits = scored
            mode = "any"
    else:
        hits = scored

    hits.sort(
        key=lambda hit: (
            # Everyone matching every word comes first; then the most hits.
            -hit["matched"],
            -hit["hits"],
            -hit["score"],
            str(hit["person"].get("full_name") or ""),
        )
    )

    if sort == "connections":
        from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.connections_payload import (
            connection_counts,
        )

        everyone = connection_counts(
            service, config, [hit["person"]["slug"] for hit in hits]
        )
        hits = [hit for hit in hits if everyone.get(hit["person"]["slug"])]
        # Stable: people with as many connections keep their search order.
        hits.sort(key=lambda hit: -everyone[hit["person"]["slug"]])

    unspecified = search_config["unspecified_facet_label"]
    facets = facet_counts(hits, facet_field, unspecified)

    if facet:
        hits = [
            hit
            for hit in hits
            if facet_value(hit["person"], facet_field, unspecified) == facet
        ]
    return mode, facets, hits


def _scored_by_scan(
    service: Any,
    config: dict[str, Any],
    tokens: list[str],
    weights: dict[str, float],
) -> list[dict[str, Any]]:
    """Candidates from SQL (``search_text LIKE``), then each one scored here."""
    data = config["data"]
    people = ds.fetch_people(
        service,
        namespace=data["namespace"],
        table=data["tables"]["people"],
        where=_like_clause(tokens) if tokens else "",
        limit=CANDIDATE_LIMIT,
    )
    children_by_table = _children_by_table(
        service, config, [person["slug"] for person in people]
    )
    scored: list[dict[str, Any]] = []
    for person in people:
        children = {
            logical: grouped.get(person["slug"], [])
            for logical, grouped in children_by_table.items()
        }
        if tokens:
            fields = field_words(person, children)
            total, matched, _ = score(fields, tokens, weights)
            if not matched:
                continue
            hits = hit_count(fields, tokens, weights)
        else:
            total, matched, hits = 0.0, 0, 0
        scored.append(
            {
                "person": person,
                "children": children,
                "score": total,
                "matched": matched,
                "hits": hits,
            }
        )
    return scored


def suggest(
    service: DatasetService, config: dict[str, Any], *, query: str
) -> list[dict[str, Any]]:
    """Names for the autocomplete list: fewer fields, no snippet, no scoring depth."""
    search_config = config["search"]
    tokens = query_tokens(query)
    if not tokens:
        return []
    weights = search_config["weights"]
    ranked: list[tuple[int, float, dict[str, Any]]] = []
    index = _index(service)
    if index is not None:
        names = {field: weights.get(field, 0.0) for field in ("full_name", "headline")}
        kept, totals, matches, _ = _ranks(index, tokens, names)
        for pid, count, total in zip(
            kept.tolist(), matches[kept].tolist(), totals[kept].tolist()
        ):
            ranked.append((count, total, index.people[pid]))
        people: list[dict[str, Any]] = []
    else:
        data = config["data"]
        people = ds.fetch_people(
            service,
            namespace=data["namespace"],
            table=data["tables"]["people"],
            where=_like_clause(tokens),
            limit=CANDIDATE_LIMIT,
        )
    for person in people:
        fields = {
            "full_name": words(person.get("full_name"))
            + words(person.get("profile_name")),
            "headline": words(person.get("headline")),
        }
        total, matched, _ = score(fields, tokens, weights)
        if matched:
            ranked.append((matched, total, person))
    ranked.sort(
        key=lambda item: (-item[0], -item[1], str(item[2].get("full_name") or ""))
    )
    return [
        {
            "slug": person.get("slug"),
            "full_name": person.get("full_name"),
            "headline": person.get("headline"),
            "photo_url": person.get("photo_url"),
        }
        for _, _, person in ranked[: search_config["max_suggestions"]]
    ]
