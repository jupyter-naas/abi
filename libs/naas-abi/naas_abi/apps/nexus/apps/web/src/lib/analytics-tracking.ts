/**
 * Lightweight, client-side analytics tracker for the Nexus app.
 *
 * Usage:
 *
 *   import { trackEvent } from '@/lib/analytics-tracking';
 *
 *   trackEvent('page_viewed', {
 *     page_path: window.location.pathname,
 *     page_title: document.title,
 *     workspace_id,
 *     workspace_name,
 *   });
 *
 * Sessions:
 *   - A session_id is generated and persisted in sessionStorage.
 *   - Sessions roll over after `INACTIVITY_MS` of no events (default 30 min).
 *   - A session_started event is emitted when a new session begins.
 *
 * The helper auto-attaches: timestamp, session_id, the signed-in user,
 * device/browser and referrer. The server stamps the authenticated identity.
 *
 * Events are POSTed to /api/analytics/events. In offline mode (no fetch /
 * SSR) the call is a no-op.
 */

import type { AnalyticsEvent, EventName } from '@/components/analytics/types';
import { getApiUrl } from '@/lib/config';
import { viewFlagActive } from '@/lib/view-flag';
import { authCredentials, getAuthHeader, useAuthStore } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';

const SESSION_KEY = 'nexus.analytics.session_id';
const SESSION_TS_KEY = 'nexus.analytics.session_last_event_ts';
const SESSION_USER_KEY = 'nexus.analytics.session_user';
const INACTIVITY_MS = 30 * 60 * 1000;

function uuid(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function getOrRotateSessionId(userId: string): { id: string; started: boolean } {
  try {
    const now = Date.now();
    const lastTsRaw = sessionStorage.getItem(SESSION_TS_KEY);
    const lastTs = lastTsRaw ? Number(lastTsRaw) : 0;
    let id = sessionStorage.getItem(SESSION_KEY);
    const started = !id || now - lastTs > INACTIVITY_MS || sessionStorage.getItem(SESSION_USER_KEY) !== userId;
    if (started || !id) {
      id = uuid();
      sessionStorage.setItem(SESSION_KEY, id);
      sessionStorage.setItem(SESSION_USER_KEY, userId);
    }
    sessionStorage.setItem(SESSION_TS_KEY, String(now));
    return { id, started };
  } catch {
    return { id: uuid(), started: false };
  }
}

function detectDevice(): string | undefined {
  if (typeof navigator === 'undefined') return undefined;
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/i.test(ua)) return 'iOS';
  if (/Android/i.test(ua)) return 'Android';
  if (/Mac/i.test(ua)) return 'Mac';
  if (/Win/i.test(ua)) return 'Windows';
  if (/Linux/i.test(ua)) return 'Linux';
  return 'Unknown';
}

