// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentProfile } from '@/lib/agent-sessions/types';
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
