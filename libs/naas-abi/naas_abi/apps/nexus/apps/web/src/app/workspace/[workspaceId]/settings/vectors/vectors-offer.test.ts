// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { createVectorsOfferApi, type VectorsOfferApi } from './vectors-offer-api';
import { bulkChanges, rowNote, vectorOfferExportRow, type VectorOfferRow, type VectorsOfferState } from './vectors-offer-model';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** A `Text` in English, as the page shows it. */
const tr = (text: Text | null): string =>
  text == null ? '' : typeof text === 'string' ? text : t(text.key as never, text.values as never);
import { VectorsOffer } from './vectors-offer';

vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});

const SCOPE = 'abi:nexus:organization/acme/nexus:workspace/ws1';

function row(over: Partial<VectorOfferRow> & Pick<VectorOfferRow, 'collection'>): VectorOfferRow {
  return { available: true, offered: true, closed_above: false, editable: true, reason: null, ...over };
}

function state(rows: VectorOfferRow[], over: Partial<VectorsOfferState> = {}): VectorsOfferState {
  return {
    workspace_id: 'ws1',
    scope: SCOPE,
    access_policy: { id: 'pol_access', name: 'Alpha access', owner_scope: SCOPE },
    ceiling: { id: 'pol_org', name: 'Acme access', owner_scope: 'abi:nexus:organization/acme' },
    editable: true,
    rows,
    error: null,
    ...over,
  };
}

const BEFORE = state([
  row({ collection: 'docs' }),
  row({ collection: 'kb', offered: false }),
  row({
    collection: 'payroll',
    offered: false,
    closed_above: true,
    editable: false,
    reason: 'Not offered by Acme access: open it there first.',
  }),
]);

function fakeApi(after?: VectorsOfferState) {
  return { read: vi.fn().mockResolvedValue(BEFORE), save: vi.fn().mockResolvedValue(after ?? BEFORE) };
}

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function render(api: ReturnType<typeof fakeApi>, target = 'ws1', policyId: string | null = null) {
  mounted = await mount(VectorsOffer, { target, policyId, api: api as unknown as VectorsOfferApi });
  await mounted.flush();
  return mounted;
}

const box = (m: Mounted, collection: string) =>
  m.host.querySelector(`tr[data-collection="${collection}"] input[data-offered]`) as HTMLInputElement | null;
const notice = (m: Mounted) => m.host.querySelector('[data-vectors-notice]')?.textContent ?? null;

describe('the vectors offer API', () => {
  it('reads and writes a workspace\'s offer, or a policy picked', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(BEFORE), { status: 200 }));
    const api = createVectorsOfferApi(fetcher);
    await api.read('ws1');
    expect(fetcher.mock.calls[0][0]).toBe('/api/workspaces/ws1/offer/vectors');
    await api.save('ws1', { docs: false }, 'pol 2');
    expect(fetcher.mock.calls[1][0]).toBe('/api/workspaces/ws1/offer/vectors?policy=pol%202');
    expect(fetcher.mock.calls[1][1]).toMatchObject({ method: 'PUT', body: JSON.stringify({ changes: { docs: false } }) });
    await api.read('new-organizations');
    expect(fetcher.mock.calls[2][0]).toBe('/api/platform/default-organization/offer/vectors');
  });
});