function detectBrowser(): string | undefined {
  if (typeof navigator === 'undefined') return undefined;
  const ua = navigator.userAgent;
  if (/Edg\//i.test(ua)) return 'Edge';
  if (/Chrome\//i.test(ua) && !/Edg\//i.test(ua)) return 'Chrome';
  if (/Firefox\//i.test(ua)) return 'Firefox';
  if (/Safari\//i.test(ua) && !/Chrome\//i.test(ua)) return 'Safari';
  return 'Unknown';
}

// Best-effort, client-side only. Derives country from the user's locale
// region (e.g. `fr-FR` → `FR`). Locale ≠ physical location, but it works
// offline and needs no third-party call. For accurate geolocation, enrich
// server-side from the request IP (e.g. `x-vercel-ip-country`).
function detectCountry(): string | undefined {
  if (typeof navigator === 'undefined') return undefined;
  try {
    const tag = navigator.language;
    if (!tag) return undefined;
    const region = new Intl.Locale(tag).region;
    return region || undefined;
  } catch {
    return undefined;
  }
}

function shortReferrer(): string | undefined {
  if (typeof document === 'undefined' || !document.referrer) return undefined;
  try {
    return new URL(document.referrer).hostname || undefined;
  } catch {
    return document.referrer;
  }
}

function getCurrentUser(): { id?: string; email?: string } {
  if (typeof window === 'undefined') return {};

  // Preferred path: read directly from the running zustand auth store. This
  // always reflects the live session, including the case where the user has
  // just logged in and persistence hasn't flushed to localStorage yet.
  try {
    const user = useAuthStore.getState().user;
    if (user?.id) return { id: user.id, email: user.email };
  } catch {
    // Store not available (e.g. very early on first render) — fall through.
  }

  // Fallback: parse the persisted snapshot from localStorage. Key matches
  // the zustand persist name in src/stores/auth.ts.
  try {
    const raw = localStorage.getItem('nexus-auth');
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    const user = parsed?.state?.user;
    if (!user) return {};
    return { id: user.id, email: user.email };
  } catch {
    return {};
  }
}

export interface TrackContext {
  workspace_id?: string;
  workspace_name?: string;
  organization_id?: string;
  page_path?: string;
  page_title?: string;
}

/**
 * The scope of a page, from its path: a workspace page (`/workspace/<id>/...`) its
 * workspace, an organization page (`/organizations/<id>/...`) its organization. The server
 * keeps either only for someone who may see it.
 */
export function pageScope(pathname: string): Pick<TrackContext, 'workspace_id' | 'organization_id'> {
  const workspace = pathname.match(/^\/workspace\/([^/]+)/);
  if (workspace) return { workspace_id: workspace[1] };
  const organization = pathname.match(/^\/organizations\/([^/]+)/);
  return organization ? { organization_id: organization[1] } : {};
}

function resolveWorkspaceName(workspace_id?: string): string | undefined {
  if (!workspace_id) return undefined;
  try {
    const ws = useWorkspaceStore.getState().workspaces.find((w) => w.id === workspace_id);
    return ws?.name;
  } catch {
    return undefined;
  }
}

function decoratePageTitle(title: string, path: string): string {
  const m = path.match(/\/chat\/(conv-[^/?#]+)/);
  return m ? `${title} - ${m[1]}` : title;
}

export function trackEvent(
  event_name: EventName,
  context: TrackContext & { properties?: Record<string, unknown> } = {},
): void {
  if (typeof window === 'undefined') return;
  // A view is not the person's activity, and the server refuses every POST of one.
  if (viewFlagActive()) return;

  const user = getCurrentUser();
  const session = getOrRotateSessionId(user.id ?? '');
  const page_path = context.page_path ?? window.location.pathname;
  const base_title = context.page_title ?? document.title.split(' | ')[0];
  const event: AnalyticsEvent = {
    event_id: uuid(),
    timestamp: new Date().toISOString(),
    session_id: session.id,
    event_name,
    user_id: user.id,
    user_email: user.email,
    workspace_id: context.workspace_id,
    workspace_name: context.workspace_name ?? resolveWorkspaceName(context.workspace_id),
    organization_id: context.workspace_id ? undefined : context.organization_id,
    page_path,
    page_title: decoratePageTitle(base_title, page_path),
    properties: context.properties,
    device: detectDevice(),
    browser: detectBrowser(),
    country: detectCountry(),
    referrer: shortReferrer(),
  };

  // A new browser session's first event says so (30-minute idle boundary).
  if (session.started && event_name !== 'session_started') {
    post({ ...event, event_id: uuid(), event_name: 'session_started', properties: undefined });
  }
  post(event);
}

/**
 * Events made before the page load's session read: the API refuses a cookie session's POST
 * without its CSRF token (403), so they wait for the token, then go. Bounded: a page that never
 * gets a session (signed out) keeps the first ones only. Not `withAuth`: each early event would
 * start its own session read (`adoptCookieSession` shares none in flight).
 */
const WAITING_MAX = 20;
let waiting: AnalyticsEvent[] = [];
let stopWaiting: (() => void) | null = null;

function post(event: AnalyticsEvent): void {
  if (useAuthStore.getState().csrfToken) return send(event);
  if (waiting.length < WAITING_MAX) waiting.push(event);
  stopWaiting ??= useAuthStore.subscribe(({ csrfToken }) => {
    if (!csrfToken) return;
    stopWaiting?.();
    stopWaiting = null;
    const ready = waiting;
    waiting = [];
    ready.forEach(send);
  });
}

// Fire-and-forget POST to the Nexus API, which persists through ABI's object storage service.
// keepalive lets events sent during unload still ship. Not authFetch: a 401 here must not log
// the user out.
function send(event: AnalyticsEvent): void {
  try {
    fetch(`${getApiUrl()}/api/analytics/events`, {
      method: 'POST',
      headers: eventHeaders(),
      credentials: authCredentials(),
      body: JSON.stringify(event),
      keepalive: true,
    }).catch(() => {
      // Swallow — tracking must never break the app.
    });
  } catch {
    // ignore
  }
}

function eventHeaders(): Record<string, string> {
  // The session's cookie travels with the request; its CSRF token goes in the header.
  return { 'Content-Type': 'application/json', ...getAuthHeader('POST') };
}

/**
 * Convenience helper for the very common page_viewed event.
 *
 *   trackPageView({ workspace_id, workspace_name });
 */
export function trackPageView(context: TrackContext = {}): void {
  trackEvent('page_viewed', context);
}
