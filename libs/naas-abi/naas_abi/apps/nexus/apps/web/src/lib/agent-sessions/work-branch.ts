/**
 * The branch an agent works on, from the branch a person starts at.
 *
 * The agent pushes to the branch of its session. A pull request needs a branch of its own:
 * from the default branch, or a protected one, the start proposes a new branch cut from it.
 */
import type { TurnView } from './reducer';
import type { BranchItem } from './types';

export type BranchMode = 'same' | 'new';

const two = (n: number) => String(n).padStart(2, '0');

/** `agent/20261231-140502`: a name nobody has to think of, that says when the work began. */
export function newBranchName(now: Date = new Date()): string {
  const day = `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}`;
  return `agent/${day}-${two(now.getHours())}${two(now.getMinutes())}${two(now.getSeconds())}`;
}

/** The branch the form shows until the person picks one: the one asked for, else the default one,
 *  else the first. Empty while it is not known (`reposRead`: the default branch would be). */
export function proposedBranch(
  asked: string | undefined,
  defaultBranch: string | undefined,
  reposRead: boolean,
  branches: readonly BranchItem[] | null,
): string {
  if (branches === null) return '';
  // None could be read: the start checks the name.
  if (branches.length === 0) return asked || defaultBranch || '';
  const has = (name: string | undefined) => branches.some((b) => b.name === name);
  if (asked && has(asked)) return asked;
  if (!reposRead) return '';
  return defaultBranch && has(defaultBranch) ? defaultBranch : branches[0].name;
}

/** What the form picks first: the branch itself, or a new one from the default or a protected
 *  branch. A new one too when the default branch is not known: this may be it. */
export function defaultBranchMode(branch: string, defaultBranch: string | undefined, branches: readonly BranchItem[]): BranchMode {
  if (defaultBranch === undefined || branch === defaultBranch) return 'new';
  return branches.find((b) => b.name === branch)?.protected ? 'new' : 'same';
}

/** The `branch` and `cut_from` a start sends. */
export function branchToSend(mode: BranchMode, from: string, name: string): { branch?: string; cut_from?: string[] } {
  if (!from) return {};
  return mode === 'new' ? { branch: name.trim(), cut_from: [from] } : { branch: from };
}

const TITLE_LENGTH = 72;

/** The title a new pull request starts with: the session's own, else the first line that the
 *  person wrote to the agent, else the branch. Never the profile's name: it says nothing. */
export function pullTitle(sessionTitle: string | null, turns: readonly TurnView[], branch: string): string {
  const own = sessionTitle?.trim();
  if (own) return own;
  for (const item of turns.flatMap((turn) => turn.items)) {
    if (item.type !== 'user') continue;
    const line = item.text.split('\n').map((l) => l.trim()).find(Boolean);
    if (line) return line.length > TITLE_LENGTH ? `${line.slice(0, TITLE_LENGTH - 1).trimEnd()}…` : line;
  }
  return branch;
}
