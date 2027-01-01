/**
 * The workflows page's model: the order of the list, the projects that use each workflow, and
 * the workflow that "New" copies.
 */
import { formatter } from '@/i18n/format';
import { msg, translate } from '@/i18n/message';
import type { Project, Workflow } from './types';

/** The name of the workflow that a workspace gets first: "New" offers a copy of it. */
export const STANDARD = 'Standard';

/** The default first, then by name. */
export function workflowOrder(a: Workflow, b: Workflow): number {
  return Number(b.default) - Number(a.default) || a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
}

/**
 * The projects that use each workflow, by workflow id, in name order. A project with no
 * workflow of its own follows the default one.
 */
export function projectsByWorkflow(workflows: readonly Workflow[], projects: readonly Project[]): Map<number, Project[]> {
  const fallback = workflows.find((workflow) => workflow.default)?.id ?? null;
  const uses = new Map<number, Project[]>(workflows.map((workflow) => [workflow.id, []]));
  for (const project of projects) {
    const id = project.workflow_id ?? fallback;
    if (id !== null) uses.get(id)?.push(project);
  }
  for (const list of uses.values()) list.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
  return uses;
}

/** The workflow that "New" copies: Standard, or else the default one. */
export function standardOf(workflows: readonly Workflow[]): Workflow | null {
  return (
    workflows.find((workflow) => workflow.name === STANDARD) ?? workflows.find((workflow) => workflow.default) ?? null
  );
}

/** The names, the first ones when they are many: "A, B, C and 2 more". */
function namesOf(items: readonly { name: string }[], shown = 3): string {
  const names = items.slice(0, shown).map((item) => item.name);
  const more = items.length - names.length;
  return more > 0 ? translate(msg('work.workflows.usedByMore', { names: names.join(', '), more })) : formatter().list(names);
}

/**
 * What uses a workflow, one line each: its projects ("Data exports and Storefront"), then the
 * workflows whose subtasks follow it ("Subtasks of Standard"). Says so when nothing does.
 */
export function usedBy(projects: readonly Project[], parents: readonly Workflow[] = []): string[] {
  const lines = [
    ...(projects.length ? [namesOf(projects)] : []),
    ...(parents.length ? [translate(msg('work.workflows.subtasksOf', { names: namesOf(parents) }))] : []),
  ];
  return lines.length ? lines : [translate(msg('work.workflows.unused'))];
}

/** The workflows whose subtasks follow the workflow `id`, in the order of the list. */
export function parentsOf(workflows: readonly Workflow[], id: number): Workflow[] {
  return workflows.filter((workflow) => workflow.definition.subtasks === id);
}
