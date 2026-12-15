"""The Activity page's facets (actor, service, workspace, type) as event store filters.

The Events tab narrows the log on the server: each facet it filters on becomes a filter of
the event store (``EventFilter``: ``$or``, ``$and``, ``$not``, ``$type``), so a page of
events is the last N that match, not N read and then thinned in the browser.

Each facet reads an event as the rest of the page does, and the filters are built to agree:

- its **actor** is ``actor_id`` (the call's IAM principal id, #1864), else ``actor_user_id``,
  else ``user_id`` (events recorded before) (``summary.actor_of``);
- its **service** is the first segment of its type under the ABI namespace, else
  ``platform`` (``summary.service_of``). A service is a prefix of the type, plus the types
  ``SERVICE_OF_TYPE`` gives it (IAM's action records are ``iam``'s); ``platform`` is the
  known types without one, listed;
- its **workspace** is the one it is about (``target_workspace_id``), else the one of the
  container it happened in (``actor_container``), else the id events recorded before
  container paths (``actor_workspace_id``, then ``workspace_id``) (``summary.event_workspace``).
  A container names a workspace when it ends in its step: containers end there (nothing
  is a container below a workspace), so "names one" is "holds a workspace step".

A facet holds the values an event may have (``any``: one of them) and the ones it may not
(``none``). Facets combine with AND.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
    ABI_NAMESPACE,
    ACTOR_KEYS,
    PLATFORM_SERVICE,
    SERVICE_OF_TYPE,
    WORKSPACE_KEYS,
    event_workspace,
    service_of,
)

WORKSPACE_STEP = "nexus:workspace/"


@dataclass(frozen=True)
class Facet:
    """The values an event's facet may take (any of them) and the ones it may not."""

    any: tuple[str, ...] = ()
    none: tuple[str, ...] = ()

    @classmethod
    def of(cls, any: Iterable[str] | None = None, none: Iterable[str] | None = None) -> Facet:
        def clean(values: Iterable[str] | None) -> tuple[str, ...]:
            return tuple(dict.fromkeys(v.strip() for v in values or () if v and v.strip()))

        return cls(clean(any), clean(none))

    def __bool__(self) -> bool:
        return bool(self.any or self.none)


@dataclass(frozen=True)
class Facets:
    actor: Facet = field(default_factory=Facet)
    service: Facet = field(default_factory=Facet)
    workspace: Facet = field(default_factory=Facet)
    type: Facet = field(default_factory=Facet)

    def __bool__(self) -> bool:
        return bool(self.actor or self.service or self.workspace or self.type)


def _present(key: str) -> dict[str, Any]:
    """The key holds a value (not missing, not blank)."""
    return {key: {"exists": True, "ne": ""}}


def actor_filter(ids: Sequence[str]) -> dict[str, Any]:
    """The event's actor is one of ``ids``: the first of ``ACTOR_KEYS`` it holds."""
    branches: list[dict[str, Any]] = []
    for index, key in enumerate(ACTOR_KEYS):
        branch: dict[str, Any] = {key: {"in": list(ids)}}
        if index:
            branch["$not"] = {"$or": [_present(k) for k in ACTOR_KEYS[:index]]}
        branches.append(branch)
    return {"$or": branches}


def service_filter(services: Sequence[str], known_types: Iterable[str]) -> dict[str, Any]:
    """The event's service is one of ``services``: a named one is its types' prefix,
    ``platform`` the known types of none (``known_types``: every type the log holds)."""
    branches: list[dict[str, Any]] = []
    for service in services:
        if service == PLATFORM_SERVICE:
            continue
        branches.append({"$type": {"prefix": f"{ABI_NAMESPACE}{service}/"}})
        own = sorted(t for t, s in SERVICE_OF_TYPE.items() if s == service)
        if own:
            branches.append({"$type": {"in": own}})
    if PLATFORM_SERVICE in services:
        platform = sorted({t for t in known_types if service_of(t) == PLATFORM_SERVICE})
        branches.append({"$type": {"in": platform}})
    return {"$or": branches}


def workspace_filter(ids: Sequence[str]) -> dict[str, Any]:
    """The event's workspace (``event_workspace``) is one of ``ids``."""
    target, container, actor_workspace, legacy = WORKSPACE_KEYS
    ids = list(ids)
    names_one = {container: {"contains": WORKSPACE_STEP}}
    return {
        "$or": [
            {target: {"in": ids}},
            {
                "$not": _present(target),
                "$or": [{container: {"suffix": f"{WORKSPACE_STEP}{w}"}} for w in ids],
            },
            {"$not": {"$or": [_present(target), names_one]}, actor_workspace: {"in": ids}},
            {
                "$not": {"$or": [_present(target), names_one, _present(actor_workspace)]},
                legacy: {"in": ids},
            },
        ]
    }


def type_filter(types: Sequence[str]) -> dict[str, Any]:
    return {"$type": {"in": list(types)}}


def facet_filter(facets: Facets, known_types: Iterable[str] = ()) -> dict[str, Any] | None:
    """The store filter of ``facets``; None when they narrow nothing."""
    known = list(known_types)
    builders = {
        "actor": actor_filter,
        "service": lambda values: service_filter(values, known),
        "workspace": workspace_filter,
        "type": type_filter,
    }
    parts: list[dict[str, Any]] = []
    for name, build in builders.items():
        facet: Facet = getattr(facets, name)
        if facet.any:
            parts.append(build(facet.any))
        if facet.none:
            parts.append({"$not": build(facet.none)})
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else {"$and": parts}


__all__ = [
    "Facet",
    "Facets",
    "actor_filter",
    "event_workspace",
    "facet_filter",
    "service_filter",
    "type_filter",
    "workspace_filter",
]
