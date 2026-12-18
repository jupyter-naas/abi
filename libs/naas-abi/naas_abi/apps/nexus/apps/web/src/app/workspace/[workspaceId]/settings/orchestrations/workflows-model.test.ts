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

  it("lists the module's jobs the catalogs declare, and leaves its agents and other items out", () => {
    const rows = workflowRows(
      [{ type: 'job', module_id: 'acme.jobs', name: 'nightly', display_name: 'nightly', description: '' }],
      [item('jobs', 'nightly'), item('jobs', 'sync'), item('agents', 'Bot')],
    );
    expect(rows.map((r) => [r.type, r.name, Boolean(r.item), r.listed])).toEqual([['job', 'nightly', true, true]]);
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

describe('the orchestrations a workspace shows (#1690)', () => {
  it('are those its organization offers, and those it offers already', async () => {
    const { rowsWithinCeiling } = await import('./workflows-model');
    const rows = [
      { type: 'job' as const, module_id: 'bob', name: 'nightly' },
      { type: 'job' as const, module_id: 'bob', name: 'weekly' },
      { type: 'workflow' as const, module_id: 'acme', name: 'ingest' },
    ];
    const none = { agents: [], apps: [], workflows: [], pipelines: [], jobs: [] };
    const ceiling = { ...none, jobs: [{ module: 'bob', name: 'nightly' }] };
    const offered = { ...none, workflows: [{ module: 'acme', name: 'ingest' }] };
    expect(rowsWithinCeiling(rows, ceiling, offered).map((r) => r.name)).toEqual(['nightly', 'ingest']);
    expect(rowsWithinCeiling(rows, null, offered)).toHaveLength(3);
  });
});
