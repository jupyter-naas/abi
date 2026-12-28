// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkflowCatalog } from './workflows-catalog';
import { catalogCellValues, orchestrationLabel, type CatalogWorkflow } from './workflows-catalog-model';

const row = (over: Partial<CatalogWorkflow>): CatalogWorkflow => ({
  type: 'workflow',
  module_id: 'acme.flows',
  name: 'ingest',
  display_name: 'ingest',
  description: '',
  orchestration: true,
  ...over,
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Platform settings › Resources › Workflows', () => {
  it('says whether Orchestrations shows each, or agents and the API alone run it', () => {
    const words = { shown: 'Shown', apiOnly: 'Agents and API only' };
    expect(orchestrationLabel(row({}), words)).toBe('Shown');
    expect(catalogCellValues(row({ orchestration: false }), 'orchestration', words)).toEqual(['Agents and API only']);
  });

  it('lists every workflow and pipeline, read only, with one total', async () => {
    const rows = [
      row({}),
      row({ type: 'pipeline', module_id: 'naas_abi', name: 'pipeline.add_individual_pipeline', display_name: 'add', orchestration: false }),
    ];
    mounted = await mount(WorkflowCatalog, { load: async () => rows });
    await mounted.flush();
    expect(mounted.host.textContent).toContain('2 workflows');
    expect([...mounted.host.querySelectorAll('[data-workflow]')].map((r) => r.getAttribute('data-workflow'))).toEqual([
      'workflow/acme.flows/ingest',
      'pipeline/naas_abi/pipeline.add_individual_pipeline',
    ]);
    expect(mounted.host.querySelector('input[type="checkbox"]')).toBeNull();
  });
});
