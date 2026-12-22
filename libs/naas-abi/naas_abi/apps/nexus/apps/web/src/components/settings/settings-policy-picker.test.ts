// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Bot, Database, Files, Package, SlidersHorizontal, Users } from 'lucide-react';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { FeatureAccessState } from '@/app/workspace/[workspaceId]/settings/features/feature-access-model';
import type { SettingsLevel } from './settings-levels';

const NAV = vi.hoisted(() => ({
  path: '/workspace/ws-1/settings/datasets',
  policy: null as string | null,
  pushed: [] as string[],
}));
vi.mock('next/navigation', () => ({
  usePathname: () => NAV.path,
  useSearchParams: () => ({ get: (key: string) => (key === 'policy' ? NAV.policy : null) }),
  useRouter: () => ({ push: (to: string) => NAV.pushed.push(to), prefetch: () => undefined, replace: () => undefined }),
}));
// The organization and workspace pickers atop the column are checked on their own.
vi.mock('./settings-scope-switcher', () => ({ SettingsScopeSwitcher: () => null }));

import { SettingsLevelsNav } from './settings-levels-nav';
import { usePolicyChoiceStore, usePolicyViewStore } from './settings-policy-picker';
import { useFeaturesSubgroup } from './features-subgroup';

const WS = 'abi:nexus:organization/acme/nexus:workspace/ws-1';
const ACCESS = { id: 'pol_w', name: 'Alpha access', owner_scope: WS };
const GRANTS = { id: 'pol_g', name: 'Analysts grants', owner_scope: WS };

const row = (key: string, choice: 'everyone' | 'nobody') => ({
  key,
  label: key,
  choice,
  principals: [],
  policy: null,
  hand_edited: false,
  offered: true,
  held: true,
  editable: true,
  reason: null,
  also: [],
});

const state = (policy: typeof ACCESS, rows: ReturnType<typeof row>[]): FeatureAccessState => ({
  workspace_id: 'ws-1',
  scope: WS,
  access_policy: ACCESS,
  policy,
  policies: [ACCESS, GRANTS],
  members_group: null,
  can: { create: true, attach: true, detach: true, widen: true },
  features: rows,
});

const link = (page: string, label: string, icon = Bot) => ({ href: `/workspace/ws-1/settings/${page}`, label, icon });
const LEVEL: SettingsLevel = {
  id: 'workspace',
  label: 'Workspace',
  index: '/workspace/ws-1/settings',
  groups: [
    { label: null, links: [{ ...link('users', 'Users', Users), description: 'The members of this workspace and their role' }] },
    { label: 'Access', links: [link('features', 'Features', SlidersHorizontal), link('modules', 'Modules', Package)] },
    {
      id: 'features',
      label: 'Features',
      links: [
        link('agents', 'Agents'),
        link('datasets', 'Datasets', Database),
        link('files', 'Files', Files),
      ],
    },
  ],
};

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  NAV.policy = null;
  NAV.pushed = [];
  NAV.path = '/workspace/ws-1/settings/datasets';
  usePolicyViewStore.setState({ views: {} });
  usePolicyChoiceStore.setState({ chosen: {} });
  useFeaturesSubgroup.setState({ open: false });
});

const hrefs = (m: Mounted) => [...m.host.querySelectorAll('nav a')].map((a) => a.getAttribute('href'));

