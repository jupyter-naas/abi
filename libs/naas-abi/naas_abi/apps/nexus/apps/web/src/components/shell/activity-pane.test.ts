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

const ROW_BASE = entry('x', 'task', '');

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
    expect(rows(mounted.host)).toEqual([['Board deck', '/workspace/ws-1/slides/board-deck']]);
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
      ['Board deck', '/workspace/ws-1/slides/board-deck'],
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

  it('names each resource readably, once, and never links a deleted one', async () => {
    const UUID = '3f9c2a7be14d4c0b9a6e1d5f8c2b7a40';
    const shown: ActivityEntry[] = [
      { ...ROW_BASE, id: 'r-1', action: 'created', resource_id: UUID, resource_label: 'Review churn drivers', summary: 'Review churn drivers' },
      { ...ROW_BASE, id: 'r-2', action: 'updated', resource_id: 'old-task', summary: 'Commented' },
      { ...ROW_BASE, id: 'r-3', action: 'deleted', resource_type: 'slides', resource_id: 'q3-roadmap', resource_label: 'Q3 roadmap' },
      { ...ROW_BASE, id: 'r-4', action: 'updated', resource_type: 'slides', resource_id: 'q3-roadmap', resource_label: 'Q3 roadmap', summary: 'Edited slide 4' },
    ];
    const api: ActivityApi = { page: async () => ({ entries: shown, next_before: null }) };
    mounted = await mount(ActivityPanel, { workspaceId: 'ws-1', pageScope: null, api, onClose: () => undefined });
    await mounted.flush();
    const items = Array.from(mounted.host.querySelectorAll('.data-history-item'));
    expect(items.map((li) => li.querySelector('.data-history-line')?.textContent)).toEqual([
      'Ada Admin created a task Review churn drivers',
      'Ada Admin changed a task old-task',
      'Ada Admin deleted a deck Q3 roadmap',
      'Ada Admin changed a deck Q3 roadmap',
    ]);
    expect(rows(mounted.host)).toEqual([
      ['Review churn drivers', `/workspace/ws-1/tasks?task=${UUID}`],
      ['old-task', '/workspace/ws-1/tasks?task=old-task'],
      ['Q3 roadmap', '/workspace/ws-1/slides/q3-roadmap'],
    ]);
    // The deleted deck is plain, muted text.
    const gone = items[2].querySelector('[data-deleted="true"]');
    expect(gone?.tagName).toBe('SPAN');
    expect(gone?.textContent).toBe('Q3 roadmap');
    // A creation's summary that repeats the title is not shown again; one that says more is.
    const metas = items.map((li) => li.querySelector('.data-history-meta')?.textContent ?? '');
    expect(metas[0]).not.toContain('Review churn drivers');
    expect(metas[1]).toContain('Commented');
    expect(metas[3]).toContain('Edited slide 4');
  });

  it('splits the scope switch into two segments that share its width', async () => {
    const { api } = fakeApi();
    mounted = await mount(ActivityPanel, { workspaceId: 'ws-1', pageScope: DECK, api, onClose: () => undefined });
    await mounted.flush();
    const list = mounted.host.querySelector('[role="tablist"][aria-label="Activity scope"]');
    const segments = Array.from(list?.querySelectorAll('[role="tab"]') ?? []);
    expect(segments.map((s) => s.textContent)).toEqual(['This page', 'This workspace']);
    expect(list?.className).toContain('w-full');
    for (const segment of segments) expect(segment.className).toContain('flex-1');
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
