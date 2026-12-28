// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { msg } from '@/i18n/message';
import { mount, type Mounted } from '@/lib/testing/mount';
import {
  createOfferApi,
  type OfferApi,
  type OfferState,
  type OntologyRow,
} from '@/lib/access-model/workspace-offer';
import { OntologiesOffer } from './ontologies-offer';
import { ontologyBulkChanges, ontologyNote } from './ontologies-offer-model';

vi.mock('next/link', async () => (await import('@/lib/testing/next-link-mock')).nextLinkMock());

const SCOPE = 'abi:nexus:organization/acme';

function row(over: Partial<OntologyRow> & Pick<OntologyRow, 'id'>): OntologyRow {
  return {
    label: over.id,
    module: 'core',
    offered: true,
    available: true,
    assignable: true,
    closed_above: false,
    editable: true,
    reason: null,
    ...over,
  };
}

function state(rows: OntologyRow[], every = false): OfferState {
  return {
    workspace_id: SCOPE,
    scope: SCOPE,
    access_policy: { id: 'pol_offer', name: 'Acme access', owner_scope: SCOPE },
    policy: { id: 'pol_offer', name: 'Acme access', owner_scope: SCOPE },
    editable: true,
    whole_module: '*',
    offered: { agents: [], apps: [], workflows: [], pipelines: [], jobs: [] },
    ontologies: { offered: [], every, rows, error: null },
  };
}

const BFO = row({ id: 'core:bfo.ttl', label: 'BFO core' });
const AGENT = row({ id: 'core:agent.ttl', label: 'Agent' });
const SALES = row({
  id: 'acme.sales:sales.ttl',
  label: 'Sales',
  module: 'acme.sales',
  offered: false,
  closed_above: true,
  editable: false,
  reason: 'Not offered by Platform access: open it there first.',
});
const BEFORE = state([AGENT, BFO, SALES]);

function fakeApi(after?: OfferState) {
  return {
    read: vi.fn().mockResolvedValue(BEFORE),
    saveOntologies: vi.fn().mockResolvedValue(after ?? BEFORE),
  };
}

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function render(api: ReturnType<typeof fakeApi>, target = 'org:acme') {
  mounted = await mount(OntologiesOffer, { target, api: api as unknown as OfferApi });
  await mounted.flush();
  return mounted;
}

const box = (m: Mounted, id: string) =>
  m.host.querySelector(`tr[data-ontology="${id}"] input[data-offered]`) as HTMLInputElement | null;

describe('the ontology files of an offer above a workspace (#1913)', () => {
  it('writes an organization\'s access, or the default', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(BEFORE), { status: 200 }));
    const api = createOfferApi(fetcher);
    await api.saveOntologies('org:acme', { 'core:bfo.ttl': false });
    await api.saveOntologies('new-organizations', { 'core:bfo.ttl': true });
    expect(fetcher.mock.calls.map((call) => call[0])).toEqual([
      '/api/organizations/acme/offer/ontologies',
      '/api/platform/default-organization/offer/ontologies',
    ]);
  });

  it('never opens in a batch what a policy above closes', () => {
    expect(ontologyBulkChanges([AGENT, BFO, SALES], ['core:bfo.ttl', 'acme.sales:sales.ttl'], true)).toEqual({});
    expect(ontologyBulkChanges([AGENT, BFO, SALES], ['core:bfo.ttl', 'acme.sales:sales.ttl'], false)).toEqual({
      'core:bfo.ttl': false,
    });
    expect(ontologyNote(SALES)).toBe('Not offered by Platform access: open it there first.');
  });

  it('keeps the platform ontology offered and read only, and says why (#2234)', () => {
    const platform = row({ id: 'naas_abi:platformontology.ttl', assignable: false, editable: false, platform: true });
    expect(ontologyNote(platform)).toEqual(msg('settings.workspace.ontologies.notes.platform'));
    expect(ontologyBulkChanges([platform], [platform.id], false)).toEqual({});
  });

  it('lists each file, shows closed what is closed above, and saves a change at once', async () => {
    const api = fakeApi(state([AGENT, { ...BFO, offered: false }, SALES]));
    const m = await render(api);
    expect([...m.host.querySelectorAll('tr[data-ontology]')].map((tr) => tr.getAttribute('data-ontology'))).toEqual([
      'core:agent.ttl',
      'core:bfo.ttl',
      'acme.sales:sales.ttl',
    ]);
    expect(box(m, 'acme.sales:sales.ttl')?.disabled).toBe(true);
    expect(m.host.textContent).toContain('Not offered by Platform access');
    expect(m.host.textContent).toContain('2 of 3 files');
    await m.click(box(m, 'core:bfo.ttl'));
    await m.flush();
    expect(api.saveOntologies).toHaveBeenCalledWith('org:acme', { 'core:bfo.ttl': false });
    expect(m.host.querySelector('[data-ontologies-notice]')?.textContent).toBe('BFO core: not offered.');
  });

  it('says when every file is offered, the ones added later too', async () => {
    const api = fakeApi();
    api.read.mockResolvedValue(state([AGENT, BFO], true));
    const m = await render(api, 'org:acme');
    expect(m.host.textContent).toContain('Every file · 2');
    expect(m.host.textContent).toContain('the ones added later too');
  });
});
