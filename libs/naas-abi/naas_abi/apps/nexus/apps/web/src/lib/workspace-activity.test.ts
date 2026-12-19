import { describe, expect, it, vi } from 'vitest';
import {
  activityHref,
  activityScopeForRoute,
  createActivityApi,
  activitySummary,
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
    expect(scope(`${WS}/graph/explorer`)).toEqual({ resourceType: 'graph' });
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
  const row = (resource_type: string, resource_id: string, more: Partial<ActivityEntry> = {}) =>
    ({ action: 'updated', summary: '', resource_label: '', resource_type, resource_id, ...more }) as ActivityEntry;
  const label = (resource_type: string, resource_id: string, more: Partial<ActivityEntry> = {}) =>
    resourceLabel(row(resource_type, resource_id, more));
  const UUID = '3f9c2a7be14d4c0b9a6e1d5f8c2b7a40';

  it('shows the name the recorder kept, whatever the type', () => {
    expect(label('task', UUID, { resource_label: 'Review churn drivers' })).toBe('Review churn drivers');
    expect(label('slides', 'q3-roadmap', { resource_label: 'Q3 roadmap' })).toBe('Q3 roadmap');
    expect(label('graph', 'http://example.org/graphs/sales', { resource_label: '  Sales  ' })).toBe('Sales');
  });

  it('names a resource from its id when nothing was kept', () => {
    expect(label('graph', 'http://example.org/graphs/sales')).toBe('sales');
    expect(label('ontology', 'http://example.org/ontology#Invoice')).toBe('Invoice');
    expect(label('ontology', 'abi:Invoice')).toBe('Invoice');
    expect(label('file', 'finance/q3/plan.md')).toBe('plan.md');
    expect(label('orchestration', 'acme.jobs/nightly')).toBe('nightly');
    expect(label('dataset', 'acme/orders')).toBe('orders');
    expect(label('slides', 'market-sizing-deck')).toBe('Market sizing deck');
    expect(label('documents', 'onboarding_guide')).toBe('Onboarding guide');
    expect(label('app', 'budget-tracker')).toBe('Budget tracker');
  });

  it('never shows a task\'s raw id: its title from a creation, else a short reference', () => {
    expect(label('task', UUID, { action: 'created', summary: 'Review churn drivers' })).toBe('Review churn drivers');
    expect(label('task', UUID, { summary: 'Commented' })).toBe('#3f9c2a7b');
    expect(label('task', UUID, { action: 'deleted' })).toBe('#3f9c2a7b');
    expect(label('task', 't-42')).toBe('t-42');
  });

  it('takes a creation\'s summary as the title of decks, documents, workbooks and graphs', () => {
    expect(label('slides', 'q3-roadmap-2', { action: 'created', summary: 'Q3 roadmap' })).toBe('Q3 roadmap');
    expect(label('graph', 'http://example.org/graphs/competitors', { action: 'created', summary: 'Competitors' })).toBe(
      'Competitors'
    );
    // A dataset's creation summary says how, not what.
    expect(label('dataset', 'acme/orders', { action: 'created', summary: 'From CSV' })).toBe('orders');
  });
});

describe('activitySummary', () => {
  const summary = (more: Partial<ActivityEntry>) =>
    activitySummary({ action: 'updated', resource_type: 'slides', resource_id: 'q3-roadmap', summary: '', ...more } as ActivityEntry);

  it('drops a summary that only repeats the label', () => {
    expect(summary({ action: 'created', summary: 'Q3 roadmap' })).toBe('');
    expect(summary({ action: 'created', summary: 'Q3 roadmap', resource_label: 'Q3 roadmap' })).toBe('');
    expect(summary({ summary: 'q3 roadmap ', resource_label: 'Q3 roadmap' })).toBe('');
  });

  it('keeps one that says more', () => {
    expect(summary({ summary: 'Edited slide 4', resource_label: 'Q3 roadmap' })).toBe('Edited slide 4');
    expect(summary({ resource_type: 'dataset', resource_id: 'acme/orders', action: 'created', summary: 'From CSV' })).toBe(
      'From CSV'
    );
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
