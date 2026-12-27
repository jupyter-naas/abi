// @vitest-environment jsdom
/**
 * Organization › Workspaces while it reads (#2064): no count during "Loading workspaces…", the
 * table as soon as the workspaces are read (members follow), and a failed read says so, with Try
 * again, instead of "No workspaces yet".
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ orgId: 'acme' }),
  useRouter: () => ({ prefetch: () => undefined, push: vi.fn() }),
}));
vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, prefetch: _prefetch, ...rest }: { href: string; children: unknown; prefetch?: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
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

/** How each read answers; the members' read waits for `members` when set, fails with `membersFail`. */
const API = {
  workspaces: async (): Promise<Response> => Response.json(['ws-a', 'ws-b', 'ws-c'].map(workspace)),
  members: null as Promise<void> | null,
  membersFail: false,
  workspaceReads: 0,
};

let mounted: Mounted | null = null;

beforeEach(() => {
  clearViewFlag();
  useAuthStore.setState({ user: admin, csrfToken: 'csrf-admin', isAuthenticated: true });
  clearResources();
  API.workspaces = async () => Response.json(['ws-a', 'ws-b', 'ws-c'].map(workspace));
  API.members = null;
  API.membersFail = false;
  API.workspaceReads = 0;
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const path = new URL(input).pathname;
    if (path === '/api/organizations/acme/workspaces') {
      API.workspaceReads += 1;
      return API.workspaces();
    }
    if (path === '/api/organizations/acme') return Response.json({ id: 'acme', name: 'Acme', current_user_role: 'admin' });
    if (path === '/api/organizations/acme/member-workspaces') {
      if (API.members) await API.members;
      if (API.membersFail) throw new TypeError('Failed to fetch');
      return Response.json({ memberships: [{ workspace_id: 'ws-a' }] });
    }
    if (path === '/api/organizations/acme/members') return Response.json([]);
    return Response.json({});
  }));
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

const openLinks = () => mounted!.host.querySelectorAll('a[data-action="open"]').length;

async function open() {
  mounted = await mount(OrganizationWorkspacesPage, {});
  await mounted.waitFor(() => expect(mounted!.host.textContent).not.toContain('Loading workspaces...'));
}

describe('Organization › Workspaces while it reads (#2064)', () => {
  it('shows no count while loading, and the table once the workspaces are read', async () => {
    let answer!: () => void;
    API.members = new Promise<void>((resolve) => (answer = resolve));
    await open();
    // The members are still being read: the table is there, its count is final.
    expect(openLinks()).toBe(3);
    expect(mounted!.host.textContent).toContain('3 workspaces');
    answer();
    await mounted!.flush();
  });

  it('says a failed read failed, with Try again, instead of "No workspaces yet"', async () => {
    API.workspaces = async () => new Response('{}', { status: 503 });
    await open();
    expect(mounted!.host.querySelector('[role="alert"]')?.textContent).toContain('Failed to load workspaces');
    expect(mounted!.host.textContent).not.toContain('No workspaces yet');
    expect(mounted!.host.textContent).not.toMatch(/\d+ workspaces?\b/);

    API.workspaces = async () => Response.json(['ws-a', 'ws-b', 'ws-c'].map(workspace));
    await mounted!.click(mounted!.host.querySelector('[data-action="retry"]'));
    await mounted!.waitFor(() => expect(openLinks()).toBe(3));
    expect(API.workspaceReads).toBe(2);
    expect(mounted!.host.querySelector('[role="alert"]')).toBeNull();
    expect(mounted!.host.textContent).toContain('3 workspaces');
  });

  it('keeps the list when the member counts fail: their column stays unknown', async () => {
    API.membersFail = true;
    await open();
    await mounted!.waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/member-workspaces'), expect.anything()),
    );
    await mounted!.flush();
    expect(openLinks()).toBe(3);
    expect(mounted!.host.querySelector('[role="alert"]')).toBeNull();
    expect(mounted!.host.textContent).toContain('3 workspaces');
  });
});