describe('the policy of a workspace’s Settings column', () => {
  it('hangs the Features pages under Access › Features, folded by default, with no Policy picker', async () => {
    NAV.path = '/workspace/ws-1/settings/users';
    usePolicyViewStore.setState({
      views: { 'ws-1|': { status: 'ready', state: state(ACCESS, [row('agents', 'everyone'), row('datasets', 'everyone')]) } },
    });
    mounted = await mount(SettingsLevelsNav, { level: LEVEL });
    await mounted.flush();
    // No Features heading any more: its pages are Access › Features' sub-group, folded.
    expect([...mounted.host.querySelectorAll('h2')].map((h) => h.textContent)).toEqual(['Access']);
    expect(mounted.host.querySelector('[data-policy-picker]')).toBeNull();
    expect(hrefs(mounted)).toEqual([
      '/workspace/ws-1/settings/users',
      '/workspace/ws-1/settings/features',
      '/workspace/ws-1/settings/modules',
    ]);
    const toggle = mounted.host.querySelector('a[href="/workspace/ws-1/settings/features"] + button[data-action="subgroup"]')!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    await mounted.click(toggle);
    // The policy is picked atop the pages (`WorkspacePolicyPicker`), not in the column.
    expect(mounted.host.querySelector('[data-features-subgroup]')).not.toBeNull();
    expect(mounted.host.querySelector('[data-policy-picker], .search-picker-trigger')).toBeNull();
    expect(hrefs(mounted)).toEqual([
      '/workspace/ws-1/settings/users',
      '/workspace/ws-1/settings/features',
      // The sub-group, under Access › Features.
      '/workspace/ws-1/settings/agents',
      '/workspace/ws-1/settings/datasets',
      '/workspace/ws-1/settings/files',
      '/workspace/ws-1/settings/modules',
    ]);
  });

  it('with another policy picked, the Access and Features links carry it, and Features lists what it grants', async () => {
    NAV.policy = 'pol_g';
    usePolicyViewStore.setState({
      views: {
        'ws-1|pol_g': {
          status: 'ready',
          state: state(GRANTS, [row('agents', 'nobody'), row('datasets', 'everyone'), row('files', 'nobody')]),
        },
      },
    });
    mounted = await mount(SettingsLevelsNav, { level: LEVEL });
    await mounted.flush();
    // A page of the sub-group open: it unfolds by itself (a Configure link of Access › Features).
    expect(mounted.host.querySelector('[data-features-subgroup]')).not.toBeNull();
    expect(mounted.host.querySelector('[data-policy-picker], .search-picker-trigger')).toBeNull();
    expect(hrefs(mounted)).toEqual([
      '/workspace/ws-1/settings/users',
      '/workspace/ws-1/settings/features?policy=pol_g',
      '/workspace/ws-1/settings/datasets?policy=pol_g',
      '/workspace/ws-1/settings/modules?policy=pol_g',
    ]);
    // The page open stays marked, its link carrying the policy.
    expect(mounted.host.querySelector('nav a[aria-current="page"]')?.getAttribute('href')).toBe(
      '/workspace/ws-1/settings/datasets?policy=pol_g'
    );
  });

  it('keeps the policy picked on its links while another page is open, and drops it on "<W> access"', async () => {
    usePolicyViewStore.setState({
      views: {
        'ws-1|pol_g': { status: 'ready', state: state(GRANTS, [row('agents', 'everyone'), row('datasets', 'everyone')]) },
        'ws-1|': { status: 'ready', state: state(ACCESS, [row('agents', 'everyone'), row('datasets', 'everyone')]) },
      },
    });
    // Datasets on Analysts grants, then Users.
    NAV.policy = 'pol_g';
    mounted = await mount(SettingsLevelsNav, { level: LEVEL });
    await mounted.flush();
    await mounted.unmount();
    NAV.policy = null;
    NAV.path = '/workspace/ws-1/settings/users';
    mounted = await mount(SettingsLevelsNav, { level: LEVEL });
    await mounted.flush();
    // The Features pages stay unfolded since Datasets was open.
    expect(hrefs(mounted)).toEqual([
      '/workspace/ws-1/settings/users',
      '/workspace/ws-1/settings/features?policy=pol_g',
      '/workspace/ws-1/settings/agents?policy=pol_g',
      '/workspace/ws-1/settings/datasets?policy=pol_g',
      '/workspace/ws-1/settings/modules?policy=pol_g',
    ]);
    // Modules opened without `?policy=` (a link of another page): "<W> access", for the column too.
    await mounted.unmount();
    NAV.path = '/workspace/ws-1/settings/modules';
    mounted = await mount(SettingsLevelsNav, { level: LEVEL });
    await mounted.flush();
    expect(hrefs(mounted)).toEqual([
      '/workspace/ws-1/settings/users',
      '/workspace/ws-1/settings/features',
      '/workspace/ws-1/settings/agents',
      '/workspace/ws-1/settings/datasets',
      '/workspace/ws-1/settings/files',
      '/workspace/ws-1/settings/modules',
    ]);
    // Remembered by workspace.
    expect(usePolicyChoiceStore.getState().chosen).toEqual({ 'ws-1': null });
  });

  it('reads the policies once per workspace and policy', async () => {
    const read = vi.fn().mockResolvedValue(state(ACCESS, []));
    usePolicyViewStore.getState().load('ws-2', null, { read, save: vi.fn() });
    usePolicyViewStore.getState().load('ws-2', null, { read, save: vi.fn() });
    await Promise.resolve();
    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledWith('ws-2', null);
    usePolicyViewStore.getState().forget('ws-2');
    expect(usePolicyViewStore.getState().views['ws-2|']).toBeUndefined();
  });
});

