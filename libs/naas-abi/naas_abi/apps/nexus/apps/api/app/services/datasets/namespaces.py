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
placeholder, ``{workspace}`` or ``{user}`` (``datasets/owners.py``): a template also
declares whose its namespaces are. ``label`` and ``description`` are what the Datasets
pages show of the namespaces it names (``about``); a namespace two entries name takes the
first that says it, an exact name before a pattern or a template.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase

from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import (
    PLACEHOLDERS,
    OwnerTemplate,
)

_PATTERN = re.compile(r"^[A-Za-z_*][A-Za-z0-9_*]*$")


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

    @property
    def template(self) -> OwnerTemplate | None:
        """The owner template it is, if it names a placeholder."""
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


def about(namespace: str, entries: Sequence[NamespaceEntry]) -> About:
    """What the entries say of ``namespace``: each of label and description from the
    first entry that says it, exact names first."""
    label: str | None = None
    description: str | None = None
    ordered = [e for e in entries if e.exact] + [e for e in entries if not e.exact]
    for entry in ordered:
        if not entry.names(namespace):
            continue
        label = label or entry.label
        description = description or entry.description
        if label and description:
            break
    return About(label, description)


def configured() -> tuple[NamespaceEntry, ...]:
    """The deployment's entries (``settings.dataset_namespaces``)."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    return entries_of(settings.dataset_namespaces)


def about_all(namespaces: Iterable[str]) -> dict[str, About]:
    """What the deployment says of each namespace (those it says nothing of left out)."""
    entries = configured()
    if not entries:
        return {}
    found = {ns: about(ns, entries) for ns in dict.fromkeys(namespaces)}
    return {ns: a for ns, a in found.items() if a.label or a.description}


__all__ = [
    "About",
    "NamespaceEntry",
    "about",
    "about_all",
    "check_name",
    "configured",
    "entries_of",
    "owner_templates",
]
