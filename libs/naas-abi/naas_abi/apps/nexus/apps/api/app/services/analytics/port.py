"""Analytics ports + HTTP/domain schemas.

The Pydantic models mirror the TypeScript contract in
``apps/web/src/components/analytics/types.ts``: they are the shape of the
scoped reads (``analytics__primary_adapter__scoped``) and of the tracker's
ingest (``POST /api/analytics/events``).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cached_property
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Domain / transport schemas (Pydantic)
# ---------------------------------------------------------------------------

EventName = Literal[
    "session_started",
    "session_ended",
    "page_viewed",
    "workspace_opened",
    "workspace_created",
    "workspace_updated",
    "file_uploaded",
    "button_clicked",
    "search_performed",
    "export_clicked",
    "invite_sent",
    "login",
    "logout",
    "error_seen",
]


class AnalyticsEvent(BaseModel):
    """One raw analytics event emitted by the frontend tracker."""

    model_config = ConfigDict(extra="allow")

    event_id: str
    timestamp: str
    user_id: str | None = None
    user_email: str | None = None
    workspace_id: str | None = None
    workspace_name: str | None = None
    # Stamped by the server from the workspace (``POST /events``); a value sent
    # by the tracker is replaced.
    organization_id: str | None = None
    session_id: str
    event_name: str
    page_path: str | None = None
    page_title: str | None = None
    properties: dict[str, Any] | None = None
    device: str | None = None
    browser: str | None = None
    country: str | None = None
    referrer: str | None = None


class TimeseriesPoint(BaseModel):
    date: str
    value: float


class MostActiveWorkspace(BaseModel):
    id: str
    name: str
    events: int
    # Its organization's name (platform scope only).
    organization_name: str | None = None


class OverviewKpi(BaseModel):
    active_users: int
    total_sessions: int
    avg_sessions_per_user: float
    total_page_views: int
    workspaces_used: int
    avg_session_duration_seconds: int
    returning_users: int
    most_active_workspace: MostActiveWorkspace | None = None


class UserRow(BaseModel):
    user_id: str
    user_email: str
    sessions: int
    page_views: int
    workspaces: int
    last_seen: str
    total_events: int
    # A platform admin, counted because the analytics include the admins.
    platform_admin: bool = False


class PageRow(BaseModel):
    page_path: str
    page_title: str
    views: int
    unique_users: int


class WorkspaceRow(BaseModel):
    workspace_id: str
    workspace_name: str
    active_users: int
    sessions: int
    events: int
    # Its organization's name (platform scope only): two may have a workspace of one name.
    organization_name: str | None = None


class SessionRow(BaseModel):
    session_id: str
    user_id: str | None = None
    user_email: str
    workspace_name: str | None = None
    # Its workspace's organization (platform scope only).
    organization_name: str | None = None
    started_at: str
    ended_at: str
    duration_seconds: int
    page_views: int
    events: int
    device: str | None = None
    browser: str | None = None


class WorkspaceRef(BaseModel):
    id: str
    name: str


class MostVisitedPage(BaseModel):
    path: str
    title: str
    views: int


class UserDetail(BaseModel):
    user_email: str
    user_id: str
    first_seen: str
    last_seen: str
    total_sessions: int
    total_page_views: int
    workspaces_used: list[WorkspaceRef]
    most_visited_page: MostVisitedPage | None = None
    sessions: list[SessionRow]
    pages: list[PageRow]
    events: list[AnalyticsEvent]


class PeriodInfo(BaseModel):
    """The calendar period a scoped response covers, in the organization's time zone."""

    period: str
    date_start: str  # ISO-8601 with the zone's offset
    date_end: str
    timezone: str
    granularity: Literal["hour", "day"]


class AnalyticsAccess(BaseModel):
    """What the caller may read of a scope's analytics (``GET .../analytics/access``)."""

    can_read: bool
    can_read_conversations: bool
    # A platform admin may count the platform admins too (``?include_admins=true``).
    can_include_admins: bool = False
    timezone: str


class OverviewResponse(BaseModel):
    kpi: OverviewKpi
    sessions_over_time: list[TimeseriesPoint]
    active_users_over_time: list[TimeseriesPoint]
    top_users: list[UserRow]
    top_pages: list[PageRow]
    workspace_activity: list[WorkspaceRow]
    recent_activity: list[AnalyticsEvent]
    period: PeriodInfo | None = None


