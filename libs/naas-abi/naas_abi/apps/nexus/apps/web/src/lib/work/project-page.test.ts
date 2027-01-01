// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { translate } from '@/i18n/message';
import { registerTestCatalog } from '@/i18n/testing';
import {
  TEXT_LIMITS,
  characters,
  chooseRepository,
  forgeSilent,
  landingBranch,
  projectChanges,
  projectForm,
  readyLines,
  refusedField,
  tooLong,
  type Read,
  type ReadyInput,
  type ReadyLine,
} from './project-page';
import type { RepositoryBranches, RepositoryList } from './types';
import { fakeProject } from './work.testkit';

registerTestCatalog();

const read = <T>(value: T): Read<T> => ({ state: 'read', value });
const LOADING = { state: 'loading' } as const;
const FAILED = { state: 'failed' } as const;
const GONE = { state: 'gone' } as const;

const REPOSITORIES: RepositoryList = {
  available: true,
  items: [
    {
      id: 'acme/web',
      forge: '',
      forge_label: 'git.example.com',
      default_branch: 'main',
      url: 'https://git.example.com/acme/web',
      empty: false,
      in_workspace: true,
    },
  ],
  unanswered: [],
};
const branches = (...names: string[]): RepositoryBranches => ({
  repository: 'acme/web',
  default_branch: 'main',
  items: names.map((name) => ({ name, default: name === 'main' })),
});

const PROJECT = fakeProject(1, { name: 'Web', workflow_id: 3, repository: 'acme/web', default_branch: 'release', pull_requests: true, protected: true });

/** A project that can land, seen by a person who may land. */
const input = (extra: Partial<ReadyInput> = {}): ReadyInput => ({
  project: PROJECT,
  editor: true,
  repositories: read(REPOSITORIES),
  branches: read(branches('main', 'release')),
  allowed: read(['GetTask', 'LandTask']),
  ...extra,
});
const states = (lines: ReadyLine[]) => lines.map((line) => line.state);
const line = (extra: Partial<ReadyInput>, id: ReadyLine['id']) => {
  const found = readyLines(input(extra)).find((l) => l.id === id)!;
  return { state: found.state, text: translate(found.text), said: found.said };
};

describe('projectChanges', () => {
  it('sends only the fields that differ', () => {
    expect(projectChanges(PROJECT, {})).toEqual({});
    expect(projectChanges(PROJECT, { name: 'Web', pullRequests: true, repository: 'acme/web', branch: 'release' })).toEqual({});
    expect(projectChanges(PROJECT, { name: '  Site ' })).toEqual({ name: 'Site' });
    expect(projectChanges(PROJECT, { workflowId: 4, pullRequests: false })).toEqual({ workflow_id: 4, pull_requests: false });
  });

  it("clears the branch and the repository with ''", () => {
    expect(projectChanges(PROJECT, { branch: '' })).toEqual({ default_branch: '' });
    expect(projectChanges(PROJECT, chooseRepository(PROJECT, {}, ''))).toEqual({ repository: '', default_branch: '' });
  });

  it('does not send a repository that differs only in case', () => {
    expect(projectChanges(PROJECT, { repository: 'Acme/Web' })).toEqual({});
  });

  it("reads a branch stored with its remote as the forge's name, and does not send it", () => {
    const project = fakeProject(1, { repository: 'acme/web', default_branch: 'origin/release' });
    expect(projectForm(project, {}).branch).toBe('release');
    expect(projectChanges(project, {})).toEqual({});
  });
});

