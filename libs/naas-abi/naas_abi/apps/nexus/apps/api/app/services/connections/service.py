"""Connections: a person's tables read from Excel and Power BI (#2371).

A connection is a personal key of IAM made for one table: its audience is
``abi:delegated:connection``, its ``resource`` the table's address below ``/api/odata/``
(``datasets/<workspace>/<namespace>/<table>``) and its ``scope`` reading that table. Its value is
the password. So IAM keeps it (a hash, a year at most, fifty per person, last use), refuses it
once revoked, expired or its owner suspended, and nothing is stored here.

One password per table: connecting a table again finds the connection there is, without its
password, which only IAM's hash remembers.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.api_keys.service import (
    MAX_DAYS,
    ApiKeysUnavailable,
    acting_for,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.datasets.access import read_scope
from naas_abi_core.engine.nats_auth import CONNECTION_AUDIENCE
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    KeyRecord,
)

DATASETS = "datasets"
_NEVER = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class DatasetTable:
    """A table as a workspace reads it."""

    workspace_id: str
    namespace: str
    name: str

    @property
    def resource(self) -> str:
        """What the key is bound to, and the table's address below ``/api/odata/``."""
        return f"{DATASETS}/{self.workspace_id}/{self.namespace}/{self.name}"

    @classmethod
    def of(cls, resource: str | None) -> DatasetTable | None:
        parts = (resource or "").split("/")
        if len(parts) != 4 or parts[0] != DATASETS or not all(parts):
            return None
        return cls(*parts[1:])


@dataclass(frozen=True)
class Connection:
    id: str
    table: DatasetTable
    created_at: datetime | None
    expires_at: datetime | None
    last_read_at: datetime | None

    @property
    def expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= datetime.now(UTC)


class ConnectionService:
    def __init__(self, iam: Callable[[], Any | None] | None = None) -> None:
        self._iam = iam

    def _engine(self) -> Any:
        iam = (self._iam or credentials.IAM)()
        if iam is None:
            raise ApiKeysUnavailable("Connections need the engine's IAM")
        return iam

    def list(self, user_id: str) -> list[Connection]:
        """The person's connections, newest first, the expired ones included."""
        iam = self._engine()
        with acting_for(user_id):
            found = iam.list_keys(user_id)
        views = [_view(key) for key in found if key.revoked_at is None]
        return sorted(
            (view for view in views if view is not None),
            key=lambda c: c.created_at or _NEVER,
            reverse=True,
        )

    def get(self, user_id: str, connection_id: str) -> Connection:
        """``IAMNotFoundError`` for one that is not the person's connection."""
        for connection in self.list(user_id):
            if connection.id == connection_id:
                return connection
        raise IAMNotFoundError("Connection not found")

    def connect(
        self, user_id: str, table: DatasetTable, container: str
    ) -> tuple[Connection, str | None]:
        """The person's connection to ``table``, and its password when it was made now."""
        same = [c for c in self.list(user_id) if c.table == table]
        live = next((c for c in same if not c.expired), None)
        if live is not None:
            return live, None
        credentials.refuse_a_limited_credential("connect a table")
        made = self._make(user_id, table, container)
        for old in same:
            self._revoke(user_id, old.id)
        # Asked twice at once: the first made is the one, so one password opens the table.
        twins = [c for c in self.list(user_id) if c.table == table and not c.expired]
        first = min(twins, key=lambda c: (c.created_at or _NEVER, c.id), default=made[0])
        if first.id != made[0].id:
            self._revoke(user_id, made[0].id)
            return first, None
        return made

    def regenerate(self, user_id: str, old: Connection, container: str) -> tuple[Connection, str]:
        """A new password for the same table, for a year; the old one stops now."""
        credentials.refuse_a_limited_credential("connect a table")
        try:
            made = self._make(user_id, old.table, container)
        except IAMConflictError:
            if old.expired:
                raise  # it holds no place to give
            # At the limit: the old one gives its place.
            self._revoke(user_id, old.id)
            return self._make(user_id, old.table, container)
        try:
            self._revoke(user_id, old.id)
        except Exception:
            # The old one still works: the new one, which nobody has seen, goes.
            self._revoke(user_id, made[0].id)
            raise
        return made

    def delete(self, user_id: str, connection_id: str) -> None:
        self._revoke(user_id, self.get(user_id, connection_id).id)

    def _make(self, user_id: str, table: DatasetTable, container: str) -> tuple[Connection, str]:
        iam = self._engine()
        with acting_for(user_id):
            created = iam.create_key(
                user_id,
                description=f"{table.namespace}/{table.name}",
                audience=CONNECTION_AUDIENCE,
                resource=table.resource,
                scope=read_scope(container, table.namespace, table.name),
                expires_at=datetime.now(UTC) + timedelta(days=MAX_DAYS),
            )
        view = _view(created.record)
        assert view is not None
        return view, created.value

    def _revoke(self, user_id: str, key_id: str) -> None:
        with acting_for(user_id):
            self._engine().revoke_key(user_id, key_id)


def _view(key: KeyRecord) -> Connection | None:
    table = DatasetTable.of(key.resource) if key.audience == CONNECTION_AUDIENCE else None
    if table is None:
        return None
    return Connection(
        id=key.key_id,
        table=table,
        created_at=key.created_at,
        expires_at=key.expires_at,
        last_read_at=key.last_used_at,
    )