class UsersDirectoryEntry(BaseModel):
    user_email: str
    user_id: str
    workspace_ids: list[str] = Field(default_factory=list)
    # The organizations they are counted in (platform scope only).
    organization_ids: list[str] = Field(default_factory=list)


class UsersResponse(BaseModel):
    users: list[UserRow]
    directory: list[UsersDirectoryEntry]


class WorkspacesDirectoryEntry(BaseModel):
    workspace_id: str
    workspace_name: str
    # Its organization (platform scope only).
    organization_id: str | None = None


class OrganizationsDirectoryEntry(BaseModel):
    organization_id: str
    organization_name: str
    # Its figures are read in this time zone once the platform is cut to it.
    timezone: str


class WorkspacesResponse(BaseModel):
    workspaces: list[WorkspaceRow]
    directory: list[WorkspacesDirectoryEntry]
    # Every organization of the platform (platform scope only).
    organizations: list[OrganizationsDirectoryEntry] = Field(default_factory=list)


class SessionsResponse(BaseModel):
    sessions: list[SessionRow]


class PagesResponse(BaseModel):
    pages: list[PageRow]


class EventsResponse(BaseModel):
    events: list[AnalyticsEvent]


UsagePeriod = Literal["this_week", "this_month", "this_year", "last_year"]


class UsageDay(BaseModel):
    date: str
    events: int


class ActivityCount(BaseModel):
    name: str
    count: int


class ActivityTypeFacet(BaseModel):
    """One event type (or tracker subtype) present in the period: ``key`` is the
    filter value (``IRI`` or ``IRI|kind``)."""

    key: str
    event_type: str
    kind: str = ""
    label: str
    service: str
    category: str
    count: int


class ActivityFacets(BaseModel):
    """What the period holds, before any filter: the choices the filters offer."""

    categories: list[ActivityCount]
    outcomes: list[ActivityCount]
    types: list[ActivityTypeFacet]


class ActivityFilters(BaseModel):
    """The filters a response applied (empty: every value)."""

    categories: list[str] = Field(default_factory=list)
    types: list[str] = Field(default_factory=list)
    outcomes: list[str] = Field(default_factory=list)


class ActivityEvent(BaseModel):
    """One attributed EventService record, as a member-facing feed shows it: its
    type, label and outcome, who, where and when; never its payload."""

    id: str
    event_type: str
    kind: str = ""
    label: str
    service: str
    category: str
    outcome: str
    timestamp: str
    user_id: str | None = None
    user_email: str | None = None
    workspace_id: str | None = None
    workspace_name: str | None = None
    # Its workspace's organization (platform scope only).
    organization_name: str | None = None
    page_path: str | None = None


class ActivityFeed(BaseModel):
    """A page of the period's records matching the filters, newest first. ``total``
    is every matching record of the period, the events KPI's count."""

    total: int
    offset: int
    limit: int
    events: list[ActivityEvent]


class UsageResponse(BaseModel):
    timezone: str
    period_start: str
    # Attributed EventService records in the period, under ``filters``: the sum of the
    # highlighted calendar days and the feed's ``total``.
    total_events: int
    page_views: int
    top_page: MostVisitedPage | None
    days: list[UsageDay]
    filters: ActivityFilters
    facets: ActivityFacets
    feed: ActivityFeed
    # The first record the activity projection holds (UTC ISO 8601); None before any.
    history_since: str | None = None


class ScopedActivityResponse(BaseModel):
    """An organization's or a workspace's attributed EventService records."""

    period: PeriodInfo
    total: int
    series: list[TimeseriesPoint]
    filters: ActivityFilters
    facets: ActivityFacets
    feed: ActivityFeed
    history_since: str | None = None


class ChatRow(BaseModel):
    """One conversation surfaced from analytics ``page_viewed`` events.

    Derived from the analytics event stream and enriched at request time with
    ``message_count`` and ``chat_title`` from the chat database (single
    grouped/IN queries batched over every conversation in the list).
    """

    conversation_id: str
    title: str
    chat_title: str | None = None
    workspace_id: str | None = None
    workspace_name: str | None = None
    user_id: str | None = None
    user_email: str | None = None
    first_viewed_at: str
    last_viewed_at: str
    page_views: int
    message_count: int = 0


