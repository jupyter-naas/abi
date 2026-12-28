"""What the deployment declares of the dataset namespaces its modules write (#1935).

One setting, ``dataset_namespaces``, says for each namespace a module writes whose it is
and what it holds, whatever store the dataset service runs on (nothing is written to the
store: the declaration is the deployment's)::

    dataset_namespaces:
      - name: crm                                  # one namespace
        label: CRM
        description: Accounts and opportunities, refreshed nightly.
      - name: market_*                             # a pattern
        description: Market data a module downloads.
      - name: people__ws_{workspace}_*             # each workspace's own namespaces
        label: People
        description: The people a workspace follows.
      - people__user_{user}                        # each person's own (a name alone)

An entry is a namespace, a pattern (``*`` matches any rest), or an owner template with one
placeholder, ``{workspace}``, ``{workspace_slug}`` or ``{user}`` (``datasets/owners.py``): a
template also declares whose its namespaces are. ``label`` and ``description`` are what the
Datasets pages show of the namespaces it names (``about``).

A module that chooses its namespaces as it writes them records them in a table of its own,
which the deployment names (``dataset_namespace_registries``)::

    dataset_namespace_registries:
      - namespace: people_registry
        table: graph_namespaces

Nexus reads the columns ``namespace``, ``label`` and ``description`` of each (any other is
ignored) through the dataset service as itself (``api``), not as the caller, at most once per
``RegistryCache.ttl``; a registry it cannot read says nothing, and the config still does.
Reading a registry shows no namespace: what a workspace sees is still its own, shared and
given ones (``datasets/access.py``), the registry's namespace included.

Each of label and description comes from the first that says it: an exact entry of the
config, then a registry's row, then a pattern or a template of the config.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import cached_property
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import (
    PLACEHOLDERS,
    OwnerTemplate,
)

_PATTERN = re.compile(r"^[A-Za-z_*][A-Za-z0-9_*]*$")
_log = logging.getLogger(__name__)
# The rows a registry is read for, at most.
REGISTRY_ROWS = 5_000


def check_name(text: str) -> str:
    """``text`` when it is a namespace, a pattern or an owner template; ``ValueError``
    otherwise."""
    if not isinstance(text, str) or not text:
        raise ValueError(f"{text!r}: a namespace, a pattern or a template")
    if any(placeholder in text for placeholder in PLACEHOLDERS):
        OwnerTemplate.parse(text)
        return text
    if not _PATTERN.fullmatch(text):
        raise ValueError(f"{text!r}: a namespace (letters, digits, '_') or a pattern ('*')")
    return text


@dataclass(frozen=True)
class About:
    """What the Datasets pages say of a namespace."""

    label: str | None = None
    description: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"label": self.label, "description": self.description}


@dataclass(frozen=True)
class NamespaceEntry:
    """One entry of ``dataset_namespaces``."""

    name: str
    label: str | None = None
    description: str | None = None

    @cached_property
    def template(self) -> OwnerTemplate | None:
        """The owner template it is, if it names a placeholder (parsed once)."""
        if any(placeholder in self.name for placeholder in PLACEHOLDERS):
            return OwnerTemplate.parse(self.name)
        return None

    @property
    def exact(self) -> bool:
        return self.template is None and "*" not in self.name

    def names(self, namespace: str) -> bool:
        """Whether it names ``namespace`` (a template's placeholder as any id)."""
        key = namespace.lower()
        template = self.template
        if template is not None:
            return key.startswith(template.prefix) and any(
                fnmatchcase(key[end:], template.suffix)
                for end in range(len(template.prefix) + 1, len(key) + 1)
            )
        return fnmatchcase(key, self.name.lower())


def entries_of(raw: Iterable[object]) -> tuple[NamespaceEntry, ...]:
    """The entries of the setting (its models, dicts or plain names)."""
    found: list[NamespaceEntry] = []
    for item in raw:
        if isinstance(item, str):
            found.append(NamespaceEntry(check_name(item)))
            continue
        fields = item if isinstance(item, dict) else vars(item) if hasattr(item, "__dict__") else {}
        found.append(
            NamespaceEntry(
                check_name(str(fields.get("name"))),
                label=fields.get("label") or None,
                description=fields.get("description") or None,
            )
        )
    return tuple(found)


def owner_templates(entries: Sequence[NamespaceEntry]) -> tuple[OwnerTemplate, ...]:
    """The owner templates among the entries, in order."""
    return tuple(t for t in (entry.template for entry in entries) if t is not None)


def about(
    namespace: str,
    entries: Sequence[NamespaceEntry],
    registered: Mapping[str, About] | None = None,
) -> About:
    """What is said of ``namespace``: each of label and description from the first that
    says it, an exact entry, then a registry's row (``registered``, by lower-case name),
    then a pattern or a template."""
    sayers: list[About] = [
        About(e.label, e.description) for e in entries if e.exact and e.names(namespace)
    ]
    row = (registered or {}).get(namespace.lower())
    if row is not None:
        sayers.append(row)
    sayers += [About(e.label, e.description) for e in entries if not e.exact and e.names(namespace)]
    label = next((a.label for a in sayers if a.label), None)
    description = next((a.description for a in sayers if a.description), None)
    return About(label, description)


@dataclass(frozen=True)
class Registry:
    """A table a module records its namespaces in: ``namespace``, ``label``,
    ``description`` per row."""

    namespace: str
    table: str


RegistryRead = Callable[[Registry], Sequence[Mapping[str, Any]]]


def _text(value: Any) -> str | None:
    return str(value).strip() or None if value is not None else None


def registered_of(rows: Iterable[Mapping[str, Any]]) -> dict[str, About]:
    """What registry rows say, by lower-case namespace (the first row of each wins; a row
    without a namespace is ignored)."""
    found: dict[str, About] = {}
    for row in rows:
        namespace = _text(row.get("namespace"))
        if namespace is None or namespace.lower() in found:
            continue
        found[namespace.lower()] = About(_text(row.get("label")), _text(row.get("description")))
    return found


class RegistryCache:
    """The registries' rows, read again after ``ttl`` seconds; one that fails is left out
    (logged) until then."""

    def __init__(
        self,
        read: RegistryRead,
        *,
        ttl: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read = read
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._held: tuple[float, tuple[Registry, ...], dict[str, About]] | None = None

    def get(self, registries: Sequence[Registry]) -> dict[str, About]:
        key = tuple(registries)
        now = self._clock()
        with self._lock:
            if self._held is not None and self._held[1] == key and self._held[0] > now:
                return self._held[2]
        found: dict[str, About] = {}
        for registry in key:
            try:
                rows = self._read(registry)
            except Exception:  # noqa: BLE001 - best effort: the config still says its part
                _log.warning(
                    f"Dataset namespace registry {registry.namespace}.{registry.table} not read",
                    exc_info=True,
                )
                continue
            for namespace, said in registered_of(rows).items():
                found.setdefault(namespace, said)
        with self._lock:
            self._held = (now + self._ttl, key, found)
        return found


def registry_reader(dataset_of: Callable[[], Any]) -> RegistryRead:
    """Read a registry through the dataset service ``dataset_of`` answers (None: none), as
    Nexus's own account: the caller's rights play no part."""

    def read(registry: Registry) -> Sequence[Mapping[str, Any]]:
        from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
        from naas_abi_core.engine.call_context import as_service_account

        dataset = dataset_of()
        if dataset is None:
            return []
        table = registry.table.replace('"', '""')
        with as_service_account("api"):
            result = DatasetsService(dataset).query(
                f'SELECT * FROM "{table}"', namespace=registry.namespace, limit=REGISTRY_ROWS
            )
        return result.rows

    return read


def _engine_dataset() -> Any:
    from naas_abi import ABIModule

    services = ABIModule.get_instance().engine.services
    return services.dataset if services.dataset_available() else None


REGISTRIES = RegistryCache(registry_reader(_engine_dataset))


def configure_registry_reader(read: RegistryRead | None) -> RegistryRead:
    """Read the registries with ``read`` (None: the engine's dataset service); answers the
    reader it replaces. Forgets what was read."""
    global REGISTRIES
    previous = REGISTRIES._read
    REGISTRIES = RegistryCache(read or registry_reader(_engine_dataset))
    return previous


def configured_registries() -> tuple[Registry, ...]:
    """The deployment's registries (``settings.dataset_namespace_registries``)."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    return tuple(
        Registry(str(item.namespace), str(item.table))
        for item in getattr(settings, "dataset_namespace_registries", ())
    )


def configured() -> tuple[NamespaceEntry, ...]:
    """The deployment's entries (``settings.dataset_namespaces``)."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    return entries_of(settings.dataset_namespaces)


def about_all(namespaces: Iterable[str]) -> dict[str, About]:
    """What the deployment and its registries say of each namespace (those nothing is said
    of left out). Blocking: it may read the registries."""
    entries = configured()
    registries = configured_registries()
    if not entries and not registries:
        return {}
    registered = REGISTRIES.get(registries) if registries else {}
    found = {ns: about(ns, entries, registered) for ns in dict.fromkeys(namespaces)}
    return {ns: a for ns, a in found.items() if a.label or a.description}


__all__ = [
    "REGISTRIES",
    "About",
    "NamespaceEntry",
    "Registry",
    "RegistryCache",
    "about",
    "about_all",
    "check_name",
    "configure_registry_reader",
    "configured",
    "configured_registries",
    "entries_of",
    "owner_templates",
    "registered_of",
    "registry_reader",
]
