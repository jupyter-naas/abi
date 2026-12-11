// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(''),
  useParams: () => ({}),
  usePathname: () => '/organizations/org-1/settings/agents',
  useRouter: () => ({ replace: () => undefined, push: () => undefined }),
}));
// The module items: the offer and IAM's catalog, faked.
vi.mock('@/lib/access-model/workspace-offer', async (importOriginal) => {
  const { moduleItemsFake } = await import('@/lib/testing/module-items-fake');
  return { ...(await importOriginal<object>()), createOfferApi: () => moduleItemsFake.offer };
});
vi.mock('@/lib/iam-admin/api', async (importOriginal) => {
  const { moduleItemsFake } = await import('@/lib/testing/module-items-fake');
  return { ...(await importOriginal<object>()), createIamAdminApi: () => moduleItemsFake.iam };
});

import { ModuleItemsPage } from './module-items-page';
import { orgModulesHref, platformModulesHref } from './module-items-page-model';
import { moduleItemsFake } from '@/lib/testing/module-items-fake';
import type { OfferApi } from '@/lib/access-model/workspace-offer';

const CATALOG = {
  modules: {
    'acme.docs': {
      agent: [
        { name: 'writer', label: 'Writer' },
        { name: 'reviewer', label: 'Reviewer' },
      ],
      app: [{ name: 'notes', label: 'Notes' }],
      workflow: [{ name: 'sync', label: 'Sync' }],
      job: [{ name: 'nightly', label: 'Nightly' }],
    },
    'acme.extra': {
      agent: [{ name: 'scout', label: 'Scout' }],
      pipeline: [{ name: 'ingest', label: 'Ingest' }],
    },
  },
  offered: { agents: [{ module: 'acme.docs', name: 'writer' }] },
};

const rows = (m: Mounted) => [...m.host.querySelectorAll('[data-module-item]')].map((r) => r.getAttribute('data-module-item'));
const enabledBox = (m: Mounted, key: string) =>
  m.host.querySelector(`input[data-enabled="${key}"]`) as HTMLInputElement | null;

const page = (props: Partial<Parameters<typeof ModuleItemsPage>[0]> = {}) => ({
  page: 'agents' as const,
  target: 'org:org-1',
  description: 'The module agents its workspaces may offer',
  modulesHref: (module: string) => orgModulesHref('org-1', module),
  ...props,
});

