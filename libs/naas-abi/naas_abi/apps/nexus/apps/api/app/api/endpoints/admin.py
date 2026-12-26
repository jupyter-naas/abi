"""Platform admin endpoints.

Surfaces capabilities scoped to platform superadmins (users with the
``is_superadmin`` flag), independent of workspace membership. The accounts
(``/api/admin/users``: the directory, invitations, superadmin, deactivation,
deletion) are ``services/accounts``; config ``users:`` only bootstraps operators.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.core.platform_tables import (
    UnknownPlatformRowError,
    UnknownPlatformTableError,
    list_platform_tables,
    read_platform_table,
    read_platform_table_row,
    read_platform_table_schema,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
    get_current_user_required,
    require_superadmin,
    with_platform_role,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.scope import PLATFORM_SCOPE, EventScope
from naas_abi_core.services.event.EventPort import EventQueryTimeoutError
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

router = APIRouter()


def _runtime_site() -> str:
    """Deploy public host for BFO Site projection (occurs-in).

    Prefer the configured public web host, then API host. Do not invent a Site
    from container/process hostname: that is not a tenant-facing occurrence
    site. Return Unknown when unset so other ABI deploys stay honest.
    """
    for key in ("PUBLIC_WEB_HOST", "PUBLIC_API_HOST"):
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        if "://" in raw:
            host = urlparse(raw).hostname
            if host:
                return host
            continue
        host = raw.split("/")[0].split(":")[0]
        if host:
            return host
    return "Unknown"


class AdminMeResponse(BaseModel):
    is_superadmin: bool


@router.get("/me", response_model=AdminMeResponse)
async def admin_me(
    current_user: User = Depends(get_current_user_required),
) -> AdminMeResponse:
    """Lightweight check the frontend can call to decide whether to show
    platform-admin surfaces (event stream, etc.). Does not 403 — returns
    a boolean so non-admin clients can simply hide the UI."""
    return AdminMeResponse(is_superadmin=(await with_platform_role(current_user)).is_superadmin)


class ConfiguredService(BaseModel):
    id: str
    adapters: list[str]


@router.get("/services", response_model=list[ConfiguredService])
async def admin_services(_: User = Depends(require_superadmin)) -> list[ConfiguredService]:
    """Platform services set in ``config.yaml`` with their adapters (Settings > Services).

    Names only: adapter configs hold credentials and are never returned.
    """
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.utils.configured_services import (
        configured_services,
    )

    services = ABIModule.get_instance().engine.configuration.services
    return [ConfiguredService(**service) for service in configured_services(services)]


class AdminTableSummary(BaseModel):
    name: str
    label: str
    section: str
    description: str
    rows: int | None = None
    columns: int | None = None
    # A read model's table: derived from the triple store, rebuilt, never edited here.
    derived: bool = False


class AdminTableColumn(BaseModel):
    name: str
    type: str
    nullable: bool
    default: str | None = None
    primary_key: bool
    references: str | None = None
    redacted: bool


class AdminTableSchema(BaseModel):
    name: str
    description: str
    columns: list[AdminTableColumn]


class AdminTable(BaseModel):
    name: str
    label: str
    description: str
    columns: list[str]
    rows: list[dict[str, Any]]
    total: int
    truncated: bool
    primary_key: list[str] = Field(default_factory=list)


class AdminTableRow(BaseModel):
    name: str
    label: str
    description: str
    id: str
    primary_key: list[str]
    columns: list[str]
    row: dict[str, Any]


@router.get("/tables", response_model=list[AdminTableSummary])
async def admin_list_tables(
    _: User = Depends(require_superadmin),
    db: AsyncSession = Depends(get_db),
) -> list[AdminTableSummary]:
    """Every registered table, in section order, with its label, section, row and column
    counts: the Nexus tables page and the export read this list, never a copy of it."""
    return [AdminTableSummary(**s.__dict__) for s in await list_platform_tables(db)]


@router.get("/tables/{name}/schema", response_model=AdminTableSchema)
async def admin_read_table_schema(
    name: str,
    _: User = Depends(require_superadmin),
    db: AsyncSession = Depends(get_db),
) -> AdminTableSchema:
    """Columns of one table: type, nullability, default, keys, masked or not."""
    try:
        schema = await read_platform_table_schema(db, name)
    except UnknownPlatformTableError as exc:
        raise HTTPException(status_code=404, detail="Unknown table") from exc
    return AdminTableSchema(
        name=schema.name,
        description=schema.description,
        columns=[AdminTableColumn(**column.__dict__) for column in schema.columns],
    )


@router.get("/tables/{name}/rows/{row_id}", response_model=AdminTableRow)
async def admin_read_table_row(
    name: str,
    row_id: str,
    _: User = Depends(require_superadmin),
    db: AsyncSession = Depends(get_db),
) -> AdminTableRow:
    """One row by its id: primary key value, or values joined with ``~`` (secrets masked)."""
    try:
        row = await read_platform_table_row(db, name, row_id)
    except UnknownPlatformTableError as exc:
        raise HTTPException(status_code=404, detail="Unknown table") from exc
    except UnknownPlatformRowError as exc:
        raise HTTPException(status_code=404, detail="Row not found") from exc
    return AdminTableRow(**row.__dict__)


@router.get("/tables/{name}", response_model=AdminTable)
async def admin_read_table(
    name: str,
    _: User = Depends(require_superadmin),
    db: AsyncSession = Depends(get_db),
) -> AdminTable:
    """Every column and row of one registered table (secrets masked)."""
    try:
        table = await read_platform_table(db, name)
    except UnknownPlatformTableError as exc:
        raise HTTPException(status_code=404, detail="Unknown table") from exc
    return AdminTable(**table.__dict__)


@router.get("/ping")
async def admin_ping(_: User = Depends(require_superadmin)) -> dict[str, bool]:
    """403s for non-superadmins. Used by the admin page to gate access."""
    return {"ok": True}


def _registered_event_types() -> dict[str, str]:
    """Every LogProcess subclass loaded by the engine, by type IRI, with its label (the
    registry EventCodec deserializes with). Empty when the event ontology cannot load."""
    try:
        # Nexus's own administration change types (#1866), registered by importing them.
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary import (  # noqa: F401
            event_audit_log,
        )
        from naas_abi_core.services.event.EventService import _build_subclass_index
        from naas_abi_core.services.event.ontologies.modules.EventOntology import (
            LogProcess,
        )
    except Exception:
        logger.exception("admin events types: import failed")
        return {}

    out: dict[str, str] = {}
    for uri, cls in _build_subclass_index().items():
        if cls is LogProcess:
            # The abstract base never appears as a stored event type. (abi:AdminChange
            # does: the copied records of an operation no change type names, #1866.)
            continue
        out[uri] = str(
            getattr(cls, "_name", None) or uri.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        )
    return out


# A read of the event log that gave up (``EventQueryTimeoutError``): the page says so.
EVENT_LOG_TIMEOUT_DETAIL = (
    "The event log took too long to read: narrow the period, the type or the filters"
)


def _unreadable(exc: Exception) -> HTTPException:
    """The 503 of a failed read of the event log: why, when it gave up on time."""
    if isinstance(exc, EventQueryTimeoutError):
        return HTTPException(status_code=503, detail=EVENT_LOG_TIMEOUT_DETAIL)
    return HTTPException(status_code=503, detail="The event log cannot be read")


def _event_service() -> Any | None:
    """The engine's event service, or None when the engine or its event log is not there."""
    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
    except Exception:
        logger.exception("admin events: engine unavailable")
        return None
    if not engine.services.events_available():
        return None
    return engine.services.events


