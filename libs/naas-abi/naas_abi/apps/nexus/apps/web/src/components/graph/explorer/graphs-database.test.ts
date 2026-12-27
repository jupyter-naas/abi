import { testText, testFormatter } from '@/i18n/testing';
import { describe, expect, it } from 'vitest';
import { sanitizeViews } from '@/components/database-view/use-database-views';
import type { ExplorerGraphMetrics } from '@/lib/graph-explorer';
import { THIS_WORKSPACE, graphGroups, graphRecords, graphViews, graphsBadge, graphsSchema } from './graphs-database';

const translator = (locale: 'en' | 'fr') => testText(locale);
const english = translator('en');
const french = translator('fr');
const SCHEMA = graphsSchema(english, testFormatter());

const KPIS = {
  named_individuals: 0,
  classes: 0,
  predicates: 0,
  relations: 0,
  literal_values: 0,
  labeled_instances: 0,
};

const graph = (uri: string, label: string, extra: Partial<ExplorerGraphMetrics> = {}): ExplorerGraphMetrics => ({
  id: uri,
  uri,
  label,
  role_label: 'data',
  triples: 0,
  instances: 0,
  ...KPIS,
  ...extra,
});

const METRICS = [
  graph('https://ontology.example.org/graph/sales', 'Sales', {
    triples: 1200,
    instances: 90,
    named_individuals: 90,
    can_write: true,
    owner_workspace_id: 'ws-1',
    owner_workspace_name: 'Acme',
    updated_at: '2026-11-30T10:00:00+00:00',
    description: '  Orders and invoices of the sales team.  ',
  }),
  graph('https://ontology.example.org/graph/leads', 'Leads', {
    role_label: 'crm',
    triples: 30,
    instances: 4,
    named_individuals: 4,
    owner_workspace_id: 'ws-2',
    owner_workspace_name: 'Demo',
  }),
  graph('https://ontology.example.org/graph/schema', 'Schema', {
    role_label: 'schema',
    triples: 5_000,
    instances: null,
    pending: true,
  }),
];

const WORKSPACE = graphViews('workspace', english);
const view = (type: 'gallery' | 'table', patch: Partial<ReturnType<typeof WORKSPACE.createView>> = {}) => ({
  id: 'v',
  ...WORKSPACE.createView(type, type),
  ...patch,
});
const names = (groups: ReturnType<typeof graphGroups>) => groups.flatMap((g) => g.records.map((r) => r.label));

