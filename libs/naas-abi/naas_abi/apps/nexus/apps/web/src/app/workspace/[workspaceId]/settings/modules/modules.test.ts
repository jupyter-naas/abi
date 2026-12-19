// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { OfferApi, OfferState } from '@/lib/access-model/workspace-offer';
import type { ResourceQuery } from '@/lib/iam-admin/types';
import { mount, type Mounted } from '@/lib/testing/mount';
import { pickColumnFilter } from '@/lib/testing/column-filter';
import { WS, fakeApi, publishedType, resourcePage } from '@/components/access/access-fixtures';
import { WorkspaceModules } from './modules';

vi.mock('@/hooks/use-workspace-resources', () => ({ reloadWorkspaceResources: vi.fn() }));
vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});

const OFFER = {
  workspace_id: 'ws-1',
  scope: WS,
  access_policy: { id: 'pol_w', name: 'Sales access', owner_scope: WS },
  editable: true,
  whole_module: '*',
  offered: { agents: [{ module: 'acme.people', name: '*' }], apps: [], workflows: [], pipelines: [] },
} as OfferState;

const PUBLISHERS = {
  scope: WS,
  publishers: [
    {
      id: 'acme.people',
      kind: 'module' as const,
      types: [publishedType('module', 'agent', [['module:UseAgent', ['${scope}/module:agent/acme.people/*']]], { module: 'acme.people' })],
    },
    {
      id: 'acme.sales',
      kind: 'module' as const,
      types: [publishedType('module', 'workflow', [['module:RunWorkflow', ['${scope}/module:workflow/acme.sales/*']]], { module: 'acme.sales' })],
    },
  ],
};

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

function setup(after: OfferState = OFFER) {
  const offerApi = { read: vi.fn().mockResolvedValue(OFFER), save: vi.fn().mockResolvedValue(after) };
  const api = fakeApi({
    publishers: vi.fn().mockResolvedValue(PUBLISHERS),
    resources: vi.fn((query: ResourceQuery) =>
      Promise.resolve(resourcePage('module', query.type, [['acme.sales/Sync', 'Sync'], ['acme.sales/Report', 'Report']])),
    ),
  });
  return { offerApi, api };
}

async function render(parts: ReturnType<typeof setup>, workspaceId = 'ws-1') {
  mounted = await mount(WorkspaceModules, {
    workspaceId,
    api: parts.api,
    offerApi: parts.offerApi as unknown as OfferApi,
  });
  await mounted.flush();
  return mounted;
}

const rowKeys = (m: Mounted) => [...m.host.querySelectorAll('tr[data-module]')].map((r) => r.getAttribute('data-module'));
const moduleSwitch = (m: Mounted, module: string) =>
  m.host.querySelector(`tr[data-module="${module}"] input[data-offer-switch]`) as HTMLInputElement | null;
const kindSwitch = (m: Mounted, key: string) =>
  m.host.querySelector(`tr[data-module-kind="${key}"] input[data-offer-switch]`) as HTMLInputElement | null;

