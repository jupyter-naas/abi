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
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.datasets import OWN
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi_core.engine.nats_auth import CONNECTION_AUDIENCE
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    KeyRecord,
)

DATASETS = "datasets"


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

    def scope(self, container: str) -> tuple[dict[str, Any], ...]:
        """Reading this table and nothing else, for Nexus and for the kernel. Nexus asks
        about its workspace's own namespaces as one (``dataset/-``), so what separates two
        tables of one is the kernel's side here, and the key's ``resource``."""
        spelled = dict.fromkeys(
            (ns, name)
            for ns in (self.namespace, self.namespace.lower())
            for name in (self.name, self.name.lower())
        )
        namespaces = dict.fromkeys(ns for ns, _ in spelled)
        asked = [OWN, *namespaces, *([ns, name] for ns, name in spelled)]
        return (
            _allow(
                ["nexus:UseFeature"], [nexus_resource("feature", container=container, id=DATASETS)]
            ),
            _allow(["nexus:QueryDataset"], [nexus_resource("dataset", id=id) for id in asked]),
            _allow(
                ["dataset:Describe", "dataset:Query", "dataset:QueryStream"],
                # Wherever its namespace is placed: a workspace's container or the platform.
                [f"abi:*dataset:dataset/{self.namespace}/{self.name}"],
            ),
        )


def _allow(actions: list[str], resources: list[str]) -> dict[str, Any]:
    return {"effect": "Allow", "actions": actions, "resources": resources}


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
            key=lambda c: c.created_at or datetime.min.replace(tzinfo=UTC),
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
        made = self._make(user_id, table, container)
        for old in same:
            self._revoke(user_id, old.id)
        return made

    def regenerate(
        self, user_id: str, connection_id: str, container: str
    ) -> tuple[Connection, str]:
        """A new password for the same table, for a year; the old one stops now."""
        old = self.get(user_id, connection_id)
        try:
            made = self._make(user_id, old.table, container)
        except IAMConflictError:
            # At the limit: the old one gives its place.
            self._revoke(user_id, old.id)
            return self._make(user_id, old.table, container)
        self._revoke(user_id, old.id)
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
                scope=table.scope(container),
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
