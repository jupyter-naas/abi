// @vitest-environment jsdom
/**
 * Creating an ontology in the page (#1718): the New ontology form (the name follows the
 * label until typed, the server's refusals said where they belong), the button shown only
 * when the page wires it, and File › New Class enabled for a created ontology only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const env = vi.hoisted(() => ({
  query: '',
  requests: [] as Array<{ url: string; init?: RequestInit }>,
  answers: [] as Array<{ status: number; body: unknown }>,
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(env.query),
  useParams: () => ({ workspaceId: 'ws-1' }),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'http://api.example.org' }));
// Menus flat, every row a button: what is enabled is the menu bar's, not Radix's.
vi.mock('@/components/ui/menu', async () => {
  const { createElement } = await import('react');
  type Row = { id: string; kind?: string; label?: unknown; disabled?: boolean; onSelect?: () => void };
  return {
    MenuBar: ({ children, trailing }: { children: unknown; trailing?: unknown }) => createElement('nav', null, children as never, trailing as never),
    Menu: ({ label, items }: { label: string; items: Row[] }) => createElement('div', { 'data-menu': label },
      items.map((item) => item.kind === 'note' ? createElement('p', { key: item.id, 'data-note': item.id }, item.label as never)
        : item.kind ? null
        : createElement('button', { key: item.id, 'data-item': item.id, disabled: item.disabled, onClick: item.onSelect }, item.label as never))),
  };
});
// The open ontology's network draws with vis-network: not what is tested here.
vi.mock('@/components/graph/vis-network', () => ({ VisNetwork: () => null, BFOBucketFilters: () => null, buildHoverTitle: () => '' }));
vi.mock('@/stores/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/stores/auth')>()),
  authFetch: async (url: string, init?: RequestInit) => {
    env.requests.push({ url, init });
    if (url.includes('/resource-access/ontologies/targets')) {
      return new Response(JSON.stringify({ workspace: { id: 'ws-1', name: 'Sales' }, workspaces: [], organization: null }), { status: 200 });
    }
    const answer = env.answers.shift() ?? { status: 200, body: { items: [] } };
    return new Response(JSON.stringify(answer.body), { status: answer.status });
  },
}));

import { useWorkspaceStore } from '@/stores/workspace';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { NewOntologyDialog } from './new-ontology-dialog';
import { OntologyOverview } from './ontology-overview';
import { OntologyMenuBar, openOntologyPath } from './ontology-menu-bar';
import { useOntologyMeta } from './use-ontology-inventory';

const IRI = 'http://ontology.naas.ai/Sales';
let mounted: Mounted | null = null;

beforeEach(() => {
  env.query = '';
  env.requests = [];
  env.answers = [];
  useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1' } as never);
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const byLabel = (text: string) =>
  [...document.querySelectorAll('label')].find((label) => label.textContent?.trim() === text);
const field = (text: string) => document.getElementById(byLabel(text)?.htmlFor || '') as HTMLInputElement | null;
const button = (text: string) =>
  [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === text) as HTMLButtonElement | undefined;

describe('NewOntologyDialog', () => {
  it('suggests the name from the label until the name is typed', async () => {
    mounted = await mount(NewOntologyDialog, { workspaceId: 'ws-1', onClose: vi.fn(), onCreated: vi.fn() });
    await mounted.type(field('Label'), 'sales pipeline 2026');
    expect(field('Name')?.value).toBe('SalesPipeline2026');
    await mounted.type(field('Name'), 'Pipeline');
    await mounted.type(field('Label'), 'something else');
    expect(field('Name')?.value).toBe('Pipeline');
  });

  it('refuses Graph before asking the server', async () => {
    mounted = await mount(NewOntologyDialog, { workspaceId: 'ws-1', onClose: vi.fn(), onCreated: vi.fn() });
    await mounted.type(field('Label'), 'Graph');
    expect(document.body.textContent).toContain('"Graph" is reserved');
    expect(button('Create ontology')?.disabled).toBe(true);
  });

  it('posts name, label, description and access, and says a taken name on the name', async () => {
    const onCreated = vi.fn();
    mounted = await mount(NewOntologyDialog, { workspaceId: 'ws-1', onClose: vi.fn(), onCreated });
    await mounted.flush();
    await mounted.type(field('Label'), 'Sales');
    env.answers.push({ status: 409, body: { detail: 'An ontology named Sales exists already' } });
    await mounted.click(button('Create ontology') ?? null);
    await mounted.flush();
    const posted = env.requests.find((r) => r.init?.method === 'POST');
    expect(posted?.url).toBe('http://api.example.org/api/ontology/ontologies?workspace_id=ws-1');
    expect(JSON.parse(String(posted?.init?.body))).toEqual({ name: 'Sales', label: 'Sales', description: null, access: [] });
    expect(field('Name')?.getAttribute('aria-invalid')).toBe('true');
    expect(document.body.textContent).toContain('An ontology named Sales exists already');
    expect(onCreated).not.toHaveBeenCalled();

    env.answers.push({ status: 200, body: { iri: `${IRI}2`, name: 'Sales2', label: 'Sales', path: `${IRI}2` } });
    await mounted.type(field('Name'), 'Sales2');
    await mounted.click(button('Create ontology') ?? null);
    await mounted.flush();
    expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ path: `${IRI}2` }));
  });
});

describe('the New ontology button', () => {
  beforeEach(() => {
    useOntologyDictionaryStore.setState({ workspaceId: 'ws-1', terms: [], ontologies: [], errors: [], loading: false, error: null } as never);
  });

  it('shows only when the page wires it', async () => {
    mounted = await mount(OntologyOverview, {});
    await mounted.flush();
    expect(button('New ontology')).toBeUndefined();
    await mounted.unmount();

    const onNewOntology = vi.fn();
    mounted = await mount(OntologyOverview, { onNewOntology });
    await mounted.flush();
    await mounted.click(button('New ontology') ?? null);
    expect(onNewOntology).toHaveBeenCalledTimes(1);
  });
});

describe('File › New Class', () => {
  async function fileMenu(query: string, meta: Record<string, object>) {
    env.query = query;
    useOntologyMeta.setState({ workspaceId: 'ws-1', meta });
    mounted = await mount(OntologyMenuBar, {});
    const row = (id: string) => document.querySelector<HTMLButtonElement>(`[data-menu="File"] [data-item="${id}"]`);
    return { newClass: row('new-class'), newProperty: row('new-property') };
  }

  it('is enabled on a created ontology this workspace edits', async () => {
    const rows = await fileMenu(`view=overview&dashboardFile=${encodeURIComponent(IRI)}`, {
      [IRI]: { source: 'workspace', editable: true, iri: IRI },
    });
    expect(rows.newClass?.disabled).toBe(false);
    expect(rows.newProperty?.disabled).toBe(false);
  });

  it('is disabled on a module ontology and on one given to read', async () => {
    const moduleFile = '/srv/acme/ontologies/modules/ReportsOntology.ttl';
    let rows = await fileMenu(`view=overview&dashboardFile=${encodeURIComponent(moduleFile)}`, { [moduleFile]: { source: 'module' } });
    expect(rows.newClass?.disabled).toBe(true);
    expect(document.body.textContent).toContain('Module ontologies are read-only');
    await mounted?.unmount();
    document.body.innerHTML = '';

    rows = await fileMenu(`view=overview&dashboardFile=${encodeURIComponent(IRI)}`, {
      [IRI]: { source: 'workspace', editable: false, iri: IRI },
    });
    expect(rows.newClass?.disabled).toBe(true);
  });

  it('reads the open ontology from the detail page, else the Files selection', () => {
    expect(openOntologyPath(`dashboardFile=${encodeURIComponent(IRI)}`)).toBe(IRI);
    expect(openOntologyPath('browser=files&ontology=a.ttl')).toBe('a.ttl');
    expect(openOntologyPath('ontology=a.ttl')).toBeNull(); // the Dictionary sidebar selects none
    expect(openOntologyPath('')).toBeNull();
  });
});
