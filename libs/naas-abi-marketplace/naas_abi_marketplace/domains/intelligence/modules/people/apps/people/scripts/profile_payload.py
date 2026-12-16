"""One profile, assembled from the nine tables into what the page renders.

Sections are built in the order the configuration asks for, and a section with
no rows is still present with its empty text. That distinction is the point: a
profile with no recommendations is not a profile whose recommendations we failed
to load, and the page says so rather than leaving a gap.
"""

from __future__ import annotations

import re
from typing import Any

from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    sparql_queries as sq,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.profile_sparql import (
    competency_queries_for_profile,
)


def _knowledge_graph(config: dict[str, Any]) -> dict[str, str]:
    graph = (config.get("data") or {}).get("graph") or {}
    return {
        "iri": str(graph.get("iri") or sq.GRAPH_IRI),
        "label": str(graph.get("label") or "People"),
    }


SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# A link a contact may carry besides mailto: and tel:, which are built here.
_WEB_URL = re.compile(r"^https?://[^\s\x00-\x1f\x7f]+$", re.IGNORECASE)
CHILD_TABLES = (
    "experience",
    "education",
    "skills",
    "certifications",
    "languages",
    "recommendations",
    "interests",
    "sources",
)


class ProfileNotFoundError(LookupError):
    def __init__(self, slug: str) -> None:
        self.slug = slug
        super().__init__(f"No profile for {slug!r}")


def _iso(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)[:10]


def _period(start: Any, end: Any, duration: Any = None) -> dict[str, Any]:
    """Dates as given, plus the label a source stated. Nothing is computed.

    An open end means the person is still there, which is different from an end
    date nobody recorded; both arrive here as None, so the source's own duration
    label is kept rather than a span invented from the dates.
    """
    return {
        "start": _iso(start),
        "end": _iso(end),
        "duration": duration or None,
    }


def _organization_logo(
    label: str | None, logos: dict[str, str], stored: str | None = None
) -> str | None:
    """The organization's logo, or None.

    ``stored`` is the logo the graph registers for the organization (abi:hasLogo),
    carried on the row by the exporter. Otherwise an instance may opt a name in
    by adding it to ``data.organization_logos`` in its config.yaml, pointing at a
    file it has placed itself. A name with neither gets no logo; the page falls
    back to initials.
    """
    if not label:
        return None
    return stored or logos.get(label)


