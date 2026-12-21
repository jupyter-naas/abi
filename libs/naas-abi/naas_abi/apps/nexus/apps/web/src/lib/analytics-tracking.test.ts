// @vitest-environment jsdom
/**
 * The analytics tracker in a view ("View as"): the viewer's page views are not the person's
 * activity, and the server refuses every POST of a view: nothing is sent.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearViewFlag, setViewFlag } from './view-flag';
import { pageScope, trackEvent, trackPageView } from './analytics-tracking';
import { useAuthStore } from '@/stores/auth';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

beforeEach(() => {
  sessionStorage.clear();
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 202 })));
  useAuthStore.setState({ csrfToken: 'csrf-1' });
});
afterEach(() => {
  useAuthStore.setState({ csrfToken: null });
  clearViewFlag();
  vi.unstubAllGlobals();
});

describe('trackEvent', () => {
  it('posts the event outside a view', () => {
    trackPageView({ workspace_id: 'ws-alpha' });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('https://api.example.test/api/analytics/events');
  });

  it('records a session start once and keeps all event types in the same session', () => {
    trackEvent('workspace_opened', { workspace_id: 'ws-alpha' });
    trackPageView({ workspace_id: 'ws-alpha' });
    trackEvent('file_uploaded', { workspace_id: 'ws-alpha' });
    const payloads = vi.mocked(fetch).mock.calls.map(([, options]) => JSON.parse(String(options?.body)));
    expect(payloads.map((event) => event.event_name)).toEqual(['session_started', 'workspace_opened', 'page_viewed', 'file_uploaded']);
    expect(new Set(payloads.map((event) => event.session_id)).size).toBe(1);
  });

  it('waits for the session read: the API refuses a POST without its CSRF token', () => {
    useAuthStore.setState({ csrfToken: null });
    trackPageView({ workspace_id: 'ws-alpha' });
    trackEvent('page_viewed', { workspace_id: 'ws-beta' });
    expect(fetch).not.toHaveBeenCalled();

    useAuthStore.setState({ csrfToken: 'csrf-2' });
    // The new browser session's session_started waits with the first event.
    expect(fetch).toHaveBeenCalledTimes(3);
    const sent = vi.mocked(fetch).mock.calls.map(([, init]) => init as RequestInit);
    const bodies = sent.map((init) => JSON.parse(String(init.body)));
    expect(bodies.map((event) => event.event_name)).toEqual(['session_started', 'page_viewed', 'page_viewed']);
    expect(bodies.map((event) => event.workspace_id)).toEqual(['ws-alpha', 'ws-alpha', 'ws-beta']);
    expect(sent.every((init) => new Headers(init.headers).get('X-CSRF-Token') === 'csrf-2')).toBe(true);
  });

  it('sends nothing in a view', () => {
    setViewFlag({ workspaceId: 'ws-alpha', returnTo: null }, Date.now() + 15 * 60_000);
    trackEvent('page_viewed', { workspace_id: 'ws-alpha' });
    trackPageView({ workspace_id: 'ws-alpha' });
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe('pageScope', () => {
  it('reads the workspace of a workspace page and the organization of an organization page (#1658)', () => {
    expect(pageScope('/workspace/ws-1/chat')).toEqual({ workspace_id: 'ws-1' });
    expect(pageScope('/organizations/org-1/settings/general')).toEqual({ organization_id: 'org-1' });
    expect(pageScope('/organizations/org-1')).toEqual({ organization_id: 'org-1' });
    expect(pageScope('/settings/general')).toEqual({});
    expect(pageScope('/organizations')).toEqual({});
  });

  it('sends the organization of an organization page', () => {
    trackPageView({ ...pageScope('/organizations/org-1/settings/general') });
    const body = JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body));
    expect(body.organization_id).toBe('org-1');
    expect(body.workspace_id).toBeUndefined();
  });
});
