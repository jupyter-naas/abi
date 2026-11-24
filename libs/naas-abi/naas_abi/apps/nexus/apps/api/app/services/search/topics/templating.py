"""Render and validate topic SPARQL templates against their role contract."""

from __future__ import annotations

import re
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.scoped_store import (
    query_shape,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
    GraphQuerySpecError,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import (
    sparql_iri,
)
from naas_abi.apps.nexus.apps.api.app.services.search.topics.topics__schema import (
    RESERVED_TOPIC_IDS,
    ROLE_CONTRACTS,
    TOPIC_ID_PATTERN,
    SearchTopic,
    SearchTopicValidationError,
    TopicResultRowDef,
)
from naas_abi_core.utils.SPARQLTemplate import STRING, escape_literal, placeholder_contexts
from rdflib.plugins.sparql import prepareQuery

PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")

_SAMPLE_PARAMS: dict[str, Any] = {
    "q": "sample",
    "uri": "http://example.org/sample",
    "limit": 10,
    "offset": 0,
    "uris": ["http://example.org/sample"],
}


def placeholders(template: str) -> set[str]:
    return {m.group(1) for m in PLACEHOLDER.finditer(template)}


_Q_OUTSIDE_A_LITERAL = (
    "{{ q }} must stand inside a quoted string literal (\"{{ q }}\" or '{{ q }}')"
)


def _q_outside_a_literal(template: str) -> bool:
    """Whether ``{{ q }}`` stands anywhere but inside a quoted literal: the
    search text is escaped for a literal (either quote), and nowhere else."""
    where = placeholder_contexts(template).get("q")
    return bool(where) and where != {STRING}


def _render_value(name: str, value: Any) -> str:
    if name == "q":
        # Content of a string literal: the template supplies the quotes, single
        # or double; both are escaped (finding Bn10 of #904).
        return escape_literal(str(value or ""))
    if name == "uri":
        return sparql_iri(str(value))
    if name == "uris":
        # The IRIs of a VALUES block: the template writes ``VALUES ?uri { {{ uris }} }``.
        if isinstance(value, str) or not isinstance(value, (list, tuple)):
            raise GraphQuerySpecError("uris must be a list of IRIs")
        return " ".join(sparql_iri(str(item)) for item in value)
    if name in {"limit", "offset"}:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise GraphQuerySpecError(f"{name} must be a non-negative integer")
        return str(value)
    raise GraphQuerySpecError(f"Unknown placeholder: {name}")


def render(template: str, role: str, params: dict[str, Any]) -> str:
    """Substitute the role's placeholders. Unknown or missing ones are errors."""
    allowed = ROLE_CONTRACTS[role].placeholders
    if _q_outside_a_literal(template):
        raise GraphQuerySpecError(_Q_OUTSIDE_A_LITERAL)

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in allowed:
            raise GraphQuerySpecError(
                f"Placeholder {{{{ {name} }}}} is not allowed in a {role} query"
            )
        if name not in params:
            raise GraphQuerySpecError(f"Missing value for {{{{ {name} }}}}")
        return _render_value(name, params[name])

    return PLACEHOLDER.sub(substitute, template)


def projected_variables(sparql: str) -> list[str]:
    algebra = prepareQuery(sparql).algebra
    return [str(v) for v in algebra.get("PV") or []]


def validate_query(template: str, role: str, *, label: str = "") -> list[str]:
    """Return human-readable errors; an empty list means the template fits its role."""
    prefix = f"{label}: " if label else ""
    contract = ROLE_CONTRACTS.get(role)
    if contract is None:
        return [f"{prefix}unknown role {role!r}"]
    if not template.strip():
        return [f"{prefix}query is empty"]

    errors = [
        f"{prefix}placeholder {{{{ {name} }}}} is not allowed (use {', '.join(sorted(contract.placeholders))})"
        for name in sorted(placeholders(template) - contract.placeholders)
    ]
    if errors:
        return errors
    if _q_outside_a_literal(template):
        return [f"{prefix}{_Q_OUTSIDE_A_LITERAL}"]
    try:
        rendered = render(template, role, _SAMPLE_PARAMS)
        kind, _ = query_shape(rendered)
        if kind != "SelectQuery":
            return [f"{prefix}must be a SELECT query"]
        projected = set(projected_variables(rendered))
    except GraphAccessError:
        return [
            f"{prefix}SERVICE and FROM clauses are not allowed: queries run on the workspace graphs"
        ]
    except Exception as exc:  # parse errors carry the useful message
        return [f"{prefix}invalid SPARQL ({exc})"]

    missing = contract.required - projected
    if missing:
        errors.append(f"{prefix}must project {', '.join('?' + v for v in sorted(missing))}")
    return errors


def _validate_rows(rows: tuple[TopicResultRowDef, ...], kind: str) -> list[str]:
    """Result rows and detail facts: ``row``-role queries with a unique id and a label."""
    errors: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if not TOPIC_ID_PATTERN.match(row.id):
            errors.append(f"{kind} id {row.id!r} is invalid")
        if row.id in seen:
            errors.append(f"{kind} id {row.id!r} is duplicated")
        seen.add(row.id)
        if not row.label.strip():
            errors.append(f"{kind} {row.id}: label is required")
        errors += validate_query(row.query, "row", label=f"{kind} {row.id}")
    return errors


def validate_topic(topic: SearchTopic) -> None:
    errors: list[str] = []
    if not TOPIC_ID_PATTERN.match(topic.id):
        errors.append("id must be 2-48 chars of a-z, 0-9, '_' or '-', starting with a letter")
    elif topic.id in RESERVED_TOPIC_IDS:
        errors.append(f"id {topic.id!r} is reserved for a search scope")
    if not topic.label.strip():
        errors.append("label is required")
    if topic.class_iri:
        try:
            sparql_iri(topic.class_iri)
        except GraphQuerySpecError:
            errors.append("class_iri is not a valid IRI")
    for graph in topic.graphs:
        try:
            sparql_iri(graph)
        except GraphQuerySpecError:
            errors.append(f"graph {graph!r} is not a valid IRI")
    errors += validate_query(topic.results_query, "results", label="results query")
    errors += validate_query(topic.header_query, "header", label="header query")
    if topic.image_query.strip():
        errors += validate_query(topic.image_query, "image", label="image query")
    errors += _validate_rows(topic.result_rows, "result row")
    errors += _validate_rows(topic.detail_facts, "detail fact")
    seen: set[str] = set()
    for section in topic.sections:
        if not TOPIC_ID_PATTERN.match(section.id):
            errors.append(f"section id {section.id!r} is invalid")
        if section.id in seen:
            errors.append(f"section id {section.id!r} is duplicated")
        seen.add(section.id)
        errors += validate_query(section.query, "section", label=f"section {section.id}")
    if errors:
        raise SearchTopicValidationError(errors)
