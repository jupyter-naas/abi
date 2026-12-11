// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

// The URL's search (`?org=`) and the router's replacements.
const NAV = vi.hoisted(() => ({ search: '', replaced: [] as string[] }));

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(NAV.search),
  useParams: () => ({ orgId: 'org-1' }),
  usePathname: () => '/settings/features/agents',
  useRouter: () => ({ replace: (href: string) => NAV.replaced.push(href), push: () => undefined }),
}));
vi.mock('@/hooks/use-openable-organizations', () => ({
  useOpenableOrganizations: () => ({
    status: 'ready',
    orgs: [
      { id: 'org-1', name: 'Acme', role: null },
      { id: 'org-2', name: 'Globex', role: null },
    ],
  }),
}));
vi.mock('@/lib/access-model/workspace-offer', async (importOriginal) => {
  const { moduleItemsFake } = await import('@/lib/testing/module-items-fake');
  return { ...(await importOriginal<object>()), createOfferApi: () => moduleItemsFake.offer };
});
vi.mock('@/lib/iam-admin/api', async (importOriginal) => {
  const { moduleItemsFake } = await import('@/lib/testing/module-items-fake');
  return { ...(await importOriginal<object>()), createIamAdminApi: () => moduleItemsFake.iam };
});

// Access › Modules: what a module link opens it on (`initialSearch`).
const MODULES = vi.hoisted(() => ({ props: [] as Record<string, unknown>[] }));
vi.mock('@/app/workspace/[workspaceId]/settings/modules/modules', () => ({
  WorkspaceModules: (props: Record<string, unknown>) => {
    MODULES.props.push(props);
    return null;
  },
}));

import PlatformAgentsPage from './agents/page';
import PlatformAppsPage from './apps/page';
import PlatformOrchestrationsPage from './orchestrations/page';
import OrgAgentsPage from '@/app/organizations/[orgId]/settings/agents/page';
import OrgAppsPage from '@/app/organizations/[orgId]/settings/apps/page';
import OrgOrchestrationsPage from '@/app/organizations/[orgId]/settings/orchestrations/page';
import OrgModulesPage from '@/app/organizations/[orgId]/settings/modules/page';
import PlatformModulesPage from '@/app/settings/access/modules/page';
import { moduleItemsFake } from '@/lib/testing/module-items-fake';

const CATALOG = {
  modules: {
    'acme.docs': {
      agent: [{ name: 'writer', label: 'Writer' }],
      app: [{ name: 'notes', label: 'Notes' }],
      workflow: [{ name: 'sync', label: 'Sync' }],
    },
  },
};

const picker = (m: Mounted) => m.host.querySelector('select[aria-label="Organization"]') as HTMLSelectElement | null;
const rows = (m: Mounted) => [...m.host.querySelectorAll('[data-module-item]')].map((r) => r.getAttribute('data-module-item'));

let mounted: Mounted | null = null;
beforeEach(() => {
  NAV.search = '';
  NAV.replaced.length = 0;
  MODULES.props.length = 0;
  moduleItemsFake.set(CATALOG);
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Platform settings › Features › Agents, Apps and Orchestrations (#1982)', () => {
  it.each([
    ['Agents', PlatformAgentsPage, 'agents|acme.docs|writer'],
    ['Apps', PlatformAppsPage, 'apps|acme.docs|notes'],
    ['Orchestrations', PlatformOrchestrationsPage, 'workflows|acme.docs|sync'],
  ])("%s opens the first organization's access, New organizations in the picker", async (_title, Page, row) => {
    const m = (mounted = await mount(Page, {}));
    await m.flush();
    expect(moduleItemsFake.readTargets).toEqual(['org:org-1']);
    expect(rows(m)).toEqual([row]);
    expect(picker(m)?.value).toBe('org-1');
    expect([...(picker(m)?.options ?? [])].map((o) => [o.value, o.textContent])).toEqual([
      ['new-organizations', 'New organizations · their first offer'],
      ['org-1', 'Acme'],
      ['org-2', 'Globex'],
    ]);
  });

  it('edits the organization picked atop, or what a new organization starts with', async () => {
    NAV.search = 'org=org-2';
    let m = (mounted = await mount(PlatformAgentsPage, {}));
    await m.flush();
    expect(moduleItemsFake.readTargets).toEqual(['org:org-2']);
    expect(m.host.querySelector('a[data-module-link]')?.getAttribute('href')).toBe(
      '/settings/access/modules?org=org-2&module=acme.docs',
    );
    await m.select(picker(m), 'new-organizations');
    expect(NAV.replaced).toEqual(['/settings/features/agents?org=new-organizations']);
    await m.unmount();

    NAV.search = 'org=new-organizations';
    moduleItemsFake.set(CATALOG);
    m = mounted = await mount(PlatformAgentsPage, {});
    await m.flush();
    expect(moduleItemsFake.readTargets).toEqual(['new-organizations']);
    await m.click(m.host.querySelector('input[data-enabled="agents|acme.docs|writer"]'));
    await m.flush();
    expect(moduleItemsFake.saveTargets).toEqual(['new-organizations']);
  });
});

describe('Organization settings › Features › Agents, Apps and Orchestrations (#1982)', () => {
  it.each([
    ['Agents', OrgAgentsPage, 'agents|acme.docs|writer'],
    ['Apps', OrgAppsPage, 'apps|acme.docs|notes'],
    ['Orchestrations', OrgOrchestrationsPage, 'workflows|acme.docs|sync'],
  ])("%s edits \"<O> access\", no organization picker", async (title, Page, row) => {
    const m = (mounted = await mount(Page, {}));
    await m.flush();
    expect(m.host.querySelector('h1, h2')?.textContent).toContain(title);
    expect(picker(m)).toBeNull();
    expect(moduleItemsFake.readTargets).toEqual(['org:org-1']);
    expect(rows(m)).toEqual([row]);
    expect(m.host.querySelector('a[data-module-link]')?.getAttribute('href')).toBe(
      '/organizations/org-1/settings/modules?module=acme.docs',
    );
    await m.click(m.host.querySelector(`input[data-enabled="${row}"]`));
    await m.flush();
    expect(moduleItemsFake.saveTargets).toEqual(['org:org-1']);
  });
});

describe("Access › Modules, opened from a module link (#1982)", () => {
  it("searches the module named (`?module=`), at the organization and on the platform", async () => {
    NAV.search = 'module=acme.docs';
    mounted = await mount(OrgModulesPage, {});
    await mounted.flush();
    expect(MODULES.props.at(-1)).toMatchObject({ workspaceId: 'org:org-1', initialSearch: 'acme.docs' });
    await mounted.unmount();

    NAV.search = 'org=org-2&module=acme.docs';
    mounted = await mount(PlatformModulesPage, {});
    await mounted.flush();
    expect(MODULES.props.at(-1)).toMatchObject({ workspaceId: 'org:org-2', initialSearch: 'acme.docs' });
  });
});