describe('the texts of the agents', () => {
  const project = fakeProject(1, { instructions: 'Run the tests.\n', setup: 'uv sync\nmake install' });

  it('sends the instructions as written, and the setup without the blanks around it', () => {
    expect(projectChanges(project, { instructions: 'Run the tests.' })).toEqual({ instructions: 'Run the tests.' });
    expect(projectChanges(project, { setup: '\nuv sync\nmake install  ' })).toEqual({});
    expect(projectChanges(project, { setup: ' uv sync\nmake all\n' })).toEqual({ setup: 'uv sync\nmake all' });
    expect(projectChanges(project, { instructions: '', setup: '  ' })).toEqual({ instructions: '', setup: '' });
  });

  it('does not take the ends of line of a text area for a change', () => {
    const stored = fakeProject(1, { instructions: 'One\r\nTwo', setup: 'a\r\nb' });
    expect(projectForm(stored, {})).toMatchObject({ instructions: 'One\nTwo', setup: 'a\nb' });
    expect(projectChanges(stored, { instructions: 'One\nTwo', setup: 'a\nb' })).toEqual({});
  });

  it('counts an emoji as one character, as the server does', () => {
    expect(characters('a🙂é')).toBe(3);
    expect(characters('')).toBe(0);
  });

  it('is too long only past the limit, for what is sent', () => {
    for (const text of ['instructions', 'setup'] as const) {
      const full = '🙂'.repeat(TEXT_LIMITS[text]);
      expect(tooLong(projectChanges(project, { [text]: full }))).toEqual([]);
      expect(tooLong(projectChanges(project, { [text]: `${full}x` }))).toEqual([text]);
    }
    // The blanks around a command are not sent.
    expect(tooLong(projectChanges(project, { setup: `${'x'.repeat(TEXT_LIMITS.setup)}\n\n` }))).toEqual([]);
    expect(tooLong({})).toEqual([]);
  });
});

describe('chooseRepository', () => {
  it('starts another repository on its default branch, and gives the stored one its branch back', () => {
    const other = chooseRepository(PROJECT, { name: 'Site' }, 'acme/api');
    expect(projectForm(PROJECT, other)).toMatchObject({ name: 'Site', repository: 'acme/api', branch: '' });
    expect(projectForm(PROJECT, chooseRepository(PROJECT, other, 'acme/web'))).toMatchObject({ branch: 'release' });
  });
});

describe('refusedField', () => {
  it('is the field the server names, else the only one sent, else the page', () => {
    expect(refusedField('name', { repository: 'acme/api' })).toBe('name');
    expect(refusedField('something', { default_branch: 'x' })).toBe('default_branch');
    expect(refusedField(null, { name: 'taken' })).toBe('name');
    expect(refusedField(null, { name: 'taken', repository: 'acme/api' })).toBeNull();
    expect(refusedField(null, { repository: 'acme/api', default_branch: 'x' })).toBeNull();
    expect(refusedField(null, { setup: 'x' })).toBe('setup');
    expect(refusedField('instructions', { instructions: 'x', setup: 'x' })).toBe('instructions');
    expect(refusedField(null, { instructions: 'x', setup: 'x' })).toBeNull();
    // The branch cleared with another repository is part of that choice.
    expect(refusedField(null, { repository: 'acme/api', default_branch: '' })).toBe('repository');
  });
});

describe('forgeSilent', () => {
  it("is only the repository's own forge", () => {
    const list = { available: true, items: [], unanswered: [{ forge: 'github', label: 'github' }] };
    expect(forgeSilent(list, 'GitHub:acme/app')).toBe(true);
    expect(forgeSilent(list, 'acme/web')).toBe(false);
    expect(forgeSilent({ ...list, unanswered: [{ forge: '', label: '' }] }, 'acme/web')).toBe(true);
  });
});

describe('landingBranch', () => {
  it("is the project's, else the repository's default, else not known", () => {
    expect(landingBranch(PROJECT, LOADING)).toBe('release');
    const none = fakeProject(1, { repository: 'acme/web' });
    expect(landingBranch(none, read(branches('main')))).toBe('main');
    expect(landingBranch(none, FAILED)).toBeNull();
  });
});