class ChatsResponse(BaseModel):
    chats: list[ChatRow]
    # Whether the caller may open a conversation's messages (``ReadAnalyticsConversation``).
    can_read_messages: bool = False


class ChatMessage(BaseModel):
    """Single message in a conversation (analytics-facing projection).

    ``metadata`` mirrors the JSON persisted on ``messages.metadata_`` — most
    importantly the ``steps`` list (tool calls, tool responses, agent routing
    steps) that drives the activity stream of an assistant turn.
    """

    id: str
    role: str
    content: str
    agent: str | None = None
    created_at: str | None = None
    metadata: dict[str, Any] | None = None


class ChatDetail(BaseModel):
    """Conversation + its messages, served to the analytics UI."""

    conversation_id: str
    workspace_id: str
    user_id: str
    title: str
    agent: str
    created_at: str | None = None
    updated_at: str | None = None
    messages: list[ChatMessage] = Field(default_factory=list)


class ChatTopRow(BaseModel):
    conversation_id: str
    title: str | None = None
    user_email: str | None = None
    workspace_name: str | None = None
    message_count: int
    likes: int = 0
    dislikes: int = 0
    agents: list[str] = []
    tools: list[str] = []
    last_message_at: str | None = None


class ChatAgentRow(BaseModel):
    agent: str
    messages: int
    chats: int


class ChatToolRow(BaseModel):
    tool_name: str
    uses: int


class ChatFeedbackRow(BaseModel):
    feedback_type: str
    count: int


class ChatAnalyticsKpi(BaseModel):
    num_chats: int
    num_messages: int
    last_message_sent: str | None = None
    chat_with_most_messages: dict | None = None
    messages_liked: int = 0
    messages_disliked: int = 0
    agents_used: int = 0
    most_agent_used: str | None = None
    tools_used: int = 0
    most_tool_used: str | None = None


class ChatAnalyticsResponse(BaseModel):
    kpi: ChatAnalyticsKpi
    messages_over_time: list[TimeseriesPoint]
    chats_over_time: list[TimeseriesPoint]
    top_agents: list[ChatAgentRow]
    top_tools: list[ChatToolRow]
    feedback_distribution: list[ChatFeedbackRow]
    top_chats: list[ChatTopRow]


class IngestResponse(BaseModel):
    ok: bool = True
    stored_at: str


# ---------------------------------------------------------------------------
# Domain exceptions
# ---------------------------------------------------------------------------


class AnalyticsDomainError(Exception):
    pass


class OutOfScope(AnalyticsDomainError):
    """A workspace, user or conversation the scope does not hold: answered 404.
    ``what`` names which (``"Workspace"``, ``"User"``)."""

    def __init__(self, what: str, identifier: str) -> None:
        super().__init__(f"{what} {identifier} is not in the scope")
        self.what = what


# ---------------------------------------------------------------------------
# Scoped analytics (epic #1533): domain values and ports
# ---------------------------------------------------------------------------

Period = Literal["today", "yesterday", "this_week", "this_month"]


