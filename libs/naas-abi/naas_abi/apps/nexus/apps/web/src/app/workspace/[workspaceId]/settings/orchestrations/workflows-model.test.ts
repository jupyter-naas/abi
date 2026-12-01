import { describe, expect, it } from 'vitest';
import type { ModuleItem } from '@/components/settings/module-items-model';
import { offeredModules, rowsOfModules, workflowKind, workflowRows } from './workflows-model';

const item = (kind: ModuleItem['kind'], name: string): ModuleItem =>
  ({ kind, module: 'acme.jobs', name, label: name }) as unknown as ModuleItem;

describe('Workspace settings › Workflows rows', () => {
  it('maps each type to its offer kind, jobs included', () => {
    expect([workflowKind('workflow'), workflowKind('pipeline'), workflowKind('job')]).toEqual([
      'workflows',
      'pipelines',
      'jobs',
    ]);
  });

  it("lists a module's jobs beside its workflows, and leaves its agents out", () => {
    const rows = workflowRows(
      [{ type: 'job', module_id: 'acme.jobs', name: 'nightly', display_name: 'nightly', description: '' }],
      [item('jobs', 'nightly'), item('jobs', 'sync'), item('agents', 'Bot')],
    );
    expect(rows.map((r) => [r.type, r.name, Boolean(r.item), r.listed])).toEqual([
      ['job', 'nightly', true, true],
      ['job', 'sync', true, false],
    ]);
  });
});

describe('the modules the workspace offers', () => {
  const row = (module_id: string) => ({ type: 'job' as const, module_id, name: 'x', display_name: 'x', description: '' });

  it('are those it offers anything of, whole or item by item, of any kind', () => {
    const modules = offeredModules({
      agents: [{ module: 'acme.sales', name: '*' }],
      apps: [],
      workflows: [{ module: 'acme.flows', name: 'ingest' }],
      pipelines: [],
      jobs: [],
    });
    expect([...(modules ?? [])].sort()).toEqual(['acme.flows', 'acme.sales']);
    expect(rowsOfModules([row('acme.sales'), row('acme.other'), row('acme.flows')], modules).map((r) => r.module_id)).toEqual([
      'acme.sales',
      'acme.flows',
    ]);
  });

  it('filter nothing until the offer is read', () => {
    expect(offeredModules(null)).toBeNull();
    expect(rowsOfModules([row('a')], null)).toHaveLength(1);
  });
});
