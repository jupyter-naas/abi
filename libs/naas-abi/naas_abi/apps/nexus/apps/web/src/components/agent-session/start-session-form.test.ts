// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentProfile, AgentSession } from '@/lib/agent-sessions/types';
import type { Machine } from '@/lib/machines';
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

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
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
  const runOn = () => host.querySelector<HTMLSelectElement>('[data-testid="agent-session-run-on"]');
  const directBox = () => host.querySelector<HTMLInputElement>('[data-testid="agent-session-direct"]');
  const submit = async () => {
    await mounted!.click(host.querySelector('[data-testid="agent-session-start"]'));
    await mounted!.flush();
  };
  return { host, start, runOn, directBox, submit, api };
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
    const options = Array.from(form.runOn()!.options).map((o) => [o.value, o.textContent, o.disabled]);
    expect(options).toEqual([
      ['', 'ABI (a sandbox on the platform)', false],
      ['m-1', 'laptop', false],
      ['m-2', 'desk (offline)', true],
    ]);
  });

  it('sends the machine; a repository is for ABI only', async () => {
    const form = await formWith([machine({})], false);
    expect(form.host.textContent).toContain('Repository (optional)');
    await pick(form.runOn()!, 'm-1');
    expect(form.host.textContent).not.toContain('Repository (optional)');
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
      await pick(form.runOn()!, 'm-1');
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
    await pick(form.runOn()!, 'm-1');
    await mounted!.click(form.directBox());
    await form.submit();
    expect(form.start).toHaveBeenLastCalledWith(expect.objectContaining({ machine_id: 'm-1', direct: true }));
  });

  it('forgets "directly as you" when another machine is picked', async () => {
    const form = await formWith([machine({ direct_allowed: true }), machine({ id: 'm-2', name: 'desk', direct_allowed: true })], true);
    await pick(form.runOn()!, 'm-1');
    await mounted!.click(form.directBox());
    expect(form.directBox()!.checked).toBe(true);
    await pick(form.runOn()!, 'm-2');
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