describe('Settings › Access › Modules', () => {
  it('lists one row per module, offered whole, in part or not, with a count and a filter', async () => {
    const parts = setup();
    const m = await render(parts);
    expect(parts.api.publishers).toHaveBeenCalledWith(WS);
    expect(rowKeys(m)).toEqual(['acme.people', 'acme.sales']);
    expect(moduleSwitch(m, 'acme.people')?.checked).toBe(true);
    expect(moduleSwitch(m, 'acme.sales')?.checked).toBe(false);
    expect(m.host.querySelector('tr[data-module="acme.people"]')?.textContent).toContain('Agents');
    // Its contents are folded until asked.
    expect(m.host.querySelector('tr[data-module-kind]')).toBeNull();
    expect(m.host.textContent).toContain('2 modules');

    await pickColumnFilter(m, 'offer', 'Not offered');
    expect(rowKeys(m)).toEqual(['acme.sales']);
  });

  it('unfolds a module by its contents, then a kind item by item, each level switched at once', async () => {
    const after = {
      ...OFFER,
      offered: { ...OFFER.offered, workflows: [{ module: 'acme.sales', name: 'Sync' }] },
    } as OfferState;
    const parts = setup(after);
    const m = await render(parts);

    await m.click(m.host.querySelector('tr[data-module="acme.sales"] [data-action="contents"]'));
    expect(kindSwitch(m, 'workflows|acme.sales')?.checked).toBe(false);
    // Its contents one step in, their items two.
    expect(m.host.querySelector('tr[data-module-kind="workflows|acme.sales"] td:nth-child(2)')?.classList).toContain('access-offer-indent-1');
    await m.click(m.host.querySelector('tr[data-module-kind="workflows|acme.sales"] [data-action="items"]'));
    await m.flush();
    // Each item a row: its name two steps in, its switch in the Offered column.
    const item = m.host.querySelector('tr[data-offer-item="acme.sales/Sync"]')!;
    expect(item.querySelector('td:nth-child(2)')?.classList).toContain('access-offer-indent-2');
    expect(item.querySelector('td[data-field="offer"] input[data-offer-switch]')).not.toBeNull();
    expect(parts.api.resources).toHaveBeenCalledWith({
      scope: WS,
      service: 'module',
      type: 'workflow',
      module: 'acme.sales',
      limit: 200,
    });
    await m.click(m.host.querySelector('[data-offer-item="acme.sales/Sync"] input[data-offer-switch]'));
    await m.flush();
    expect(parts.offerApi.save).toHaveBeenCalledWith(
      'ws-1',
      [{ kind: 'workflows', module: 'acme.sales', name: 'Sync', offered: true }],
      null,
    );
    expect(m.host.querySelector('[data-modules-notice]')?.textContent).toBe('Sync added to the offer.');
    expect(m.host.querySelector('tr[data-module-kind="workflows|acme.sales"] [data-field="offer"]')?.textContent).toContain(
      '1 item: Sync',
    );
    // The module, offered in part now: its row says which part.
    expect(m.host.querySelector('tr[data-module="acme.sales"] [data-field="offer"]')?.textContent).toContain(
      'Workflows: 1 item',
    );
  });

  it('offers or takes back a whole module at once, every kind of it', async () => {
    const parts = setup();
    const m = await render(parts);
    await m.click(moduleSwitch(m, 'acme.people'));
    await m.flush();
    expect(parts.offerApi.save).toHaveBeenLastCalledWith(
      'ws-1',
      [{ kind: 'agents', module: 'acme.people', name: '*', offered: false }],
      null,
    );
    await m.click(moduleSwitch(m, 'acme.sales'));
    await m.flush();
    expect(parts.offerApi.save).toHaveBeenLastCalledWith(
      'ws-1',
      [{ kind: 'workflows', module: 'acme.sales', name: '*', offered: true }],
      null,
    );
    expect(m.host.querySelector('[data-modules-notice]')?.textContent).toBe('acme.sales added to the offer.');
  });

  it('offers or takes back the modules selected in one write, the filtered ones with select all', async () => {
    const parts = setup();
    const m = await render(parts);
    // The Offered filter keeps acme.sales (not offered): select all takes it alone.
    await pickColumnFilter(m, 'offer', 'Not offered');
    await m.click(m.host.querySelector('thead input[data-action="select-all"]'));
    expect(m.host.querySelector('[data-bulk-bar]')?.textContent).toContain('1 module selected');
    await m.click(m.host.querySelector('[data-bulk-bar] [data-bulk-action="offer"]'));
    expect(document.querySelector('[data-bulk-confirm]')?.textContent).toContain('Offer 1 module whole?');
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[data-bulk-confirm] button')].find(
      (b) => b.textContent === 'Offer',
    )!;
    await m.click(confirm);
    await m.flush();
    expect(parts.offerApi.save).toHaveBeenCalledWith(
      'ws-1',
      [{ kind: 'workflows', module: 'acme.sales', name: '*', offered: true }],
      null,
    );
  });

  it("opens on a module's row when another page links to it (`?module=`)", async () => {
    const parts = setup();
    mounted = await mount(WorkspaceModules, {
      workspaceId: 'ws-1',
      api: parts.api,
      offerApi: parts.offerApi as unknown as OfferApi,
      initialSearch: 'acme.sales',
    });
    await mounted.flush();
    expect(rowKeys(mounted)).toEqual(['acme.sales']);
    // The kit's search box (a search input) holds the module searched.
    expect((mounted.host.querySelector('input[type="search"]') as HTMLInputElement).value).toBe('acme.sales');
  });

  it("in a workspace's Settings, edits the policy of the URL, its Policy dropdown atop the page", async () => {
    const parts = setup();
    mounted = await mount(WorkspaceModules, {
      workspaceId: 'ws-1',
      api: parts.api,
      offerApi: parts.offerApi as unknown as OfferApi,
      initialPolicy: 'pol_grants',
    });
    await mounted.flush();
    expect(parts.offerApi.read).toHaveBeenCalledWith('ws-1', 'pol_grants');
    expect(mounted.host.querySelector('[data-policy-picker] select[data-field="policy"]')).not.toBeNull();
  });

  it('is read-only when IAM does not let the caller change "<W> access"', async () => {
    const parts = setup();
    parts.offerApi.read.mockResolvedValue({ ...OFFER, editable: false });
    const m = await render(parts);
    expect(moduleSwitch(m, 'acme.people')?.disabled).toBe(true);
    expect(m.host.textContent).toContain('Read-only: IAM does not let you change Sales access.');
  });

  it('edits another policy of the workspace, picked in the header', async () => {
    const GRANTS = { id: 'pol_grants', name: 'Analysts grants', owner_scope: WS };
    const ACCESS = OFFER.access_policy!;
    const onOffer = { ...OFFER, policy: ACCESS, policies: [ACCESS, GRANTS] } as OfferState;
    const onGrants = {
      ...onOffer,
      policy: GRANTS,
      offered: { agents: [], apps: [], workflows: [], pipelines: [] },
    } as OfferState;
    const parts = setup(onGrants);
    parts.offerApi.read.mockImplementation(async (_ws: string, policy?: string | null) =>
      policy === 'pol_grants' ? onGrants : onOffer,
    );
    const onPolicyChange = vi.fn();
    mounted = await mount(WorkspaceModules, {
      workspaceId: 'ws-1',
      api: parts.api,
      offerApi: parts.offerApi as unknown as OfferApi,
      onPolicyChange,
    });
    await mounted.flush();
    await mounted.select(mounted.host.querySelector('select[data-field="policy"]'), 'pol_grants');
    await mounted.flush();
    expect(parts.offerApi.read).toHaveBeenLastCalledWith('ws-1', 'pol_grants');
    expect(onPolicyChange).toHaveBeenCalledWith('pol_grants');
    expect(mounted.host.textContent).toContain('2 modules');

    await mounted.click(moduleSwitch(mounted, 'acme.people'));
    await mounted.flush();
    expect(parts.offerApi.save).toHaveBeenLastCalledWith(
      'ws-1',
      [{ kind: 'agents', module: 'acme.people', name: '*', offered: true }],
      'pol_grants',
    );
    expect(mounted.host.querySelector('[data-modules-notice]')?.textContent).toBe('acme.people added to Analysts grants.');
  });

  it("shows each kind's action and the events it emits, read once for the page, linking to Activity", async () => {
    const parts = setup();
    const ABI = 'http://ontology.naas.ai/abi/';
    const emitsApi = {
      read: vi.fn().mockResolvedValue({
        ok: true,
        data: {
          actions: [
            { action: 'module:RunWorkflow', service: 'module', name: 'RunWorkflow', level: 'write', resource_types: ['workflow'], events: [`${ABI}discovery/RunStarted`] },
            { action: 'module:UseAgent', service: 'module', name: 'UseAgent', level: 'write', resource_types: ['agent'], events: [] },
          ],
          types: [{ event_type: `${ABI}discovery/RunStarted`, label: 'RunStarted', service: 'discovery' }],
        },
      }),
    };
    mounted = await mount(WorkspaceModules, {
      workspaceId: 'ws-1',
      api: parts.api,
      offerApi: parts.offerApi as unknown as OfferApi,
      emitsApi,
    });
    const m = mounted;
    await m.flush();
    await m.click(m.host.querySelector('tr[data-module="acme.sales"] [data-action="contents"]'));
    expect(emitsApi.read).toHaveBeenCalledTimes(1);
    expect(emitsApi.read).toHaveBeenCalledWith(['module']);
    const cell = m.host.querySelector('tr[data-module-kind="workflows|acme.sales"] td[data-field="emits"]')!;
    expect(cell.textContent).toContain('module:RunWorkflow');
    const chip = cell.querySelector('a[data-emits-type]')!;
    expect(chip.textContent).toBe('RunStarted');
    expect(chip.getAttribute('href')).toBe(`/settings/activity?view=events&type=${encodeURIComponent(`${ABI}discovery/RunStarted`)}`);
  });

  it("lists an organization's admins no module beyond its access, the platform admin every one", async () => {
    const ORG = 'abi:nexus:organization/acme';
    const orgOffer = { ...OFFER, workspace_id: ORG, scope: ORG, access_policy: { id: 'pol_o', name: 'Acme access', owner_scope: ORG } };
    // Its owners and admins (they only narrow it): the API's ceiling is the policy itself.
    const admins = setup();
    admins.offerApi.read.mockResolvedValue({
      ...orgOffer,
      ceiling: { agents: [{ module: 'acme.people', name: '*' }], apps: [], workflows: [], pipelines: [], jobs: [] },
    });
    let m = await render(admins, 'org:acme');
    expect(rowKeys(m)).toEqual(['acme.people']);
    await mounted?.unmount();
    // The platform admin (who widens it): no ceiling, every module of the platform.
    const platform = setup();
    platform.offerApi.read.mockResolvedValue({ ...orgOffer, ceiling: null });
    m = await render(platform, 'org:acme');
    expect(rowKeys(m)).toEqual(['acme.people', 'acme.sales']);
  });
});

