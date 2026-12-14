// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AccessLevelsApi, LevelRow, LevelsState } from '@/lib/access-model/access-levels';
import { mount, type Mounted } from '@/lib/testing/mount';
import { pickColumnFilter } from '@/lib/testing/column-filter';
import { CoreServices } from './core-services';

vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});

const SCOPE = 'abi:nexus:organization/acme/nexus:workspace/ws1';
const ACCESS = { id: 'pol_access', name: 'Alpha access', owner_scope: SCOPE };
const GRANTS = { id: 'pol_grants', name: 'Analysts grants', owner_scope: SCOPE };

const row = (over: Partial<LevelRow> & Pick<LevelRow, 'name' | 'label'>): LevelRow => ({
  key: `service:${over.name}`,
  kind: 'service',
  level: 'admin',
  choices: ['none', 'read', 'write', 'admin'],
  actions: { read: [`${over.name}:Get`], write: [`${over.name}:Put`], admin: [`${over.name}:Drop`] },
  ...over,
});

const ROWS = [
  row({ name: 'triple_store', label: 'Knowledge graph (triple store)' }),
  row({ name: 'secret', label: 'Secrets', level: 'read', choices: ['none', 'read', 'write'], actions: { read: ['secret:Get'], write: ['secret:Put'] } }),
];

