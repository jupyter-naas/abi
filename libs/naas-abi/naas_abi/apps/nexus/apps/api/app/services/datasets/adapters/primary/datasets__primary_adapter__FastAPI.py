"""Datasets FastAPI primary adapter: the catalog, SQL, and CSV writes.

Reads are every workspace role's, of what the workspace uses (``access.py``: its own
namespaces, the shared ones and those its offer gives). Each route's guard decides the
workspace (the ``datasets`` feature and the caller's membership, on ``dataset/-``); the
route then asks ``access`` for the namespace and the dataset. Writes (create a table from
CSV, upload CSV, drop a table) are the workspace's owners' and admins' (``*DatasetTable``),
on a table the workspace uses or in a new namespace (``access.require_write``), which the
create places in the workspace; the kernel decides each write too. The CSV is the raw
request body (``text/csv``)."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets import access
from naas_abi.apps.nexus.apps.api.app.services.datasets import namespaces as namespace_about
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__dependencies import (  # noqa: E501
    get_datasets_service,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__schemas import (  # noqa: E501
    DatasetColumn,
    DatasetHistoryResponse,
    DatasetInfo,
    DatasetListResponse,
    DatasetNamespaceAbout,
    DatasetPartition,
    DatasetQueryRequest,
    DatasetQueryResponse,
    DatasetRowsResponse,
    DatasetSnapshot,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.csv_tables import MAX_CSV_BYTES
from naas_abi.apps.nexus.apps.api.app.services.datasets.datasets__schema import (
    DatasetCsvError,
    DatasetCsvTooLargeError,
    DatasetInfoData,
    DatasetQueryError,
    DatasetQueryResultData,
    DatasetQueryTimeoutError,
    DatasetServiceUnavailableError,
    InvalidDatasetIdentifierError,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.datasets import OWN
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from naas_abi_core.engine.call_context import inside
from naas_abi_core.services.dataset.DatasetPort import (
    DatasetAlreadyExistsError,
    DatasetNotFoundError,
    DatasetSnapshotNotFoundError,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

READ_ONLY = "This namespace is read-only in this workspace"

router = APIRouter(dependencies=[Depends(get_current_user_required)])


class DatasetsFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


def _to_info(value: DatasetInfoData, *, rows: int | None = None) -> DatasetInfo:
    return DatasetInfo(
        name=value.name,
        namespace=value.namespace,
        columns=[DatasetColumn(name=col.name, type=col.type) for col in value.columns],
        partitions=[
            DatasetPartition(column=part.column, transform=part.transform)
            for part in value.partitions
        ],
        primary_key=list(value.primary_key),
        snapshot_id=value.snapshot_id,
        location=value.location,
        rows=rows,
        updated_at=value.updated_at,
        size_bytes=value.size_bytes,
    )


def _to_query(value: DatasetQueryResultData) -> DatasetQueryResponse:
    return DatasetQueryResponse(
        columns=value.columns,
        rows=value.rows,
        truncated=value.truncated,
        limit=value.limit,
    )


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DatasetServiceUnavailableError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, DatasetNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DatasetSnapshotNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DatasetAlreadyExistsError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A table named {exc.name} already exists in {exc.namespace}",
        )
    if isinstance(exc, PermissionDeniedError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=READ_ONLY)
    if isinstance(exc, DatasetCsvTooLargeError):
        return HTTPException(status_code=413, detail=str(exc))
    if isinstance(exc, (DatasetQueryError, DatasetCsvError, InvalidDatasetIdentifierError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, NotImplementedError):
        return HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Not available for this dataset backend",
        )
    if isinstance(exc, DatasetQueryTimeoutError):
        return HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get(
    "/",
    response_model=DatasetListResponse,
    dependencies=[guard("ListDatasets", literal=OWN)],
)
async def list_datasets(
    workspace_id: str = Query(..., min_length=1, max_length=100),
    namespace: str | None = Query(default=None, max_length=128),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    items = await _visible(
        datasets_service, user=current_user, workspace_id=workspace_id, namespace=namespace
    )
    # Last change and size, read once the listing holds only the caller's tables.
    items = await asyncio.to_thread(datasets_service.with_stats, items)
    # No row counts here: a count reads every table, so ``/rows`` gives them per
    # namespace and the listing answers at once.
    # Off the loop: it may read the registries (cached).
    said = await asyncio.to_thread(namespace_about.about_all, [item.namespace for item in items])
    return DatasetListResponse(
        datasets=[_to_info(item) for item in items],
        total=len(items),
        namespaces=[
            DatasetNamespaceAbout(namespace=ns, **about.as_dict()) for ns, about in said.items()
        ],
    )


async def _visible(
    datasets_service: DatasetsService, *, user: User, workspace_id: str, namespace: str | None
) -> list[DatasetInfoData]:
    """The tables the caller may list in the workspace (``namespace``'s alone if given).

    Namespaces are platform-wide (``dataset/<namespace>/<name>``): the listing keeps
    what the workspace uses (its own, shared, given; not closed) and the caller may list,
    and a namespace refused as a whole (what a policy on ``dataset/<namespace>`` denies,
    as the query is) is left out. Nothing else is read before this filter.
    """
    try:
        items = await asyncio.to_thread(datasets_service.list, namespace=namespace)
    except Exception as exc:
        raise _http_error(exc) from exc
    return await access.visible(items, user=user, workspace_id=workspace_id)


@router.get(
    "/rows",
    response_model=DatasetRowsResponse,
    dependencies=[guard("ListDatasets", literal=OWN)],
)
async def namespace_rows(
    workspace_id: str = Query(..., min_length=1, max_length=100),
    namespace: str = Query(..., min_length=1, max_length=128),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    """Rows per table of ``namespace``, for the tables the caller may list there.
    Best effort: a failing count leaves its tables out. Kept until the namespace
    changes, so asking again is cheap."""
    items = await _visible(
        datasets_service, user=current_user, workspace_id=workspace_id, namespace=namespace
    )
    try:
        counts = await asyncio.to_thread(datasets_service.row_counts, items)
    except Exception:  # noqa: BLE001 - counts are a nicety
        counts = {}
    return DatasetRowsResponse(
        namespace=namespace,
        rows={name: rows for (ns, name), rows in counts.items() if ns == namespace},
    )


@router.get(
    "/{namespace}/{name}",
    response_model=DatasetInfo,
    dependencies=[guard("GetDataset", literal=OWN)],
)
async def describe_dataset(
    namespace: str,
    name: str,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    # The guard decided the workspace; the namespace and the dataset are decided here,
    # as in list and query.
    await access.require_datasets(
        "GetDataset", [(namespace, name)], user=current_user, workspace_id=workspace_id
    )
    try:
        info = await asyncio.to_thread(datasets_service.describe, name, namespace=namespace)
    except Exception as exc:
        raise _http_error(exc) from exc
    # Its rows, best effort as in the list: a link to the table shows them at once.
    try:
        counts = await asyncio.to_thread(datasets_service.row_counts, [info])
    except Exception:  # noqa: BLE001 - counts are a nicety
        counts = {}
    return _to_info(info, rows=counts.get((info.namespace, info.name)))


@router.get(
    "/{namespace}/{name}/history",
    response_model=DatasetHistoryResponse,
    dependencies=[guard("GetDataset", literal=OWN)],
)
async def dataset_history(
    namespace: str,
    name: str,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    """The snapshots that created or changed the table, oldest first. Pass one's
    ``snapshot_id`` to preview or query to read the data as it was then."""
    # As ``describe_dataset``.
    await access.require_datasets(
        "GetDataset", [(namespace, name)], user=current_user, workspace_id=workspace_id
    )
    try:
        snapshots = await asyncio.to_thread(datasets_service.history, name, namespace=namespace)
    except Exception as exc:
        raise _http_error(exc) from exc
    return DatasetHistoryResponse(
        snapshots=[
            DatasetSnapshot(snapshot_id=item.snapshot_id, created_at=item.created_at)
            for item in snapshots
        ]
    )


@router.get(
    "/{namespace}/{name}/preview",
    response_model=DatasetQueryResponse,
    dependencies=[guard("PreviewDataset", literal=OWN)],
)
async def preview_dataset(
    namespace: str,
    name: str,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    limit: int | None = Query(default=None, ge=1, le=1000),
    snapshot_id: int | None = Query(default=None, ge=0),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    # As ``describe_dataset``.
    await access.require_datasets(
        "PreviewDataset", [(namespace, name)], user=current_user, workspace_id=workspace_id
    )
    try:
        return _to_query(
            await asyncio.to_thread(
                datasets_service.preview,
                name,
                namespace=namespace,
                limit=limit,
                snapshot_id=snapshot_id,
            )
        )
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post(
    "/{namespace}/query",
    response_model=DatasetQueryResponse,
    dependencies=[declares("QueryDataset")],
)
async def query_namespace(
    namespace: str,
    payload: DatasetQueryRequest,
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    # The workspace is in the body, so the check happens here, not in a guard. It
    # carries the feature and the caller's membership; the namespace is
    # platform-wide, so the resource is ``dataset/<namespace>`` whatever it is. The
    # SQL may name datasets of other namespaces: each one it reads is checked too.
    try:
        await access.require_query(current_user, payload.workspace_id, payload.sql, namespace)
    except DatasetQueryError as exc:
        raise _http_error(exc) from exc
    try:
        return _to_query(
            await asyncio.to_thread(
                datasets_service.query,
                payload.sql,
                namespace=namespace,
                limit=payload.limit,
                snapshot_id=payload.snapshot_id,
            )
        )
    except Exception as exc:
        raise _http_error(exc) from exc


async def _csv_body(request: Request) -> bytes:
    """The request body, refused (413) past ``MAX_CSV_BYTES`` before it is all read."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_CSV_BYTES:
        raise _http_error(DatasetCsvTooLargeError(int(declared), MAX_CSV_BYTES))
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_CSV_BYTES:
            raise _http_error(DatasetCsvTooLargeError(len(data), MAX_CSV_BYTES))
    return bytes(data)


async def _written(datasets_service: DatasetsService, info: DatasetInfoData) -> DatasetInfo:
    """``info`` with its row count, best effort (as a table's page carries it)."""
    try:
        counts = await asyncio.to_thread(datasets_service.row_counts, [info])
    except Exception:  # noqa: BLE001 - the count is a nicety
        counts = {}
    return _to_info(info, rows=counts.get((info.namespace, info.name)))


@router.post(
    "/{namespace}/{name}",
    response_model=DatasetInfo,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        guard("CreateDatasetTable", id=("namespace", "name"), denied=access.WRITE_REFUSED)
    ],
)
async def create_dataset(
    namespace: str,
    name: str,
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    """A new table from CSV (the body): one text column per header column. A new namespace
    is created in the workspace (the kernel places it in the call's container): its own."""
    container = await access.require_write(
        "CreateDatasetTable", namespace, name, user=current_user, workspace_id=workspace_id
    )
    content = await _csv_body(request)

    def create() -> DatasetInfoData:
        with inside(container):
            return datasets_service.create_from_csv(name, namespace=namespace, content=content)

    try:
        info = await asyncio.to_thread(create)
    except Exception as exc:
        raise _http_error(exc) from exc
    await record_activity(workspace_id, "created", "dataset", f"{namespace}/{name}", "From CSV")
    return await _written(datasets_service, info)


@router.post(
    "/{namespace}/{name}/rows",
    response_model=DatasetInfo,
    dependencies=[
        guard("WriteDatasetTable", id=("namespace", "name"), denied=access.WRITE_REFUSED)
    ],
)
async def upload_dataset_rows(
    namespace: str,
    name: str,
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    mode: Literal["append", "replace"] = Query(default="append"),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
):
    """CSV rows (the body) into an existing table: added after its rows, or in
    their place (``mode=replace``)."""
    await access.require_write(
        "WriteDatasetTable", namespace, name, user=current_user, workspace_id=workspace_id
    )
    content = await _csv_body(request)
    try:
        info = await asyncio.to_thread(
            datasets_service.upload_csv, name, namespace=namespace, content=content, mode=mode
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    await record_activity(
        workspace_id,
        "updated",
        "dataset",
        f"{namespace}/{name}",
        "Rows replaced from CSV" if mode == "replace" else "Rows added from CSV",
    )
    return await _written(datasets_service, info)


@router.delete(
    "/{namespace}/{name}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[guard("DropDatasetTable", id=("namespace", "name"), denied=access.WRITE_REFUSED)],
)
async def drop_dataset(
    namespace: str,
    name: str,
    workspace_id: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user_required),
    datasets_service: DatasetsService = Depends(get_datasets_service),
) -> Response:
    """Drop the table: jobs and queries that read it fail afterwards."""
    await access.require_write(
        "DropDatasetTable", namespace, name, user=current_user, workspace_id=workspace_id
    )
    try:
        await asyncio.to_thread(datasets_service.drop, name, namespace=namespace)
    except Exception as exc:
        raise _http_error(exc) from exc
    await record_activity(workspace_id, "deleted", "dataset", f"{namespace}/{name}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
