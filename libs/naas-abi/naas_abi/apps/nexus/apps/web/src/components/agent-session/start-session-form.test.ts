// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentProfile, AgentSession } from '@/lib/agent-sessions/types';
import type { Machine } from '@/lib/machines';
import type { LoginList } from '@/lib/agent-logins';
import { StartSessionForm } from './start-session-form';

const PROFILE: AgentProfile = {
  id: 'fake',
  name: 'Fake agent',
  description: null,
  program: 'fake',
  model: 'fake-model',
  builtin: true,
  workspace_id: null,
  usable: true,
  model_offered: true,
};

const loginState = vi.hoisted(() => ({ offered: false, list: null as unknown }));
vi.mock('@/hooks/use-logins-offered', () => ({ useLoginsOffered: () => loginState.offered }));
vi.mock('@/lib/agent-logins', async (original) => ({
  ...(await original<typeof import('@/lib/agent-logins')>()),
  listLogins: async () => loginState.list as LoginList,
}));

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  loginState.offered = false;
  loginState.list = null;
});

async function startWith(error: unknown) {
  const api = {
    profiles: vi.fn(async () => ({ items: [PROFILE] })),
    repos: vi.fn(async () => []),
    branches: vi.fn(async () => []),
    machines: vi.fn(async () => []),
    directMode: vi.fn(async () => ({ organisation_allows: false })),
    start: vi.fn(async () => {
      throw error;
    }),
  } as unknown as AgentSessionsApi;
  mounted = await mount(StartSessionForm, { workspaceId: 'w1', api, onStarted: vi.fn() });
  await mounted.flush();
  const button = mounted.host.querySelector<HTMLButtonElement>('[data-testid="agent-session-start"]')!;
  expect(button.disabled).toBe(false);
  await mounted.click(button);
  await mounted.flush();
  return { host: mounted.host, button };
}

describe('StartSessionForm', () => {
  it('shows a 422 of a field it shows under that field', async () => {
    const { host, button } = await startWith(
      errorFromBody(422, { detail: [{ loc: ['body', 'prompt', 'str'], msg: 'Input should be a valid string' }] }),
    );
    expect(host.textContent).toContain('Input should be a valid string');
    expect(host.textContent).not.toContain('prompt: Input');
    expect(button.disabled).toBe(false);
  });

  it('shows a 422 of a field it does not show above the form', async () => {
    const { host, button } = await startWith(errorFromBody(422, { detail: [{ loc: ['body', 'workspace_id'], msg: 'Field required' }] }));
    expect(host.textContent).toContain('workspace_id: Field required');
    expect(button.disabled).toBe(false);
  });
});

function machine(over: Partial<Machine>): Machine {
  return {
    id: 'm-1',
    owner: 'u1',
    name: 'laptop',
    account_id: 'sa-1',
    account_name: 'machine/laptop-abc123',
    subject_prefix: 'abi.node.t1',
    os: 'linux',
    arch: 'x86_64',
    node_version: '1',
    direct_allowed: false,
    state: 'active',
    online: true,
    created_at: '2026-12-01T00:00:00Z',
    last_seen_at: null,
    removed_at: null,
    ...over,
  };
}

const REPO = { repo_id: 'org/proj', name: 'proj', default_branch: 'main', empty: false };

async function formWith(machines: Machine[], organisationAllows: boolean) {
  const start = vi.fn(async () => ({ id: 's1' }) as AgentSession);
  const api = {
    profiles: vi.fn(async () => ({ items: [PROFILE] })),
    repos: vi.fn(async () => [REPO]),
    branches: vi.fn(async () => [{ name: 'main', protected: false }]),
    machines: vi.fn(async () => machines),
    directMode: vi.fn(async () => ({ organisation_allows: organisationAllows })),
    start,
  } as unknown as AgentSessionsApi;
  mounted = await mount(StartSessionForm, { workspaceId: 'w1', api, onStarted: vi.fn() });
  await mounted.flush();
  const host = mounted.host;
  const runOn = () => host.querySelector<HTMLElement>('[data-testid="agent-session-run-on"]');
  const runIn = async (id: string) => {
    await mounted!.click(runOn()!.querySelector(`input[value="${id}"]`));
    await mounted!.flush();
  };
  const directBox = () => host.querySelector<HTMLInputElement>('[data-testid="agent-session-direct"]');
  const submit = async () => {
    await mounted!.click(host.querySelector('[data-testid="agent-session-start"]'));
    await mounted!.flush();
  };
  return { host, start, runOn, runIn, directBox, submit, api };
}

async function pick(select: HTMLSelectElement, value: string) {
  await mounted!.select(select, value);
  await mounted!.flush();
}