describe('readyLines', () => {
  it('has all five met for a project that can land, with a link to the repository', () => {
    const lines = readyLines(input());
    expect(lines.map((l) => l.id)).toEqual(['forge', 'repository', 'branch', 'right', 'protection']);
    expect(states(lines)).toEqual(['met', 'met', 'met', 'met', 'met']);
    expect(lines[1].href).toBe('https://git.example.com/acme/web');
    expect(translate(lines[4].text)).toBe('Only the platform writes to release');
  });

  it('no forge: says who sets one up, and the rest waits', () => {
    const lines = readyLines(input({ repositories: read({ available: false, items: [], unanswered: [] }), branches: GONE }));
    expect(states(lines)).toEqual(['missing', 'waits', 'waits', 'waits', 'waits']);
    expect(translate(lines[0].text)).toMatch(/no source control. A platform administrator sets up a forge/);
  });

  it('no repository: asks an editor to choose, and names who chooses to the others', () => {
    const project = fakeProject(1);
    const lines = readyLines(input({ project, branches: LOADING }));
    expect(states(lines)).toEqual(['met', 'missing', 'waits', 'waits', 'waits']);
    expect(line({ project }, 'repository').text).toBe('Choose a repository.');
    expect(line({ project, editor: false }, 'repository').text).toMatch(/An admin of this workspace chooses one/);
  });

  it('a repository the person does not read, or that is gone', () => {
    const lines = readyLines(input({ branches: GONE }));
    expect(states(lines)).toEqual(['met', 'missing', 'waits', 'met', 'waits']);
    expect(translate(lines[1].text)).toMatch(/can’t read acme\/web, or it is gone/);
  });

  it('a branch that is not there, and a repository with none', () => {
    expect(line({ branches: read(branches('main')) }, 'branch')).toMatchObject({
      state: 'missing',
      text: 'The branch release is not in acme/web, or you may not see it. Choose another branch, or make this one.',
    });
    const empty = read({ ...REPOSITORIES, items: [{ ...REPOSITORIES.items[0], empty: true }] });
    expect(line({ repositories: empty, branches: read(branches()) }, 'branch')).toMatchObject({
      state: 'missing',
      text: expect.stringMatching(/acme\/web has no branch yet/),
    });
    expect(line({ branches: read(branches('main')) }, 'protection').state).toBe('waits');
  });

  it('branches the person may not list: not known, never an empty repository', () => {
    const hidden = { branches: read(branches()) };
    expect(line(hidden, 'branch')).toMatchObject({ state: 'unknown', text: expect.stringMatching(/may not list the branches of acme\/web/) });
    // The list of repositories failed: it can't say that this one is empty.
    expect(line({ ...hidden, repositories: FAILED }, 'branch').state).toBe('unknown');
    expect(line({ ...hidden, repositories: LOADING }, 'branch').state).toBe('loading');
  });

  it('a protection the forge has not answered for yet is not met', () => {
    for (const known of [false, undefined]) {
      expect(line({ project: { ...PROJECT, protected: known } }, 'protection')).toMatchObject({
        state: 'waits',
        text: 'Work protects release on the forge now. This can take some seconds.',
      });
    }
  });

  it('no right to land', () => {
    expect(line({ allowed: read(['GetTask', 'MoveTask']) }, 'right')).toMatchObject({
      state: 'missing',
      text: 'You may not merge into acme/web, so you can’t move its tasks to Done. Ask an administrator of the repository.',
    });
  });

  it("no protection: the server's words", () => {
    const project = { ...PROJECT, unprotected: 'release in acme/web is not protected.' };
    expect(line({ project }, 'protection')).toEqual({
      state: 'missing',
      said: 'release in acme/web is not protected.',
      text: 'Work tries again.',
    });
  });

  it('a read that failed decides nothing: its lines say so, and none is missing', () => {
    const all = readyLines(input({ repositories: FAILED, branches: FAILED, allowed: FAILED }));
    expect(states(all)).toEqual(['unknown', 'unknown', 'unknown', 'unknown', 'unknown']);
    expect(all.map((l) => translate(l.text))).toEqual([
      'Can’t check the forge now.',
      'Can’t check the repository now.',
      'Can’t check the branch now.',
      'Can’t check your right to land now.',
      'Can’t check the protection of the branch now.',
    ]);
    expect(states(readyLines(input({ branches: FAILED })))).toEqual(['met', 'met', 'unknown', 'met', 'unknown']);
    expect(states(readyLines(input({ repositories: FAILED })))).toEqual(['unknown', 'met', 'met', 'met', 'met']);
    expect(states(readyLines(input({ allowed: GONE })))[3]).toBe('unknown');
    // A forge that did not answer leaves its repositories out of the list: that is not "gone".
    const silent = read({ available: true, items: [], unanswered: [{ forge: '', label: 'git.example.com' }] });
    expect(states(readyLines(input({ repositories: silent, branches: FAILED })))).toEqual(['met', 'unknown', 'unknown', 'met', 'unknown']);
  });

  it('says that it checks while it reads, and does not guess a default branch', () => {
    expect(states(readyLines(input({ repositories: LOADING, branches: LOADING, allowed: LOADING })))).toEqual(Array(5).fill('loading'));
    const project = { ...PROJECT, default_branch: null };
    const unnamed = read({ ...branches('main'), default_branch: null });
    expect(line({ project, branches: unnamed }, 'branch').state).toBe('unknown');
  });
});
