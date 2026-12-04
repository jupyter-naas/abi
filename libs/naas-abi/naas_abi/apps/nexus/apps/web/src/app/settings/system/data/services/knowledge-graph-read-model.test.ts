// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ReadModelView } from './knowledge-graph-read-model-api';

const calls = vi.hoisted(() => [] as { url: string; init?: RequestInit }[]);
const state = vi.hoisted(() => ({ view: null as unknown, inline: false }));

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'http://api.test' }));
vi.mock('@/stores/auth', () => ({
  authFetch: async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const json = (status: number, body: unknown) =>
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    if (!init?.method) return json(200, state.view);
    return json(202, state.inline
      ? { run_id: null, job: 'graph_read_model_rebuild', inline: true }
      : { run_id: 'run-3', job: 'graph_read_model_rebuild', inline: false });
  },
}));

const { KnowledgeGraphReadModel } = await import('./knowledge-graph-read-model');

function view(over: Partial<ReadModelView> = {}): ReadModelView {
  return {
    kind: 'sql',
    jobs_available: true,
    job: 'graph_read_model_rebuild',
    schedule: 'every 30m',
    status: {
      graphs: 12,
      ontologies: 30,
      graphs_counted: 12,
      graphs_indexed: 11,
      ontologies_counted: 30,
      rebuilding: false,
      last_rebuild: {
        started_at: new Date(Date.now() - 6 * 60_000).toISOString(),
        finished_at: new Date(Date.now() - 5 * 60_000).toISOString(),
        graphs: 12,
        ontologies: 30,
        counted: 3,
        removed: 1,
        failed: [],
      },
    },
    runs: [{ run_id: 'run-0', status: 'SUCCEEDED', started_at: null, finished_at: null, error: '', full: false }],
    ...over,
  };
}

let mounted: Mounted | null = null;
const button = (text: string) =>
  [...(mounted?.host.querySelectorAll('button') ?? [])].find((b) => b.textContent?.trim().startsWith(text)) ?? null;
const posts = () => calls.filter((c) => c.init?.method === 'POST');

beforeEach(() => {
  calls.length = 0;
  state.view = view();
  state.inline = false;
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function open(): Promise<Mounted> {
  mounted = await mount(KnowledgeGraphReadModel, {});
  await mounted.flush();
  return mounted;
}

describe('Knowledge graph › Read model', () => {
  it('shows what the read model holds and when it was last rebuilt', async () => {
    const m = await open();
    expect(calls[0].url).toBe('http://api.test/api/graph/admin/read-model');
    expect(m.host.querySelector('[data-testid="read-model-summary"]')?.textContent).toBe(
      '12 graphs · 12 counted · 11 indexed · 30 ontologies',
    );
    expect(m.host.querySelector('[data-testid="read-model-last"]')?.textContent).toContain('5 min ago');
    expect(m.host.textContent).toContain('reconciled every 30m');
    expect(m.host.textContent).toContain('Latest runs');
  });

  it('starts a rebuild as a job and says which run', async () => {
    const m = await open();
    await m.click(button('Rebuild'));
    await m.flush();
    const [post] = posts();
    expect(post.url).toBe('http://api.test/api/graph/admin/read-model/rebuild');
    expect(JSON.parse(String(post.init?.body))).toEqual({ full: false });
    expect(m.host.textContent).toContain('Rebuild started (run run-3)');
  });

  it('recounts everything on request, in the API when no job host runs', async () => {
    state.view = view({ jobs_available: false });
    state.inline = true;
    const m = await open();
    expect(m.host.textContent).toContain('The job host is unavailable');
    await m.click(button('Recount everything'));
    await m.flush();
    expect(JSON.parse(String(posts()[0].init?.body))).toEqual({ full: true });
    expect(m.host.textContent).toContain('Rebuild started in the API');
  });

  it('cannot start another while one is rebuilding', async () => {
    state.view = view({ status: { ...view().status, rebuilding: true } });
    await open();
    expect(button('Rebuild')?.disabled).toBe(true);
    expect(button('Recount everything')?.disabled).toBe(true);
  });
});