@dataclass(frozen=True)
class AnalyticsScope:
    """What a scoped read may count: resolved on the server (primary adapter), never
    from a request value. Only events of ``member_ids`` in ``workspace_ids`` count.

    ``organization_id`` is the organization of the scope (the workspace's for a
    workspace scope, None for a workspace in no organization); ``timezone`` is that
    organization's. ``organization_pages``: the organization's own pages (events with
    its organization and no workspace) count too, in an organization scope not cut to
    one workspace. ``admin_ids``: the platform admins counted among ``member_ids``
    because the caller included the admins.

    A ``platform`` scope is its ``organizations``' scopes side by side (``platform``):
    an event counts when it counts in one of them, so the platform's figures are the
    sum of its organizations'. Its other fields are what they hold together.
    """

    kind: Literal["platform", "organization", "workspace"]
    organization_id: str | None
    workspace_ids: tuple[str, ...]
    member_ids: tuple[str, ...]
    timezone: str = "UTC"
    # The scope's workspaces each member holds a role in (the users directory).
    member_workspaces: dict[str, tuple[str, ...]] = field(
        default_factory=dict, compare=False, hash=False
    )
    organization_pages: bool = False
    admin_ids: tuple[str, ...] = ()
    # An organization scope's name, where the platform shows its organizations.
    organization_name: str | None = None
    organizations: tuple[AnalyticsScope, ...] = ()

    @classmethod
    def platform(
        cls, organizations: Sequence[AnalyticsScope], timezone: str = "UTC"
    ) -> AnalyticsScope:
        """Every organization of ``organizations`` (their own scopes), read together
        in ``timezone``."""
        held: dict[str, list[str]] = {}
        for org in organizations:
            for uid in org.member_ids:
                held.setdefault(uid, []).extend(org.member_workspaces.get(uid, ()))
        # An admin is marked only when no organization counts them as its own.
        own = {uid for org in organizations for uid in org.member_ids if uid not in org.admin_ids}
        return cls(
            kind="platform",
            organization_id=None,
            workspace_ids=tuple(ws for org in organizations for ws in org.workspace_ids),
            member_ids=tuple(sorted(held)),
            timezone=timezone,
            member_workspaces={uid: tuple(found) for uid, found in held.items()},
            organization_pages=any(org.organization_pages for org in organizations),
            admin_ids=tuple(sorted(held.keys() - own)),
            organizations=tuple(organizations),
        )

    @property
    def parts(self) -> tuple[AnalyticsScope, ...]:
        """The scopes of one organization or workspace this one is made of."""
        return self.organizations if self.kind == "platform" else (self,)

    @cached_property
    def organization_by_workspace(self) -> dict[str, AnalyticsScope]:
        """Each workspace of a platform scope -> its organization's; nothing for another."""
        return {ws: org for org in self.organizations for ws in org.workspace_ids}

    def _platform_narrowed(
        self, organization_id: str | None, workspace_id: str | None, user_id: str | None
    ) -> AnalyticsScope:
        """Cut to an organization, or to a workspace, the platform is that organization's
        own scope (its time zone included); cut to a user, the organizations they are in."""
        if organization_id is not None:
            for org in self.organizations:
                if org.organization_id == organization_id:
                    return org.narrowed(workspace_id=workspace_id, user_id=user_id)
            raise OutOfScope("Organization", organization_id)
        if workspace_id is not None:
            owner = self.organization_by_workspace.get(workspace_id)
            if owner is None:
                raise OutOfScope("Workspace", workspace_id)
            return owner.narrowed(workspace_id=workspace_id, user_id=user_id)
        if user_id is not None:
            theirs = [org for org in self.organizations if user_id in org.member_ids]
            if not theirs:
                raise OutOfScope("User", user_id)
            return AnalyticsScope.platform(
                [org.narrowed(user_id=user_id) for org in theirs], self.timezone
            )
        return self

    def narrowed(
        self,
        *,
        organization_id: str | None = None,
        workspace_id: str | None = None,
        user_id: str | None = None,
    ) -> AnalyticsScope:
        """The scope cut to one workspace and/or one user, both of which it must
        hold (``OutOfScope`` otherwise); a platform scope also to one organization."""
        if self.kind == "platform":
            return self._platform_narrowed(organization_id, workspace_id, user_id)
        if organization_id is not None and organization_id != self.organization_id:
            raise OutOfScope("Organization", organization_id)
        workspaces = self.workspace_ids
        members = self.member_ids
        if workspace_id is not None:
            if workspace_id not in workspaces:
                raise OutOfScope("Workspace", workspace_id)
            workspaces = (workspace_id,)
        if user_id is not None:
            if user_id not in members:
                raise OutOfScope("User", user_id)
            members = (user_id,)
        return replace(
            self,
            workspace_ids=workspaces,
            member_ids=members,
            member_workspaces={m: self.member_workspaces.get(m, ()) for m in members},
            organization_pages=self.organization_pages and workspace_id is None,
            admin_ids=tuple(a for a in self.admin_ids if a in members),
        )


@dataclass(frozen=True)
class OrganizationRecord:
    """An organization as a platform read resolves it."""

    organization_id: str
    name: str
    timezone: str
    workspace_ids: tuple[str, ...]


