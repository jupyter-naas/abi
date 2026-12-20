// @vitest-environment jsdom
/**
 * Organization › Workspaces lists every workspace of the organization (#2066). Rendering the
 * table must not warm a route per row: the "Open" link prefetches its workspace on intent only
 * (pointer, focus, touch), as the Settings column does (#1609).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';

const nav = vi.hoisted(() => ({ prefetched: [] as string[], linkPrefetch: [] as unknown[] }));

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ orgId: 'acme' }),
  useRouter: () => ({ prefetch: (href: string) => nav.prefetched.push(href), push: vi.fn() }),
}));
vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, prefetch, ...rest }: { href: string; children: unknown; prefetch?: unknown }) => {
      nav.linkPrefetch.push(prefetch);
      return createElement('a', { href, ...rest }, children as never);
    },
  };
});

import { clearResources } from '@/lib/resource-cache';
import { clearViewFlag } from '@/lib/view-flag';
import { useAuthStore, type User } from '@/stores/auth';
import OrganizationWorkspacesPage from './workspaces';

const admin: User = { id: 'admin', email: 'admin@example.invalid', name: 'Admin', createdAt: new Date() };
const workspace = (id: string) => ({
  id,
  name: `Workspace ${id}`,
  slug: id,
  owner_id: 'admin',
  organization_id: 'acme',
  created_at: '2026-12-01T00:00:00Z',
});

let mounted: Mounted | null = null;

beforeEach(() => {
  clearViewFlag();
  useAuthStore.setState({ user: admin, csrfToken: 'csrf-admin', isAuthenticated: true });
  clearResources();
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const path = new URL(input).pathname;
    if (path === '/api/organizations/acme/workspaces') return Response.json(['ws-a', 'ws-b', 'ws-c'].map(workspace));
    if (path === '/api/organizations/acme') return Response.json({ id: 'acme', name: 'Acme', current_user_role: 'member' });
    return Response.json({});
  }));
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  nav.prefetched = [];
  nav.linkPrefetch = [];
});

const openLink = (id: string) =>
  mounted!.host.querySelector<HTMLAnchorElement>(`a[data-action="open"][href="/workspace/${id}/home"]`)!;

async function open() {
  mounted = await mount(OrganizationWorkspacesPage, {});
  for (let i = 0; i < 20 && !mounted.host.querySelector('a[data-action="open"]'); i += 1) await mounted.flush();
}

describe('Organization › Workspaces prefetch', () => {
  it('prefetches no workspace as the table renders', async () => {
    await open();
    expect(mounted!.host.querySelectorAll('a[data-action="open"]')).toHaveLength(3);
    expect(nav.linkPrefetch.length).toBeGreaterThan(0);
    expect(nav.linkPrefetch.every((prefetch) => prefetch === false)).toBe(true);
    expect(nav.prefetched).toEqual([]);
  });

  it('prefetches the workspace an Open link leads to on hover, focus or touch', async () => {
    await open();
    await act(async () => {
      openLink('ws-a').dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    });
    expect(nav.prefetched).toEqual(['/workspace/ws-a/home']);

    await act(async () => openLink('ws-b').focus());
    expect(nav.prefetched).toEqual(['/workspace/ws-a/home', '/workspace/ws-b/home']);

    await act(async () => {
      openLink('ws-c').dispatchEvent(new TouchEvent('touchstart', { bubbles: true }));
    });
    expect(nav.prefetched).toEqual(['/workspace/ws-a/home', '/workspace/ws-b/home', '/workspace/ws-c/home']);
  });
});