describe('the search of a Settings column', () => {
  const search = (m: Mounted) => m.host.querySelector<HTMLInputElement>('[data-settings-search] input')!;

  it('sits under the pickers and finds a page by its name or what it is for', async () => {
    NAV.path = '/workspace/ws-1/settings/users';
    usePolicyViewStore.setState({ views: { 'ws-1|': { status: 'ready', state: state(ACCESS, []) } } });
    mounted = await mount(SettingsLevelsNav, { level: LEVEL });
    await mounted.flush();
    expect(search(mounted).placeholder).toBe('Search settings…');
    // By what it is for.
    await mounted.type(search(mounted), 'role');
    expect(hrefs(mounted)).toEqual(['/workspace/ws-1/settings/users']);
    // A page of the Features sub-group: Access › Features stays above it, unfolded.
    await mounted.type(search(mounted), 'data');
    expect(hrefs(mounted)).toEqual(['/workspace/ws-1/settings/features', '/workspace/ws-1/settings/datasets']);
    await mounted.type(search(mounted), 'nothing like it');
    expect(mounted.host.textContent).toContain('No page matches.');
    await mounted.type(search(mounted), '');
    expect(hrefs(mounted)).toEqual([
      '/workspace/ws-1/settings/users',
      '/workspace/ws-1/settings/features',
      '/workspace/ws-1/settings/modules',
    ]);
  });
});

describe('the Features pages of an organization and of the platform', () => {
  const orgLink = (page: string, label: string, icon = Bot) => ({ href: `/organizations/acme/settings/${page}`, label, icon });
  const ORG: SettingsLevel = {
    id: 'organization',
    label: 'Organization',
    index: '/organizations/acme/settings/general',
    groups: [
      { label: null, links: [orgLink('general', 'General', Users)] },
      { label: 'Access', links: [orgLink('features', 'Features', SlidersHorizontal), orgLink('modules', 'Modules', Package)] },
      { id: 'features', label: 'Features', links: [orgLink('datasets', 'Datasets', Database), orgLink('files', 'Files', Files)] },
    ],
  };
  const PLATFORM: SettingsLevel = {
    id: 'platform',
    label: 'Platform',
    index: '/settings/general',
    groups: [
      { label: null, links: [{ href: '/settings/general', label: 'General', icon: Users }] },
      {
        label: 'Access',
        links: [
          { href: '/settings/access/features', label: 'Features', icon: SlidersHorizontal },
          { href: '/settings/access/modules', label: 'Modules', icon: Package },
        ],
      },
      {
        id: 'features',
        label: 'Features',
        links: [
          { href: '/settings/features/datasets', label: 'Datasets', icon: Database },
          { href: '/settings/features/files', label: 'Files', icon: Files },
        ],
      },
    ],
  };

  it('hang under the organization’s Access › Features, folded, with no Features heading', async () => {
    NAV.path = '/organizations/acme/settings/general';
    mounted = await mount(SettingsLevelsNav, { level: ORG });
    await mounted.flush();
    expect([...mounted.host.querySelectorAll('h2')].map((h) => h.textContent)).toEqual(['Access']);
    expect(hrefs(mounted)).toEqual([
      '/organizations/acme/settings/general',
      '/organizations/acme/settings/features',
      '/organizations/acme/settings/modules',
    ]);
    await mounted.click(mounted.host.querySelector('a[href="/organizations/acme/settings/features"] + button[data-action="subgroup"]')!);
    expect(hrefs(mounted)).toEqual([
      '/organizations/acme/settings/general',
      '/organizations/acme/settings/features',
      '/organizations/acme/settings/datasets',
      '/organizations/acme/settings/files',
      '/organizations/acme/settings/modules',
    ]);
  });

  it('hang under the platform’s Access › Features, unfolded when one of them is open', async () => {
    NAV.path = '/settings/features/files';
    mounted = await mount(SettingsLevelsNav, { level: PLATFORM });
    await mounted.flush();
    expect([...mounted.host.querySelectorAll('h2')].map((h) => h.textContent)).toEqual(['Access']);
    expect(mounted.host.querySelector('a[href="/settings/access/features"] + button[data-action="subgroup"]')?.getAttribute('aria-expanded')).toBe('true');
    expect(hrefs(mounted)).toEqual([
      '/settings/general',
      '/settings/access/features',
      '/settings/features/datasets',
      '/settings/features/files',
      '/settings/access/modules',
    ]);
    expect(mounted.host.querySelector('nav a[aria-current="page"]')?.getAttribute('href')).toBe('/settings/features/files');
  });
});