@dataclass(frozen=True)
class Slot:
    """One bucket of a period's time series: ``label`` in the organization's time
    zone (``YYYY-MM-DDTHH`` or ``YYYY-MM-DD``), ``[start, end)`` in naive UTC."""

    label: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class PeriodWindow:
    """A calendar period resolved in a time zone: ``[start, end)`` in naive UTC (what
    the tables hold), the local bounds for display, and its buckets."""

    period: str
    timezone: str
    start: datetime
    end: datetime
    local_start: datetime
    local_end: datetime
    granularity: Literal["hour", "day"]
    slots: tuple[Slot, ...]

    def info(self) -> PeriodInfo:
        return PeriodInfo(
            period=self.period,
            date_start=self.local_start.isoformat(),
            date_end=self.local_end.isoformat(),
            timezone=self.timezone,
            granularity=self.granularity,
        )


@dataclass(frozen=True)
class RecordedEvent:
    """A tracker event as the rollups apply it: identity already set by the server
    (``user_id`` from the token, ``workspace_id`` kept only for a member,
    ``organization_id`` from the workspace). ``timestamp`` is naive UTC; ``payload``
    is the tracker payload without any email."""

    event_id: str
    timestamp: datetime
    session_id: str
    event_name: str
    user_id: str | None = None
    workspace_id: str | None = None
    organization_id: str | None = None
    page_path: str | None = None
    page_title: str | None = None
    device: str | None = None
    browser: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SessionAggregate:
    session_id: str
    user_id: str
    workspace_id: str
    started_at: datetime
    ended_at: datetime
    page_views: int
    events: int
    device: str | None
    browser: str | None


@dataclass(frozen=True)
class UserAggregate:
    user_id: str
    sessions: int
    page_views: int
    workspaces: int
    total_events: int
    last_seen: datetime | None


@dataclass(frozen=True)
class PageAggregate:
    page_path: str
    page_title: str
    views: int
    unique_users: int


@dataclass(frozen=True)
class WorkspaceAggregate:
    workspace_id: str
    active_users: int
    sessions: int
    events: int


@dataclass(frozen=True)
class OverviewAggregate:
    """The session figures of the overview and its series; active users, page views
    and workspaces are the sums of ``users`` and ``workspaces``, which it reads too."""

    total_sessions: int
    avg_session_duration_seconds: int
    returning_users: int
    sessions_per_slot: tuple[int, ...]
    users_per_slot: tuple[int, ...]


@dataclass(frozen=True)
class ConversationAggregate:
    conversation_id: str
    workspace_id: str
    user_id: str
    title: str
    agent: str
    created_at: datetime | None
    updated_at: datetime | None
    message_count: int


@dataclass(frozen=True)
class ChatTopAggregate:
    conversation_id: str
    workspace_id: str
    user_id: str
    title: str
    message_count: int
    likes: int
    dislikes: int
    agents: tuple[str, ...]
    tools: tuple[str, ...]
    last_message_at: datetime | None


@dataclass(frozen=True)
class ChatAggregate:
    num_chats: int
    num_messages: int
    likes: int
    dislikes: int
    last_message_at: datetime | None
    messages_per_slot: tuple[int, ...]
    chats_per_slot: tuple[int, ...]
    # (agent id, messages, chats), (tool, uses), (feedback type, count)
    agents: tuple[tuple[str, int, int], ...]
    tools: tuple[tuple[str, int], ...]
    feedback_types: tuple[tuple[str, int], ...]
    top_chats: tuple[ChatTopAggregate, ...]


class AnalyticsEventLogPort(ABC):
    """Where an ingested event is recorded first: the EventService log
    (``AnalyticsEventRecorded``), which the rollups' consumer reads."""

    @abstractmethod
    def save_event(self, event: dict[str, Any]) -> str:
        """Append one stamped tracker event to the log (never its email). Returns
        where it landed."""
        raise NotImplementedError


