// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession, PullItem, SessionState } from '@/lib/agent-sessions/types';
import { SessionBranch, branchResult } from './session-branch';

const b = (...names: string[]) => names.map((name) => ({ name, protected: false }));
const pull = (over: Partial<PullItem>): PullItem => ({
  number: 1, title: 'A', state: 'open', source_branch: 'agent/a', target_branch: 'main', ...over,
});

describe('branchResult', () => {
  it('goes back to the branch that the work was cut from', () => {
    expect(branchResult({ branch: 'agent/a', cut_from: ['dev'] }, 'main', b('main', 'dev', 'agent/a'), [])).toEqual({
      pushed: true, pull: null, target: 'dev',
    });
    // That branch is gone: the default one.
    expect(branchResult({ branch: 'agent/a', cut_from: ['dev'] }, 'main', b('main'), [])).toMatchObject({ pushed: false, target: 'main' });
  });

  it('has no pull request from the default branch to itself', () => {
    expect(branchResult({ branch: null }, 'main', b('main'), [])).toEqual({ pushed: true, pull: null, target: null });
  });

  it('takes the open pull request of the branch, else the newest', () => {
    const pulls = [pull({ number: 3, state: 'closed' }), pull({ number: 2 }), pull({ number: 9, source_branch: 'other' })];
    expect(branchResult({ branch: 'agent/a' }, 'main', b('agent/a'), pulls).pull!.number).toBe(2);
    expect(branchResult({ branch: 'agent/a' }, 'main', b('agent/a'), [pulls[0], pull({ number: 1, state: 'merged' })]).pull!.number).toBe(3);
  });
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const SESSION = { id: 's1', workspace_id: 'w1', repository: 'acme/app', branch: 'agent/a', cut_from: ['main'] } as unknown as AgentSession;

async function shown(branches: string[], pulls: PullItem[] | Error, props: { state?: SessionState; readOnly?: boolean } = {}) {
  const api = {
    repos: vi.fn(async () => [{ repo_id: 'acme/app', name: 'app', default_branch: 'main', empty: false }]),
    branches: vi.fn(async () => b(...branches)),
    pulls: vi.fn(async () => {
      if (pulls instanceof Error) throw pulls;
      return pulls;
    }),
  } as unknown as AgentSessionsApi;
  mounted = await mount(SessionBranch, { session: SESSION, state: props.state ?? 'idle', api, title: 'Fix it', readOnly: props.readOnly });
  await mounted.flush();
  const link = (id: string) => mounted!.host.querySelector(`[data-testid="${id}"]`)?.getAttribute('href') ?? null;
  return { text: mounted.host.textContent ?? '', branch: link('agent-session-branch-link'), pull: link('agent-session-pull-link'), create: link('agent-session-new-pull') };
}

describe('SessionBranch', () => {
  it('says that nothing is pushed yet, and gives no link to a branch that is not there', async () => {
    const line = await shown(['main'], []);
    expect(line.text).toContain('agent/a');
    expect(line.text).toContain('Nothing is pushed yet');
    expect([line.branch, line.pull, line.create]).toEqual([null, null, null]);
  });

  it('opens a pull request with the form filled in', async () => {
    const line = await shown(['main', 'agent/a'], []);
    expect(line.branch).toBe('/workspace/w1/code/r/acme/app?ref=agent%2Fa');
    expect(line.create).toBe('/workspace/w1/code/r/acme/app/pulls?new=1&source=agent%2Fa&target=main&title=Fix+it');
  });

  it('gives the pull request in place of a new one, and both once it is closed', async () => {
    const open = await shown(['main', 'agent/a'], [pull({ number: 7 })]);
    expect([open.pull, open.create]).toEqual(['/workspace/w1/code/r/acme/app/pulls/7', null]);
    await mounted!.unmount();
    const merged = await shown(['main', 'agent/a'], [pull({ number: 7, state: 'merged' })]);
    expect(merged.text).toContain('Pull request #7 (merged)');
    expect(merged.create).not.toBeNull();
  });

  it('keeps the pull request of a branch that its merge deleted', async () => {
    const line = await shown(['main'], [pull({ number: 7, state: 'merged' })]);
    expect(line.text).toContain('Pull request #7 (merged)');
    expect(line.text).not.toContain('Nothing is pushed yet');
    expect([line.branch, line.pull, line.create]).toEqual([null, '/workspace/w1/code/r/acme/app/pulls/7', null]);
  });

  it('keeps the name when the forge cannot be read, and opens nothing for a reader', async () => {
    const broken = await shown(['main', 'agent/a'], new Error('no'));
    expect(broken.text).toBe('Branchagent/a');
    await mounted!.unmount();
    expect((await shown(['main', 'agent/a'], [], { readOnly: true })).create).toBeNull();
  });
});