describe('the graphs database', () => {
  it('reads a record per graph: role, figures, owner, access and last change', () => {
    const [sales, leads, schema] = graphRecords(METRICS, { scope: 'workspace', workspaceId: 'ws-1' });
    expect(sales).toMatchObject({
      label: 'Sales',
      role: 'data',
      triples: 1200,
      instances: 90,
      owner: THIS_WORKSPACE,
      access: 'write',
      updatedAt: '2026-11-30T10:00:00+00:00',
      description: 'Orders and invoices of the sales team.',
    });
    // Another workspace's graph shows its name; what the caller may do is read.
    expect(leads).toMatchObject({ owner: 'Demo', access: 'read', updatedAt: null, description: null });
    // A graph still being counted has no figures yet, not zero.
    expect(schema).toMatchObject({ owner: null, instances: null, pending: true });
  });

  it('shows no access on the platform: its administrators read every graph', () => {
    const [sales, leads] = graphRecords(METRICS, { scope: 'platform' });
    expect(sales.access).toBeNull();
    expect(sales.owner).toBe('Acme');
    expect(leads.owner).toBe('Demo');
  });

  it("shows neither access nor owner workspace in an organization's settings", () => {
    expect(graphRecords(METRICS, { scope: 'organization', orgId: 'org-1' })[0].access).toBeNull();
    expect(graphViews('organization', english).createView('table', 'Table').visible).toEqual(['role', 'triples', 'instances', 'classes', 'updated']);
  });

  it('opens on a gallery of triples, individuals and classes, then a table', () => {
    const [gallery, table] = WORKSPACE.defaultViews();
    expect(WORKSPACE.defaultViews()).toHaveLength(2);
    expect(gallery).toMatchObject({ type: 'gallery', groupBy: null, visible: ['role', 'access', 'triples', 'instances', 'classes'] });
    expect(table).toMatchObject({ type: 'table', groupBy: null });
    expect(table.visible).toEqual(['role', 'triples', 'instances', 'classes', 'owner', 'access', 'updated']);
    expect(graphViews('platform', english).createView('table', 'Table').visible).not.toContain('access');
    expect(graphViews('platform', english).createView('gallery', 'Gallery').visible).not.toContain('access');
  });

  it('saves the views per workspace, apart from other databases', () => {
    expect(WORKSPACE.storagePrefix).toMatch(/^nexus\.graph\.graphs\.views/);
  });

  it('groups the gallery by role, like the tiles of before', () => {
    const records = graphRecords(METRICS, { scope: 'workspace', workspaceId: 'ws-1' });
    const groups = graphGroups(SCHEMA, records, view('gallery', { groupBy: 'role' }), '');
    expect(groups.map((g) => [g.label, g.records.map((r) => r.label)])).toEqual([
      ['crm', ['Leads']],
      ['data', ['Sales']],
      ['schema', ['Schema']],
    ]);
  });

  it('searches a graph by its name or its IRI', () => {
    const records = graphRecords(METRICS, { scope: 'workspace', workspaceId: 'ws-1' });
    expect(names(graphGroups(SCHEMA, records, view('table'), 'lead'))).toEqual(['Leads']);
    expect(names(graphGroups(SCHEMA, records, view('table'), 'graph/sales'))).toEqual(['Sales']);
  });

  it('sorts the figures as numbers, the unknown ones last', () => {
    const records = graphRecords(METRICS, { scope: 'workspace', workspaceId: 'ws-1' });
    const sorted = graphGroups(SCHEMA, records, view('table', { sort: { property: 'triples', direction: 'desc' } }), '');
    // A graph still being counted has no figure yet: it comes last.
    expect(names(sorted)).toEqual(['Sales', 'Leads', 'Schema']);
    const instances = graphGroups(SCHEMA, records, view('table', { sort: { property: 'instances', direction: 'asc' } }), '');
    expect(names(instances)).toEqual(['Leads', 'Sales', 'Schema']);
  });

  it('filters on the owner workspace and the access', () => {
    const records = graphRecords(METRICS, { scope: 'workspace', workspaceId: 'ws-1' });
    const owned = [{ id: 'f', property: 'owner' as const, operator: 'is' as const, value: 'This workspace' }];
    expect(names(graphGroups(SCHEMA, records, view('table', { filters: owned }), ''))).toEqual(['Sales']);
    expect(names(graphGroups(SCHEMA, records, view('table', { columnFilters: { access: { selected: ['Read only'] } } }), ''))).toEqual([
      'Leads',
      'Schema',
    ]);
  });

  it('keeps a saved view on known properties only', () => {
    const [saved] = sanitizeViews(
      [{ id: '1', name: 'Table', type: 'table', visible: ['owner', 'nope'], filters: [], sort: null, groupBy: 'role' }],
      WORKSPACE,
    )!;
    expect(saved.visible).toEqual(['owner']);
    expect(saved.groupBy).toBe('role');
  });

  it('names its default views and its owner and access values in the page language', () => {
    expect(WORKSPACE.defaultViews().map((item) => item.name)).toEqual(['Gallery', 'Graphs']);
    expect(graphViews('workspace', french).defaultViews().map((item) => item.name)).toEqual(['Galerie', 'Graphes']);
    const [sales] = graphRecords(METRICS, { scope: 'workspace', workspaceId: 'ws-1' });
    expect(SCHEMA.propertyText(sales, 'owner')).toBe('This workspace');
    expect(SCHEMA.propertyText(sales, 'access')).toBe('Read and write');
    expect(SCHEMA.propertyText(sales, 'triples')).toBe('1,200');
  });

  it('counts the graphs the badge shows', () => {
    expect(graphsBadge(0, english)).toBe('0 graphs');
    expect(graphsBadge(1, english)).toBe('1 graph');
    expect(graphsBadge(12, english)).toBe('12 graphs');
    expect(graphsBadge(12, french)).toBe('12 graphes');
  });
});
