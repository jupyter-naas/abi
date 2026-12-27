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

/** "Used by A, B and 3 more", or what an unused workflow says. */
export function usedBy(projects: readonly Project[], shown = 3): string {
  if (!projects.length) return translate(msg('work.workflows.unused'));
  const names = projects.slice(0, shown).map((project) => project.name);
  const more = projects.length - names.length;
  if (more > 0) return translate(msg('work.workflows.usedByMore', { names: names.join(', '), more }));
  if (names.length === 1) return translate(msg('work.workflows.usedBy', { names: names[0] }));
  return translate(msg('work.workflows.usedBy', { names: formatter().list(names) }));
}
