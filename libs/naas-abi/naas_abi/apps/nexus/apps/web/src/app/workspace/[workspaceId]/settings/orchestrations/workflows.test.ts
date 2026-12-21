import { describe, expect, it } from 'vitest';
import {
  WORKFLOW_EXPORT_COLUMNS,
  fetchWorkflowSettings,
  sortedWorkflows,
  workflowCellValues,
  workflowExportRow,
  workflowKey,
  workflowRows,
  workflowSearchTexts,
  type WorkflowSetting,
} from './workflows-model';
import type { ModuleItem } from '@/components/settings/module-items-model';

/** The Enabled column's words, in English. */
const enabled = (item: { offered: boolean } | null) => (!item || item.offered ? 'Enabled' : 'Disabled');

const item = (over: Partial<WorkflowSetting>): WorkflowSetting => ({
  type: 'workflow',
  module_id: 'acme.people',
  name: 'sync',
  display_name: 'sync',
  description: '',
  ...over,
});

const ITEMS = [
  item({ name: 'sync', display_name: 'Sync', description: 'Syncs the directory' }),
  item({ type: 'pipeline', name: 'pipeline.import', display_name: 'Import' }),
  item({ module_id: 'acme.market', name: 'prices', display_name: 'Prices' }),
];

describe('orchestration settings', () => {
  it('sorts by module then name', () => {
    expect(sortedWorkflows(ITEMS).map((i) => i.name)).toEqual(['prices', 'pipeline.import', 'sync']);
  });

  it('gives each column the values its filter sees, and the search its texts', () => {
    expect(workflowCellValues(ITEMS[1], 'name', enabled)).toEqual(['Import']);
    expect(workflowCellValues(ITEMS[1], 'type', enabled)).toEqual(['pipeline']);
    expect(workflowCellValues(ITEMS[2], 'module', enabled)).toEqual(['acme.market']);
    expect(workflowSearchTexts(ITEMS[0])).toEqual(['Sync', 'sync', 'acme.people', 'Syncs the directory']);
  });

  it('exports a row with its key, type, module and description', () => {
    expect(WORKFLOW_EXPORT_COLUMNS).toEqual(['name', 'key', 'type', 'module', 'description', 'enabled']);
    expect(workflowExportRow(ITEMS[0], enabled)).toEqual(['Sync', 'sync', 'workflow', 'acme.people', 'Syncs the directory', 'Enabled']);
  });

  it('lists the orchestrations alone, each with its module item; an agent tool alone is left to Workflows', () => {
    const catalog: ModuleItem[] = [
      { kind: 'workflows', module: 'acme.people', name: 'sync', label: 'sync', offered: false, grantable: true },
      // A workflow an agent runs as a tool alone: no orchestration, Settings › Workflows' row.
      { kind: 'pipelines', module: 'acme.people', name: 'pipeline.clean', label: 'Clean', offered: false, grantable: true },
      { kind: 'agents', module: 'acme.people', name: 'Coach', label: 'Coach', offered: true, grantable: true },
    ];
    const rows = workflowRows([ITEMS[0]], catalog);
    expect(rows.map((row) => [workflowKey(row), row.listed, row.item?.label])).toEqual([
      ['workflow/acme.people/sync', true, 'sync'],
    ]);
    expect(workflowCellValues(rows[0], 'enabled', enabled)).toEqual(['Disabled']);
  });

  it('keys an item by its type, module and name', () => {
    expect(workflowKey(ITEMS[1])).toBe('pipeline/acme.people/pipeline.import');
  });

  it('reads through the workspace API, with its words on a refusal', async () => {
    const calls: string[] = [];
    const ok = async (url: string) => {
      calls.push(url);
      return new Response(JSON.stringify({ orchestrations: ITEMS }), { status: 200 });
    };
    expect(await fetchWorkflowSettings('ws 1', ok)).toHaveLength(3);
    expect(calls).toEqual(['/api/workspaces/ws%201/orchestrations/settings']);
    const refused = async () =>
      new Response(JSON.stringify({ detail: 'You do not have permission to do this' }), { status: 403 });
    await expect(fetchWorkflowSettings('ws-1', refused)).rejects.toThrow(
      'You do not have permission to do this'
    );
  });
});