def _experience(
    rows: list[dict[str, Any]], logos: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Roles grouped under their employer, in the order the exporter set."""
    logos = logos or {}
    groups: list[dict[str, Any]] = []
    by_group: dict[Any, dict[str, Any]] = {}
    for row in rows:
        key = row.get("group_seq", row.get("seq"))
        group = by_group.get(key)
        if group is None:
            group = {
                "organization": row.get("organization"),
                "organization_logo": _organization_logo(
                    row.get("organization"), logos, row.get("organization_logo")
                ),
                "location": row.get("location"),
                "roles": [],
            }
            by_group[key] = group
            groups.append(group)
        group["roles"].append(
            {
                "title": row.get("title"),
                # The client the role was performed for, when staffed there by the
                # organization heading this group (a consulting engagement).
                # Absent for a direct employment role.
                "client": row.get("client"),
                "client_logo": _organization_logo(
                    row.get("client"), logos, row.get("client_logo")
                ),
                "context": row.get("context"),
                "description": row.get("description"),
                **_period(
                    row.get("start_date"),
                    row.get("end_date"),
                    row.get("duration_label"),
                ),
            }
        )
    for group in groups:
        starts = [role["start"] for role in group["roles"] if role["start"]]
        ends = [role["end"] for role in group["roles"] if role["end"]]
        group["start"] = min(starts) if starts else None
        # One open role makes the whole stay open.
        group["end"] = max(ends) if ends and len(ends) == len(group["roles"]) else None
    return groups


def _section_items(
    logical: str, rows: list[dict[str, Any]], config: dict[str, Any] | None = None
) -> list[Any]:
    if logical == "experience":
        logos = ((config or {}).get("data") or {}).get("organization_logos") or {}
        return _experience(rows, logos)
    if logical == "skills":
        return [row["skill_name"] for row in rows if row.get("skill_name")]
    if logical == "education":
        return [
            {
                "school": row.get("school"),
                "degree": row.get("degree"),
                "field_of_study": row.get("field_of_study"),
                "description": row.get("description"),
                **_period(row.get("start_date"), row.get("end_date")),
            }
            for row in rows
        ]
    if logical == "certifications":
        return [
            {
                "name": row.get("name"),
                "issuer": row.get("issuer"),
                "issued": _iso(row.get("issued")),
                "expires": _iso(row.get("expires")),
                "status": row.get("status"),
                "credential_url": row.get("credential_url"),
            }
            for row in rows
        ]
    if logical == "languages":
        return [
            {"name": row.get("name"), "proficiency": row.get("proficiency")}
            for row in rows
        ]
    if logical == "recommendations":
        return [
            {
                "author_name": row.get("author_name"),
                "author_headline": row.get("author_headline"),
                "relationship": row.get("relationship"),
                "written_on": _iso(row.get("written_on")),
                "content": row.get("content"),
            }
            for row in rows
        ]
    if logical == "interests":
        return [
            {
                "name": row.get("name"),
                "description": row.get("description"),
                "kind": row.get("kind"),
            }
            for row in rows
        ]
    if logical == "sources":
        return [
            {"url": row.get("source_url"), "label": row.get("source_label")}
            for row in rows
        ]
    raise KeyError(f"Unknown section {logical!r}")


def _facts(person: dict[str, Any], facts: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for fact in facts:
        value = person.get(fact["field"])
        if value in (None, ""):
            continue
        out.append(
            {
                "label": fact["label"],
                "value": f"{value}{fact.get('suffix', '')}",
            }
        )
    return out


def _contact_href(field: str, value: str) -> str:
    """The link of a contact: ``mailto:`` and ``tel:`` built here, any other
    field only as an ``http(s)`` URL ("" otherwise: shown, not linked)."""
    if field == "email":
        return f"mailto:{value}"
    if field == "phone":
        # tel: takes the digits and a leading +; spaces and dots are for people.
        return "tel:" + re.sub(r"[^\d+]", "", value)
    return value if _WEB_URL.match(value) else ""


def _contact(
    person: dict[str, Any], contact: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """The ways to reach this person, in configured order, skipping what is absent."""
    out: list[dict[str, str]] = []
    for item in contact:
        value = person.get(item["field"])
        if value in (None, ""):
            continue
        out.append(
            {
                "field": item["field"],
                "label": item["label"],
                "value": str(value),
                "href": _contact_href(item["field"], str(value)),
            }
        )
    return out


def profile(
    service: DatasetService, config: dict[str, Any], *, slug: str
) -> dict[str, Any]:
    """Everything one profile page shows, in the configured section order."""
    if not SLUG_PATTERN.match(slug or ""):
        raise ProfileNotFoundError(slug)

    data = config["data"]
    namespace = data["namespace"]
    tables = data["tables"]

    people = ds.fetch_people(
        service,
        namespace=namespace,
        table=tables["people"],
        where=f"slug = {ds.sql_literal(slug)}",
        limit=1,
    )
    if not people:
        raise ProfileNotFoundError(slug)
    person = people[0]

    rows_by_table = {
        logical: ds.fetch_children(
            service,
            namespace=namespace,
            table=tables[logical],
            slugs=[slug],
            order_by="skill_name" if logical == "skills" else "seq",
        ).get(slug, [])
        for logical in CHILD_TABLES
    }

    sections = []
    for section in config["profile"]["sections"]:
        if not section["enabled"]:
            continue
        section_id = section["id"]
        items = (
            [person.get("about")]
            if section_id == "about" and person.get("about")
            else []
        )
        if section_id != "about":
            items = _section_items(
                section_id, rows_by_table.get(section_id, []), config
            )
        sections.append(
            {
                "id": section_id,
                "label": section["label"],
                "empty_text": section["empty_text"],
                "items": items,
            }
        )

    place = [person.get("country"), person.get("office") or person.get("city")]
    return {
        "slug": person.get("slug"),
        "full_name": person.get("full_name"),
        # The name the person's LinkedIn export gave, when it is not the label.
        "profile_name": person.get("profile_name"),
        "label_edited": bool(person.get("label_edited")),
        # Slugs of the duplicates merged into this person (scripts/curation).
        "merged_from": list(person.get("merged_from") or []),
        "headline": person.get("headline"),
        "quote": person.get("quote"),
        "photo_url": person.get("photo_url"),
        "organization": person.get("organization"),
        "organization_logo": person.get("organization_logo"),
        "country_code": person.get("country_code"),
        "place": [value for value in place if value],
        "public_profile_url": person.get("public_profile_url"),
        "facts": _facts(person, config["profile"]["facts"]),
        "contact": _contact(person, config["profile"].get("contact") or []),
        "sections": sections,
        "knowledge_graph": _knowledge_graph(config),
        "competency_queries": competency_queries_for_profile(slug),
    }


def related(
    service: DatasetService, config: dict[str, Any], *, slug: str, limit: int = 4
) -> dict[str, Any]:
    """Other people in the same facet value, for the column beside a profile."""
    data = config["data"]
    facet_field = config["search"]["facet_field"]
    people = ds.fetch_people(
        service,
        namespace=data["namespace"],
        table=data["tables"]["people"],
        where=f"slug = {ds.sql_literal(slug)}",
        limit=1,
    )
    if not people or not people[0].get(facet_field):
        return {"facet_field": facet_field, "value": None, "people": []}

    value = str(people[0][facet_field])
    same = ds.fetch_people(
        service,
        namespace=data["namespace"],
        table=data["tables"]["people"],
        where=(
            f"{facet_field} = {ds.sql_literal(value)} AND slug <> {ds.sql_literal(slug)}"
        ),
        limit=limit,
    )
    return {
        "facet_field": facet_field,
        "value": value,
        "people": [
            {
                "slug": row.get("slug"),
                "full_name": row.get("full_name"),
                "headline": row.get("headline"),
                "photo_url": row.get("photo_url"),
            }
            for row in same
        ],
    }