def audit_scope() -> EventScope:
    """Activity's Administration filter (``?scope=admin``, Access › Audit until #1862): the
    administration changes (IAM's, the System app's, the organizations', the settings')
    and the other changes, as
    ``GET /iam/audit`` reads them (#1866), with IAM's own records of a sign-out
    everywhere and of a manifest submitted (#1868)."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        audit_event_labels,
        audit_event_types,
    )

    return EventScope("audit", audit_event_types(), audit_event_labels())


@router.get("/events/types")
async def admin_events_types(
    _: User = Depends(require_superadmin),
) -> list[dict[str, Any]]:
    """Every event type: the registered LogProcess types and the types stored in the log, with
    their service, how many are stored and when the last one was (``event_log.type_rows``).

    Backs the Activity page's type filter and its Types tab, so a type can be picked even
    with none stored yet. ``uri`` and ``label`` are as before; ``service``, ``count``,
    ``last_at`` and ``registered`` are added. The counts are left at zero when the log
    cannot be read.
    """
    return await _events_types(PLATFORM_SCOPE)


@router.get("/audit/events/types")
async def audit_events_types(
    _: User = Depends(require_superadmin),
) -> list[dict[str, Any]]:
    """``/events/types`` of Activity's Administration filter: the administration change types only."""
    return await _events_types(audit_scope())


async def _events_types(scope: EventScope) -> list[dict[str, Any]]:
    from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import type_rows

    registered = _registered_event_types()
    stored: list[Any] = []
    event_service = _event_service()
    if event_service is not None:
        try:
            stored = await asyncio.to_thread(event_service.event_types)
        except Exception:
            logger.exception("admin events types: stored types unreadable")
    return scope.type_rows(type_rows(registered, stored))


