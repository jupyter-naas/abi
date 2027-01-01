// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import type { Project, Workflow } from './types';
import { parentsOf, projectsByWorkflow, standardOf, usedBy, workflowOrder } from './workflow-list';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const workflow = (id: number, name: string, isDefault = false): Workflow => ({
  id,
  workspace_id: 'ws',
  name,
  default: isDefault,
  definition: { columns: [], edges: [] },
  owner_id: null,
  version: 1,
  allowed: [],
});

const project = (id: number, name: string, workflowId: number | null): Project => ({
  id,
  workspace_id: 'ws',
  name,
  instructions: '',
  setup: '',
  use_workspace: false,
  use_organisation: false,
  workflow_id: workflowId,
  pull_requests: false,
  issues: false,
  default_branch: null,
  version: 1,
  allowed: [],
});

const STANDARD = workflow(1, 'Standard', true);
const FAST = workflow(2, 'Fast');
const ALPHA = workflow(3, 'alpha');

describe('the workflows page', () => {
  it('lists the default first, then by name', () => {
    expect([FAST, ALPHA, STANDARD].sort(workflowOrder).map((w) => w.name)).toEqual(['Standard', 'alpha', 'Fast']);
  });

  it('gives the projects that use each workflow; one with none follows the default', () => {
    const uses = projectsByWorkflow([STANDARD, FAST, ALPHA], [project(1, 'Web', 2), project(2, 'Api', null), project(3, 'App', 1)]);
    expect(uses.get(1)?.map((p) => p.name)).toEqual(['Api', 'App']);
    expect(uses.get(2)?.map((p) => p.name)).toEqual(['Web']);
    expect(uses.get(3)).toEqual([]);
  });

  it('copies Standard, or else the default one', () => {
    expect(standardOf([FAST, STANDARD])).toBe(STANDARD);
    const other = workflow(4, 'Main', true);
    expect(standardOf([FAST, other])).toBe(other);
    expect(standardOf([FAST])).toBeNull();
  });

  it('says which projects use a workflow', () => {
    const named = (...names: string[]) => names.map((name, i) => project(i, name, 1));
    expect(usedBy([])).toEqual(['No project uses it']);
    expect(usedBy(named('Web'))).toEqual(['Web']);
    expect(usedBy(named('Api', 'Web'))).toEqual(['Api and Web']);
    expect(usedBy(named('A', 'B', 'C', 'D', 'E'))).toEqual(['A, B, C and 2 more']);
  });
});

describe('the workflows whose subtasks follow one', () => {
  it('are named with its projects', () => {
    const workflow = (id: number, name: string, subtasks: number | null): Workflow =>
      ({ id, name, default: false, workspace_id: 'ws', owner_id: null, version: 1, allowed: [], definition: { columns: [], edges: [], subtasks } });
    const all = [workflow(1, 'Standard', 3), workflow(2, 'Small change', null), workflow(3, 'Part of a task', null)];
    expect(parentsOf(all, 3).map((w) => w.name)).toEqual(['Standard']);
    expect(parentsOf(all, 1)).toEqual([]);
    expect(usedBy([], parentsOf(all, 3))).toEqual(['Subtasks of Standard']);
    expect(usedBy([{ name: 'Web' } as never], parentsOf(all, 3))).toEqual(['Web', 'Subtasks of Standard']);
  });
});