describe('StartSessionForm › Run on', () => {
  it('has no picker without an enrolled machine, and starts on ABI', async () => {
    const form = await formWith([], true);
    expect(form.runOn()).toBeNull();
    await form.submit();
    expect(form.start).toHaveBeenCalledWith(expect.objectContaining({ workspace_id: 'w1', machine_id: undefined, direct: undefined }));
  });

  it('offers ABI and the online machines; an offline or removed one cannot be picked', async () => {
    const form = await formWith(
      [machine({}), machine({ id: 'm-2', name: 'desk', online: false }), machine({ id: 'm-3', name: 'old', state: 'removed' })],
      false,
    );
    const places = [...form.runOn()!.querySelectorAll('input')].map((place) => [place.value, place.closest('label')?.textContent, place.disabled]);
    expect(places).toEqual([
      ['', 'Here, in a sandbox', false],
      ['m-1', 'On laptop', false],
      ['m-2', 'On desk (offline)', true],
    ]);
  });

  it('sends the machine; a repository is for ABI only', async () => {
    const form = await formWith([machine({})], false);
    expect(form.host.textContent).toContain('Repository');
    await form.runIn('m-1');
    expect(form.host.textContent).not.toContain('Repository');
    // The organization does not allow direct mode: no "directly as you", and the reason.
    expect(form.directBox()).toBeNull();
    expect(form.host.textContent).toContain('your organization does not allow direct mode');
    await form.submit();
    expect(form.start).toHaveBeenCalledWith(expect.objectContaining({ machine_id: 'm-1', direct: undefined, repository: undefined }));
  });

  it('offers "directly as you" only when the organization and the node allow it', async () => {
    const cases: [boolean, boolean, boolean][] = [
      [false, false, false],
      [true, false, false],
      [false, true, false],
      [true, true, true],
    ];
    for (const [org, node, offered] of cases) {
      const form = await formWith([machine({ direct_allowed: node })], org);
      expect(form.directBox()).toBeNull(); // ABI first: never there
      await form.runIn('m-1');
      expect(form.directBox() !== null).toBe(offered);
      if (!offered) {
        expect(form.host.textContent).toContain(org ? 'its node does not allow direct mode' : 'your organization does not allow');
      }
      await mounted?.unmount();
      mounted = null;
    }
  });

  it('sends direct when asked', async () => {
    const form = await formWith([machine({ direct_allowed: true }), machine({ id: 'm-2', name: 'desk', direct_allowed: true })], true);
    await form.runIn('m-1');
    await mounted!.click(form.directBox());
    await form.submit();
    expect(form.start).toHaveBeenLastCalledWith(expect.objectContaining({ machine_id: 'm-1', direct: true }));
  });

  it('forgets "directly as you" when another machine is picked', async () => {
    const form = await formWith([machine({ direct_allowed: true }), machine({ id: 'm-2', name: 'desk', direct_allowed: true })], true);
    await form.runIn('m-1');
    await mounted!.click(form.directBox());
    expect(form.directBox()!.checked).toBe(true);
    await form.runIn('m-2');
    expect(form.directBox()!.checked).toBe(false);
    await form.submit();
    expect(form.start).toHaveBeenLastCalledWith(expect.objectContaining({ machine_id: 'm-2', direct: undefined }));
  });

  it('starts on ABI when the machines or the switch cannot be read', async () => {
    const start = vi.fn(async () => ({ id: 's1' }) as AgentSession);
    const api = {
      profiles: vi.fn(async () => ({ items: [PROFILE] })),
      repos: vi.fn(async () => []),
      branches: vi.fn(async () => []),
      machines: vi.fn(async () => {
        throw errorFromBody(404, { detail: 'Not found' });
      }),
      directMode: vi.fn(async () => {
        throw errorFromBody(404, { detail: 'Not found' });
      }),
      start,
    } as unknown as AgentSessionsApi;
    mounted = await mount(StartSessionForm, { workspaceId: 'w1', api, onStarted: vi.fn() });
    await mounted.flush();
    expect(mounted.host.querySelector('[data-testid="agent-session-run-on"]')).toBeNull();
    await mounted.click(mounted.host.querySelector('[data-testid="agent-session-start"]'));
    await mounted.flush();
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ machine_id: undefined }));
  });
});

const BRANCHES = [
  { name: 'main', protected: false },
  { name: 'release', protected: true },
  { name: 'feat/x', protected: false },
];

