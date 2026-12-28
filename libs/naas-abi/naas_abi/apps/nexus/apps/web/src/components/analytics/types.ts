export type EventName =
  | 'session_started'
  | 'session_ended'
  | 'page_viewed'
  | 'workspace_opened'
  | 'workspace_created'
  | 'workspace_updated'
  | 'file_uploaded'
  | 'button_clicked'
  | 'search_performed'
  | 'export_clicked'
  | 'invite_sent'
  | 'login'
  | 'logout'
  | 'error_seen';

export interface AnalyticsEvent {
  event_id: string;
  timestamp: string;
  user_id?: string;
  user_email?: string;
  workspace_id?: string;
  workspace_name?: string;
  /** An organization's own page (no workspace); the server keeps it for its people. */
  organization_id?: string;
  session_id: string;
  event_name: EventName;
  page_path?: string;
  page_title?: string;
  properties?: Record<string, unknown>;
  device?: string;
  browser?: string;
  country?: string;
  referrer?: string;
}

/** The four calendar periods the API accepts (`?period=`), in the organization's timezone. */
export type AnalyticsPeriod = 'today' | 'yesterday' | 'this_week' | 'this_month';

/** Bucket size of a period's time series: `YYYY-MM-DDTHH` (hour) or `YYYY-MM-DD` (day). */
export type AnalyticsGranularity = 'hour' | 'day';

/** The period a response covers, as the server computed it (`OverviewResponse.period`). */
export interface PeriodInfo {
  period: AnalyticsPeriod | string;
  /** ISO-8601 with offset. */
  date_start: string;
  date_end: string;
  /** IANA name, e.g. `Europe/Paris`. */
  timezone: string;
  granularity: AnalyticsGranularity;
}

/** `GET {base}/analytics/access`: what the caller may read at a scope. */
export interface AnalyticsAccess {
  can_read: boolean;
  can_read_conversations: boolean;
  /** A platform admin may count the platform admins too (`?include_admins=true`). */
  can_include_admins: boolean;
  timezone: string;
}

export interface UsersDirectoryEntry {
  user_id: string;
  user_email: string;
  workspace_ids: string[];
  /** The organizations they are counted in (platform scope only). */
  organization_ids?: string[];
}

export interface WorkspacesDirectoryEntry {
  workspace_id: string;
  workspace_name: string;
  /** Its organization (platform scope only). */
  organization_id?: string | null;
}

/** An organization of the platform, whose figures are read in its own time zone. */
export interface OrganizationsDirectoryEntry {
  organization_id: string;
  organization_name: string;
  timezone: string;
}

export interface TimeseriesPoint {
  date: string;
  value: number;
}

export interface OverviewKpi {
  active_users: number;
  total_sessions: number;
  avg_sessions_per_user: number;
  total_page_views: number;
  workspaces_used: number;
  avg_session_duration_seconds: number;
  returning_users: number;
  most_active_workspace: { id: string; name: string; events: number; organization_name?: string | null } | null;
}

export interface UserRow {
  user_id: string;
  user_email: string;
  sessions: number;
  page_views: number;
  workspaces: number;
  last_seen: string;
  total_events: number;
  /** A platform admin, counted because the analytics include the admins. */
  platform_admin?: boolean;
}

export interface PageRow {
  page_path: string;
  page_title: string;
  views: number;
  unique_users: number;
}

export interface WorkspaceRow {
  workspace_id: string;
  workspace_name: string;
  active_users: number;
  sessions: number;
  events: number;
  /** Its organization's name (platform scope only): two may have a workspace of one name. */
  organization_name?: string | null;
}

export interface SessionRow {
  session_id: string;
  user_id?: string | null;
  user_email: string;
  workspace_name?: string;
  /** Its workspace's organization (platform scope only). */
  organization_name?: string | null;
  started_at: string;
  ended_at: string;
  duration_seconds: number;
  page_views: number;
  events: number;
  device?: string;
  browser?: string;
}

export interface UserDetail {
  user_email: string;
  user_id: string;
  first_seen: string;
  last_seen: string;
  total_sessions: number;
  total_page_views: number;
  workspaces_used: { id: string; name: string }[];
  most_visited_page: { path: string; title: string; views: number } | null;
  sessions: SessionRow[];
  pages: PageRow[];
  events: AnalyticsEvent[];
}

export interface OverviewResponse {
  kpi: OverviewKpi;
  period?: PeriodInfo;
  sessions_over_time: TimeseriesPoint[];
  active_users_over_time: TimeseriesPoint[];
  top_users: UserRow[];
  top_pages: PageRow[];
  workspace_activity: WorkspaceRow[];
  recent_activity: AnalyticsEvent[];
}

export interface ChatRow {
  conversation_id: string;
  title: string;
  chat_title?: string | null;
  workspace_id?: string | null;
  workspace_name?: string | null;
  user_id?: string | null;
  user_email?: string | null;
  first_viewed_at: string;
  last_viewed_at: string;
  page_views: number;
  message_count: number;
}