class AnalyticsEventPort(ABC):
    """Ingest side: where the tracker's events become rollups.

    ``apply_events`` is idempotent (an event already applied is skipped), so the
    consumer, a direct ingest and the backfill may all hand it the same event.
    """

    @abstractmethod
    async def apply_events(self, events: list[RecordedEvent], *, not_before: datetime) -> int:
        """Store and count the events not seen yet, newer than ``not_before``
        (naive UTC). Events with no organization get their workspace's. Returns how
        many were new."""
        raise NotImplementedError

    @abstractmethod
    async def apply_legacy_events(self, events: list[RecordedEvent], *, raw_since: datetime) -> int:
        """Count the removed analytics app's events whatever their age: the raw row
        only for those since ``raw_since`` (naive UTC), the rollups for all. An event
        is counted once however many times it is replayed, and not at all if it was
        counted already (its raw row). Returns how many were new."""
        raise NotImplementedError

    @abstractmethod
    async def purge_events(self, before: datetime) -> int:
        """Delete the raw events older than ``before`` (naive UTC); the rollups stay."""
        raise NotImplementedError

    @abstractmethod
    async def job_last_run(self, name: str) -> datetime | None:
        """When the job ``name`` last ran (naive UTC); None if never."""
        raise NotImplementedError

    @abstractmethod
    async def record_job_run(self, name: str, at: datetime) -> None:
        raise NotImplementedError

    @abstractmethod
    async def claim_job(self, name: str, *, now: datetime, every: float) -> bool:
        """Claim the run of a periodic job at ``now``: True for the one process that
        finds it never ran or last ran at least ``every`` seconds ago."""
        raise NotImplementedError

    @abstractmethod
    async def renew_job(self, name: str, *, now: datetime) -> None:
        """Keep the claim of a long job held: its run is at ``now`` (the process that
        claimed it, still working)."""
        raise NotImplementedError