async function repoForm(
  initial: { repository: string; branch?: string; prompt?: string } | undefined,
  { profile = PROFILE, start = vi.fn(async () => ({ id: 's1' }) as AgentSession), branches = async () => BRANCHES, repos = async () => [REPO] } = {},
) {
  const api = {
    profiles: vi.fn(async () => ({ items: [profile] })),
    repos: vi.fn(repos),
    branches: vi.fn(branches),
    machines: vi.fn(async () => [machine({})]),
    directMode: vi.fn(async () => ({ organisation_allows: false })),
    start,
  } as unknown as AgentSessionsApi;
  mounted = await mount(StartSessionForm, { workspaceId: 'w1', api, onStarted: vi.fn(), initial, listHref: '/workspace/w1/agent-sessions' });
  await mounted.flush();
  await mounted.flush();
  const at = <T extends Element>(id: string) => mounted!.host.querySelector<T>(`[data-testid="${id}"]`);
  return {
    host: mounted.host,
    start,
    api,
    from: () => at<HTMLSelectElement>('agent-session-branch-from'),
    mode: () => at<HTMLSelectElement>('agent-session-work-on'),
    name: () => at<HTMLInputElement>('agent-session-new-branch'),
    button: () => at<HTMLButtonElement>('agent-session-start')!,
    login: () => at<HTMLElement>('agent-session-add-login'),
    at,
  };
}

describe('StartSessionForm › its name and its places', () => {
  it('takes the first words of the text as the name, when the person gives none', async () => {
    const form = await formWith([], true);
    const text = form.host.querySelector('[data-testid="agent-session-first-prompt"]');
    await mounted!.type(text, '\n  Find why the checkout page is slow on a phone.\nThen tell me.');
    await form.submit();
    expect(form.start).toHaveBeenLastCalledWith(expect.objectContaining({ title: 'Find why the checkout page is slow on a phone.' }));
  });

  it('shows many places as a menu', async () => {
    const form = await formWith([machine({}), machine({ id: 'm-2', name: 'desk' }), machine({ id: 'm-3', name: 'lab' })], false);
    expect(form.runOn()!.tagName).toBe('SELECT');
    await pick(form.runOn() as HTMLSelectElement, 'm-3');
    await form.submit();
    expect(form.start).toHaveBeenLastCalledWith(expect.objectContaining({ machine_id: 'm-3' }));
  });
});

