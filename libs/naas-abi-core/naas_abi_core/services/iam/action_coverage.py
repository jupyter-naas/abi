"""The coverage gate between Permissions and Activity (#1867, S5 of
docs/adr/20261209_activity_permissions_bridge.md).

Over the registered catalogs and the loaded event ontologies:

- every ``write`` and ``admin`` action names a domain event type in
  ``ActionSpec.events`` (S3's generic ``abi:ActionPerformed`` / ``abi:ActionDenied``
  do not count: they record every action), or is exempt with a reason;
- every ``abi:LogProcess`` class (its subclasses' subclasses included), and every
  event type published from code only, declares ``abi:realizesAction`` towards a
  registered action, or is exempt with a reason;
- every exemption names a registered write or admin action, or a known event
  type, that is not covered (no stale exemption), and gives a reason.

The exemptions are data, in one reviewed registry (YAML, ``Exemptions.load``);
the platform's gate (catalogs, ontologies, registry) is collected where every
catalog is in reach, Nexus's ``services/iam/action_coverage.py`` in naas_abi.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml
from rdflib import Graph, URIRef
from rdflib.query import ResultRow

from naas_abi_core.services.iam.action_types import ABI, REALIZES_ACTION, action_iri
from naas_abi_core.services.iam.catalog import ActionCatalog

COVERED_LEVELS = ("write", "admin")
LOG_PROCESS = f"{ABI}LogProcess"
# S3's records of enforcement: every allowed write and admin action is an
# ActionPerformed, every refusal an ActionDenied. They name the action as data,
# so naming them in ActionSpec.events covers nothing.
GENERIC_RECORDS = frozenset({f"{ABI}ActionPerformed", f"{ABI}ActionDenied"})
# The prefixes an event type may be written with in the registry.
PREFIXES = {"abi": ABI, "nexus": "http://ontology.naas.ai/nexus/"}
# Where a module's catalog is never looked for.
_SKIPPED_DIRS = frozenset(
    {"node_modules", "__pycache__", ".venv", ".next", ".git", "dist", "build"}
)


class ExemptionsError(ValueError):
    """A registry of exemptions that cannot be read."""


def _refuse_duplicate_keys(node: yaml.Node | None) -> None:
    """A key given twice in a mapping would hide the first: refused."""
    if isinstance(node, yaml.MappingNode):
        seen: set[str] = set()
        for key, value in node.value:
            if key.value in seen:
                raise ExemptionsError(
                    f"duplicate key {key.value!r} (line {key.start_mark.line + 1})"
                )
            seen.add(key.value)
            _refuse_duplicate_keys(value)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _refuse_duplicate_keys(item)


def _reason(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ExemptionsError(f"{name}: the reason is a string, not {value!r}")
    return value


def _expand(name: str) -> str:
    """An event type's IRI from ``abi:<path>``, ``nexus:<path>`` or the IRI."""
    if name.startswith(("http://", "https://")):
        return name
    prefix, sep, rest = name.partition(":")
    if not sep or prefix not in PREFIXES:
        raise ExemptionsError(
            f"event type {name!r}: use a full IRI or one of the prefixes "
            f"{', '.join(sorted(PREFIXES))}"
        )
    return f"{PREFIXES[prefix]}{rest}"