@router.get("/events/summary")
async def admin_events_summary(
    since: str | None = Query(
        None, description="Start of the frame (ISO 8601). Default: 24 h before its end."
    ),
    until: str | None = Query(None, description="End of the frame (ISO 8601). Default: now."),
    event_class: str | None = Query(None, description="Only events of this type IRI."),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """The frame's figures for the Activity page's Overview (``event_log.summarize``): events,
    actors and errors, the events per service along a timeline, the most active actors (with
    their names when the identity graph knows them) and the types seen. Read from the stored
    records, at most ``MAX_SUMMARY_EVENTS`` (``truncated`` then says the figures are partial).
    """
    return await _events_summary(PLATFORM_SCOPE, since, until, event_class)


@router.get("/audit/events/summary")
async def audit_events_summary(
    since: str | None = Query(None, description="As /events/summary's."),
    until: str | None = Query(None, description="As /events/summary's."),
    event_class: str | None = Query(None, description="As /events/summary's."),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """``/events/summary`` of Activity's Administration filter: the administration changes only."""
    return await _events_summary(audit_scope(), since, until, event_class)


async def _events_summary(
    scope: EventScope, since: str | None, until: str | None, event_class: str | None
) -> dict[str, Any]:
    from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
        InvalidFrameError,
        frame_of,
        summarize,
    )

    try:
        frame = frame_of(since, until)
    except InvalidFrameError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    event_service = _event_service()
    if event_service is None or (event_class and not scope.holds(event_class)):
        return summarize([], frame)
    # The scope's types, when it has its own (``EventScope.narrow``).
    narrowed = {"filter": scope_filter} if (scope_filter := scope.narrow(None)) else {}

    def read() -> dict[str, Any]:
        with event_service.query_stored_stream(
            event_type=event_class or None,
            since_timestamp=frame.since_iso,
            until_timestamp=frame.until_iso,
            **narrowed,
        ) as rows:
            return summarize(rows, frame)

    try:
        summary = await asyncio.to_thread(read)
    except Exception as exc:
        logger.exception("admin events summary: query failed")
        raise _unreadable(exc) from exc
    await _name_actors(summary["top_actors"] + summary["facets"]["actors"])
    await _name_workspaces(summary["facets"]["workspaces"])
    return summary


async def _name_workspaces(workspaces: list[dict[str, Any]]) -> None:
    """Add ``name`` to each workspace the identity graph knows. Best effort, as for actors."""
    if not workspaces:
        return
    try:
        from naas_abi import ABIModule
        from naas_abi.apps.nexus.apps.api.app.services.identity_graph.resolver import (
            IdentityResolver,
        )

        triple_store = ABIModule.get_instance().engine.services.triple_store
        resolver = IdentityResolver(query=triple_store.query)
        identities = await asyncio.to_thread(
            resolver.resolve, workspace_ids=[w["workspace"] for w in workspaces]
        )
    except Exception:
        logger.exception("admin events summary: workspace names unresolved")
        return
    for workspace in workspaces:
        known = identities.workspaces.get(workspace["workspace"])
        if known is not None and known.name:
            workspace["name"] = known.name


async def _name_actors(actors: list[dict[str, Any]]) -> None:
    """Add ``name`` to each actor the identity graph knows. Best effort, as for events."""
    if not actors:
        return
    try:
        from naas_abi import ABIModule
        from naas_abi.apps.nexus.apps.api.app.services.identity_graph.resolver import (
            IdentityResolver,
        )

        triple_store = ABIModule.get_instance().engine.services.triple_store
        resolver = IdentityResolver(query=triple_store.query)
        identities = await asyncio.to_thread(resolver.resolve, [a["actor"] for a in actors])
    except Exception:
        logger.exception("admin events summary: actor names unresolved")
        return
    for actor in actors:
        user = identities.users.get(actor["actor"])
        if user is not None and user.name:
            actor["name"] = user.name


# --- Activity ↔ Permissions (#1869): what each action emits, what authorized an event -----


@lru_cache(maxsize=1)
def _realizing_actions() -> dict[str, tuple[str, ...]]:
    from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import (
        platform_catalogs,
        realizing_actions,
    )

    return realizing_actions(platform_catalogs())


@router.get("/events/emits")
async def admin_events_emits(
    service: list[str] | None = Query(
        None, description="Only the actions of these services (`triple_store`, `module`…)."
    ),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """What each action emits, for Access › Core Services and Modules (one call per page):
    the actions of ``service`` (every catalog's without), each with the event types it names
    (``ActionSpec.events``), and those types' labels. From the catalogs only: the event log
    is not read (counting it scans every stored event; Activity › Types has the counts)."""
    from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import (
        emits,
        platform_catalogs,
    )

    return emits(platform_catalogs(), service)


class _AuthorizationQuery(BaseModel):
    trace_id: str
    span_id: str | None
    event_type: str | None
    at: str | None


def _authorization_query(
    trace_id: str = Query(
        ..., min_length=1, max_length=128, description="The event's trace (``trace_id``)."
    ),
    span_id: str | None = Query(None, max_length=128, description="The event's span."),
    event_type: str | None = Query(
        None, max_length=512, description="The event's type IRI: the actions it realizes."
    ),
    at: str | None = Query(
        None, description="The event's time (ISO 8601): the records are read an hour around it."
    ),
) -> _AuthorizationQuery:
    return _AuthorizationQuery(trace_id=trace_id, span_id=span_id, event_type=event_type, at=at)


@router.get("/events/authorization")
async def admin_events_authorization(
    query: _AuthorizationQuery = Depends(_authorization_query),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """What authorized an event, for Activity's inspector: IAM's records
    (``ActionPerformed``, ``ActionDenied``, #1865) of its trace, the one of an action its type
    realizes first (``match``: ``action``, then ``span``, then ``trace``). One read of the
    log: the two record types, the trace, an hour either side of ``at``, at most
    ``MAX_TRACE_RECORDS``. ``records`` is empty when IAM recorded nothing for the call (an
    allowed read, the engine's own account, a record sampled out or older than #1865)."""
    return await _events_authorization(PLATFORM_SCOPE, query)


@router.get("/audit/events/authorization")
async def audit_events_authorization(
    query: _AuthorizationQuery = Depends(_authorization_query),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """``/events/authorization`` of Activity's Administration filter: for an administration change only (an
    ``event_type`` outside the audit's reads nothing), under the audit's gate."""
    return await _events_authorization(audit_scope(), query)


async def _events_authorization(scope: EventScope, query: _AuthorizationQuery) -> dict[str, Any]:
    from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import (
        MAX_TRACE_RECORDS,
        InvalidFrameError,
        authorization_filter,
        authorization_records,
        authorization_window,
    )

    trace_id = query.trace_id.strip()
    event_type = (query.event_type or "").strip() or None
    realizes = list(_realizing_actions().get(event_type, ())) if event_type else []
    answer: dict[str, Any] = {
        "trace_id": trace_id,
        "realizes": realizes,
        "records": [],
        "available": True,
    }
    try:
        since, until = authorization_window(query.at)
    except InvalidFrameError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not trace_id or (event_type and not scope.holds(event_type)):
        return answer
    if scope.types is not None and not event_type:
        # A scope of its own answers for one of its types only.
        return answer
    event_service = _event_service()
    if event_service is None:
        return {**answer, "available": False}

    def read() -> list[Any]:
        return event_service.query_stored(
            filter=authorization_filter(trace_id),
            since_timestamp=since,
            until_timestamp=until,
            newest_first=True,
            limit=MAX_TRACE_RECORDS,
        )

    try:
        rows = await asyncio.to_thread(read)
    except Exception as exc:
        logger.exception("admin events authorization: query failed")
        raise _unreadable(exc) from exc
    answer["records"] = authorization_records(rows, realizes, query.span_id)
    return answer


FacetValues = dict[str, list[str] | None]


def _facet_params(
    actor: list[str] | None = Query(None, description="Only events of one of these actors."),
    not_actor: list[str] | None = Query(None, description="No event of these actors."),
    service: list[str] | None = Query(None, description="Only events of one of these services."),
    not_service: list[str] | None = Query(None, description="No event of these services."),
    workspace: list[str] | None = Query(
        None, description="Only events about or in one of these workspaces."
    ),
    not_workspace: list[str] | None = Query(None, description="No event of these workspaces."),
    type: list[str] | None = Query(None, description="Only events of one of these type IRIs."),
    not_type: list[str] | None = Query(None, description="No event of these type IRIs."),
) -> FacetValues:
    """The Events tab's filters (``actor``, ``service``, ``workspace``, ``type`` and their
    ``not_``), as ``/events/recent`` and ``/events/stream`` take them."""
    return {
        "actor": actor,
        "not_actor": not_actor,
        "service": service,
        "not_service": not_service,
        "workspace": workspace,
        "not_workspace": not_workspace,
        "type": type,
        "not_type": not_type,
    }


@dataclass(frozen=True)
class RecentQuery:
    limit: int
    event_class: str | None
    q: str | None
    before_seq: int | None
    since: str | None
    until: str | None
    facets: FacetValues


def _recent_query(
    limit: int = Query(100, ge=1, le=1000),
    event_class: str | None = Query(
        None,
        description="Event type URI to filter by. Applied server-side so the "
        "limit returns the last N events of THIS type.",
    ),
    q: str | None = Query(
        None,
        description="Case-insensitive substring searched server-side across the "
        "entire event payload (not just the loaded page), within the period: the "
        "last 24 h without `since`, as with a facet.",
    ),
    before_seq: int | None = Query(
        None,
        ge=1,
        description="Return only events older than this seq, for 'load older' paging.",
    ),
    since: str | None = Query(None, description="Only events at or after this time (ISO 8601)."),
    until: str | None = Query(None, description="Only events at or before this time (ISO 8601)."),
    facets: FacetValues = Depends(_facet_params),
) -> RecentQuery:
    return RecentQuery(limit, event_class, q, before_seq, since, until, facets)


@router.get("/events/recent")
async def admin_events_recent(
    _: User = Depends(require_superadmin),
    query: RecentQuery = Depends(_recent_query),
) -> list[dict[str, Any]]:
    """Return the most recent ``limit`` LogProcess events matching the filters.

    The ``limit`` is applied AFTER ``event_class`` / ``q`` / facet filtering, so a rare
    type yields its last N occurrences rather than being lost in a window of
    recent all-type activity. Events come back oldest-first; the frontend
    reverses them for display.

    The facets (``actor``, ``service``, ``workspace``, ``type`` and their ``not_``) are the
    Events tab's filters, read as the page reads an event (``event_log.facets``): each one
    any of its values, none of its ``not_`` values; together, all of them. Each event
    carries ``_workspace``, the workspace it is about or happened in.
    """
    return await _events_recent(PLATFORM_SCOPE, query)


@router.get("/audit/events/recent")
async def audit_events_recent(
    _: User = Depends(require_superadmin),
    query: RecentQuery = Depends(_recent_query),
) -> list[dict[str, Any]]:
    """``/events/recent`` of Activity's Administration filter: the administration changes only, whatever
    type or filter is asked (``EventScope.narrow``)."""
    return await _events_recent(audit_scope(), query)


async def _events_recent(scope: EventScope, query: RecentQuery) -> list[dict[str, Any]]:
    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
    except Exception:
        logger.exception("admin events recent: engine unavailable")
        return []

    if not engine.services.events_available():
        return []

    event_service = engine.services.events

    # Resolve the requested type URI to its LogProcess subclass. An unknown
    # URI means "no such type" → empty result (not a 500).
    event_class = query.event_class
    resolved_class = None
    if event_class and not scope.holds(event_class):
        return []
    if event_class:
        try:
            from naas_abi_core.services.event.EventService import (
                _build_subclass_index,
            )

            resolved_class = _build_subclass_index().get(event_class)
        except Exception:
            logger.exception("admin events recent: type resolution failed")
            resolved_class = None
        if resolved_class is None:
            return []

    # `seq <= until_seq`, so to page strictly older than `before_seq` we cap at
    # before_seq - 1.
    until_seq = (query.before_seq - 1) if query.before_seq else None

    # The frame's bounds, as the log stores its timestamps (UTC ISO 8601).
    from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
        InvalidFrameError,
        frame_of,
    )

    since_timestamp = until_timestamp = None
    if query.since or query.until:
        try:
            frame = frame_of(query.since, query.until)
        except InvalidFrameError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        since_timestamp = frame.since_iso if query.since else None
        until_timestamp = frame.until_iso if query.until else None
    if since_timestamp is None and (query.q or any(query.facets.values())):
        # A search or a facet reads every payload it passes: without a start, the
        # last 24 h (``DEFAULT_FRAME``), not the whole log.
        since_timestamp = frame_of(None, None).since_iso

    def read() -> list[Any]:
        json_filter = scope.narrow(_facet_filter(event_service, **query.facets))
        # newest_first=True + limit → the last N matching events; reversed below
        # to the oldest-first contract the frontend expects.
        return event_service.query(
            event_class=resolved_class,
            until_seq=until_seq,
            since_timestamp=since_timestamp,
            until_timestamp=until_timestamp,
            filter=json_filter,
            search=query.q,
            newest_first=True,
            limit=query.limit,
        )

    try:
        # On a worker thread: a long read must not hold this process's event loop.
        events = await asyncio.to_thread(read)
    except EventQueryTimeoutError as exc:
        logger.warning(f"admin events recent: {exc}")
        raise _unreadable(exc) from exc
    except Exception:
        logger.exception("admin events recent: query failed")
        return []

    out = _serialized(reversed(events))
    await _attach_identities(engine, out)
    return out


def _facet_filter(event_service: Any, **values: list[str] | None) -> dict[str, Any] | None:
    """The store filter of the Events tab's facets (``event_log.facets``); None for none."""
    from naas_abi.apps.nexus.apps.api.app.services.event_log.facets import (
        Facet,
        Facets,
        facet_filter,
    )

    facets = Facets(
        **{
            name: Facet.of(values.get(name), values.get(f"not_{name}"))
            for name in ("actor", "service", "workspace", "type")
        }
    )
    if not facets:
        return None
    known_types: list[str] = []
    if facets.service:
        # ``platform`` is the known types of no service: every type registered or stored.
        known_types = list(_registered_event_types())
        try:
            known_types += [t.event_type for t in event_service.event_types()]
        except Exception:
            logger.exception("admin events: stored types unreadable")
    return facet_filter(facets, known_types)


def _serialized(events: Any) -> list[dict[str, Any]]:
    """Events as the Activity page reads them: their fields, ``_seq``, ``_stored_at``,
    ``_site`` and ``_workspace``, JSON-safe; one that cannot be written is left out."""
    from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import event_workspace
    from naas_abi_core.services.event import EventCodec

    site = _runtime_site()
    out: list[dict[str, Any]] = []
    for ev in events:
        try:
            payload = EventCodec.to_event_dict(ev)
            payload["_seq"] = getattr(ev, "_seq", None)
            payload["_stored_at"] = getattr(ev, "_stored_at", None) or None
            payload["_site"] = site
            payload["_workspace"] = event_workspace(payload)
            # JSON round-trip drops anything non-JSON-safe.
            out.append(json.loads(json.dumps(payload, default=str)))
        except Exception:
            logger.exception("admin events: serialize failed")
    return out


# --- Live events (#1876): the log's tail, pushed while someone watches ------------------

# A stream catches up from the last event its viewer holds with at most this many.
LIVE_CATCH_UP = 500
LIVE_BATCH = 100
LIVE_KEEPALIVE_SECONDS = 15.0
_live_hubs: Any = None


def _build_live_hub(engine: Any) -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.event_log.live import LiveEventsHub

    events = engine.services.events

    def read_after(seq: int, limit: int) -> list[dict[str, Any]]:
        out = _serialized(events.query(since_seq=seq, limit=limit))
        if out:
            _enrich(engine, out)
        return out

    return LiveEventsHub(read_after, lambda: events.max_seq())


async def _live_hub() -> Any | None:
    """This process's live hub for this event loop, or None without an event log."""
    global _live_hubs
    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
        if not engine.services.events_available():
            return None
    except Exception:
        logger.exception("admin events stream: engine unavailable")
        return None
    if _live_hubs is None:
        from naas_abi.apps.nexus.apps.api.app.services.event_log.live import PerLoop

        _live_hubs = PerLoop(lambda: _build_live_hub(engine))
    return _live_hubs.get()


def _sse(body: dict[str, Any]) -> str:
    return f"data: {json.dumps(body, default=str)}\n\n"


@router.get("/events/stream")
async def admin_events_stream(
    request: Request,
    _: User = Depends(require_superadmin),
    after_seq: int | None = Query(
        None, ge=0, description="The last event the viewer holds: later ones are sent first."
    ),
    q: str | None = Query(None, description="As /events/recent's search."),
    facets: FacetValues = Depends(_facet_params),
    max_seconds: float = Query(900, gt=0, le=3600),
) -> StreamingResponse:
    """The events stored from now on, as server-sent events, filtered as ``/events/recent``.

    One tail per API process reads the log while at least one stream is open
    (``event_log.live``): its cost follows the processes, not the viewers. Frames:
    ``{"type": "status", "state": "live", "seq": n}`` (n: the last event before the stream),
    then ``{"type": "events", "events": [...], "dropped": n}`` oldest first (first the ones
    after ``after_seq``, at most ``LIVE_CATCH_UP``, ``"gap": true`` when there were more),
    and ``{"type": "status", "state": "ended" | "unavailable", "reason": ...}``.
    """
    return await _events_stream(PLATFORM_SCOPE, request, after_seq, q, facets, max_seconds)


@router.get("/audit/events/stream")
async def audit_events_stream(
    request: Request,
    _: User = Depends(require_superadmin),
    after_seq: int | None = Query(None, ge=0, description="As /events/stream's."),
    q: str | None = Query(None, description="As /events/recent's search."),
    facets: FacetValues = Depends(_facet_params),
    max_seconds: float = Query(900, gt=0, le=3600),
) -> StreamingResponse:
    """``/events/stream`` of Activity's Administration filter: the administration changes only."""
    return await _events_stream(audit_scope(), request, after_seq, q, facets, max_seconds)


async def _events_stream(
    scope: EventScope,
    request: Request,
    after_seq: int | None,
    q: str | None,
    facets: FacetValues,
    max_seconds: float,
) -> StreamingResponse:
    hub = await _live_hub()
    event_service = _event_service() if hub is not None else None

    async def frames() -> AsyncIterator[str]:
        if hub is None or event_service is None:
            yield _sse({"type": "status", "state": "unavailable", "reason": "No event log"})
            return
        json_filter = scope.narrow(
            await asyncio.to_thread(lambda: _facet_filter(event_service, **facets))
        )
        async with hub.subscribe(json_filter, q or "") as viewer:
            yield _sse({"type": "status", "state": "live", "seq": viewer.start_seq})
            if after_seq is not None and after_seq < viewer.start_seq:

                def catch_up() -> list[dict[str, Any]]:
                    rows = event_service.query(
                        since_seq=after_seq,
                        until_seq=viewer.start_seq,
                        filter=json_filter,
                        search=q or None,
                        newest_first=True,
                        limit=LIVE_CATCH_UP,
                    )
                    return _serialized(reversed(rows))

                try:
                    missed = await asyncio.to_thread(catch_up)
                except Exception:
                    logger.exception("admin events stream: catch-up failed")
                    missed = []
                if missed:
                    await _attach_identities_of(missed)
                    yield _sse(
                        {
                            "type": "events",
                            "events": missed,
                            "dropped": 0,
                            "gap": len(missed) >= LIVE_CATCH_UP,
                        }
                    )
            deadline = time.monotonic() + max_seconds
            last_frame = time.monotonic()
            while time.monotonic() < deadline:
                if await request.is_disconnected():
                    return
                try:
                    first = await asyncio.wait_for(viewer.get(), timeout=1.0)
                except TimeoutError:
                    if time.monotonic() - last_frame >= LIVE_KEEPALIVE_SECONDS:
                        last_frame = time.monotonic()
                        yield ": keepalive\n\n"
                    continue
                batch = [first, *viewer.drain(LIVE_BATCH - 1)]
                last_frame = time.monotonic()
                yield _sse({"type": "events", "events": batch, "dropped": viewer.dropped})
            yield _sse({"type": "status", "state": "ended", "reason": "stream time limit"})

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _enrich(engine: Any, events: list[dict[str, Any]]) -> None:
    """``_identity`` on each event, from the identity graph. Best effort."""
    try:
        from naas_abi.apps.nexus.apps.api.app.services.identity_graph.resolver import (
            IdentityResolver,
            enrich_events,
        )

        enrich_events(events, IdentityResolver(query=engine.services.triple_store.query))
    except Exception:
        logger.exception("admin events: identity resolution failed")


async def _attach_identities_of(events: list[dict[str, Any]]) -> None:
    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
    except Exception:
        return
    await _attach_identities(engine, events)


async def _attach_identities(engine: Any, events: list[dict[str, Any]]) -> None:
    """Add ``_identity`` (person names, workspace, roles) from graph/nexus-identity.

    Payloads only hold ids. Best effort: without a triple store the events
    are returned as they are.
    """
    try:
        from naas_abi.apps.nexus.apps.api.app.services.identity_graph.resolver import (
            IdentityResolver,
            enrich_events,
        )

        triple_store = engine.services.triple_store
        await asyncio.to_thread(enrich_events, events, IdentityResolver(query=triple_store.query))
    except Exception:
        logger.exception("admin events recent: identity resolution failed")


# --- Requests (#1873): the activity log's HTTP requests, across actors -------------------


def _activity_log() -> Any | None:
    """The engine's activity log, or None when the engine or its log is not there."""
    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
    except Exception:
        logger.exception("admin requests: engine unavailable")
        return None
    if not engine.services.activity_log_available():
        return None
    return engine.services.activity_log


# A read of the request log that gave up: a 504, which the page answers with a shorter frame.
REQUEST_LOG_TIMEOUT_DETAIL = "The activity log took too long to read: choose a shorter frame"


def _requests_unreadable(exc: Exception) -> HTTPException:
    if isinstance(exc, TimeoutError):
        return HTTPException(status_code=504, detail=REQUEST_LOG_TIMEOUT_DETAIL)
    return HTTPException(status_code=503, detail="The activity log cannot be read")


def _request_frame(since: str | None, until: str | None) -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
        InvalidFrameError,
        frame_of,
    )

    try:
        return frame_of(since, until)
    except InvalidFrameError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/requests/summary")
async def admin_requests_summary(
    since: str | None = Query(
        None, description="Start of the frame (ISO 8601). Default: 24 h before its end."
    ),
    until: str | None = Query(None, description="End of the frame (ISO 8601). Default: now."),
    actor: str | None = Query(None, description="Only this actor's requests."),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """The frame's figures for the Requests page's Overview and Actors
    (``activity_log.requests.summarize_requests``): requests, errors (5xx), error rate, p95,
    actors, the requests per status class along a timeline, and the actors, most requests
    first, named when the identity graph knows them. At most ``MAX_SUMMARY_REQUESTS`` are
    read (``truncated`` then says the figures are partial)."""
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import (
        MAX_SUMMARY_REQUESTS,
        read_requests,
        summarize_requests,
    )

    frame = _request_frame(since, until)
    log = _activity_log()
    if log is None:
        return summarize_requests([], frame)
    try:
        # One more than the limit: the summary then knows it is partial.
        summary = await asyncio.to_thread(
            lambda: summarize_requests(
                read_requests(log, frame, actor=actor or None, limit=MAX_SUMMARY_REQUESTS + 1),
                frame,
            )
        )
    except Exception as exc:
        logger.exception("admin requests summary: query failed")
        raise _requests_unreadable(exc) from exc
    await _name_actors(summary["top_actors"])
    return summary


@router.get("/requests/recent")
async def admin_requests_recent(
    limit: int = Query(100, ge=1, le=500),
    since: str | None = Query(None, description="Only requests at or after this time."),
    until: str | None = Query(None, description="Only requests at or before this time."),
    actor: str | None = Query(None, description="Only this actor's requests."),
    q: str | None = Query(
        None, description="Searched in each request's method, path, status, actor and ids."
    ),
    before: str | None = Query(None, description="The cursor of the next page (``next``)."),
    _: User = Depends(require_superadmin),
) -> dict[str, Any]:
    """The newest HTTP requests of every actor (or one), merged newest first, ``limit`` at a
    time; ``next`` is the cursor of the older page, null on the last. Each request carries
    its actor's name when the identity graph knows it (``actor_name``)."""
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import (
        InvalidCursorError,
        parse_cursor,
        recent_requests,
    )

    try:
        cursor = parse_cursor(before) if before else None
    except InvalidCursorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    frame = _request_frame(since, until)
    log = _activity_log()
    if log is None:
        return {"requests": [], "next": None}
    try:
        rows, following = await asyncio.to_thread(
            lambda: recent_requests(
                log, frame=frame, limit=limit, before=cursor, actor=actor or None, q=q or ""
            )
        )
    except Exception as exc:
        logger.exception("admin requests recent: query failed")
        raise _requests_unreadable(exc) from exc
    await _name_requests(rows)
    return {"requests": rows, "next": following}


async def _name_requests(
    rows: list[dict[str, Any]], known: dict[str, str | None] | None = None
) -> None:
    """``actor_name`` on each request, from the identity graph; ``known``: the names already
    looked up (a live stream's), extended with the new ones."""
    known = {} if known is None else known
    missing = [
        {"actor": one} for one in dict.fromkeys(row["actor"] for row in rows) if one not in known
    ]
    if missing:
        await _name_actors(missing)
        known.update({a["actor"]: a.get("name") for a in missing})
    for row in rows:
        row["actor_name"] = known.get(row["actor"])


# --- Live requests (#1916): the request log's tail, pushed while someone watches ----------

_live_requests_hubs: Any = None


async def _live_requests_hub(log: Any) -> Any:
    """This process's live requests hub for this event loop."""
    global _live_requests_hubs
    if _live_requests_hubs is None:
        from naas_abi.apps.nexus.apps.api.app.services.activity_log.live_requests import (
            LiveRequestsHub,
        )
        from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import (
            requests_since,
        )
        from naas_abi.apps.nexus.apps.api.app.services.event_log.live import PerLoop

        _live_requests_hubs = PerLoop(
            lambda: LiveRequestsHub(lambda since, limit: requests_since(log, since, limit))
        )
    return _live_requests_hubs.get()


@router.get("/requests/stream")
async def admin_requests_stream(
    request: Request,
    after: str | None = Query(
        None,
        description="The time of the newest request the viewer holds: the later ones are "
        "sent first.",
    ),
    actor: str | None = Query(None, description="Only this actor's requests."),
    q: str | None = Query(None, description="As /requests/recent's search."),
    max_seconds: float = Query(900, gt=0, le=3600),
    _: User = Depends(require_superadmin),
) -> StreamingResponse:
    """The requests recorded from now on, as server-sent events, narrowed as
    ``/requests/recent``.

    One tail per API process reads the request log while at least one stream is open
    (``activity_log.live_requests``). Frames, as ``/events/stream``'s:
    ``{"type": "status", "state": "live"}``, then ``{"type": "events", "events": [...],
    "dropped": n}`` oldest first (first the ones after ``after``, at most ``LIVE_CATCH_UP``,
    ``"gap": true`` when there were more), and ``{"type": "status", "state": "ended" |
    "unavailable", "reason": ...}``. Each request is a ``/requests/recent`` row.
    """
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import (
        recent_requests,
    )
    from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import Frame

    held: datetime | None = None
    if after:
        try:
            held = datetime.fromisoformat(after.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="after must be an ISO 8601 time") from exc
        if held.tzinfo is None:
            held = held.replace(tzinfo=UTC)
    log = _activity_log()
    hub = await _live_requests_hub(log) if log is not None else None

    async def frames() -> AsyncIterator[str]:
        if hub is None:
            yield _sse({"type": "status", "state": "unavailable", "reason": "No activity log"})
            return
        names: dict[str, str | None] = {}
        async with hub.subscribe(actor or "", q or "") as viewer:
            yield _sse({"type": "status", "state": "live"})
            if held is not None and held < viewer.start:
                frame = Frame(since=held, until=viewer.start)
                try:
                    missed, more = await asyncio.to_thread(
                        lambda: recent_requests(
                            log, frame=frame, limit=LIVE_CATCH_UP, actor=actor or None, q=q or ""
                        )
                    )
                except Exception:
                    logger.exception("admin requests stream: catch-up failed")
                    missed, more = [], None
                # After the newest request held: not that one again.
                missed = [r for r in missed if datetime.fromisoformat(r["at"]) > held]
                if missed:
                    missed.reverse()
                    await _name_requests(missed, names)
                    yield _sse(
                        {"type": "events", "events": missed, "dropped": 0, "gap": more is not None}
                    )
            deadline = time.monotonic() + max_seconds
            last_frame = time.monotonic()
            while time.monotonic() < deadline:
                if await request.is_disconnected():
                    return
                try:
                    first = await asyncio.wait_for(viewer.get(), timeout=1.0)
                except TimeoutError:
                    if time.monotonic() - last_frame >= LIVE_KEEPALIVE_SECONDS:
                        last_frame = time.monotonic()
                        yield ": keepalive\n\n"
                    continue
                batch = [first, *viewer.drain(LIVE_BATCH - 1)]
                await _name_requests(batch, names)
                last_frame = time.monotonic()
                yield _sse({"type": "events", "events": batch, "dropped": viewer.dropped})
            yield _sse({"type": "status", "state": "ended", "reason": "stream time limit"})

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
