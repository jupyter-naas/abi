"""``/api/iam/connections``: a person's own connections (``services/connections/service.py``).

Session-only, as every route under ``/api/iam/``: a connection's password makes no other.
IAM decides on the person's own keys, and ``datasets/access.py`` whether they read the table.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.api_keys.service import ApiKeysUnavailable
from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.secondary.datasets import (
    DatasetSource,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.port import FeedError, TableNotFound
from naas_abi.apps.nexus.apps.api.app.services.connections.service import (
    Connection,
    ConnectionService,
    DatasetTable,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets import access
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__dependencies import (  # noqa: E501
    get_dataset_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi.apps.nexus.apps.api.app.utils.public_urls import public_api_host
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    PermissionDeniedError,
)
from pydantic import BaseModel, Field

router = APIRouter()
_service = ConnectionService()
NO_TABLE = "Table not found"


def get_connection_service() -> ConnectionService:
    return _service


def feed_address(table: DatasetTable) -> str:
    """The table's address for Excel and Power BI: the API's public one, never the
    request's (a proxy may stand before it)."""
    return f"{(public_api_host() or settings.api_url).rstrip('/')}/api/odata/{table.resource}"


class ConnectionRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=200, pattern=r"^[^/?#%\s]+$")
    namespace: str = Field(..., max_length=200, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    table: str = Field(..., max_length=200, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")


class ConnectionResponse(BaseModel):
    id: str
    workspace_id: str
    namespace: str
    table: str
    address: str
    username: str
    created_at: datetime | None
    expires_at: datetime | None
    last_read_at: datetime | None
    expired: bool

    @classmethod
    def of(cls, connection: Connection, owner: User) -> ConnectionResponse:
        return cls(
            id=connection.id,
            workspace_id=connection.table.workspace_id,
            namespace=connection.table.namespace,
            table=connection.table.name,
            address=feed_address(connection.table),
            username=owner.email,
            created_at=connection.created_at,
            expires_at=connection.expires_at,
            last_read_at=connection.last_read_at,
            expired=connection.expired,
        )


class ConnectionMade(BaseModel):
    connection: ConnectionResponse
    password: str | None = Field(
        description="Shown this once: it is not stored. Null when the table was connected already."
    )


def _refusal(exc: Exception) -> HTTPException:
    if isinstance(exc, ApiKeysUnavailable):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, IAMConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, detail="Too many connections: delete one")
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Connection not found")


_REFUSED = (ApiKeysUnavailable, IAMConflictError, IAMNotFoundError, PermissionDeniedError)


async def _readable(user: User, asked: DatasetTable, dataset: DatasetService | None):
    """The table as it is stored and its workspace's container, for a person who reads it
    there: ``AuthzDenied`` or a 404 otherwise."""
    if dataset is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="No dataset service")
    await access.require_datasets(
        "QueryDataset",
        [(asked.namespace, asked.name)],
        user=user,
        workspace_id=asked.workspace_id,
    )
    source = DatasetSource(dataset, asked.namespace, asked.name)
    try:
        found = await run_in_threadpool(source.describe)
    except TableNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NO_TABLE) from None
    except FeedError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message) from exc
    container = await AUTHZ.container_of(asked.workspace_id)
    if container is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NO_TABLE)
    return DatasetTable(asked.workspace_id, asked.namespace, found.name), container


@router.get(
    "/connections",
    response_model=list[ConnectionResponse],
    dependencies=[declares("iam:ListKeys")],
)
async def list_connections(
    current_user: User = Depends(get_current_user_required),
    service: ConnectionService = Depends(get_connection_service),
) -> list[ConnectionResponse]:
    if viewing():
        return []  # the person's own, as their API keys
    try:
        found = await run_in_threadpool(service.list, current_user.id)
    except _REFUSED as exc:
        raise _refusal(exc) from exc
    return [ConnectionResponse.of(c, current_user) for c in found]


@router.post(
    "/connections",
    response_model=ConnectionMade,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "The table was connected already: no password"}},
    dependencies=[declares("iam:CreateKey")],
)
async def connect_table(
    body: ConnectionRequest,
    response: Response,
    current_user: User = Depends(get_current_user_required),
    service: ConnectionService = Depends(get_connection_service),
    dataset: DatasetService | None = Depends(get_dataset_service),
) -> ConnectionMade:
    asked = DatasetTable(body.workspace_id, body.namespace, body.table)
    table, container = await _readable(current_user, asked, dataset)
    try:
        connection, password = await run_in_threadpool(
            service.connect, current_user.id, table, container
        )
    except _REFUSED as exc:
        raise _refusal(exc) from exc
    if password is None:
        response.status_code = status.HTTP_200_OK
    response.headers["Cache-Control"] = "no-store"
    return ConnectionMade(
        connection=ConnectionResponse.of(connection, current_user), password=password
    )


@router.post(
    "/connections/{connection_id}/password",
    response_model=ConnectionMade,
    dependencies=[declares("iam:CreateKey")],
)
async def regenerate_password(
    connection_id: str,
    response: Response,
    current_user: User = Depends(get_current_user_required),
    service: ConnectionService = Depends(get_connection_service),
    dataset: DatasetService | None = Depends(get_dataset_service),
) -> ConnectionMade:
    try:
        old = await run_in_threadpool(service.get, current_user.id, connection_id)
        _, container = await _readable(current_user, old.table, dataset)
        connection, password = await run_in_threadpool(
            service.regenerate, current_user.id, connection_id, container
        )
    except _REFUSED as exc:
        raise _refusal(exc) from exc
    response.headers["Cache-Control"] = "no-store"
    return ConnectionMade(
        connection=ConnectionResponse.of(connection, current_user), password=password
    )


@router.delete(
    "/connections/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[declares("iam:RevokeKey")],
)
async def delete_connection(
    connection_id: str,
    current_user: User = Depends(get_current_user_required),
    service: ConnectionService = Depends(get_connection_service),
) -> None:
    try:
        await run_in_threadpool(service.delete, current_user.id, connection_id)
    except _REFUSED as exc:
        raise _refusal(exc) from exc
