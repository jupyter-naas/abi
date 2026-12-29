"""``/api/odata/datasets/<workspace>/<namespace>/<table>``: the feed Excel and Power BI read.

The address is the feed's service root; the rows are ``<address>/<table>``. The one credential
is a connection's, as HTTP Basic: its owner's email and its password (the middleware reads it,
``auth/credentials.py`` says it opens nothing else). Every read is checked again: the key is
bound to this table, and its owner still reads it (``datasets/access.py``, then the kernel).

Whatever is wrong (no password, a wrong one, expired, deleted, another table, a table out of
reach or gone) the answer is one 401, which says nothing of the table. Refused passwords are
counted per address and connection, so an old workbook locks out no one else in an office.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import iterate_in_threadpool, run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_auth_service,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import (
    CONNECTION,
    basic_credentials,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.service import AuthService
from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.primary.connections__primary_adapter__FastAPI import (  # noqa: E501
    feed_address,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.secondary.datasets import (
    DatasetSource,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.odata.documents import (
    metadata_document,
    rows_document,
    service_document,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.odata.options import parse_query
from naas_abi.apps.nexus.apps.api.app.services.connections.port import (
    FeedError,
    Table,
    TableNotFound,
    TableSource,
    VersionGone,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.service import DatasetTable
from naas_abi.apps.nexus.apps.api.app.services.datasets import access
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__dependencies import (  # noqa: E501
    get_dataset_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.rate_limit import (
    ensure_under_limit,
    get_rate_limit_identifier,
    record_attempt,
)
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import parse_key
from naas_abi_core.services.dataset.DatasetService import DatasetService

PAGE_ROWS = 20_000
ENDPOINT = "odata"
# All of an address's connections together: this many times one's.
ADDRESS_FACTOR = 10
_HEADERS = {"OData-Version": "4.0", "Cache-Control": "no-store"}
_ROOT = "/datasets/{workspace_id}/{namespace}/{table}"

router = APIRouter(dependencies=[declares("QueryDataset")])


class _Attempts:
    """The refused passwords of this address, for this connection and for all."""

    def __init__(self, request: Request, password: str) -> None:
        address = get_rate_limit_identifier(request)
        try:
            key = parse_key(password)[1]
        except ValueError:
            key = "-"
        limit = settings.rate_limit_ip_attempts
        self._limits = {f"{address}|{key}": limit, address: limit * ADDRESS_FACTOR}

    async def ensure(self) -> None:
        for identifier, limit in self._limits.items():
            await ensure_under_limit(identifier, ENDPOINT, limit)

    async def record(self) -> None:
        for identifier in self._limits:
            await record_attempt(identifier, ENDPOINT)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Wrong user name or password",
        headers={**_HEADERS, "WWW-Authenticate": 'Basic realm="Nexus", charset="UTF-8"'},
    )


@dataclass(frozen=True)
class Feed:
    """The feed a request may read, its table described."""

    source: TableSource
    table: Table
    root: str


async def readable_feed(
    workspace_id: str,
    namespace: str,
    table: str,
    request: Request,
    auth: AuthService = Depends(get_auth_service),
    dataset: DatasetService | None = Depends(get_dataset_service),
) -> Feed:
    given = basic_credentials(request.headers.get("authorization"))
    if given is None:
        raise _unauthorized()
    attempts = _Attempts(request, given[1])
    await attempts.ensure()
    if dataset is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="No dataset service")
    asked = DatasetTable(workspace_id, namespace, table)
    source = DatasetSource(dataset, namespace, table)
    if await _opens(request, given[0], asked, auth):
        try:
            return Feed(source, await run_in_threadpool(source.describe), feed_address(asked))
        except TableNotFound:
            pass
    await attempts.record()
    raise _unauthorized()


async def _opens(request: Request, name: str, asked: DatasetTable, auth: AuthService) -> bool:
    credential = getattr(request.state, "nexus_credential", None)
    # A cookie, or a key made for another table, opens no feed.
    if credential is None or credential.kind != CONNECTION or credential.resource != asked.resource:
        return False
    owner = await auth.adapter.get_user_by_id(credential.user_id)
    if owner is None or owner.email.strip().casefold() != name.strip().casefold():
        return False
    try:
        await access.require_datasets(
            "QueryDataset",
            [(asked.namespace, asked.name)],
            user=credential.user_id,
            workspace_id=asked.workspace_id,
        )
    except AuthzDenied:
        return False
    return True


def _refused(exc: FeedError) -> Response:
    return JSONResponse(
        {"error": {"code": exc.code, "message": exc.message}},
        status_code=exc.status,
        headers=_HEADERS,
    )


def _wants(request: Request) -> tuple[str, bool]:
    """``(the answer's media type, whether 64-bit numbers are written as text)``, from
    ``$format``, else ``Accept``: metadata is minimal unless none is asked for."""
    asked = (request.query_params.get("$format") or request.headers.get("accept", "")).lower()
    first = asked.replace(" ", "").split(",")[0]
    level = "none" if "metadata=none" in first else "minimal"
    as_text = "ieee754compatible=true" in first
    suffix = ";IEEE754Compatible=true" if as_text else ""
    return f"application/json;odata.metadata={level}{suffix}", as_text


@router.get(_ROOT)
@router.get(_ROOT + "/", include_in_schema=False)
async def service_root(request: Request, feed: Feed = Depends(readable_feed)) -> Response:
    """The service document: the table there is to read."""
    return JSONResponse(
        service_document(feed.table, feed.root),
        media_type=_wants(request)[0],
        headers=_HEADERS,
    )


@router.get(_ROOT + "/$metadata")
async def metadata(feed: Feed = Depends(readable_feed)) -> Response:
    """The table's columns and their types (CSDL)."""
    return Response(metadata_document(feed.table), media_type="application/xml", headers=_HEADERS)


@router.get(_ROOT + "/{entity_set}/$count")
async def count(entity_set: str, request: Request, feed: Feed = Depends(readable_feed)) -> Response:
    """How many rows there are, or match ``$filter``."""
    if entity_set != feed.table.name:
        return _refused(_no_such(entity_set))
    try:
        given = request.query_params.multi_items()
        query = parse_query(given, feed.table)
        paged = query.skip or query.top is not None or query.version is not None
        if query.selected or query.order or query.count or paged:
            raise FeedError(400, "BadRequest", "/$count takes $filter only")
        found = await run_in_threadpool(feed.source.count, feed.table.version, query.where)
    except FeedError as exc:
        return _refused(exc)
    return PlainTextResponse(str(found), headers=_HEADERS)


@router.get(_ROOT + "/{entity_set}")
async def rows(entity_set: str, request: Request, feed: Feed = Depends(readable_feed)) -> Response:
    """The rows, a page at a time, each page written as it is read."""
    if entity_set != feed.table.name:
        return _refused(_no_such(entity_set))
    media_type, as_text = _wants(request)
    try:
        query = parse_query(request.query_params.multi_items(), feed.table)
        version = feed.table.version if query.version is None else query.version
        total = (
            await run_in_threadpool(feed.source.count, version, query.where)
            if query.count
            else None
        )

        def pieces() -> Iterator[str]:
            with feed.source.rows(query.page(version, PAGE_ROWS)) as found:
                yield from rows_document(
                    feed.table,
                    query,
                    found,
                    root=feed.root,
                    version=version,
                    size=PAGE_ROWS,
                    count=total,
                    context="metadata=none" not in media_type,
                    big_as_text=as_text,
                )

        body = pieces()
        # The query runs before the answer starts: what it refuses is still an error.
        first = await run_in_threadpool(next, body)
    except FeedError as exc:
        return _refused(exc)
    except Exception:
        if query.version is None or query.version == feed.table.version:
            raise
        # A next page of an older version the store no longer reads.
        logger.exception("The next page of a connected table could not be read")
        return _refused(VersionGone())
    return StreamingResponse(_written(first, body), media_type=media_type, headers=_HEADERS)


async def _written(first: str, body: Any) -> AsyncIterator[str]:
    try:
        yield first
        async for piece in iterate_in_threadpool(body):
            yield piece
    finally:
        # A reader that left: the query is closed all the same.
        with anyio.CancelScope(shield=True):
            await run_in_threadpool(body.close)


def _no_such(name: str) -> FeedError:
    return FeedError(404, "NotFound", f"This feed has no {name!r}")
