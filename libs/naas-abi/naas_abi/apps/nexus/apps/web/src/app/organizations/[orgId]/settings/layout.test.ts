// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const state = vi.hoisted(() => ({
  role: 'member' as string | null,
  access: null as null | { actions: Record<string, boolean> },
  replaced: [] as string[],
  readsAnalytics: false,
  primary: '#112233',
  organizationReads: 0,
  mobile: false,
  holdOrgRead: null as Promise<void> | null,
}));

vi.mock('next/navigation', () => ({
  usePathname: () => '/organizations/acme/settings/general',
  useParams: () => ({ orgId: 'acme' }),
  useRouter: () => ({ replace: (to: string) => state.replaced.push(to), push: () => undefined, prefetch: () => undefined }),
}));
vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => state.mobile }));
vi.mock('@/hooks/use-dev-route-warmup', () => ({ useDevRouteWarmup: () => undefined }));
vi.mock('@/hooks/use-platform-settings-access', () => ({
  usePlatformSettingsAccess: () => ({ status: 'ready', actions: {}, retry: () => undefined }),
}));
// The column: this organization's level, as the layout has read it (role, IAM access).
vi.mock('@/hooks/use-settings-levels', async () => {
  const { currentSettingsLevel, settingsLevels } = await import('@/components/settings/settings-levels');
  return {
    useSettingsTabs: ({ organization }: { organization?: { id: string; items: never[] } }) => ({
      tabs: [],
      pagesReady: true,
      level: currentSettingsLevel(
        settingsLevels({
          account: [],
          workspace: null,
          organization: organization ? { ...organization, name: 'Acme', current: true } : null,
          otherOrganizations: [],
          platform: [],
        }),
        '/organizations/acme/settings/general'
      ),
    }),
  };
});
vi.mock('@/lib/iam-admin/use-access', () => ({
  useIamAccess: () => ({ access: state.access, loading: false, error: null, can: () => false }),
}));
vi.mock('@/hooks/use-analytics-access', () => ({
  useReadsAnalytics: () => state.readsAnalytics,
  useAnalyticsAccess: () => ({
    status: 'ready' as const,
    access: { can_read: state.readsAnalytics, timezone: 'UTC' },
  }),
}));
vi.mock('@/stores/workspace', () => {
  const store = { currentWorkspaceId: 'ws-1' };
  return { useWorkspaceStore: (select: (s: typeof store) => unknown) => select(store) };
});
vi.mock('@/stores/auth', () => ({
  useAuthStore: (select: (s: unknown) => unknown) => select({ logout: () => undefined }),
  authFetch: async (url: string) => {
    if (url !== '/api/organizations/acme') {
      return new Response(JSON.stringify([{ id: 'acme' }, { id: 'beta' }]), { status: 200 });
    }
    state.organizationReads += 1;
    if (state.holdOrgRead) await state.holdOrgRead;
    return new Response(
      JSON.stringify({ name: 'Acme', current_user_role: state.role, primary_color: state.primary }),
      { status: 200 }
    );
  },
}));

import { createElement, useEffect, useState } from 'react';
import { act } from 'react';
import { settingsLevelReturnPath, settingsReturnPath } from '@/lib/settings-scope-path';
import OrganizationSettingsLayout from './layout';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  state.replaced = [];
  state.readsAnalytics = false;
  state.mobile = false;
  state.primary = '#112233';
  state.holdOrgRead = null;
  window.sessionStorage.clear();
  window.localStorage.clear();
});

async function render(): Promise<string> {
  mounted = await mount(OrganizationSettingsLayout, { children: createElement('p', null, 'GENERAL PAGE') });
  for (let i = 0; i < 4; i += 1) await mounted.flush();
  return mounted.host.textContent ?? '';
}

