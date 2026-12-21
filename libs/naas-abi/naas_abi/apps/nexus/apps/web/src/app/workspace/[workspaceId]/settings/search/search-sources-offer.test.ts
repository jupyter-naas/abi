// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { createOfferApi, type OfferApi, type OfferState } from '@/lib/access-model/workspace-offer';
import { SearchSourcesOffer } from './search-sources-offer';
import { sourceBulkChanges, sourceNote, sourceRows } from './search-sources-offer-model';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** A `Text` in English, as `useText()` shows it. */
const text = (value: Text) => (typeof value === 'string' ? value : t(value.key as never, value.values as never));

vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});

const SCOPE = 'abi:nexus:organization/acme';

function state(sources: string[], over: Partial<OfferState> = {}): OfferState {
  return {
    workspace_id: SCOPE,
    scope: SCOPE,
    access_policy: { id: 'pol_offer', name: 'Acme access', owner_scope: SCOPE },
    policy: { id: 'pol_offer', name: 'Acme access', owner_scope: SCOPE },
    editable: true,
    whole_module: '*',
    offered: { agents: [], apps: [], workflows: [], pipelines: [], jobs: [], search_sources: sources },
    // A policy above offering Chats and Files alone (the page shows any; nothing is above an
    // organization's access today).
    search_sources_closed: Object.fromEntries(
      ['apps', 'documents', 'slides', 'sheets', 'datasets', 'vectors', 'ontology', 'graph', 'maps', 'agents', 'web.wikipedia', 'web.duckduckgo'].map(
        (id) => [id, 'Platform access']
      )
    ),
    ...over,
  };
}

const BEFORE = state(['chat', 'files']);

function fakeApi(after?: OfferState) {
  return {
    read: vi.fn().mockResolvedValue(BEFORE),
    saveSearchSources: vi.fn().mockResolvedValue(after ?? BEFORE),
  };
}

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function render(api: ReturnType<typeof fakeApi>, target = 'org:acme') {
  mounted = await mount(SearchSourcesOffer, { target, api: api as unknown as OfferApi });
  await mounted.flush();
  return mounted;
}

const box = (m: Mounted, id: string) =>
  m.host.querySelector(`tr[data-source="${id}"] input[data-offered]`) as HTMLInputElement | null;

describe('the search sources of an offer above a workspace (#1913)', () => {
  it('writes an organization\'s access, or the default', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(BEFORE), { status: 200 }));
    const api = createOfferApi(fetcher);
    await api.saveSearchSources('org:acme', { chat: false });
    await api.saveSearchSources('new-organizations', { chat: true });
    expect(fetcher.mock.calls.map((call) => call[0])).toEqual([
      '/api/organizations/acme/offer/search-sources',
      '/api/platform/default-organization/offer/search-sources',
    ]);
  });

  it('lists every source, features then web engines, and who closes one above', () => {
    const rows = sourceRows(BEFORE);
    expect(rows[0].group).toBe('feature');
    expect(rows.at(-1)?.id).toBe('web.duckduckgo');
    const chat = rows.find((row) => row.id === 'chat')!;
    const wiki = rows.find((row) => row.id === 'web.wikipedia')!;
    expect(chat.offered && chat.editable && chat.closedBy === null).toBe(true);
    expect(wiki.offered || wiki.editable).toBe(false);
    expect(text(sourceNote(wiki)!)).toBe('Not offered by Platform access: open it there first.');
    // A batch never opens what is closed above.
    expect(sourceBulkChanges(rows, ['chat', 'web.wikipedia'], true)).toEqual({});
    expect(sourceBulkChanges(rows, ['chat', 'web.wikipedia'], false)).toEqual({ chat: false });
  });

  it('saves a source taken back at once, and keeps closed what is closed above', async () => {
    const api = fakeApi(state(['files']));
    const m = await render(api);
    expect(m.host.textContent).toContain('the workspaces of this organization may offer');
    expect(m.host.textContent).toContain('2 of 14 sources');
    expect(box(m, 'web.wikipedia')?.disabled).toBe(true);
    expect(box(m, 'chat')?.checked).toBe(true);
    await m.click(box(m, 'chat'));
    await m.flush();
    expect(api.saveSearchSources).toHaveBeenCalledWith('org:acme', { chat: false });
    expect(m.host.querySelector('[data-search-notice]')?.textContent).toBe('Chats: not offered.');
    expect(box(m, 'chat')?.checked).toBe(false);
  });

  it('says what a new organization starts with', async () => {
    const m = await render(fakeApi(), 'new-organizations');
    expect(m.host.textContent).toContain('a new organization starts offering its workspaces');
  });
});