@dataclass(frozen=True)
class Exemptions:
    """What the gate lets through, each with its reason: actions by qualified
    name (``service:Action``), event types by IRI."""

    actions: Mapping[str, str] = field(default_factory=dict)
    events: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> Exemptions:
        """``actions: {<service>: {<Action>: <reason>}}`` and
        ``events: {<abi:… | nexus:… | IRI>: <reason>}``."""
        text = Path(path).read_text(encoding="utf-8")
        _refuse_duplicate_keys(yaml.compose(text, Loader=yaml.SafeLoader))
        data = yaml.safe_load(text) or {}
        if not isinstance(data, Mapping):
            raise ExemptionsError(f"{path}: a mapping of actions and events")
        unknown = set(data) - {"actions", "events"}
        if unknown:
            raise ExemptionsError(
                f"{path}: unknown sections {sorted(unknown)} (other than actions, events)"
            )
        actions: dict[str, str] = {}
        for service, names in (data.get("actions") or {}).items():
            if not isinstance(names, Mapping):
                raise ExemptionsError(
                    f"actions.{service}: a mapping of action names to reasons"
                )
            for name, reason in names.items():
                qualified = f"{service}:{name}"
                actions[qualified] = _reason(qualified, reason)
        events: dict[str, str] = {}
        section = data.get("events") or {}
        if not isinstance(section, Mapping):
            raise ExemptionsError("events: a mapping of event types to reasons")
        for name, reason in section.items():
            iri = _expand(str(name))
            if iri in events:
                raise ExemptionsError(f"events: duplicate key {name!r}")
            events[iri] = _reason(str(name), reason)
        return cls(actions=actions, events=events)


@dataclass(frozen=True)
class Coverage:
    """What the gate found. ``gaps`` empty: it passes."""

    actions_checked: tuple[str, ...]
    actions_covered: tuple[str, ...]
    actions_exempt: Mapping[str, str]
    events_checked: tuple[str, ...]
    events_linked: tuple[str, ...]
    events_exempt: Mapping[str, str]
    gaps: tuple[str, ...]

    @staticmethod
    def by_reason(exempt: Mapping[str, str]) -> dict[str, list[str]]:
        """The names exempt for each reason, the most used reason first."""
        found: dict[str, list[str]] = {}
        for name, reason in sorted(exempt.items()):
            found.setdefault(reason, []).append(name)
        return dict(sorted(found.items(), key=lambda item: (-len(item[1]), item[0])))

    def summary(self) -> str:
        """The counts, and the exemptions by reason: what a reviewer reads."""
        lines = [
            (
                f"Write and admin actions: {len(self.actions_checked)} checked, "
                f"{len(self.actions_covered)} covered by a domain event, "
                f"{len(self.actions_exempt)} exempt."
            ),
        ]
        for reason, names in self.by_reason(self.actions_exempt).items():
            lines.append(f"  {len(names):4d}  {reason}")
        lines.append(
            f"Event types: {len(self.events_checked)} checked, "
            f"{len(self.events_linked)} linked to an action, "
            f"{len(self.events_exempt)} exempt."
        )
        for reason, names in self.by_reason(self.events_exempt).items():
            lines.append(f"  {len(names):4d}  {reason}")
        lines.append(f"Gaps: {len(self.gaps)}.")
        lines += [f"  - {gap}" for gap in self.gaps]
        return "\n".join(lines)


def log_process_types(graph: Graph) -> set[str]:
    """Every ``abi:LogProcess`` class in ``graph``, its subclasses' subclasses
    included, ``abi:LogProcess`` itself not."""
    rows = graph.query(
        "SELECT DISTINCT ?event WHERE { ?event "
        f"<http://www.w3.org/2000/01/rdf-schema#subClassOf>+ <{LOG_PROCESS}> }}"
    )
    return {str(cast(ResultRow, row)[0]) for row in rows} - {LOG_PROCESS}


def _realized(graph: Graph) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for event, action in graph.subject_objects(URIRef(REALIZES_ACTION)):
        found.setdefault(str(event), set()).add(str(action))
    return found


