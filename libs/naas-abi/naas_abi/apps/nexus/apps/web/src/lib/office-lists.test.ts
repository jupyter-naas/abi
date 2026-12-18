// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { FAKE_API, fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { authFetch } from '@/stores/auth';
import { dispatchDocumentUpdated } from '@/stores/documents';
import { dispatchSheetsWorkbookUpdated } from '@/stores/sheets';
import { dispatchSlidesDeckUpdated } from '@/stores/slides';
import {
  peekOfficeProjects,
  peekOfficeTemplates,
  prefetchOfficeLists,
  readOfficeProjects,
  readOfficeTemplates,
} from './office-lists';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

let version = 1;
let api: { calls: string[] };
let clock: { advance: (ms: number) => void };
const reads = (what: string) => api.calls.filter((call) => call.startsWith(`GET /api/${what}?`));
const titles = (kind: 'slides' | 'documents' | 'sheets', ws: string) =>
  peekOfficeProjects<{ title: string }>(kind, ws)?.data.map((row) => row.title);

beforeEach(() => {
  version = 1;
  api = fakeApi(({ method, path, url }) => {
    const ws = url.searchParams.get('workspace_id');
    if (method === 'GET' && path.endsWith('/projects')) return Response.json([{ slug: 'q4', title: `${ws} v${version}` }]);
    if (method === 'GET' && path.endsWith('/templates')) return Response.json([{ id: 'blank', name: 'Blank' }]);
    return Response.json({ ok: true });
  });
  clock = freshFeatureCache();
});

describe('the Office gallery lists', () => {
  it('serve a return from memory and hold each workspace apart', async () => {
    await readOfficeProjects('slides', 'ws-1');
    await readOfficeProjects('slides', 'ws-2');
    await readOfficeProjects('slides', 'ws-1');
    expect(reads('slides/projects')).toHaveLength(2);
    expect(titles('slides', 'ws-1')).toEqual(['ws-1 v1']);
    expect(titles('slides', 'ws-2')).toEqual(['ws-2 v1']);
    expect(titles('documents', 'ws-1')).toBeUndefined();
  });

  it('keep offering an old list while it is read again in the background', async () => {
    await readOfficeProjects('documents', 'ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.officeProjects);
    expect(peekOfficeProjects('documents', 'ws-1')?.fresh).toBe(false);
    version = 2;
    const refresh = readOfficeProjects('documents', 'ws-1');
    expect(titles('documents', 'ws-1')).toEqual(['ws-1 v1']);
    await refresh;
    expect(titles('documents', 'ws-1')).toEqual(['ws-1 v2']);
    expect(peekOfficeProjects('documents', 'ws-1')?.fresh).toBe(true);
  });

  it('keep the templates longer than the items', async () => {
    await readOfficeTemplates('sheets', 'ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.officeProjects);
    expect(peekOfficeTemplates('sheets', 'ws-1')?.fresh).toBe(true);
    clock.advance(FEATURE_LIST_TTL_MS.officeTemplates);
    expect(peekOfficeTemplates('sheets', 'ws-1')?.fresh).toBe(false);
  });

  it.each([
    ['create', 'POST', '/api/slides/projects'],
    ['rename or archive', 'PATCH', '/api/slides/projects/q4'],
    ['save', 'PUT', '/api/slides/projects/q4/deck'],
    ['apply a template', 'POST', '/api/slides/projects/q4/apply-template'],
    ['insert a slide', 'POST', '/api/slides/projects/q4/slides/insert'],
  ])('drop the items after a %s', async (_what, method, path) => {
    await readOfficeProjects('slides', 'ws-1');
    await authFetch(`${FAKE_API}${path}?workspace_id=ws-1`, { method, body: '{}' });
    expect(peekOfficeProjects('slides', 'ws-1')).toBeNull();
    await readOfficeProjects('slides', 'ws-1');
    expect(reads('slides/projects')).toHaveLength(2);
  });

  it('keep the items when an open item starts its sidecar, and another kind is untouched', async () => {
    await readOfficeProjects('slides', 'ws-1');
    await readOfficeProjects('sheets', 'ws-1');
    await authFetch(`${FAKE_API}/api/slides/projects/q4/runtime?workspace_id=ws-1`, { method: 'POST' });
    await authFetch(`${FAKE_API}/api/documents/projects?workspace_id=ws-1`, { method: 'POST', body: '{}' });
    expect(peekOfficeProjects('slides', 'ws-1')).not.toBeNull();
    expect(peekOfficeProjects('sheets', 'ws-1')).not.toBeNull();
  });

  it("drop a kind's items when Abi writes one from the chat (its update event)", async () => {
    for (const kind of ['slides', 'documents', 'sheets'] as const) await readOfficeProjects(kind, 'ws-1');
    dispatchSlidesDeckUpdated({ slug: 'q4' });
    expect(peekOfficeProjects('slides', 'ws-1')).toBeNull();
    expect(peekOfficeProjects('documents', 'ws-1')).not.toBeNull();
    dispatchDocumentUpdated({ slug: 'q4' });
    dispatchSheetsWorkbookUpdated({ slug: 'q4' });
    expect(peekOfficeProjects('documents', 'ws-1')).toBeNull();
    expect(peekOfficeProjects('sheets', 'ws-1')).toBeNull();
  });

  it('offer nothing of a previous session', async () => {
    await readOfficeProjects('slides', 'ws-1');
    signIn('two');
    await settle();
    expect(peekOfficeProjects('slides', 'ws-1')).toBeNull();
  });

  it('are warmed by a rail prefetch, items and templates', async () => {
    prefetchOfficeLists('documents', 'ws-1');
    prefetchOfficeLists('documents', 'ws-1');
    await settle();
    await readOfficeProjects('documents', 'ws-1');
    await readOfficeTemplates('documents', 'ws-1');
    expect(reads('documents/projects')).toHaveLength(1);
    expect(reads('documents/templates')).toHaveLength(1);
  });
});
