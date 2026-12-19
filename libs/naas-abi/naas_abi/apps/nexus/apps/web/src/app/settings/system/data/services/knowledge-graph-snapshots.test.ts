// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { SnapshotsView } from './knowledge-graph-snapshots-api';

const SNAP = '20261202T010000Z';
const SALES = 'https://ontology.example.org/graph/sales';
const PEOPLE = 'https://ontology.example.org/graph/people';

const calls = vi.hoisted(() => [] as { url: string; init?: RequestInit }[]);
const state = vi.hoisted(() => ({ view: null as unknown, failRestore: '' }));

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'http://api.test' }));
vi.mock('@/stores/auth', () => ({
  authFetch: async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const json = (status: number, body: unknown) =>
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    if (!init?.method) return json(200, state.view);
    if (url.endsWith('/restore')) {
      return state.failRestore ? json(501, { detail: state.failRestore }) : json(202, { run_id: 'run-2', job: 'triple_store_restore' });
    }
    return json(202, { run_id: 'run-1', job: 'triple_store_snapshot' });
  },
}));

const { KnowledgeGraphSnapshots } = await import('./knowledge-graph-snapshots');

function view(over: Partial<SnapshotsView> = {}): SnapshotsView {
  return {
    available: true,
    supported: true,
    jobs_available: true,
    schedule: '0 0 1 * * *',
    time_zone: 'UTC',
    retention: 7,
    snapshots: [
      {
        id: SNAP,
        status: 'complete',
        created_at: '2026-12-02T01:00:00+00:00',
        finished_at: '2026-12-02T01:02:00+00:00',
        graph_count: 2,
        triple_count: 1500,
        size_bytes: 20480,
        error: null,
        graphs: [
          { iri: SALES, triples: 1000, size_bytes: 12000 },
          { iri: PEOPLE, triples: 500, size_bytes: 8480 },
        ],
      },
      {
        id: '20261201T010000Z',
        status: 'failed',
        created_at: '2026-12-01T01:00:00+00:00',
        finished_at: null,
        graph_count: 0,
        triple_count: 0,
        size_bytes: 0,
        error: 'store went away',
        graphs: [],
      },
    ],
    runs: [
      { run_id: 'run-0', job: 'triple_store_snapshot', status: 'SUCCEEDED', started_at: null, finished_at: null, error: '', snapshot_id: null, graph: null },
    ],
    ...over,
  };
}

let mounted: Mounted | null = null;
const button = (root: ParentNode, text: string) =>
  [...root.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(text)) ?? null;
const dialog = () => document.body.querySelector('[role="dialog"]');
const posts = () => calls.filter((c) => c.init?.method === 'POST');

beforeEach(() => {
  calls.length = 0;
  state.view = view();
  state.failRestore = '';
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function open(): Promise<Mounted> {
  mounted = await mount(KnowledgeGraphSnapshots, {});
  await mounted.flush();
  return mounted;
}

describe('Knowledge graph › Snapshots', () => {
  it('lists each snapshot with its date, graphs, size and status', async () => {
    const m = await open();
    expect(calls[0].url).toBe('http://api.test/api/graph/admin/snapshots');
    const rows = m.host.querySelectorAll('.kg-snapshot-row');
    expect(rows).toHaveLength(2);
    const cells = [...rows[0].querySelectorAll('td')].map((td) => td.textContent);
    expect(cells[1]).toBe('2');
    expect(cells[3]).toMatch(/KB|kB/);
    expect(cells[4]).toBe('Complete');
    expect(rows[1].textContent).toContain('Failed');
    // Only a complete snapshot restores.
    expect(button(rows[0], 'Restore')).not.toBeNull();
    expect(button(rows[1], 'Restore')).toBeNull();
    expect(m.host.textContent).toContain('0 0 1 * * *');
    expect(m.host.textContent).toContain('Latest runs');
  });

  it('takes a snapshot now and says the run started', async () => {
    const m = await open();
    await m.click(button(m.host, 'Snapshot now'));
    await m.flush();
    expect(posts()).toEqual([expect.objectContaining({ url: 'http://api.test/api/graph/admin/snapshots' })]);
    expect(m.host.textContent).toContain('Snapshot started (run run-1)');
  });

  it('cannot take or restore when the store cannot clear one graph', async () => {
    state.view = view({ supported: false });
    const m = await open();
    expect(button(m.host, 'Snapshot now')?.disabled).toBe(true);
    expect(m.host.textContent).toContain('snapshots are not available');
  });

  it('restores one graph after the snapshot id is typed', async () => {
    const m = await open();
    await m.click(button(m.host.querySelector('.kg-snapshot-row') as Element, 'Restore'));
    await m.select(dialog()?.querySelector('select') ?? null, PEOPLE);
    await m.click(button(dialog() as Element, 'Continue'));
    expect(dialog()?.textContent).toContain(PEOPLE);
    const confirm = button(dialog() as Element, 'Restore graph') as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    await m.type(dialog()?.querySelector('input') ?? null, 'wrong');
    expect(confirm.disabled).toBe(true);
    await m.type(dialog()?.querySelector('input') ?? null, SNAP);
    expect(confirm.disabled).toBe(false);
    await m.click(confirm);
    await m.flush();
    const [post] = posts();
    expect(post.url).toBe(`http://api.test/api/graph/admin/snapshots/${SNAP}/restore`);
    expect(JSON.parse(String(post.init?.body))).toEqual({ graph: PEOPLE, confirm: SNAP });
    expect(dialog()).toBeNull();
    expect(m.host.textContent).toContain('Restore started (run run-2)');
  });

  it('restores everything only after two confirmations', async () => {
    const m = await open();
    await m.click(button(m.host.querySelector('.kg-snapshot-row') as Element, 'Restore'));
    await m.click(dialog()?.querySelector('input[value="all"]') ?? null);
    await m.click(button(dialog() as Element, 'Continue'));
    // First: what is replaced. No typing yet.
    expect(dialog()?.textContent).toContain('Restore the whole store?');
    expect(dialog()?.querySelector('input')).toBeNull();
    await m.click(button(dialog() as Element, 'Continue'));
    // Second: the snapshot id typed.
    expect(dialog()?.textContent).toContain('Confirm: restore everything');
    const confirm = button(dialog() as Element, 'Restore everything') as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    expect(posts()).toHaveLength(0);
    await m.type(dialog()?.querySelector('input') ?? null, SNAP);
    await m.click(confirm);
    await m.flush();
    expect(JSON.parse(String(posts()[0].init?.body))).toEqual({ all: true, confirm: SNAP });
  });

  it('keeps the dialog open with the reason when a restore is refused', async () => {
    state.failRestore = 'This triple store keeps no named graphs';
    const m = await open();
    await m.click(button(m.host.querySelector('.kg-snapshot-row') as Element, 'Restore'));
    await m.click(button(dialog() as Element, 'Continue'));
    await m.type(dialog()?.querySelector('input') ?? null, SNAP);
    await m.click(button(dialog() as Element, 'Restore graph'));
    await m.flush();
    expect(dialog()?.textContent).toContain('This triple store keeps no named graphs');
  });

  it('cancelling the first step of everything restores nothing', async () => {
    const m = await open();
    await m.click(button(m.host.querySelector('.kg-snapshot-row') as Element, 'Restore'));
    await m.click(dialog()?.querySelector('input[value="all"]') ?? null);
    await m.click(button(dialog() as Element, 'Continue'));
    await m.click(button(dialog() as Element, 'Cancel'));
    expect(dialog()).toBeNull();
    expect(posts()).toHaveLength(0);
  });
});