describe('organization settings by URL (UJ-O1)', () => {
  it('show General and the admin sections to an organization admin (Olivia)', async () => {
    state.role = 'admin';
    state.access = { actions: { 'iam:ListPolicies': true } };
    const text = await render();
    expect(text).toContain('GENERAL PAGE');
    expect(text).toContain('Users');
    expect(text).toContain('Policies');
    expect(text).not.toContain('Roles & permissions');
    expect(mounted?.host.querySelector('header [aria-label="Help"]')).not.toBeNull();
    expect(mounted?.host.querySelector('header [aria-label="Log out"]')).not.toBeNull();
  });

  it('refuse an organization member with no iam: right there (Eve, Bob)', async () => {
    state.role = 'member';
    state.access = { actions: { 'iam:ListPolicies': false } };
    const text = await render();
    expect(text).not.toContain('GENERAL PAGE');
    expect(text).not.toContain('Workspaces');
    expect(text).toContain('You have no access to these settings');
  });

  it('send a member holding iam: rights there to the first Access page they hold', async () => {
    state.role = 'member';
    state.access = { actions: { 'iam:ListPolicies': true } };
    await render();
    expect(state.replaced).toEqual(['/organizations/acme/settings/policies']);
  });

  it('show Analytics to an organization admin the analytics API lets read', async () => {
    state.role = 'admin';
    state.access = null;
    expect(await render()).not.toContain('Analytics');
    await mounted?.unmount();
    state.readsAnalytics = true;
    expect(await render()).toContain('Analytics');
  });

  it('remember a section once it opens, never a refused one or one that sends the caller elsewhere', async () => {
    state.role = 'member';
    state.access = { actions: { 'iam:ListPolicies': false } };
    expect(await render()).toContain('You have no access to these settings');
    expect(settingsReturnPath('nothing')).toBe('nothing');

    await mounted?.unmount();
    state.access = { actions: { 'iam:ListPolicies': true } };
    await render();
    expect(state.replaced).toEqual(['/organizations/acme/settings/policies']);
    expect(settingsReturnPath('nothing')).toBe('nothing');

    await mounted?.unmount();
    state.role = 'admin';
    expect(await render()).toContain('GENERAL PAGE');
    expect(settingsReturnPath('nothing')).toBe('/organizations/acme/settings/general');
    expect(settingsLevelReturnPath('organization')).toBe('/organizations/acme/settings/general');
  });

  it('show the desktop-only gate on a phone, and remember nothing (#2100)', async () => {
    state.role = 'admin';
    state.access = { actions: { 'iam:ListPolicies': true } };
    state.mobile = true;
    const text = await render();
    expect(text).toContain('Open Nexus on a larger screen to use Organization settings');
    expect(text).not.toContain('GENERAL PAGE');
    expect(text).not.toContain('Users');
    expect(settingsReturnPath('nothing')).toBe('nothing');
  });

  it('restyle on a branding update without remounting the page (#1607)', async () => {
    state.role = 'admin';
    state.access = { actions: { 'iam:ListPolicies': true } };
    let pageMounts = 0;
    function Page() {
      const [typed, setTyped] = useState('');
      useEffect(() => {
        pageMounts += 1;
      }, []);
      return createElement('input', {
        'data-page': '',
        value: typed,
        onChange: (event: { target: { value: string } }) => setTyped(event.target.value),
      });
    }
    mounted = await mount(OrganizationSettingsLayout, { children: createElement(Page) });
    for (let i = 0; i < 4; i += 1) await mounted.flush();
    await mounted.type(mounted.host.querySelector('[data-page]'), 'unsaved');
    const reads = state.organizationReads;
    const styleBefore = mounted.host.querySelector('[data-org-settings-root]')!.getAttribute('style');

    state.primary = '#445566';
    await act(async () => window.dispatchEvent(new CustomEvent('org-branding-updated')));
    for (let i = 0; i < 4; i += 1) await mounted.flush();

    expect(state.organizationReads).toBe(reads + 1);
    expect(pageMounts).toBe(1);
    expect(mounted.host.querySelector<HTMLInputElement>('[data-page]')!.value).toBe('unsaved');
    const root = mounted.host.querySelector<HTMLElement>('[data-org-settings-root]')!;
    expect(root.getAttribute('style')).not.toBe(styleBefore);
  });

  it('keeps the colours last shown while the organization is read, never Nexus green (#2171)', async () => {
    state.role = 'admin';
    state.access = { actions: { 'iam:ListPolicies': true } };
    const { rememberBrandColors } = await import('@/lib/brand-color-cache');
    rememberBrandColors('/organizations/acme/settings/general', { '--color-primary': '#0057B8' });
    let release: () => void = () => undefined;
    state.holdOrgRead = new Promise<void>((resolve) => {
      release = resolve;
    });
    mounted = await mount(OrganizationSettingsLayout, { children: createElement('p', null, 'GENERAL PAGE') });
    const pending = mounted.host.querySelector<HTMLElement>('[data-org-settings-root]')!;
    expect(pending.style.getPropertyValue('--color-primary')).toBe('#0057B8');
    expect(pending.className).not.toContain('settings-layout-root-platform-colors');
    release();
    for (let i = 0; i < 4; i += 1) await mounted.flush();
    const painted = mounted.host.querySelector<HTMLElement>('[data-org-settings-root]')!;
    expect(painted.style.getPropertyValue('--color-primary')).toBe('#112233');
  });
});