describe('StartSessionForm › from a repository', () => {
  it('works on the branch that is open, and waits for the person to press Start', async () => {
    const form = await repoForm({ repository: 'org/proj', branch: 'feat/x', prompt: 'Fix the title' });
    expect(form.at<HTMLSelectElement>('agent-session-repository')).toMatchObject({ value: 'org/proj', disabled: true });
    expect(form.from()!.value).toBe('feat/x');
    expect(form.mode()!.value).toBe('same');
    expect(form.at<HTMLTextAreaElement>('agent-session-first-prompt')!.value).toBe('Fix the title');
    // The clone runs on ABI: no machine to pick.
    expect(form.at('agent-session-run-on')).toBeNull();
    expect(form.start).not.toHaveBeenCalled();
    await mounted!.click(form.button());
    await mounted!.flush();
    const sent = (form.start.mock.calls as unknown[][])[0][0] as Record<string, unknown>;
    expect(sent).toMatchObject({ repository: 'org/proj', branch: 'feat/x', prompt: 'Fix the title' });
    expect(sent.cut_from).toBeUndefined();
  });

  it.each(['main', 'release'])('cuts a new branch from %s, which a pull request cannot start from', async (branch) => {
    const form = await repoForm({ repository: 'org/proj', branch });
    expect(form.mode()!.value).toBe('new');
    expect(form.name()!.value).toMatch(/^agent\/\d{8}-\d{6}$/);
    await mounted!.type(form.name(), 'agent/fix ');
    await mounted!.click(form.button());
    await mounted!.flush();
    expect(form.start).toHaveBeenCalledWith(expect.objectContaining({ branch: 'agent/fix', cut_from: [branch] }));
  });

  it('works on the default branch itself when the person says so', async () => {
    const form = await repoForm({ repository: 'org/proj', branch: 'main' });
    await pick(form.mode()!, 'same');
    expect(form.name()).toBeNull();
    await mounted!.click(form.button());
    await mounted!.flush();
    expect(form.start).toHaveBeenCalledWith(expect.objectContaining({ branch: 'main' }));
  });

  it('does not take the name of a branch that is there, nor no name', async () => {
    const form = await repoForm({ repository: 'org/proj', branch: 'main' });
    await mounted!.type(form.name(), 'feat/x');
    expect(form.host.textContent).toContain('has a branch of this name already');
    expect(form.button().disabled).toBe(true);
    await mounted!.type(form.name(), ' ');
    expect(form.button().disabled).toBe(true);
  });

  it('says that a branch is gone, and picks the default one', async () => {
    const form = await repoForm({ repository: 'org/proj', branch: 'old' });
    expect(form.host.textContent).toContain('The branch old is not in the repository any more');
    expect(form.from()!.value).toBe('main');
  });

  it('says that an empty repository has no branch, and does not start', async () => {
    const form = await repoForm({ repository: 'org/proj' }, { branches: async () => [] });
    expect(form.host.textContent).toContain('This repository has no branch yet');
    expect(form.name()).toBeNull();
    expect(form.button().disabled).toBe(true);
  });

  it('keeps the branch of the page when the branches cannot be read', async () => {
    const form = await repoForm({ repository: 'org/proj', branch: 'feat/x' }, { branches: async () => { throw new Error('no'); } });
    expect(form.from()!.value).toBe('feat/x');
    expect(form.button().disabled).toBe(false);
  });

  it('does not start before the default branch is known, and keeps what the person picked until then', async () => {
    let answer: (items: (typeof REPO)[]) => void = () => undefined;
    const repos = () => new Promise<(typeof REPO)[]>((resolve) => (answer = resolve));
    const form = await repoForm({ repository: 'org/proj', branch: 'main' }, { repos });
    expect(form.from()!.value).toBe('main');
    expect(form.button().disabled).toBe(true);
    await pick(form.from()!, 'feat/x');
    answer([REPO]);
    await mounted!.flush();
    expect(form.from()!.value).toBe('feat/x');
    expect(form.mode()!.value).toBe('same');
    expect(form.button().disabled).toBe(false);
    expect(form.api.branches).toHaveBeenCalledTimes(1);
  });

  it('proposes a new branch when the default branch cannot be read', async () => {
    const form = await repoForm({ repository: 'org/proj', branch: 'main' }, { repos: async () => { throw new Error('no'); } });
    expect(form.mode()!.value).toBe('new');
    await mounted!.click(form.button());
    await mounted!.flush();
    expect(form.start).toHaveBeenCalledWith(
      expect.objectContaining({ branch: expect.stringMatching(/^agent\//), cut_from: ['main'] }),
    );
  });

  it('starts nothing on a branch that it cannot name', async () => {
    const no = async () => { throw new Error('no'); };
    const form = await repoForm({ repository: 'org/proj' }, { repos: no, branches: no });
    expect(form.host.textContent).toContain('The branches cannot be read');
    expect(form.button().disabled).toBe(true);
  });

  it('says that every place is in use, and where to close a session', async () => {
    const start = vi.fn(async () => {
      throw errorFromBody(503, { detail: { code: 'CAPACITY', message: 'This engine runs 4 live agents already' } });
    });
    const form = await repoForm({ repository: 'org/proj', branch: 'feat/x' }, { start });
    await mounted!.click(form.button());
    await mounted!.flush();
    expect(form.host.textContent).toContain('Every place for an agent is in use. Close a session that you do not need');
    expect(form.host.querySelector('[role="alert"] a')!.getAttribute('href')).toBe('/workspace/w1/agent-sessions');
    expect(form.button().disabled).toBe(false);
  });
});

describe('StartSessionForm › with no login', () => {
  const NONE = { logins: [], orders: {} };
  const OWN = { logins: [{ id: 'l1', kind: 'claude', name: 'Mine', state: 'ok' }], orders: { claude: ['l1'] } };

  it('says how to add one, and does not start a profile that runs on a login only', async () => {
    loginState.offered = true;
    loginState.list = NONE;
    const form = await repoForm({ repository: 'org/proj', branch: 'feat/x' }, { profile: { ...PROFILE, logins: ['claude'], login_only: true } });
    expect(form.login()!.textContent).toContain('runs on a login of your own');
    expect(form.login()!.querySelector('a')!.getAttribute('href')).toBe('/account/logins');
    expect(form.button().disabled).toBe(true);
  });

  it.each(['rejected', 'unreadable'])('says it to a person whose only login is %s', async (state) => {
    loginState.offered = true;
    loginState.list = { ...OWN, logins: [{ ...OWN.logins[0], state }] };
    const form = await repoForm(undefined, { profile: { ...PROFILE, logins: ['claude'], login_only: true } });
    expect(form.login()!.textContent).toContain('replace its token');
    expect(form.button().disabled).toBe(true);
  });

  it('says it too when the profile has a key of the organisation, and lets the person start', async () => {
    loginState.offered = true;
    loginState.list = NONE;
    const form = await repoForm(undefined, { profile: { ...PROFILE, logins: ['claude'] } });
    expect(form.login()!.querySelector('a')!.getAttribute('href')).toBe('/account/logins');
    expect(form.button().disabled).toBe(false);
  });

  it('says nothing to a person who has one', async () => {
    loginState.offered = true;
    loginState.list = OWN;
    const form = await repoForm(undefined, { profile: { ...PROFILE, logins: ['claude'], login_only: true } });
    expect(form.login()).toBeNull();
    expect(form.button().disabled).toBe(false);
  });
});