const state = (over: Partial<LevelsState> = {}): LevelsState => ({
  workspace_id: 'ws1',
  kind: 'service',
  mode: 'cap',
  access_policy: ACCESS,
  policy: ACCESS,
  policies: [ACCESS, GRANTS],
  editable: true,
  reason: null,
  rows: ROWS,
  ...over,
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const level = (m: Mounted, service: string, value: string) =>
  m.host.querySelector(`tr[data-service="${service}"] [data-level="${value}"]`) as HTMLButtonElement | null;

describe('Settings › Access › Services', () => {
  it('caps each core service for the workspace, apart from the Nexus features, saved at once', async () => {
    const api = {
      read: vi.fn().mockResolvedValue(state()),
      save: vi.fn().mockResolvedValue(state({ rows: [{ ...ROWS[0], level: 'read' }, ROWS[1]] })),
    };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi }));
    await m.flush();
    expect(api.read).toHaveBeenCalledWith('ws1', 'service', null);
    expect(m.host.textContent).toContain('2 services');
    expect(m.host.textContent).toContain('How far everyone here goes with each engine service, admins included');
    expect(level(m, 'triple_store', 'admin')?.getAttribute('aria-checked')).toBe('true');
    // Secrets have no admin level.
    expect(level(m, 'secret', 'admin')).toBeNull();

    await m.click(level(m, 'triple_store', 'read'));
    await m.flush();
    expect(api.save).toHaveBeenCalledWith('ws1', 'service', { 'service:triple_store': 'read' }, null);
    expect(level(m, 'triple_store', 'read')?.getAttribute('aria-checked')).toBe('true');
    expect(m.host.querySelector('[data-services-notice]')?.textContent).toBe('Knowledge graph (triple store): Read.');

    await pickColumnFilter(m, 'access', 'Read');
    expect([...m.host.querySelectorAll('tr[data-service]')].map((r) => r.getAttribute('data-service'))).toEqual([
      'triple_store',
      'secret',
    ]);
  });

  it('sets the access of the rows selected in one save, the filtered ones with select all', async () => {
    const api = {
      read: vi.fn().mockResolvedValue(state()),
      save: vi.fn().mockResolvedValue(state({ rows: [ROWS[0], { ...ROWS[1], level: 'write' }] })),
    };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi }));
    await m.flush();
    // A column filter keeps Secrets (Read): select all takes it alone.
    await pickColumnFilter(m, 'access', 'Read');
    await m.click(m.host.querySelector('thead input[data-action="select-all"]'));
    expect(m.host.querySelector('[data-bulk-bar]')?.textContent).toContain('1 service selected');
    await m.click(m.host.querySelector('[data-bulk-bar] [data-bulk-action="write"]'));
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[data-bulk-confirm] button')].find(
      (b) => b.textContent === 'Set to Write',
    )!;
    await m.click(confirm);
    await m.flush();
    expect(api.save).toHaveBeenCalledWith('ws1', 'service', { 'service:secret': 'write' }, null);
    expect(m.host.querySelector('[data-services-notice]')?.textContent).toBe('1 service: Write.');
  });

  it('says in the modal which selected rows a level does not fit', async () => {
    const api = { read: vi.fn().mockResolvedValue(state()), save: vi.fn().mockResolvedValue(state()) };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi }));
    await m.flush();
    await m.click(m.host.querySelector('thead input[data-action="select-all"]'));
    await m.click(m.host.querySelector('[data-bulk-bar] [data-bulk-action="admin"]'));
    // Secrets have no admin level.
    expect(document.querySelector('[data-bulk-confirm]')?.textContent).toContain(
      '1 of the 2 services cannot take this level and stays as it is.',
    );
  });

  it('edits what another policy grants, picked in the header, and is read-only when IAM says so', async () => {
    const granting = state({ mode: 'grant', policy: GRANTS, rows: ROWS.map((r) => ({ ...r, level: 'none' })) });
    const api = {
      read: vi.fn(async (_ws: string, _kind: string, policy?: string | null) => (policy === 'pol_grants' ? granting : state())),
      save: vi.fn().mockResolvedValue(granting),
    };
    const onPolicyChange = vi.fn();
    const m = (mounted = await mount(CoreServices, {
      workspaceId: 'ws1',
      api: api as unknown as AccessLevelsApi,
      onPolicyChange,
    }));
    await m.flush();
    await m.select(m.host.querySelector('select[data-field="policy"]'), 'pol_grants');
    await m.flush();
    expect(api.read).toHaveBeenLastCalledWith('ws1', 'service', 'pol_grants');
    expect(onPolicyChange).toHaveBeenCalledWith('pol_grants');
    expect(m.host.textContent).toContain('2 services');
    expect(m.host.textContent).toContain('grants whoever holds it');

    await m.unmount();
    api.read.mockResolvedValue(state({ editable: false, reason: 'IAM does not let you change Alpha access.' }));
    const ro = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi }));
    await ro.flush();
    expect(level(ro, 'secret', 'write')?.disabled).toBe(true);
    expect(ro.host.textContent).toContain('IAM does not let you change Alpha access.');
  });

  it('shows, for each action unfolded, the event types it emits, read once, each a link to Activity', async () => {
    const api = { read: vi.fn().mockResolvedValue(state()), save: vi.fn() };
    const ABI = 'http://ontology.naas.ai/abi/';
    const emitsApi = {
      read: vi.fn().mockResolvedValue({
        ok: true,
        data: {
          counted: true,
          actions: [
            { action: 'triple_store:Get', service: 'triple_store', name: 'Get', level: 'read', resource_types: ['graph'], events: [] },
            { action: 'triple_store:Put', service: 'triple_store', name: 'Put', level: 'write', resource_types: ['graph'], events: [`${ABI}triple_store/TriplesInserted`, `${ABI}triple_store/TripleStoreError`] },
            { action: 'triple_store:Drop', service: 'triple_store', name: 'Drop', level: 'admin', resource_types: ['graph'], events: [] },
          ],
          types: [
            { event_type: `${ABI}triple_store/TriplesInserted`, label: 'TriplesInserted', service: 'triple_store', count: 1204, last_at: '2026-12-09T10:00:00+00:00' },
            { event_type: `${ABI}triple_store/TripleStoreError`, label: 'TripleStoreError', service: 'triple_store', count: 0, last_at: null },
          ],
        },
      }),
    };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi, emitsApi }));
    await m.flush();
    await m.flush();
    // One read for the page, of its services.
    expect(emitsApi.read).toHaveBeenCalledTimes(1);
    expect(emitsApi.read).toHaveBeenCalledWith(['secret', 'triple_store']);

    const put = m.host.querySelector('tr[data-service="triple_store"] [data-action-row="triple_store:Put"]')!;
    const chips = [...put.querySelectorAll('a[data-emits-type]')];
    expect(chips.map((a) => a.textContent)).toEqual(['TriplesInserted · 1,204', 'TripleStoreError · 0']);
    expect(chips[0].getAttribute('href')).toBe(
      `/settings/activity?view=events&type=${encodeURIComponent(`${ABI}triple_store/TriplesInserted`)}`,
    );
    expect(chips[0].getAttribute('title')).toContain('1,204 in the event log');
    expect(chips[1].getAttribute('title')).toContain('none in the event log yet');
    // An action without a type of its own says why; one the catalogs do not know shows nothing.
    expect(m.host.querySelector('[data-action-row="triple_store:Get"] [data-emits-none]')?.textContent).toBe(
      'No event: an allowed read is not recorded',
    );
    expect(m.host.querySelector('[data-action-row="triple_store:Drop"] [data-emits-none]')?.textContent).toContain('ActionPerformed');
    expect(m.host.querySelector('[data-action-row="secret:Get"] [data-emits]')).toBeNull();
    expect(m.host.querySelector('tr[data-service="triple_store"] [data-emits-note]')?.textContent).toContain('every event of the type in the log');
  });

  it('shows the actions as a plain list when nothing is read of what they emit', async () => {
    const api = { read: vi.fn().mockResolvedValue(state()), save: vi.fn() };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi, emitsApi: null }));
    await m.flush();
    expect(m.host.querySelector('[data-action-row]')).toBeNull();
    expect(m.host.querySelector('tr[data-service="secret"] [data-level-actions]')?.textContent).toContain('Write: secret:Put');
  });

  it("offers an organization's admins no level above its access, the platform admin every level", async () => {
    // Its owners and admins: the API caps each row at the policy's own level.
    const capped = state({ workspace_id: 'abi:nexus:organization/acme', rows: [{ ...ROWS[0], level: 'read', ceiling: 'read' }] });
    const api = { read: vi.fn().mockResolvedValue(capped), save: vi.fn() };
    let m = (mounted = await mount(CoreServices, { workspaceId: 'org:acme', api: api as unknown as AccessLevelsApi }));
    await m.flush();
    expect(level(m, 'triple_store', 'read')).not.toBeNull();
    expect(level(m, 'triple_store', 'write')).toBeNull();
    expect(level(m, 'triple_store', 'admin')).toBeNull();
    await mounted.unmount();
    // The platform admin: no ceiling, every level.
    const open = state({ workspace_id: 'abi:nexus:organization/acme', rows: [{ ...ROWS[0], level: 'read', ceiling: null }] });
    m = mounted = await mount(CoreServices, {
      workspaceId: 'org:acme',
      api: { read: vi.fn().mockResolvedValue(open), save: vi.fn() } as unknown as AccessLevelsApi,
    });
    await m.flush();
    expect(level(m, 'triple_store', 'admin')).not.toBeNull();
  });
});

