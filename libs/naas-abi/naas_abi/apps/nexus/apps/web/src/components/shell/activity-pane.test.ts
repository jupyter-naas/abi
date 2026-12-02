// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ActivityApi, ActivityEntry, ActivityScope } from '@/lib/workspace-activity';

vi.mock('next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
    createElement('a', { href, ...rest }, children as never),
}));
vi.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1',
  useSearchParams: () => new URLSearchParams(),
}));

import { ActivityPanel } from './activity-pane';

const entry = (id: string, resource_type: string, resource_id: string, summary = ''): ActivityEntry => ({
  id,
  at: '2026-12-02T10:00:00Z',
  actor_id: 'u-1',
  actor: 'Ada Admin',
  action: 'updated',
  resource_type,
  resource_id,
  summary,
});

const DECK: ActivityScope = { resourceType: 'slides', resourceId: 'board-deck' };

/** A fake API: the deck's own change, or the workspace's two, the second on a page of its own. */
function fakeApi() {
  const calls: { scope: ActivityScope | null; before: string | null | undefined }[] = [];
  const api: ActivityApi = {
    page: vi.fn(async (_ws, scope, options = {}) => {
      calls.push({ scope, before: options.before });
      if (scope) return { entries: [entry('a-1', 'slides', 'board-deck', 'Edited its slides')], next_before: null };
      if (!options.before) return { entries: [entry('a-1', 'slides', 'board-deck')], next_before: 'cursor-1' };
      return { entries: [entry('a-2', 'file', 'finance/plan.md', 'Uploaded')], next_before: null };
    }),
  };
  return { api, calls };
}

const rows = (host: HTMLElement) =>
  Array.from(host.querySelectorAll('.data-history-item a')).map((a) => [a.textContent, a.getAttribute('href')]);
const tab = (host: HTMLElement, name: string) =>
  Array.from(host.querySelectorAll('[role="tab"]')).find((b) => b.textContent === name) as HTMLButtonElement;

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('ActivityPanel', () => {
  it('shows the page\'s changes first, then the workspace\'s, page by page', async () => {
    const { api, calls } = fakeApi();
    mounted = await mount(ActivityPanel, { workspaceId: 'ws-1', pageScope: DECK, api, onClose: () => undefined });
    await mounted.flush();
    expect(tab(mounted.host, 'This page').getAttribute('aria-selected')).toBe('true');
    expect(calls).toEqual([{ scope: DECK, before: undefined }]);
    expect(rows(mounted.host)).toEqual([['board-deck', '/workspace/ws-1/slides/board-deck']]);
    expect(mounted.host.textContent).toContain('Ada Admin changed a deck');
    expect(mounted.host.textContent).toContain('Edited its slides');

    await mounted.click(tab(mounted.host, 'This workspace'));
    await mounted.flush();
    expect(calls[1]).toEqual({ scope: null, before: undefined });
    const more = Array.from(mounted.host.querySelectorAll('button')).find((b) => b.textContent === 'Load more');
    await mounted.click(more ?? null);
    await mounted.flush();
    expect(calls[2]).toEqual({ scope: null, before: 'cursor-1' });
    expect(rows(mounted.host)).toEqual([
      ['board-deck', '/workspace/ws-1/slides/board-deck'],
      ['plan.md', '/workspace/ws-1/files/browse?source=workspace-files&path=finance%2Fplan.md'],
    ]);
    expect(Array.from(mounted.host.querySelectorAll('button')).some((b) => b.textContent === 'Load more')).toBe(false);

    await mounted.click(tab(mounted.host, 'This page'));
    await mounted.flush();
    expect(calls[3]).toEqual({ scope: DECK, before: undefined });
    expect(rows(mounted.host)).toHaveLength(1);
  });

  it('shows the workspace\'s changes where the page records none', async () => {
    const { api, calls } = fakeApi();
    mounted = await mount(ActivityPanel, { workspaceId: 'ws-1', pageScope: null, api, onClose: () => undefined });
    await mounted.flush();
    expect(tab(mounted.host, 'This page').disabled).toBe(true);
    expect(tab(mounted.host, 'This workspace').getAttribute('aria-selected')).toBe('true');
    expect(calls).toEqual([{ scope: null, before: undefined }]);
  });

  it('says why nothing shows, and closes', async () => {
    const onClose = vi.fn();
    const api: ActivityApi = { page: async () => Promise.reject(new Error('Not a member of this workspace')) };
    mounted = await mount(ActivityPanel, { workspaceId: 'ws-1', pageScope: DECK, api, onClose });
    await mounted.flush();
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toBe('Not a member of this workspace');
    await mounted.click(mounted.host.querySelector('button[aria-label="Close activity"]'));
    expect(onClose).toHaveBeenCalled();
  });
});