describe('Modules of an access policy in an older form, no allow-list yet (#1910)', () => {
  const ORG = 'abi:nexus:organization/acme';
  const older = {
    ...OFFER,
    workspace_id: ORG,
    scope: ORG,
    access_policy: { id: 'pol_o', name: 'Acme access', owner_scope: ORG },
    offered: { agents: [], apps: [], workflows: [], pipelines: [], jobs: [] },
    ceiling: null,
    allow_list: false,
  } as OfferState;

  it('says it narrows nothing, shows every module offered whole and switches none', async () => {
    const parts = setup();
    parts.offerApi.read.mockResolvedValue(older);
    const m = await render(parts, 'org:acme');
    expect(m.host.querySelector('[data-unnarrowed]')?.textContent).toContain(
      'Acme access does not narrow anything yet: everything is allowed.',
    );
    expect(m.host.textContent).not.toContain('Read-only');
    expect(rowKeys(m)).toEqual(['acme.people', 'acme.sales']);
    for (const name of ['acme.people', 'acme.sales']) {
      expect(moduleSwitch(m, name)?.checked).toBe(true);
      expect(moduleSwitch(m, name)?.disabled).toBe(true);
      expect(m.host.querySelector(`tr[data-module="${name}"]`)?.textContent).toContain('Whole module');
    }
    // Its contents, unfolded: every kind whole, every item offered, none switched.
    await m.click(m.host.querySelector('tr[data-module="acme.sales"] [data-action="contents"]'));
    expect(kindSwitch(m, 'workflows|acme.sales')?.checked).toBe(true);
    expect(kindSwitch(m, 'workflows|acme.sales')?.disabled).toBe(true);
    await m.click(m.host.querySelector('tr[data-module-kind="workflows|acme.sales"] [data-action="items"]'));
    await m.flush();
    const items = [...m.host.querySelectorAll<HTMLInputElement>('tr[data-offer-item] input[data-offer-switch]')];
    expect(items.map((i) => [i.checked, i.disabled])).toEqual([
      [true, true],
      [true, true],
    ]);
    await m.click(moduleSwitch(m, 'acme.people'));
    await m.click(m.host.querySelector('input[data-select-row="acme.people"]'));
    await m.flush();
    expect(m.host.querySelector('[data-bulk-bar]')).toBeNull();
    expect(parts.offerApi.save).not.toHaveBeenCalled();
  });

  it('leaves an allow-list as it is', async () => {
    const parts = setup();
    parts.offerApi.read.mockResolvedValue({ ...older, allow_list: true });
    const m = await render(parts, 'org:acme');
    expect(m.host.querySelector('[data-unnarrowed]')).toBeNull();
    expect(moduleSwitch(m, 'acme.people')?.checked).toBe(false);
    expect(moduleSwitch(m, 'acme.people')?.disabled).toBe(false);
  });

  it('says an organization, not a workspace, has no access policy yet', async () => {
    const parts = setup();
    parts.offerApi.read.mockResolvedValue({ ...older, allow_list: true, editable: false, access_policy: null });
    const m = await render(parts, 'org:acme');
    expect(m.host.textContent).toContain('This organization has no access policy yet.');
  });
});

