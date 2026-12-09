"""Whose a dataset namespace is: a workspace's, a person's, or nobody's (#1935).

A namespace is a workspace's **own** when:

* the kernel placed it in the workspace's container (``dataset:namespace/<ns>``, IAM's
  placements): the first table of a new namespace is placed in the container of the call
  that creates it, so a table created from a workspace (``CreateDatasetTable``, which runs
  in the workspace's container) places its new namespace there, and a module or kernel
  writer that creates its first table ``inside`` a workspace's container, or puts the
  placement itself (``iam:PutPlacement``), places it explicitly;
* or the deployment declares it so (an entry of ``dataset_namespaces`` with a placeholder,
  ``datasets/namespaces.py``): a template naming the
  namespaces a module writes for each workspace (``{workspace}``) or each person
  (``{user}``), for a module whose jobs write them at the platform (a job reaches the
  platform's namespaces only, so it cannot place them in a workspace).

A template is the namespace with one placeholder, ``{workspace}`` (the workspace's id
without its ``ws-`` prefix) or ``{user}`` (the person's id), each in lower case with any
character a namespace cannot hold as ``_``; ``*`` matches any rest. For example
``people__ws_{workspace}_*`` and ``people__user_{user}_*``. Names are matched in lower case;
when several ids fit, the longest wins (``ws-acme-eu`` before ``ws-acme`` for
``people__ws_acme_eu_people``). A placement wins over a template.

A person's own namespace is used by that person alone, in any workspace where they use
Datasets; a workspace's own by its people. Nothing else here: what a workspace is given or
shares is its offer's and the deployment's (``datasets/access.py``).
"""

from __future__ import annotations

import re
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Literal

OwnerKind = Literal["workspace", "user"]
PLACEHOLDERS: dict[str, OwnerKind] = {"{workspace}": "workspace", "{user}": "user"}
_NOT_IDENTIFIER = re.compile(r"[^a-z0-9_]")
_TEMPLATE_TEXT = re.compile(r"^[A-Za-z0-9_*{}]+$")


@dataclass(frozen=True)
class Owner:
    """A namespace's owner: a workspace (by id) or a person (by user id)."""

    kind: OwnerKind
    id: str


def token(kind: OwnerKind, owner_id: str) -> str:
    """How a template spells an owner's id in a namespace."""
    text = owner_id.lower()
    if kind == "workspace":
        text = text.removeprefix("ws-")
    return _NOT_IDENTIFIER.sub("_", text)


@dataclass(frozen=True)
class OwnerTemplate:
    """``<prefix>{workspace|user}<suffix>``: the suffix may hold ``*``."""

    kind: OwnerKind
    prefix: str
    suffix: str

    @classmethod
    def parse(cls, text: str) -> OwnerTemplate:
        """``ValueError`` unless ``text`` has exactly one placeholder, a namespace's
        characters and ``*`` (after the placeholder only)."""
        if not isinstance(text, str) or not _TEMPLATE_TEXT.fullmatch(text):
            raise ValueError(f"{text!r}: a namespace with {{workspace}} or {{user}}")
        found = [(p, k) for p, k in PLACEHOLDERS.items() if p in text]
        if len(found) != 1 or text.count(found[0][0]) != 1:
            raise ValueError(f"{text!r}: exactly one of {{workspace}} or {{user}}")
        placeholder, kind = found[0]
        prefix, _, suffix = text.partition(placeholder)
        if "*" in prefix or "{" in prefix + suffix or "}" in prefix + suffix:
            raise ValueError(f"{text!r}: '*' only after the placeholder")
        return cls(kind, prefix.lower(), suffix.lower())

    def owner_id(self, namespace: str, tokens: Mapping[str, str]) -> str | None:
        """The id (of ``tokens``: ``{token: id}``) whose namespace this is; the longest
        token that fits wins."""
        name = namespace.lower()
        if not name.startswith(self.prefix):
            return None
        rest = name[len(self.prefix) :]
        for end in range(len(rest), 0, -1):
            found = tokens.get(rest[:end])
            if found is not None and fnmatchcase(rest[end:], self.suffix):
                return found
        return None