describe('VectorsOffer', () => {
  it('lists each platform collection and whether the workspace uses it', async () => {
    const m = await render(fakeApi());
    expect([...m.host.querySelectorAll('thead th')].map((th) => th.textContent)).toEqual(['', 'Collection', 'Offered']);
    expect([...m.host.querySelectorAll('tr[data-collection]')].map((tr) => tr.getAttribute('data-collection'))).toEqual([
      'docs',
      'kb',
      'payroll',
    ]);
    expect(box(m, 'docs')?.checked).toBe(true);
    expect(box(m, 'kb')?.checked).toBe(false);
    expect(m.host.textContent).toContain('3 collections');
    expect(m.host.textContent).toContain('This workspace always uses its own.');
    expect(m.host.querySelector('a[href*="pol_access"]')?.textContent).toBe('Alpha access');
  });

  it('keeps what the organization closes read-only, with why', async () => {
    const m = await render(fakeApi());
    expect(box(m, 'payroll')?.disabled).toBe(true);
    expect(m.host.querySelector('tr[data-collection="payroll"]')?.textContent).toContain('Not offered by Acme access');
  });

  it('closes a collection at once, and says so', async () => {
    const after = state([row({ collection: 'docs', offered: false }), ...BEFORE.rows.slice(1)]);
    const api = fakeApi(after);
    const m = await render(api);
    await m.click(box(m, 'docs'));
    await m.flush();
    expect(api.save).toHaveBeenCalledWith('ws1', { docs: false }, null);
    expect(box(m, 'docs')?.checked).toBe(false);
    expect(notice(m)).toBe('docs: not offered.');
  });

  it('offers the collections selected in one save', async () => {
    const api = fakeApi();
    const m = await render(api);
    await m.click(m.host.querySelector('thead input[data-action="select-all"]'));
    expect(m.host.querySelector('[data-bulk-bar]')?.textContent).toContain('2 collections selected');
    await m.click(m.host.querySelector('[data-bulk-bar] [data-bulk-action="on"]'));
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[data-bulk-confirm] button')].find((b) => b.textContent === 'Offer')!;
    await m.click(confirm);
    await m.flush();
    expect(api.save).toHaveBeenCalledWith('ws1', { kb: true }, null);
    expect(notice(m)).toBe('1 collection offered.');
  });

  it('says what IAM refused, and what the store could not list', async () => {
    const api = fakeApi();
    api.save.mockRejectedValue(new Error('only the platform admin lifts its Denies'));
    const m = await render(api);
    await m.click(box(m, 'kb'));
    await m.flush();
    expect(m.host.textContent).toContain('only the platform admin lifts its Denies');
    await m.unmount();
    mounted = null;

    const empty = fakeApi();
    empty.read.mockResolvedValue(state([], { error: 'The vector collections could not be listed.' }));
    const n = await render(empty);
    expect(n.host.textContent).toContain('The vector collections could not be listed.');
  });

  it('reads and writes the policy picked, and on an organization speaks of its workspaces', async () => {
    const api = fakeApi();
    await render(api, 'ws1', 'pol_g');
    expect(api.read).toHaveBeenCalledWith('ws1', 'pol_g');
    await mounted!.unmount();
    mounted = null;
    const org = fakeApi();
    const m = await render(org, 'org:acme');
    expect(org.read).toHaveBeenCalledWith('org:acme', null);
    expect(m.host.textContent).toContain('workspaces of this organization');
  });

  it('on New organizations, edits what a new organization starts closing, the picker atop', async () => {
    const api = fakeApi();
    mounted = await mount(VectorsOffer, {
      target: 'new-organizations',
      policyId: null,
      api: api as unknown as VectorsOfferApi,
      pickerPrefix: createElement('span', { 'data-organization-picker': '' }, 'Organization'),
    });
    await mounted.flush();
    expect(api.read).toHaveBeenCalledWith('new-organizations', null);
    expect(mounted.host.textContent).toContain('a new organization starts offering its workspaces');
    expect(mounted.host.querySelector('[data-policy-picker] [data-organization-picker]')).not.toBeNull();
    await mounted.click(box(mounted, 'docs'));
    await mounted.flush();
    expect(api.save).toHaveBeenCalledWith('new-organizations', { docs: false }, null);
  });
});

describe('the vectors offer model', () => {
  it('a batch change names the editable rows it changes', () => {
    expect(bulkChanges(BEFORE.rows, ['docs', 'kb', 'payroll'], true)).toEqual({ kb: true });
    expect(bulkChanges(BEFORE.rows, ['docs', 'kb', 'payroll'], false)).toEqual({ docs: false });
  });

  it('says why a row cannot change, and exports as the table shows', () => {
    expect(tr(rowNote(row({ collection: 'gone', available: false })))).toBe('No longer in the vector store: closed here only.');
    expect(vectorOfferExportRow(BEFORE.rows[2], tr)).toEqual(['payroll', 'No', 'Yes']);
  });

  it('on a workspace\'s own page, gives what the caller holds and takes back what is given', () => {
    const rows = [
      row({ collection: 'docs', given: true }),
      row({ collection: 'kb', offered: false, givable: true }),
      row({ collection: 'lab', offered: false, givable: false }),
    ];
    expect(bulkChanges(rows, ['docs', 'kb', 'lab'], true)).toEqual({ kb: true });
    expect(bulkChanges(rows, ['docs', 'kb', 'lab'], false)).toEqual({ docs: false });
    expect(tr(rowNote(rows[2]))).toBe('Only who holds it gives it (the platform admin).');
  });
});

describe('the vectors offer page that gives', () => {
  it('takes a given collection back, and keeps one the caller cannot give read-only', async () => {
    const given = state(
      [row({ collection: 'docs', given: true }), row({ collection: 'lab', offered: false, givable: false })],
      { gives: true }
    );
    const api = { read: vi.fn().mockResolvedValue(given), save: vi.fn().mockResolvedValue(given) };
    const m = await render(api);
    expect(box(m, 'lab')?.disabled).toBe(true);
    await m.click(box(m, 'docs'));
    await m.flush();
    expect(api.save).toHaveBeenCalledWith('ws1', { docs: false }, null);
    expect(notice(m)).toBe('docs: taken back.');
  });
});
