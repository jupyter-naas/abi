// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { Bot, Database, Package, SlidersHorizontal, Users } from 'lucide-react';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { SettingsLevel } from './settings-levels';

const WS = 'abi:nexus:organization/acme/nexus:workspace/ws-1';

// The URL: a push opens the page it names, as the router would.
const NAV = vi.hoisted(() => ({
  path: '/workspace/ws-1/settings/features',
  search: '',
  pushed: [] as string[],
}));
const go = (href: string) => {
  const [path, search = ''] = href.split('?');
  NAV.path = path;
  NAV.search = search;
};
vi.mock('next/navigation', () => ({
  usePathname: () => NAV.path,
  useParams: () => ({ workspaceId: 'ws-1' }),
  useSearchParams: () => new URLSearchParams(NAV.search),
  useRouter: () => ({ push: (to: string) => NAV.pushed.push(to), replace: () => undefined, prefetch: () => undefined }),
}));
vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});
vi.mock('@/hooks/use-workspace-resources', () => ({ reloadWorkspaceResources: vi.fn() }));
// The organization and workspace pickers atop the column are checked on their own.
vi.mock('./settings-scope-switcher', () => ({ SettingsScopeSwitcher: () => null }));

// The workspace's policies: "Alpha access" (its offer) and "Analysts grants", which grants Datasets.
const POLICIES = vi.hoisted(() => {
  const scope = 'abi:nexus:organization/acme/nexus:workspace/ws-1';
  const access = { id: 'pol_access', name: 'Alpha access', owner_scope: scope };
  const grants = { id: 'pol_g', name: 'Analysts grants', owner_scope: scope };
  return { access, grants, scope, picked: (policyId?: string | null) => (policyId === grants.id ? grants : access) };
});
const featureRow = (key: string, choice: 'everyone' | 'nobody') => ({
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
vi.mock('@/app/workspace/[workspaceId]/settings/features/feature-access-api', () => ({
  createFeatureAccessApi: () => ({
    read: async (_ws: string, policyId: string | null) => ({
      workspace_id: 'ws-1',
      scope: POLICIES.scope,
      access_policy: POLICIES.access,
      policy: POLICIES.picked(policyId),
      policies: [POLICIES.access, POLICIES.grants],
      members_group: null,
      can: { create: true, attach: true, detach: true, widen: true },
      features: [featureRow('agents', policyId ? 'nobody' : 'everyone'), featureRow('datasets', 'everyone')],
    }),
    save: vi.fn(),
  }),
}));
// Without the levels, Access › Features shows its table read-only: enough here.
vi.mock('@/lib/access-model/access-levels', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  createAccessLevelsApi: () => ({ read: () => Promise.reject(new Error('no levels')), save: vi.fn() }),
}));
vi.mock('@/app/workspace/[workspaceId]/settings/datasets/datasets-api', () => ({
  createDatasetsOfferApi: () => ({
    read: async () => ({
      workspace_id: 'ws-1',
      scope: POLICIES.scope,
      access_policy: POLICIES.access,
      ceiling: null,
      editable: true,
      rows: [],
      error: null,
    }),
    save: vi.fn(),
  }),
}));
vi.mock('@/lib/access-model/workspace-offer', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  createOfferApi: () => ({
    read: async (_ws: string, policyId?: string | null) => ({
      workspace_id: 'ws-1',
      scope: POLICIES.scope,
      access_policy: POLICIES.access,
      policy: POLICIES.picked(policyId),
      policies: [POLICIES.access, POLICIES.grants],
      editable: true,
      whole_module: '*',
      offered: { agents: [], apps: [], workflows: [], pipelines: [] },
    }),
    save: vi.fn(),
  }),
}));
vi.mock('@/lib/iam-admin/api', async (importOriginal) => {
  const { fakeApi } = await import('@/components/access/access-fixtures');
  return {
    ...(await importOriginal<object>()),
    createIamAdminApi: () => fakeApi({ publishers: async (scope: string) => ({ scope, publishers: [] }) }),
  };
});

import FeaturesSettingsPage from '@/app/workspace/[workspaceId]/settings/features/page';
import DatasetsSettingsPage from '@/app/workspace/[workspaceId]/settings/datasets/page';
import ModulesSettingsPage from '@/app/workspace/[workspaceId]/settings/modules/page';
import { SettingsLevelsNav } from './settings-levels-nav';
import { usePolicyChoiceStore, usePolicyViewStore } from './settings-policy-picker';
import { useFeaturesSubgroup } from './features-subgroup';

const link = (page: string, label: string, icon = Bot) => ({ href: `/workspace/ws-1/settings/${page}`, label, icon });
const LEVEL: SettingsLevel = {
  id: 'workspace',
  label: 'Workspace',
  index: '/workspace/ws-1/settings',
  groups: [
    { label: null, links: [link('users', 'Users', Users)] },
    { label: 'Access', links: [link('features', 'Features', SlidersHorizontal), link('modules', 'Modules', Package)] },
    { label: 'Features', links: [link('agents', 'Agents'), link('datasets', 'Datasets', Database)] },
  ],
};