describe('Core Services of an access policy in an older form, no allow-list yet (#1910)', () => {
  const OLDER = 'Acme access does not narrow anything yet: everything is allowed. It is in an older form, so items cannot be switched here.';

  it('says it narrows nothing, once, and sets no level', async () => {
    const older = state({
      access_policy: { ...ACCESS, name: 'Acme access' },
      policy: { ...ACCESS, name: 'Acme access' },
      editable: false,
      reason:
        'Acme access does not narrow anything yet: everything is allowed. It is in an older form, so items cannot be switched here until the access migration converts it.',
      allow_list: false,
    });
    const api = { read: vi.fn().mockResolvedValue(older), save: vi.fn() };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'org:acme', api: api as unknown as AccessLevelsApi }));
    await m.flush();
    expect(m.host.querySelector('[data-unnarrowed]')?.textContent).toBe(OLDER);
    // The notice alone, not the API's reason beside it.
    expect(m.host.textContent).not.toContain('until the access migration');
    expect(level(m, 'triple_store', 'admin')?.getAttribute('aria-checked')).toBe('true');
    expect(level(m, 'triple_store', 'read')?.disabled).toBe(true);
    await m.click(level(m, 'triple_store', 'read'));
    await m.click(m.host.querySelector('input[data-select-row="service:triple_store"]'));
    await m.flush();
    expect(m.host.querySelector('[data-bulk-bar]')).toBeNull();
    expect(api.save).not.toHaveBeenCalled();
  });

  it('leaves an allow-list as it is', async () => {
    const api = { read: vi.fn().mockResolvedValue(state({ allow_list: true })), save: vi.fn() };
    const m = (mounted = await mount(CoreServices, { workspaceId: 'ws1', api: api as unknown as AccessLevelsApi }));
    await m.flush();
    expect(m.host.querySelector('[data-unnarrowed]')).toBeNull();
    expect(level(m, 'triple_store', 'read')?.disabled).toBe(false);
  });
});
