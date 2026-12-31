/**
 * The branch an agent works on, from the branch a person starts at.
 *
 * The agent pushes to the branch of its session. A pull request needs a branch of its own:
 * from the default branch, or a protected one, the start proposes a new branch cut from it.
 */
import type { BranchItem } from './types';

export type BranchMode = 'same' | 'new';

const two = (n: number) => String(n).padStart(2, '0');

/** `agent/20261231-1405`: a name nobody has to think of, that says when the work began. */
export function newBranchName(now: Date = new Date()): string {
  const day = `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}`;
  return `agent/${day}-${two(now.getHours())}${two(now.getMinutes())}${two(now.getSeconds())}`;
}

/** What the form picks first: the branch itself, or a new one from the default or a protected branch. */
export function defaultBranchMode(branch: string, defaultBranch: string | undefined, branches: readonly BranchItem[]): BranchMode {
  if (branch === defaultBranch) return 'new';
  return branches.find((b) => b.name === branch)?.protected ? 'new' : 'same';
}

/** The `branch` and `cut_from` a start sends. */
export function branchToSend(mode: BranchMode, from: string, name: string): { branch?: string; cut_from?: string[] } {
  if (!from) return {};
  return mode === 'new' ? { branch: name.trim(), cut_from: [from] } : { branch: from };
}