class AccountUsageQueryPort(ABC):
    """Personal analytics across all scopes, always filtered by one account id."""

    @abstractmethod
    async def usage_page_views(
        self, user_id: str, window: PeriodWindow, raw_since: datetime
    ) -> list[tuple[str, int]]:
        """Page views by path, including views with no path."""
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Activity (#2136): every attributed EventService record
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ActivityFilter:
    """Which records count: each part empty means every value. ``types`` holds filter
    values (``IRI`` or ``IRI|kind``, ``event_log.normalize.type_key``)."""

    categories: tuple[str, ...] = ()
    types: tuple[str, ...] = ()
    outcomes: tuple[str, ...] = ()


# Whose records: one person's, across every scope (Account Usage), or a scope's.
ActivitySubject = str | AnalyticsScope


@dataclass(frozen=True)
class ActivityFacetRow:
    event_type: str
    kind: str
    category: str
    outcome: str
    count: int


@dataclass(frozen=True)
class ActivityRecord:
    key: str
    timestamp: datetime  # naive UTC
    event_type: str
    kind: str
    category: str
    outcome: str
    user_id: str
    workspace_id: str
    organization_id: str
    page_path: str


class ActivityProjectionPort(ABC):
    """Write side of the activity projection: idempotent by record key, so the
    consumer, the heal and a replay may hand it the same record."""

    @abstractmethod
    async def apply_activity(self, events: list[Any], *, not_before: datetime) -> int:
        """Store and count the normalized records (``event_log.normalize``) attributed
        to a person, not seen yet and not older than ``not_before`` (naive UTC).
        Records with no organization get their workspace's. Returns how many were new."""
        raise NotImplementedError

    @abstractmethod
    async def consumer_position(self, consumer_id: str) -> int:
        """The last log ``seq`` the consumer applied; 0 if none."""
        raise NotImplementedError

    @abstractmethod
    async def advance_consumer(self, consumer_id: str, last_seq: int, *, now: datetime) -> None:
        """Move the consumer to ``last_seq``, never back (several processes drain)."""
        raise NotImplementedError

    @abstractmethod
    async def reset_consumer(self, consumer_id: str, last_seq: int, *, now: datetime) -> None:
        """Move the consumer to ``last_seq`` even back: a log that restarted its ``seq``."""
        raise NotImplementedError

    @abstractmethod
    async def purge_activity(self, before: datetime) -> int:
        """Delete the records older than ``before`` (naive UTC); the counts stay."""
        raise NotImplementedError


class ActivityQueryPort(ABC):
    """Read side: the counts come from the quarter-hour rollup, the feed from the
    records; both read the same rows under the same subject, window and filter."""

    @abstractmethod
    async def activity_counts(
        self, subject: ActivitySubject, window: PeriodWindow, selection: ActivityFilter
    ) -> tuple[int, ...]:
        """Records per slot of ``window``."""
        raise NotImplementedError

    @abstractmethod
    async def activity_facets(
        self, subject: ActivitySubject, window: PeriodWindow
    ) -> list[ActivityFacetRow]:
        """Records of the window per type, subtype, category and outcome."""
        raise NotImplementedError

    @abstractmethod
    async def activity_feed(
        self,
        subject: ActivitySubject,
        window: PeriodWindow,
        selection: ActivityFilter,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[ActivityRecord], int]:
        """A page of the matching records (newest first) and how many match."""
        raise NotImplementedError

    @abstractmethod
    async def activity_history_since(self) -> datetime | None:
        """The oldest record the projection was built from (naive UTC)."""
        raise NotImplementedError

    @abstractmethod
    async def user_emails(self, user_ids: list[str]) -> dict[str, str]:
        raise NotImplementedError

    @abstractmethod
    async def workspace_names(self, workspace_ids: list[str]) -> dict[str, str]:
        raise NotImplementedError


class AnalyticsQueryPort(ABC):
    """Read side: one bounded SQL query per figure, over the rollups of a scope and
    a period. Nothing reads the whole history."""

    # -- the scope's directory -------------------------------------------------

    @abstractmethod
    async def organization_timezone(self, organization_id: str) -> str | None:
        """The organization's time zone; None for an unknown organization."""
        raise NotImplementedError

    @abstractmethod
    async def organization_workspaces(self, organization_id: str) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    async def organizations(self) -> list[OrganizationRecord]:
        """Every organization of the platform with its workspaces, by id."""
        raise NotImplementedError

    @abstractmethod
    async def workspace_organization(self, workspace_id: str) -> tuple[bool, str | None]:
        """(whether the workspace exists, its organization)."""
        raise NotImplementedError

    @abstractmethod
    async def user_emails(self, user_ids: list[str]) -> dict[str, str]:
        raise NotImplementedError

    @abstractmethod
    async def workspace_names(self, workspace_ids: list[str]) -> dict[str, str]:
        raise NotImplementedError

    @abstractmethod
    async def agent_names(self, agent_ids: list[str]) -> dict[str, str]:
        raise NotImplementedError

    # -- rollups ---------------------------------------------------------------

    @abstractmethod
    async def overview(self, scope: AnalyticsScope, window: PeriodWindow) -> OverviewAggregate:
        raise NotImplementedError

    @abstractmethod
    async def users(self, scope: AnalyticsScope, window: PeriodWindow) -> list[UserAggregate]:
        raise NotImplementedError

    @abstractmethod
    async def sessions(
        self, scope: AnalyticsScope, window: PeriodWindow, *, limit: int
    ) -> list[SessionAggregate]:
        raise NotImplementedError

    @abstractmethod
    async def pages(self, scope: AnalyticsScope, window: PeriodWindow) -> list[PageAggregate]:
        raise NotImplementedError

    @abstractmethod
    async def workspaces(
        self, scope: AnalyticsScope, window: PeriodWindow
    ) -> list[WorkspaceAggregate]:
        raise NotImplementedError

    @abstractmethod
    async def events(
        self, scope: AnalyticsScope, window: PeriodWindow, *, limit: int
    ) -> list[dict[str, Any]]:
        """The raw events (tracker payloads, newest first) of the scope and period."""
        raise NotImplementedError

    @abstractmethod
    async def chat_page_views(self, scope: AnalyticsScope, window: PeriodWindow) -> dict[str, int]:
        """Page views of each conversation's page (``/chat/<conversation id>``)."""
        raise NotImplementedError

    # -- chats (the chat tables, read only) ------------------------------------

    @abstractmethod
    async def conversations(
        self, scope: AnalyticsScope, window: PeriodWindow, *, limit: int
    ) -> list[ConversationAggregate]:
        """Conversations of the scope updated in the period, most recent first."""
        raise NotImplementedError

    @abstractmethod
    async def conversation_in_scope(
        self, scope: AnalyticsScope, conversation_id: str
    ) -> ConversationAggregate | None:
        raise NotImplementedError

    @abstractmethod
    async def chat_analytics(
        self, scope: AnalyticsScope, window: PeriodWindow, *, top: int
    ) -> ChatAggregate:
        raise NotImplementedError