let mounted: Mounted | null = null;
async function open(page: () => ReturnType<typeof createElement>) {
  await mounted?.unmount();
  mounted = await mount(page, {});
  // The page's reads, then the picker's.
  await mounted.flush();
  await mounted.flush();
  return mounted;
}
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  go('/workspace/ws-1/settings/features');
  NAV.pushed = [];
  usePolicyViewStore.setState({ views: {} });
  usePolicyChoiceStore.setState({ chosen: {} });
  useFeaturesSubgroup.setState({ open: false });
});

const picker = (m: Mounted) => m.host.querySelector<HTMLSelectElement>('[data-policy-picker] select[data-field="policy"]');
const options = (m: Mounted) => [...(picker(m)?.options ?? [])].map((o) => o.textContent);
const navHrefs = (m: Mounted) => [...m.host.querySelectorAll('nav a')].map((a) => a.getAttribute('href'));
const WITH_NAV = () => createElement(SettingsLevelsNav, { level: LEVEL });

describe('the Policy picker atop the Features and Access pages of a workspace', () => {
  it('sits atop Access › Features, "<W> access" first and picked by default; another one opens the page on it', async () => {
    const m = await open(() => createElement(FeaturesSettingsPage));
    expect(options(m)).toEqual(['Alpha access', 'Analysts grants']);
    expect(picker(m)?.value).toBe('pol_access');
    // Before the notices and the table's search.
    expect(m.host.querySelector('[data-policy-picker]')?.compareDocumentPosition(m.host.querySelector('input[type="search"]')!)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING
    );
    await m.select(picker(m), 'pol_g');
    expect(NAV.pushed).toEqual(['/workspace/ws-1/settings/features?policy=pol_g']);
  });

  it('sits atop a page under Features (Datasets), on the URL\'s policy; "<W> access" drops `?policy=`', async () => {
    go('/workspace/ws-1/settings/datasets?policy=pol_g');
    const m = await open(() => createElement(DatasetsSettingsPage));
    expect(options(m)).toEqual(['Alpha access', 'Analysts grants']);
    expect(picker(m)?.value).toBe('pol_g');
    await m.select(picker(m), 'pol_access');
    expect(NAV.pushed).toEqual(['/workspace/ws-1/settings/datasets']);
  });

  it('sits atop Modules, its search kept when another policy is picked', async () => {
    go('/workspace/ws-1/settings/modules?module=acme.sales');
    const m = await open(() => createElement(ModulesSettingsPage));
    expect(options(m)).toEqual(['Alpha access', 'Analysts grants']);
    expect(picker(m)?.value).toBe('pol_access');
    await m.select(picker(m), 'pol_g');
    expect(NAV.pushed).toEqual(['/workspace/ws-1/settings/modules?module=acme.sales&policy=pol_g']);
  });

  it('is one choice: picked on a page, the column carries it and the next page opens on it', async () => {
    go('/workspace/ws-1/settings/datasets');
    let m = await open(() => createElement('div', null, WITH_NAV(), createElement(DatasetsSettingsPage)));
    // No picker in the column any more: the page's alone.
    expect(m.host.querySelectorAll('[data-policy-picker]')).toHaveLength(1);
    expect(m.host.querySelector('nav [data-policy-picker], nav .search-picker-trigger')).toBeNull();
    await m.select(picker(m), 'pol_g');
    go(NAV.pushed[0]);
    m = await open(() => createElement('div', null, WITH_NAV(), createElement(DatasetsSettingsPage)));
    expect(picker(m)?.value).toBe('pol_g');
    expect(navHrefs(m)).toContain('/workspace/ws-1/settings/modules?policy=pol_g');
    expect(navHrefs(m)).toContain('/workspace/ws-1/settings/features?policy=pol_g');

    // Another page between (Users): the column keeps the policy picked on its links.
    go('/workspace/ws-1/settings/users');
    m = await open(WITH_NAV);
    expect(navHrefs(m)).toContain('/workspace/ws-1/settings/modules?policy=pol_g');
    expect(navHrefs(m)).toContain('/workspace/ws-1/settings/users');

    // The next page opened from the column: Modules, on that policy.
    go('/workspace/ws-1/settings/modules?policy=pol_g');
    m = await open(() => createElement(ModulesSettingsPage));
    expect(picker(m)?.value).toBe('pol_g');
    expect(m.host.textContent).toContain('Analysts grants');
  });

  it('a page that sets the policy opened without `?policy=` is on "<W> access", and so is the column after it', async () => {
    usePolicyChoiceStore.getState().remember('ws-1', 'pol_g');
    go('/workspace/ws-1/settings/datasets');
    const m = await open(() => createElement('div', null, WITH_NAV(), createElement(DatasetsSettingsPage)));
    expect(picker(m)?.value).toBe('pol_access');
    expect(navHrefs(m)).toContain('/workspace/ws-1/settings/modules');
    expect(navHrefs(m)).not.toContain('/workspace/ws-1/settings/modules?policy=pol_g');
    expect(usePolicyChoiceStore.getState().chosen['ws-1']).toBeNull();
  });
});