export interface ChatsResponse {
  chats: ChatRow[];
  /** Whether the caller may open a conversation's messages and export it. */
  can_read_messages?: boolean;
}

export interface UsersResponse {
  users: UserRow[];
  directory: UsersDirectoryEntry[];
}

export interface WorkspacesResponse {
  workspaces: WorkspaceRow[];
  directory: WorkspacesDirectoryEntry[];
  /** Every organization (platform scope only). */
  organizations?: OrganizationsDirectoryEntry[];
}

export interface SessionsResponse {
  sessions: SessionRow[];
}

export interface PagesResponse {
  pages: PageRow[];
}

export interface EventsResponse {
  events: AnalyticsEvent[];
}

export interface ChatMessageStep {
  tool_name: string;
  prefix: string;
  status: string;
  input?: string | null;
  output?: string | null;
}

export type ChatMessageFeedback = 'like' | 'dislike';

export interface ChatMessageMetadata {
  execution_time?: number | null;
  steps?: ChatMessageStep[];
  sources?: string[];
  feedback?: ChatMessageFeedback | null;
  feedback_type?: string | null;
  feedback_detail?: string | null;
  feedback_severity?: number | null;
  [key: string]: unknown;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system' | string;
  content: string;
  agent?: string | null;
  created_at?: string | null;
  metadata?: ChatMessageMetadata | null;
}

export interface ChatTopRow {
  conversation_id: string;
  title?: string | null;
  user_email?: string | null;
  workspace_name?: string | null;
  message_count: number;
  likes: number;
  dislikes: number;
  agents?: string[] | null;
  tools?: string[] | null;
  last_message_at?: string | null;
}

export interface ChatAgentRow {
  agent: string;
  messages: number;
  chats: number;
}

export interface ChatToolRow {
  tool_name: string;
  uses: number;
}

export interface ChatFeedbackRow {
  feedback_type: string;
  count: number;
}

export interface ChatAnalyticsKpi {
  num_chats: number;
  num_messages: number;
  last_message_sent?: string | null;
  chat_with_most_messages?: { id: string; title: string; count: number } | null;
  messages_liked: number;
  messages_disliked: number;
  agents_used: number;
  most_agent_used?: string | null;
  tools_used: number;
  most_tool_used?: string | null;
}

export interface ChatAnalyticsResponse {
  kpi: ChatAnalyticsKpi;
  messages_over_time: TimeseriesPoint[];
  chats_over_time: TimeseriesPoint[];
  top_agents: ChatAgentRow[];
  top_tools: ChatToolRow[];
  feedback_distribution: ChatFeedbackRow[];
  top_chats: ChatTopRow[];
}

export interface ChatDetail {
  conversation_id: string;
  workspace_id: string;
  user_id: string;
  title: string;
  agent: string;
  created_at?: string | null;
  updated_at?: string | null;
  messages: ChatMessage[];
}

// ---------------------------------------------------------------------------
// Activity (#2136): every attributed EventService record, the same contract for
// Account Usage (`/api/auth/usage`) and a scope's `/analytics/activity`.
// ---------------------------------------------------------------------------

export type ActivityCategory = 'interaction' | 'activity' | 'access' | 'system';
export type ActivityOutcome = 'success' | 'denied' | 'failure';

export interface ActivityCount<N extends string = string> {
  name: N;
  count: number;
}

/** One event type (or tracker subtype) of the period: `key` is its filter value. */
export interface ActivityTypeFacet {
  key: string;
  event_type: string;
  kind: string;
  label: string;
  service: string;
  category: ActivityCategory;
  count: number;
}

export interface ActivityFacets {
  categories: ActivityCount<ActivityCategory>[];
  outcomes: ActivityCount<ActivityOutcome>[];
  types: ActivityTypeFacet[];
}

export interface ActivityFilters {
  categories: ActivityCategory[];
  types: string[];
  outcomes: ActivityOutcome[];
}

export interface ActivityEvent {
  id: string;
  event_type: string;
  kind: string;
  label: string;
  service: string;
  category: ActivityCategory;
  outcome: ActivityOutcome;
  timestamp: string;
  user_id: string | null;
  user_email: string | null;
  workspace_id: string | null;
  workspace_name: string | null;
  /** Its workspace's organization (platform scope only). */
  organization_name?: string | null;
  page_path: string | null;
}

export interface ActivityFeed {
  /** Every record of the period matching the filters: the events count. */
  total: number;
  offset: number;
  limit: number;
  events: ActivityEvent[];
}

export interface ScopedActivityResponse {
  period: PeriodInfo;
  total: number;
  series: TimeseriesPoint[];
  filters: ActivityFilters;
  facets: ActivityFacets;
  feed: ActivityFeed;
  history_since: string | null;
}
