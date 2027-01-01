/**
 * A project's page (`/work/projects/<n>`), without React: what its form changes, and what
 * "Ready to land" says.
 *
 * The form keeps only what the person edited over the stored project, so a change someone else
 * made meanwhile shows in the fields they did not touch, and a save sends only what changed.
 *
 * "Ready to land" is five lines, each from what the server said last: the project, the
 * repositories, the repository's branches and the board's `allowed`. A read that failed decides
 * nothing: its line is `unknown` ("Can't check now"), never missing.
 */
import { msg, type Message } from '@/i18n/message';
import type { Project, ProjectChanges, RepositoryBranches, RepositoryList, RepositoryOption } from './types';

// -- the form ------------------------------------------------------------------------

export interface ProjectForm {
  name: string;
  workflowId: number | null;
  /** Empty: none. */
  repository: string;
  /** Empty: the repository's default branch. */
  branch: string;
  pullRequests: boolean;
  /** Markdown, as written: spaces and blank lines around it stay. */
  instructions: string;
  /** One command or more, each on its line. */
  setup: string;
}

export type ProjectEdits = Partial<ProjectForm>;

/** A stored branch as the forge names it: a project may keep a remote's name of it. */
function plainBranch(name: string | null): string {
  return (name ?? '').replace(/^origin\//, '');
}

/** The repository as the forges compare ids: `Acme/App` is `acme/app`. */
export function sameRepository(a: string, b: string): boolean {
  return a.toLowerCase() === b.toLowerCase();
}

/** `acme/app` of `github:acme/app`: the forge's name apart. */
export function repositoryPath(repository: string): string {
  return repository.slice(repository.indexOf(':') + 1);
}

/** A text as a text area holds it: one sign for each end of line. */
function lines(text: string): string {
  return text.replace(/\r\n?/g, '\n');
}

export function storedForm(project: Project): ProjectForm {
  return {
    name: project.name,
    workflowId: project.workflow_id,
    repository: project.repository ?? '',
    branch: plainBranch(project.default_branch),
    pullRequests: project.pull_requests,
    instructions: lines(project.instructions),
    setup: lines(project.setup),
  };
}

export function projectForm(project: Project, edits: ProjectEdits): ProjectForm {
  return { ...storedForm(project), ...edits };
}

/**
 * The edits with `repository` chosen: a branch belongs to its repository, so another one starts on
 * its own default branch, and the stored one gets the stored branch back.
 */
export function chooseRepository(project: Project, edits: ProjectEdits, repository: string): ProjectEdits {
  const { branch: _branch, ...rest } = edits;
  return sameRepository(repository, storedForm(project).repository) ? { ...rest, repository } : { ...rest, repository, branch: '' };
}

/** The fields to send: only those that differ from the stored project. */
export function projectChanges(project: Project, edits: ProjectEdits): ProjectChanges {
  const stored = storedForm(project);
  const form = projectForm(project, edits);
  const changes: ProjectChanges = {};
  if (form.name.trim() !== stored.name) changes.name = form.name.trim();
  if (form.workflowId !== null && form.workflowId !== stored.workflowId) changes.workflow_id = form.workflowId;
  if (!sameRepository(form.repository, stored.repository)) changes.repository = form.repository;
  if (form.branch.trim() !== stored.branch) changes.default_branch = form.branch.trim();
  if (form.pullRequests !== stored.pullRequests) changes.pull_requests = form.pullRequests;
  if (form.instructions !== stored.instructions) changes.instructions = form.instructions;
  if (form.setup.trim() !== stored.setup.trim()) changes.setup = form.setup.trim();
  return changes;
}

/** The most characters of each text, as the service has them (`projects/domain/catalog.py`). */
export const TEXT_LIMITS = { instructions: 20_000, setup: 4_000 } as const;
export type ProjectText = keyof typeof TEXT_LIMITS;

/** The characters of a text as the service counts them: an emoji of two UTF-16 units is one. */
export function characters(text: string): number {
  let count = 0;
  for (const _ of text) count += 1;
  return count;
}

/** The texts to send that are past their limit: the service refuses them. */
export function tooLong(changes: ProjectChanges): ProjectText[] {
  return (Object.keys(TEXT_LIMITS) as ProjectText[]).filter((text) => characters(changes[text] ?? '') > TEXT_LIMITS[text]);
}

export type ProjectField = 'name' | 'workflow_id' | 'repository' | 'default_branch' | 'pull_requests' | ProjectText;
const FIELDS: readonly ProjectField[] = [
  'name',
  'workflow_id',
  'repository',
  'default_branch',
  'pull_requests',
  'instructions',
  'setup',
];

/**
 * Where the words of a refused save (a 422) go: the field it names; else the only field that was
 * sent; null for the page itself, when they can be about more than one. A branch cleared with
 * another repository is part of that choice, and no server refuses it.
 */
export function refusedField(named: string | null, sent: ProjectChanges): ProjectField | null {
  const field = FIELDS.find((f) => f === named);
  if (field) return field;
  const refusable = FIELDS.filter((f) => sent[f] !== undefined && !(f === 'default_branch' && sent[f] === ''));
  return refusable.length === 1 ? refusable[0] : null;
}

// -- the reads -----------------------------------------------------------------------

/** What a read gave last. `gone`: the server answered that the person can't see it. */
export type Read<T> = { state: 'loading' } | { state: 'failed' } | { state: 'gone' } | { state: 'read'; value: T };

/** The repository in the list the person may choose from. */
export function repositoryOf(repositories: Read<RepositoryList>, id: string): RepositoryOption | null {
  if (repositories.state !== 'read') return null;
  return repositories.value.items.find((item) => sameRepository(item.id, id)) ?? null;
}

/** The forge that holds the repository did not answer: its absence from the list says nothing. */
export function forgeSilent(list: RepositoryList, id: string): boolean {
  const forge = id.includes(':') ? id.slice(0, id.indexOf(':')).toLowerCase() : '';
  return list.unanswered.some((silent) => silent.forge === forge);
}

// -- ready to land ---------------------------------------------------------------------

export type ReadyId = 'forge' | 'repository' | 'branch' | 'right' | 'protection';
/**
 * `met`; `missing`; `unknown`: it can't be checked now; `loading`; `waits`: it has no answer
 * before a line above it is met.
 */
export type ReadyState = 'met' | 'missing' | 'unknown' | 'loading' | 'waits';

export interface ReadyLine {
  id: ReadyId;
  state: ReadyState;
  text: Message;
  /** The server's own words, before `text`. */
  said?: string;
  /** The repository's page on its forge. */
  href?: string | null;
}

export interface ReadyInput {
  project: Project;
  /** The person may change the project. */
  editor: boolean;
  repositories: Read<RepositoryList>;
  /** Of the project's stored repository. */
  branches: Read<RepositoryBranches>;
  /** The board's `allowed` for the project: the person's actions on its tasks. */
  allowed: Read<readonly string[]>;
}

/** Each line names what can't be checked: more than one can fail at a time. */
const cantCheck = (what: ReadyId) => msg('work.projects.ready.cantCheck', { what });
const CHECKING = msg('work.projects.ready.checking');

/** A read that gave no answer, as a line; null when it gave one. */
function noAnswer(id: ReadyId, read: Read<unknown>): ReadyLine | null {
  if (read.state === 'loading') return { id, state: 'loading', text: CHECKING };
  if (read.state === 'failed') return { id, state: 'unknown', text: cantCheck(id) };
  return null;
}

function forgeLine({ repositories }: ReadyInput): ReadyLine {
  const id = 'forge';
  if (repositories.state !== 'read') return noAnswer(id, repositories) ?? { id, state: 'unknown', text: cantCheck(id) };
  return repositories.value.available
    ? { id, state: 'met', text: msg('work.projects.ready.forge') }
    : { id, state: 'missing', text: msg('work.projects.ready.noForge') };
}

function repositoryLine({ project, editor, repositories, branches }: ReadyInput): ReadyLine {
  const id = 'repository';
  const repository = project.repository;
  if (!repository) {
    return { id, state: 'missing', text: editor ? msg('work.projects.ready.chooseRepository') : msg('work.projects.ready.askRepository') };
  }
  const listed = repositoryOf(repositories, repository);
  if (branches.state === 'gone') return { id, state: 'missing', text: msg('work.projects.ready.goneRepository', { repository }) };
  // Its branches, or its place in the list, say that the person reads it.
  if (branches.state === 'read' || listed) {
    return { id, state: 'met', text: msg('work.projects.ready.repository', { repository }), href: listed?.url ?? null };
  }
  return noAnswer(id, branches) ?? { id, state: 'unknown', text: cantCheck(id) };
}

/** The branch the project's tasks land on; null when the forge's default is not known. */
export function landingBranch(project: Project, branches: Read<RepositoryBranches>): string | null {
  return plainBranch(project.default_branch) || (branches.state === 'read' ? branches.value.default_branch : null);
}

function branchLine({ project, repositories, branches }: ReadyInput): ReadyLine {
  const id = 'branch';
  const repository = project.repository ?? '';
  if (branches.state !== 'read') return noAnswer(id, branches) ?? { id, state: 'waits', text: msg('work.projects.ready.branchWaits') };
  const names = branches.value.items.map((branch) => branch.name);
  if (names.length === 0) {
    // The list leaves out what the person may not list: only the repository says that it has none.
    const listed = repositoryOf(repositories, repository);
    if (listed?.empty) return { id, state: 'missing', text: msg('work.projects.ready.noBranch', { repository }) };
    if (!listed && repositories.state !== 'read') return noAnswer(id, repositories) ?? { id, state: 'unknown', text: cantCheck(id) };
    return { id, state: 'unknown', text: msg('work.projects.ready.hiddenBranches', { repository }) };
  }
  const branch = landingBranch(project, branches);
  if (branch === null) return { id, state: 'unknown', text: cantCheck(id) };
  return names.includes(branch)
    ? { id, state: 'met', text: msg('work.projects.ready.branch', { branch }) }
    : { id, state: 'missing', text: msg('work.projects.ready.goneBranch', { branch, repository }) };
}

function rightLine({ project, allowed }: ReadyInput): ReadyLine {
  const id = 'right';
  const repository = project.repository ?? '';
  if (allowed.state !== 'read') return noAnswer(id, allowed) ?? { id, state: 'unknown', text: cantCheck(id) };
  return allowed.value.includes('LandTask')
    ? { id, state: 'met', text: msg('work.projects.ready.right', { repository }) }
    : { id, state: 'missing', text: msg('work.projects.ready.noRight', { repository }) };
}

function protectionLine(input: ReadyInput, branch: ReadyLine): ReadyLine {
  const id = 'protection';
  const { project, branches } = input;
  if (project.unprotected) return { id, state: 'missing', said: project.unprotected, text: msg('work.projects.ready.triesAgain') };
  if (branch.state === 'missing' || branch.state === 'waits') {
    return { id, state: 'waits', text: msg('work.projects.ready.protectionWaits') };
  }
  if (branches.state !== 'read') return noAnswer(id, branches) ?? { id, state: 'unknown', text: cantCheck(id) };
  const name = landingBranch(project, branches);
  if (name === null) return { id, state: 'unknown', text: cantCheck(id) };
  // Neither word: the forge has not answered yet. That is not a protected branch.
  return project.protected
    ? { id, state: 'met', text: msg('work.projects.ready.protection', { branch: name }) }
    : { id, state: 'waits', text: msg('work.projects.ready.protecting', { branch: name }) };
}

/**
 * When to read the project again while its protection is not known to be there, after a save or an
 * open: the forge answers in the background, and no change says so to the page. Then it stops.
 */
export const PROTECTION_READS_MS: readonly number[] = [1_000, 3_000, 7_000, 15_000, 30_000, 60_000];

export function awaitsProtection(project: Project | null): boolean {
  return Boolean(project?.repository && !project.protected);
}

/** The five lines of "Ready to land", in order. */
export function readyLines(input: ReadyInput): ReadyLine[] {
  const forge = forgeLine(input);
  if (forge.state === 'missing') {
    const waits = (id: ReadyId, text: Message): ReadyLine => ({ id, state: 'waits', text });
    return [
      forge,
      waits('repository', msg('work.projects.ready.repositoryWaits')),
      waits('branch', msg('work.projects.ready.branchWaits')),
      waits('right', msg('work.projects.ready.rightWaits')),
      waits('protection', msg('work.projects.ready.protectionWaits')),
    ];
  }
  const repository = repositoryLine(input);
  if (!input.project.repository) {
    return [
      forge,
      repository,
      { id: 'branch', state: 'waits', text: msg('work.projects.ready.branchWaits') },
      { id: 'right', state: 'waits', text: msg('work.projects.ready.rightWaits') },
      { id: 'protection', state: 'waits', text: msg('work.projects.ready.protectionWaits') },
    ];
  }
  const branch = branchLine(input);
  return [forge, repository, branch, rightLine(input), protectionLine(input, branch)];
}
