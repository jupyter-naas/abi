"""Who wrote a note or made a change, by name: the people of a task's notes and history.

The work service records who acted by id (``by_id``: the call's user, an IAM principal
id). It keeps no person's name: a user's principal has none, so its ``by_name`` is the
id again, and a name kept there would stay the old one after a rename. Each read of the
notes and the history names the people of its answer as Nexus names them now, in one
read of Nexus's users for all their ids:

* a person who holds a role in the task's workspace (theirs, their organization's, or a
  platform admin's) is named (their name, else their email), for a caller who may list
  the workspace's members (``ListWorkspaceMembers``);
* any other person (one who left, one of another workspace) has ``by_name`` null: the
  page says "A person".

``by_you`` marks the caller's own lines (``by_id`` is the subject of the call): the page
says "You". The page knows its user's Nexus id, which is not always their principal.

A principal is a Nexus user whose ``id`` or ``principal_id`` it is, or, for a user of
the built-in login, whose ``id`` IAM keeps as its subject. An id that is no Nexus user
(a service account) keeps the name that the service recorded, unless that name is only
the id. A failure to read the names never fails the read: its people show unnamed.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from fastapi import Depends
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.iam import authz, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
    MEMBERSHIPS,
    is_user_principal_id,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.workspaces__primary_adapter__FastAPI import (  # noqa: E501
    get_workspace_service,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, ResourceNotFoundError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Person:
    """A Nexus user, as the names read them."""

    id: str
    principal_id: str | None
    name: str | None
    email: str | None

    @property
    def label(self) -> str | None:
        return (self.name or "").strip() or (self.email or "").strip() or None


class People(Protocol):
    async def __call__(self, ids: Sequence[str]) -> list[Person]:
        """The users whose ``id`` or ``principal_id`` is one of ``ids``."""
        ...


class SqlPeople:
    """Nexus's ``users`` table, without the deleted accounts (their row stays as the
    author of what they wrote, their email released): a deleted person is not named."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def __call__(self, ids: Sequence[str]) -> list[Person]:
        if not ids:
            return []
        rows = await self._db.execute(
            select(UserModel.id, UserModel.principal_id, UserModel.name, UserModel.email).where(
                or_(UserModel.id.in_(ids), UserModel.principal_id.in_(ids)),
                UserModel.deleted_at.is_(None),
            )
        )
        return [Person(r.id, r.principal_id, r.name, r.email) for r in rows]


def _subjects(principal_ids: Sequence[str]) -> dict[str, str]:
    """The Nexus id IAM keeps for each user principal (its subject for the built-in
    login, else the principal itself); one that IAM does not know is left out."""
    iam = runtime.iam()
    found: dict[str, str] = {}
    for principal_id in principal_ids:
        try:
            found[principal_id] = MEMBERSHIPS._user_id(iam, principal_id)
        except (IAMNotFoundError, ResourceNotFoundError):
            continue
    return found


class _ByPerson(Protocol):
    by_id: str | None
    by_name: str | None
    by_you: bool

    def model_copy(self, *, update: dict[str, Any] | None = None, deep: bool = False) -> Any: ...


M = TypeVar("M", bound=_ByPerson)


class PeopleNames:
    """The names of the people a task's answer names, as one caller may read them."""

    def __init__(self, people: People, workspaces: WorkspaceService) -> None:
        self._people = people
        self._workspaces = workspaces

    async def __call__(
        self, user: Any, workspace_id: str, ids: Iterable[str | None]
    ) -> dict[str, str | None]:
        """``{id: name}`` for each of ``ids`` that is a Nexus user: their name, or None for
        one the caller may not see. An id that is no user is left out."""
        wanted = sorted({one for one in ids if one})
        if not wanted:
            return {}
        try:
            return await self._read(user, workspace_id, wanted)
        except Exception:  # noqa: BLE001 - the names are a hint: the read goes on without them
            logger.warning(
                "work: the people of a task in %s were not named", workspace_id, exc_info=True
            )
            return {}

    async def _read(self, user: Any, workspace_id: str, ids: list[str]) -> dict[str, str | None]:
        found = self._match(ids, await self._people(ids))
        # IAM is asked only for the user principals the users table does not name: users of
        # the built-in login, whose Nexus id is their principal's subject.
        rest = [one for one in ids if one not in found and is_user_principal_id(one)]
        subjects = await run_in_threadpool(_subjects, rest) if rest else {}
        if subjects:
            rows = await self._people(sorted(set(subjects.values())))
            by_id = {row.id: row for row in rows}
            for one, subject in subjects.items():
                if subject in by_id:
                    found[one] = by_id[subject]
        if not found:
            return {}
        seen: set[str] = set()
        if await authz.AUTHZ.allowed(
            "ListWorkspaceMembers", user=user, workspace=workspace_id, id="-"
        ):
            # Both of a linked user's ids: IAM names a platform admin by one or the other.
            members = {key for row in found.values() for key in _keys(row)}
            seen = set(await self._workspaces.roles_in(workspace_id, sorted(members)))
        return {
            one: (row.label if seen.intersection(_keys(row)) else None)
            for one, row in found.items()
        }

    @staticmethod
    def _match(ids: Sequence[str], rows: Sequence[Person]) -> dict[str, Person]:
        by_id = {row.id: row for row in rows}
        by_principal = {row.principal_id: row for row in rows if row.principal_id}
        found: dict[str, Person] = {}
        for one in ids:
            row = by_principal.get(one) or by_id.get(one)
            if row is not None:
                found[one] = row
        return found


def _keys(row: Person) -> set[str]:
    """The ids a person's roles may be read by: their Nexus id and their principal."""
    return {row.id, *([row.principal_id] if row.principal_id else [])}


def get_people_names(
    db: AsyncSession = Depends(get_db),
    workspaces: WorkspaceService = Depends(get_workspace_service),
) -> PeopleNames:
    return PeopleNames(SqlPeople(db), workspaces)


def named(items: Sequence[M], names: dict[str, str | None], caller: str | None = None) -> list[M]:
    """``items`` with each person's name from ``names``; a name that is only the id of
    someone not in ``names`` becomes null. ``caller``: the call's subject, whose lines
    are ``by_you`` (the call's own when not given)."""
    me = caller if caller is not None else call_subject()
    found: list[M] = []
    for item in items:
        update: dict[str, Any] = {"by_you": item.by_id is not None and item.by_id == me}
        if item.by_id is not None and item.by_id in names:
            update["by_name"] = names[item.by_id]
        elif item.by_name is not None and item.by_name == item.by_id:
            update["by_name"] = None
        found.append(item.model_copy(update=update))
    return found
