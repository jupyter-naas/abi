import { describe, expect, it, vi } from 'vitest';
import {
  activityHref,
  activityScopeForRoute,
  createActivityApi,
  describeActivity,
  resourceLabel,
  type ActivityEntry,
} from './workspace-activity';

const WS = '/workspace/ws-1';
const scope = (path: string, search = '') => activityScopeForRoute(path, new URLSearchParams(search), 'ws-1');

describe('activityScopeForRoute', () => {
  it('names the resource a page shows', () => {
    expect(scope(`${WS}/graph/individuals`, 'graph=http://example.org/graphs/sales')).toEqual({
      resourceType: 'graph',
      resourceId: 'http://example.org/graphs/sales',
    });
    expect(scope(`${WS}/datasets/acme/orders`)).toEqual({ resourceType: 'dataset', resourceId: 'acme/orders' });
    expect(scope(`${WS}/datasets/acme%20sales/q3%20orders`)).toEqual({
      resourceType: 'dataset',
      resourceId: 'acme sales/q3 orders',
    });
    expect(scope(`${WS}/slides/board-deck`)).toEqual({ resourceType: 'slides', resourceId: 'board-deck' });
    expect(scope(`${WS}/documents/policy`)).toEqual({ resourceType: 'documents', resourceId: 'policy' });
    expect(scope(`${WS}/sheets/budget`)).toEqual({ resourceType: 'sheets', resourceId: 'budget' });
    expect(scope(`${WS}/tasks`, 'task=t-42')).toEqual({ resourceType: 'task', resourceId: 't-42' });
    expect(scope(`${WS}/apps/p/budget-tracker`)).toEqual({ resourceType: 'app', resourceId: 'budget-tracker' });
    expect(scope(`${WS}/files/browse`, 'source=workspace-files&path=finance/q3/plan.md')).toEqual({
      resourceType: 'file',
      resourceId: 'finance/q3/plan.md',
    });
  });

  it('falls back to the kind of thing a list page shows', () => {
    expect(scope(`${WS}/graph`)).toEqual({ resourceType: 'graph' });
    expect(scope(`${WS}/graph/network`)).toEqual({ resourceType: 'graph' });
    expect(scope(`${WS}/ontology`, 'ontology=modules/Sales.ttl')).toEqual({ resourceType: 'ontology' });
    expect(scope(`${WS}/datasets`)).toEqual({ resourceType: 'dataset' });
    expect(scope(`${WS}/datasets/acme`)).toEqual({ resourceType: 'dataset' });
    expect(scope(`${WS}/slides`)).toEqual({ resourceType: 'slides' });
    expect(scope(`${WS}/slides/new`)).toEqual({ resourceType: 'slides' });
    expect(scope(`${WS}/tasks`)).toEqual({ resourceType: 'task' });
    expect(scope(`${WS}/apps`)).toEqual({ resourceType: 'app' });
    expect(scope(`${WS}/orchestrations`)).toEqual({ resourceType: 'orchestration' });
    // A folder, or another drive's file: the page is Files.
    expect(scope(`${WS}/files/browse`, 'source=workspace-files&path=finance/q3')).toEqual({ resourceType: 'file' });
    expect(scope(`${WS}/files/browse`, 'source=my-files&path=notes.md')).toEqual({ resourceType: 'file' });
  });

  it('has no page scope where nothing is recorded', () => {
    expect(scope(`${WS}/home`)).toBeNull();
    expect(scope(`${WS}/chat/abc`)).toBeNull();
    expect(scope('/workspace/ws-2/slides/board-deck')).toBeNull();
    expect(scope(null as unknown as string)).toBeNull();
  });
});

describe('activityHref', () => {
  const entry = (resource_type: string, resource_id: string, action = 'updated') =>
    ({ resource_type, resource_id, action }) as ActivityEntry;

  it('opens the item, or its section once it is gone', () => {
    expect(activityHref('ws-1', entry('graph', 'http://example.org/g'))).toBe(
      `${WS}/graph/individuals?graph=http%3A%2F%2Fexample.org%2Fg`,
    );
    expect(activityHref('ws-1', entry('dataset', 'acme/q3 orders'))).toBe(`${WS}/datasets/acme/q3%20orders`);
    expect(activityHref('ws-1', entry('slides', 'board-deck'))).toBe(`${WS}/slides/board-deck`);
    expect(activityHref('ws-1', entry('task', 't-42'))).toBe(`${WS}/tasks?task=t-42`);
    expect(activityHref('ws-1', entry('file', 'finance/plan.md'))).toBe(
      `${WS}/files/browse?source=workspace-files&path=finance%2Fplan.md`,
    );
    expect(activityHref('ws-1', entry('app', 'tracker'))).toBe(`${WS}/apps/p/tracker`);
    expect(activityHref('ws-1', entry('ontology', 'abi:Invoice'))).toBe(`${WS}/ontology`);
    expect(activityHref('ws-1', entry('orchestration', 'acme.jobs/nightly', 'run'))).toBe(`${WS}/orchestrations`);
    expect(activityHref('ws-1', entry('slides', 'board-deck', 'deleted'))).toBe(`${WS}/slides`);
    expect(activityHref('ws-1', entry('unknown', 'x'))).toBeNull();
  });
});

describe('describeActivity', () => {
  it('says what was done to what', () => {
    expect(describeActivity({ action: 'created', resource_type: 'slides' } as ActivityEntry)).toBe('created a deck');
    expect(describeActivity({ action: 'run', resource_type: 'orchestration' } as ActivityEntry)).toBe(
      'ran an orchestration',
    );
    expect(describeActivity({ action: 'deleted', resource_type: 'file' } as ActivityEntry)).toBe('deleted a file');
  });
});

describe('resourceLabel', () => {
  it('names the resource shortly', () => {
    const label = (resource_type: string, resource_id: string) => resourceLabel({ resource_type, resource_id });
    expect(label('graph', 'http://example.org/graphs/sales')).toBe('sales');
    expect(label('ontology', 'http://example.org/ontology#Invoice')).toBe('Invoice');
    expect(label('ontology', 'abi:Invoice')).toBe('Invoice');
    expect(label('file', 'finance/q3/plan.md')).toBe('plan.md');
    expect(label('orchestration', 'acme.jobs/nightly')).toBe('nightly');
    expect(label('dataset', 'acme/orders')).toBe('acme/orders');
  });
});

describe('createActivityApi', () => {
  it('asks for a page of the workspace or of one resource, and the next one', async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ entries: [], next_before: null })));
    const api = createActivityApi(fetcher);
    await api.page('ws 1', { resourceType: 'dataset', resourceId: 'acme/orders' }, { limit: 20 });
    await api.page('ws-1', null, { before: '2026-12-02T10:00:00|a-1' });
    expect(fetcher.mock.calls.map((call) => (call as unknown[])[0])).toEqual([
      '/api/workspaces/ws%201/activity?limit=20&resource_type=dataset&resource_id=acme%2Forders',
      '/api/workspaces/ws-1/activity?limit=30&before=2026-12-02T10%3A00%3A00%7Ca-1',
    ]);
  });

  it('rejects with the reason the API gave', async () => {
    const api = createActivityApi(async () => new Response(JSON.stringify({ detail: 'Not a member' }), { status: 403 }));
    await expect(api.page('ws-1', null)).rejects.toThrow('Not a member');
  });
});