describe('Settings › Access › Modules while it reads (#2064)', () => {
  const badge = (m: Mounted) => m.host.querySelector('h2')?.nextElementSibling?.textContent ?? null;

  it('shows loading and no count until what the modules publish is read, then the final count', async () => {
    const parts = setup();
    let answer!: (value: typeof PUBLISHERS) => void;
    parts.api.publishers = vi.fn(() => new Promise<typeof PUBLISHERS>((resolve) => (answer = resolve)));
    const m = await render(parts);
    // The offer is read (one module offered), the publishers are not: no partial "1 module".
    expect(m.host.textContent).toContain('Loading modules…');
    expect(badge(m)).toBeNull();
    expect(rowKeys(m)).toEqual([]);

    answer(PUBLISHERS);
    await m.flush();
    expect(badge(m)).toBe('2 modules');
    expect(rowKeys(m)).toEqual(['acme.people', 'acme.sales']);
  });

  it('says a failed read failed, with Try again, which reads again', async () => {
    const parts = setup();
    parts.offerApi.read = vi.fn().mockRejectedValueOnce(new Error('Timed out')).mockResolvedValue(OFFER);
    const m = await render(parts);
    expect(m.host.querySelector('[role="alert"]')?.textContent).toContain('Timed out');
    expect(m.host.querySelector('[data-action="retry"]')).not.toBeNull();
    expect(m.host.textContent).not.toContain('No module you may offer here.');
    expect(badge(m)).toBeNull();

    await m.click(m.host.querySelector('[data-action="retry"]'));
    await m.flush();
    expect(parts.offerApi.read).toHaveBeenCalledTimes(2);
    expect(m.host.querySelector('[role="alert"]')).toBeNull();
    expect(badge(m)).toBe('2 modules');
  });
});