def parse_templates(texts: Iterable[str]) -> tuple[OwnerTemplate, ...]:
    return tuple(OwnerTemplate.parse(text) for text in texts)


def declared_owner(
    namespace: str,
    templates: Sequence[OwnerTemplate],
    *,
    workspaces: Iterable[str] = (),
    users: Iterable[str] = (),
) -> Owner | None:
    """The owner the first template that fits declares; None when none does."""
    tokens: dict[OwnerKind, dict[str, str]] = {
        "workspace": {token("workspace", w): w for w in workspaces},
        "user": {token("user", u): u for u in users},
    }
    for template in templates:
        found = template.owner_id(namespace, tokens[template.kind])
        if found is not None:
            return Owner(template.kind, found)
    return None


class NamespaceOwnersPort(ABC):
    """Where each namespace lives and whose it is."""

    @abstractmethod
    async def placements(self, namespaces: Iterable[str]) -> dict[str, str | None]:
        """The container IAM placed each namespace in (``abi:`` for the platform); None
        for one never created (no placement)."""

    @abstractmethod
    async def owners(self, namespaces: Iterable[str]) -> dict[str, Owner | None]:
        """Each namespace's owner: the workspace it is placed in, else the one a template
        declares; None for nobody's."""


class IamNamespaceOwners(NamespaceOwnersPort):
    """IAM's placements of the kernel's ``dataset`` service, and the deployment's
    templates (``settings.dataset_namespaces``) over the ids Nexus records (read
    again after ``ttl`` seconds)."""

    def __init__(self, *, ttl: float = 60.0) -> None:
        self._ttl = ttl
        self._ids: tuple[float, list[str], list[str]] | None = None

    async def placements(self, namespaces: Iterable[str]) -> dict[str, str | None]:
        from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
        from naas_abi_core.engine.call_context import as_service_account
        from naas_abi_core.services.dataset.iam_catalog import SERVICE as DATASET
        from naas_abi_core.services.iam.names import encode_id
        from starlette.concurrency import run_in_threadpool

        wanted = list(dict.fromkeys(namespaces))

        def read() -> dict[str, str | None]:
            with as_service_account("api"):
                held = {p.id_key: p.container for p in runtime.iam().list_placements(DATASET)}
            return {ns: held.get(encode_id([ns], "path")) for ns in wanted}

        return await run_in_threadpool(read)

    async def _known_ids(self) -> tuple[list[str], list[str]]:
        now = time.monotonic()
        if self._ids is not None and self._ids[0] > now:
            return self._ids[1], self._ids[2]
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from sqlalchemy import text

        async with AsyncSessionLocal() as db:
            workspaces = [str(r[0]) for r in (await db.execute(text("SELECT id FROM workspaces")))]
            users = [str(r[0]) for r in (await db.execute(text("SELECT id FROM users")))]
        self._ids = (now + self._ttl, workspaces, users)
        return workspaces, users

    async def owners(self, namespaces: Iterable[str]) -> dict[str, Owner | None]:
        from naas_abi.apps.nexus.apps.api.app.services.datasets.namespaces import (
            configured,
            owner_templates,
        )
        from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_of

        wanted = list(dict.fromkeys(namespaces))
        placed = await self.placements(wanted)
        found: dict[str, Owner | None] = {}
        for ns in wanted:
            container = placed[ns]
            workspace = workspace_of(container) if container else None
            found[ns] = Owner("workspace", workspace) if workspace else None
        templates = owner_templates(configured())
        undeclared = [ns for ns in wanted if found[ns] is None]
        if templates and undeclared:
            workspaces, users = await self._known_ids()
            for ns in undeclared:
                found[ns] = declared_owner(ns, templates, workspaces=workspaces, users=users)
        return found


__all__ = [
    "PLACEHOLDERS",
    "IamNamespaceOwners",
    "NamespaceOwnersPort",
    "Owner",
    "OwnerTemplate",
    "declared_owner",
    "parse_templates",
    "token",
]