let mounted: Mounted | null = null;
beforeEach(() => moduleItemsFake.set({}));
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Features › Agents, Apps and Orchestrations of an organization and the platform (#1982)', () => {
  it("shows an organization's admins only what its access allows (the API's ceiling)", async () => {
    moduleItemsFake.set({ ...CATALOG, ceiling: { agents: [{ module: 'acme.docs', name: '*' }] } });
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    expect(moduleItemsFake.readTargets).toEqual(['org:org-1']);
    expect(rows(m)).toEqual(['agents|acme.docs|reviewer', 'agents|acme.docs|writer']);
    expect(m.host.textContent).toContain('2 agents');
    expect(enabledBox(m, 'agents|acme.docs|writer')?.checked).toBe(true);
    expect(enabledBox(m, 'agents|acme.docs|reviewer')?.checked).toBe(false);
  });

  it('shows the platform admin every item of the modules (no ceiling): they widen it', async () => {
    moduleItemsFake.set({ ...CATALOG, ceiling: null });
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    expect(rows(m)).toEqual(['agents|acme.docs|reviewer', 'agents|acme.docs|writer', 'agents|acme.extra|scout']);
    // A module's row in the organization's Access › Modules.
    expect(m.host.querySelector('[data-module-item="agents|acme.extra|scout"] a[data-module-link]')?.getAttribute('href')).toBe(
      '/organizations/org-1/settings/modules?module=acme.extra',
    );
  });

  it('lists every item for New organizations, whatever ceiling is read, and says it is a copy', async () => {
    moduleItemsFake.set({ ...CATALOG, ceiling: { agents: [{ module: 'acme.docs', name: 'writer' }] } });
    const m = (mounted = await mount(
      ModuleItemsPage,
      page({ target: 'new-organizations', modulesHref: (module) => platformModulesHref('new-organizations', module) }),
    ));
    await m.flush();
    expect(moduleItemsFake.readTargets).toEqual(['new-organizations']);
    expect(rows(m)).toHaveLength(3);
    expect(m.host.textContent).toContain('a new organization starts offering');
    expect(m.host.querySelector('a[data-module-link]')?.getAttribute('href')).toBe(
      '/settings/access/modules?org=new-organizations&module=acme.docs',
    );
  });

  it('lists Orchestrations from jobs, workflows and pipelines alone, with a Type column', async () => {
    moduleItemsFake.set(CATALOG);
    const m = (mounted = await mount(ModuleItemsPage, page({ page: 'orchestrations' })));
    await m.flush();
    expect(rows(m)).toEqual(['jobs|acme.docs|nightly', 'workflows|acme.docs|sync', 'pipelines|acme.extra|ingest']);
    expect([...m.host.querySelectorAll('[data-filter-trigger]')].map((b) => b.getAttribute('data-filter-trigger'))).toEqual([
      'name',
      'type',
      'module',
      'enabled',
    ]);
    expect(m.host.textContent).toContain('3 orchestrations');
  });

  it('lists Apps with no Type column', async () => {
    moduleItemsFake.set(CATALOG);
    const m = (mounted = await mount(ModuleItemsPage, page({ page: 'apps' })));
    await m.flush();
    expect(rows(m)).toEqual(['apps|acme.docs|notes']);
    expect([...m.host.querySelectorAll('[data-filter-trigger]')].map((b) => b.getAttribute('data-filter-trigger'))).toEqual([
      'name',
      'module',
      'enabled',
    ]);
  });

  it("saves a switch into the organization's access, the same one Modules edits", async () => {
    moduleItemsFake.set(CATALOG);
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    await m.click(enabledBox(m, 'agents|acme.extra|scout'));
    await m.flush();
    expect(moduleItemsFake.saveTargets).toEqual(['org:org-1']);
    expect(moduleItemsFake.saves).toEqual([
      { changes: [{ kind: 'agents', module: 'acme.extra', name: 'scout', offered: true }], policyId: null },
    ]);
    expect(enabledBox(m, 'agents|acme.extra|scout')?.checked).toBe(true);
    expect(m.host.querySelector('[data-module-items-notice]')?.textContent).toBe('Scout enabled.');
  });

  it.each([
    ['org:org-1', '/api/organizations/org-1/offer'],
    ['new-organizations', '/api/platform/default-organization/offer'],
  ])('writes %s at %s', async (target, path) => {
    moduleItemsFake.set(CATALOG);
    const { createOfferApi } = await vi.importActual<typeof import('@/lib/access-model/workspace-offer')>(
      '@/lib/access-model/workspace-offer',
    );
    const calls: { url: string; method: string; body: unknown }[] = [];
    const state = {
      workspace_id: target,
      scope: 'abi:nexus:organization/org-1',
      access_policy: { id: 'pol_org', name: 'Acme access', owner_scope: 'abi:nexus:organization/org-1' },
      editable: true,
      whole_module: '*',
      offered: { agents: [], apps: [], workflows: [], pipelines: [], jobs: [] },
    };
    const fetcher = async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null });
      return new Response(JSON.stringify(state), { status: 200, headers: { 'Content-Type': 'application/json' } });
    };
    const offerApi = createOfferApi(fetcher) as OfferApi;
    const m = (mounted = await mount(ModuleItemsPage, page({ target, offerApi })));
    await m.flush();
    await m.click(enabledBox(m, 'agents|acme.docs|writer'));
    await m.flush();
    expect(calls).toEqual([
      { url: path, method: 'GET', body: null },
      { url: path, method: 'PUT', body: { changes: [{ kind: 'agents', module: 'acme.docs', name: 'writer', offered: true }] } },
    ]);
  });

  it('is read-only where IAM does not let the caller change the policy', async () => {
    moduleItemsFake.set({ ...CATALOG, editable: false });
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    expect(enabledBox(m, 'agents|acme.docs|writer')?.disabled).toBe(true);
    expect(m.host.textContent).toContain('Read-only');
  });

  it('says an organization, not a workspace, has no access policy yet', async () => {
    moduleItemsFake.set({ ...CATALOG, editable: false, accessPolicy: null });
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    expect(m.host.textContent).toContain('This organization has no access policy yet.');
    expect(m.host.textContent).not.toContain('This workspace');
  });
});

describe('an access policy in an older form, no allow-list yet (#1910)', () => {
  const box = (m: Mounted, key: string) => enabledBox(m, key)!;

  it('says it narrows nothing, shows every item enabled and switches none', async () => {
    moduleItemsFake.set({ ...CATALOG, ceiling: null, allowList: false });
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    expect(m.host.querySelector('[data-unnarrowed]')?.textContent).toBe(
      'Alpha access does not narrow anything yet: everything is allowed. It is in an older form, so items cannot be switched here.',
    );
    expect(m.host.textContent).not.toContain('Read-only');
    const keys = ['agents|acme.docs|reviewer', 'agents|acme.docs|writer', 'agents|acme.extra|scout'];
    expect(rows(m)).toEqual(keys);
    for (const key of keys) {
      expect(box(m, key).checked).toBe(true);
      expect(box(m, key).disabled).toBe(true);
      expect((m.host.querySelector(`input[data-select-row="${key}"]`) as HTMLInputElement).disabled).toBe(true);
    }
    await m.click(box(m, 'agents|acme.extra|scout'));
    await m.click(m.host.querySelector('input[data-select-row="agents|acme.docs|writer"]'));
    await m.flush();
    expect(m.host.querySelector('[data-bulk-bar]')).toBeNull();
    expect(moduleItemsFake.saves).toEqual([]);
  });

  it('leaves an allow-list as it is: no notice, its items as offered', async () => {
    moduleItemsFake.set({ ...CATALOG, ceiling: null, allowList: true });
    const m = (mounted = await mount(ModuleItemsPage, page()));
    await m.flush();
    expect(m.host.querySelector('[data-unnarrowed]')).toBeNull();
    expect(box(m, 'agents|acme.docs|writer').checked).toBe(true);
    expect(box(m, 'agents|acme.extra|scout').checked).toBe(false);
    expect(box(m, 'agents|acme.extra|scout').disabled).toBe(false);
  });
});