def coverage(
    catalogs: Iterable[ActionCatalog],
    graph: Graph,
    exemptions: Exemptions,
    *,
    published: Iterable[str] = (),
) -> Coverage:
    """Check ``catalogs`` against the event types of ``graph`` (and those
    ``published`` from code with no ``abi:LogProcess`` class in an event
    ontology), letting ``exemptions`` through."""
    catalogs = tuple(catalogs)
    gaps: list[str] = []
    known_events = log_process_types(graph) | set(published)
    realized = _realized(graph)
    registered = {action_iri(c.service, a.name) for c in catalogs for a in c.actions}

    # Actions.
    checked: list[str] = []
    covered: list[str] = []
    levels: dict[str, str] = {}
    for catalog in sorted(catalogs, key=lambda c: c.service):
        for spec in sorted(catalog.actions, key=lambda a: a.name):
            name = catalog.qualified(spec.name)
            for event in spec.events:
                if event not in known_events:
                    gaps.append(
                        f"action {name} names {event}, which no loaded event "
                        "ontology defines as an abi:LogProcess"
                    )
            if spec.level not in COVERED_LEVELS:
                continue
            checked.append(name)
            levels[name] = spec.level
            if set(spec.events) - GENERIC_RECORDS:
                covered.append(name)
    for name in checked:
        if name in covered or name in exemptions.actions:
            continue
        gaps.append(
            f"action {name} ({levels[name]}) names no event type: add one to its "
            "ActionSpec.events, or exempt it with a reason"
        )
    actions_exempt: dict[str, str] = {}
    for name, reason in sorted(exemptions.actions.items()):
        if name not in levels:
            gaps.append(
                f"stale exemption: {name} is no registered write or admin action"
            )
        elif name in covered:
            gaps.append(
                f"stale exemption: action {name} names an event type now, "
                "remove its exemption"
            )
        else:
            actions_exempt[name] = reason
        if not reason.strip():
            gaps.append(f"exemption of {name} gives no reason")

    # Event types.
    linked: list[str] = []
    for event in sorted(known_events):
        actions = realized.get(event, set())
        for action in sorted(actions - registered):
            gaps.append(
                f"event type {event} realizes {action}, "
                "which no registered catalog declares"
            )
        if actions:
            linked.append(event)
        elif event not in exemptions.events:
            gaps.append(
                f"event type {event} declares no abi:realizesAction: link it to the "
                "actions it records, or exempt it with a reason"
            )
    events_exempt: dict[str, str] = {}
    for event, reason in sorted(exemptions.events.items()):
        if event not in known_events:
            gaps.append(
                f"stale exemption: {event} is no loaded or published event type"
            )
        elif event in linked:
            gaps.append(
                f"stale exemption: event type {event} realizes an action now, "
                "remove its exemption"
            )
        else:
            events_exempt[event] = reason
        if not reason.strip():
            gaps.append(f"exemption of {event} gives no reason")

    return Coverage(
        actions_checked=tuple(checked),
        actions_covered=tuple(covered),
        actions_exempt=actions_exempt,
        events_checked=tuple(sorted(known_events)),
        events_linked=tuple(linked),
        events_exempt=events_exempt,
        gaps=tuple(gaps),
    )


def find_module_catalogs(
    packages: Mapping[str, Sequence[str | Path]],
) -> list[tuple[ActionCatalog, list[Path]]]:
    """The catalogs modules declare (``iam_catalog.yaml`` beside a module class)
    under ``packages`` (a package name and its directories), each with the event
    ontologies beside it (``ontologies/**/*EventOntology.ttl``). A module's key is
    its package path, as ``Module.module_key`` names it."""
    from naas_abi_core.services.iam.module_scopes import (
        CATALOG_FILE,
        load_module_catalog,
    )

    found: list[tuple[ActionCatalog, list[Path]]] = []
    for package, directories in sorted(packages.items()):
        for directory in directories:
            root = Path(directory)
            for current, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in _SKIPPED_DIRS)
                if CATALOG_FILE not in files:
                    continue
                here = Path(current)
                module = ".".join((package, *here.relative_to(root).parts))
                catalog = load_module_catalog(here, module)
                if catalog is None:
                    continue
                ontologies = sorted((here / "ontologies").glob("**/*EventOntology.ttl"))
                found.append((catalog, ontologies))
    return found
