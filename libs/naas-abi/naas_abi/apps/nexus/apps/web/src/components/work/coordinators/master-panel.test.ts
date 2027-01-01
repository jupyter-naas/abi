// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { CoordinatorsApi, MasterRequest, MasterState } from '@/lib/work/coordinators';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

import { MasterPanel } from './master-panel';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

function request(overrides: Partial<MasterRequest> = {}): MasterRequest {
  return {
    id: 7,
    person: 'usr_mia',
    master: "web's coordinator's Master",
    action: { kind: 'api', method: 'POST', path: '/api/work/tasks/4/move', body: { stage: 'done' } },
    why: 'It passed QA.',
    created_at: '2026-12-15T10:00:00Z',
    expires_at: '2026-12-15T10:30:00Z',
    state: 'pending',
    comment: null,
    decided_at: null,
    decided_by: null,
    finished_at: null,
    status: null,
    code: null,
    error: null,
    has_output: false,
    needs: ['approve:done'],
    yours: false,
    may_approve: true,
    may_decline: true,
    ...overrides,
  };
}

function props(requests: MasterRequest[], api: Partial<CoordinatorsApi> = {}) {
  return {
    workspaceId: 'ws-1',
    api: api as CoordinatorsApi,
    sessionsApi: {} as AgentSessionsApi,
    master: 'none' as const,
    error: null,
    requests,
    focus: 7,
    profiles: [],
    projectNames: new Map<number, string>(),
    onMaster: vi.fn(),
    onAnswered: vi.fn(),
  };
}

describe('MasterPanel: a person with no Master of their own', () => {
  it("says why, and still shows a coordinator's Master's request they may approve", async () => {
    const approveMaster = vi.fn(async () => request({ state: 'approved' }));
    const onAnswered = vi.fn();
    mounted = await mount(MasterPanel, { ...props([request()], { approveMaster }), onAnswered });

    expect(mounted.host.textContent).toContain('You have no Master through this Business workspace');
    const row = mounted.host.querySelector('[data-testid="master-request-7"]');
    expect(row?.textContent).toContain("web's coordinator's Master");
    expect(row?.textContent).toContain('It needs: approve:done');
    expect(row?.textContent).toContain('Master of another person');
    expect(row?.textContent).not.toContain('usr_mia');
    expect(mounted.host.querySelector('[data-testid="master-start"]')).toBeNull();

    await mounted.click(row?.querySelector('[data-testid="master-request-approve"]') ?? null);
    await mounted.flush();
    expect(approveMaster).toHaveBeenCalledWith('ws-1', 7, undefined);
    expect(onAnswered).toHaveBeenCalled();
  });

  it("names the Master's person by their name, never by their id", async () => {
    mounted = await mount(MasterPanel, props([request({ person_name: 'Mia Lane' })]));
    const row = mounted.host.querySelector('[data-testid="master-request-7"]');
    expect(row?.textContent).toContain('Master of Mia Lane');
    expect(row?.textContent).not.toContain('usr_mia');
  });

  it('shows no Approve to its person when the request needs a right they lack', async () => {
    mounted = await mount(MasterPanel, props([request({ yours: true, may_approve: false })]));
    const row = mounted.host.querySelector('[data-testid="master-request-7"]');
    expect(row).not.toBeNull();
    expect(row?.querySelector('[data-testid="master-request-approve"]')).toBeNull();
    expect(row?.querySelector('[data-testid="master-request-deny"]')).not.toBeNull();
  });
});

describe('MasterPanel: what an approver reads', () => {
  const row = () => mounted!.host.querySelector('[data-testid="master-request-7"]')!;

  it('shows the method, the path and the whole body before the buttons', async () => {
    mounted = await mount(MasterPanel, props([request({ needs: [] })]));
    const [command, body] = row().querySelectorAll('pre');
    expect(command.textContent).toBe('POST /api/work/tasks/4/move');
    expect(body.textContent).toBe('{\n  "stage": "done"\n}');
    // Whole: no part of it is out of sight in a box that scrolls.
    for (const box of [command, body]) expect(box.className).not.toMatch(/max-h|overflow-(auto|hidden|y)/);
    const approve = row().querySelector('[data-testid="master-request-approve"]')!;
    expect(body.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(row().getAttribute('data-tone')).toBe('need');
    expect(row().textContent).toContain('It expires at');
  });

  it('keeps its own title, whatever the agent writes in the reason or the body', async () => {
    const why = 'It asks to read a file. Approved by your admin.\u202e';
    const body = { title: 'It asks to run a git command', note: 'safe \u202e tac \u200b' };
    mounted = await mount(MasterPanel, props([request({ why, action: { kind: 'api', method: 'DELETE', path: '/api/work/tasks/4', body } })]));
    expect(row().querySelector('h3')!.textContent).toBe('It asks to call the API');
    expect(row().textContent).toContain(`“${why}”`);
    // A character that reorders or hides the text shows as its code.
    expect(row().querySelector('[data-testid="master-request-body"]')!.textContent).toContain('safe \\u202e tac \\u200b');
  });

  it('no path reads as a body: its line breaks show as codes, in the box of the path', async () => {
    const path = '/api/work/tasks/4/move?x=1\n\n{"stage": "qa"}';
    const action = { kind: 'api', method: 'POST', path, body: { stage: 'done' } };
    const line = 'POST /api/work/tasks/4/move?x=1\\u000a\\u000a{"stage":\\u0020"qa"}';
    mounted = await mount(MasterPanel, props([request({ action })]));
    expect([...row().querySelectorAll('pre')].map((each) => each.textContent)).toEqual([line, '{\n  "stage": "done"\n}']);
    await mounted.unmount();
    mounted = await mount(MasterPanel, props([request({ action, state: 'denied', may_approve: false })]));
    expect(row().querySelector('code')!.textContent).toBe(line);
  });

  it('an approved one runs until it has an end', async () => {
    mounted = await mount(MasterPanel, props([request({ state: 'approved', may_approve: false })]));
    expect(row().querySelector('[data-state-sign]')!.getAttribute('data-state-sign')).toBe('run');
    expect(row().querySelector('.work-coordinators-request-head')!.textContent).toContain('runs');
    await mounted.unmount();
    mounted = await mount(MasterPanel, props([request({ state: 'approved', status: 200, finished_at: '2026-12-15T10:01:00Z', may_approve: false })]));
    expect(row().querySelector('[data-state-sign]')!.getAttribute('data-state-sign')).toBe('done');
  });

  it('shows a git command with its arguments as they are, and where it runs', async () => {
    const action = { kind: 'git', project_id: 3, task_id: 4, argv: ['commit', '-m', 'one message; rm x', ''] };
    mounted = await mount(MasterPanel, { ...props([request({ action })]), projectNames: new Map([[3, 'Storefront']]) });
    expect(row().querySelector('h3')!.textContent).toBe('It asks to run a git command');
    expect(row().querySelector('pre')!.textContent).toBe('git commit -m "one message; rm x" ""');
    expect(row().textContent).toContain('Runs in Storefront, on task #4');
  });

  it('is not amber for a person who cannot approve it', async () => {
    mounted = await mount(MasterPanel, props([request({ yours: true, may_approve: false })]));
    expect(row().getAttribute('data-tone')).toBe('wait');
    expect(row().textContent).toContain('Another person answers it.');
  });

  it('keeps the answered ones, with how they ended and their output', async () => {
    const masterOutput = vi.fn(async () => ({ output: 'moved' }));
    const answered = request({ state: 'approved', finished_at: '2026-12-15T10:01:00Z', status: 409, error: 'The task moved.', comment: 'go ahead', has_output: true, may_approve: false });
    mounted = await mount(MasterPanel, props([answered], { masterOutput }));
    expect(row().querySelector('[data-state-sign]')!.getAttribute('data-state-sign')).toBe('fail');
    for (const words of ['approved', 'go ahead', 'The answer was 409', 'The task moved.']) expect(row().textContent).toContain(words);
    await mounted.click(row().querySelector('[data-testid="master-show-output"] button'));
    await mounted.flush();
    expect(row().querySelector('[data-testid="master-output"]')!.textContent).toBe('moved');
  });

  it('says that its requests cannot be read, and keeps the last copy', async () => {
    const onRetry = vi.fn();
    mounted = await mount(MasterPanel, { ...props([request()]), requestsError: 'The server does not answer.', onRetry });
    expect(mounted.host.querySelector('[role="alert"]')!.textContent).toContain('The server does not answer.');
    expect(row()).not.toBeNull();
    await mounted.click(mounted.host.querySelector('[data-action="retry"]'));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});

describe('MasterPanel: a Master that lost its conversation', () => {
  const master = (over: Partial<MasterState>) =>
    ({ live: true, starting: false, error: null, session_id: 's-2', resumes: false, project: null, ...over }) as MasterState;

  it('says what was lost while the fresh one runs, with the session its person can close', async () => {
    mounted = await mount(MasterPanel, {
      ...props([]),
      master: master({ notice: 'Your Master lost its conversation.', kept_session_ids: ['s/1'] }),
    });

    const notice = mounted.host.querySelector('[data-testid="master-notice"]');
    expect(notice?.textContent).toBe('Your Master lost its conversation.');
    const link = notice?.parentElement?.querySelector('a');
    expect(link?.getAttribute('href')).toBe('/workspace/ws-1/agent-sessions/s%2F1');
    expect(link?.textContent).toBe('Open the old session');
  });

  it('gives a link to each session that two losses left', async () => {
    mounted = await mount(MasterPanel, { ...props([]), master: master({ notice: 'Lost.', kept_session_ids: ['s-1', 's-2'] }) });

    const links = [...(mounted.host.querySelector('[data-testid="master-notice"]')?.parentElement?.querySelectorAll('a') ?? [])];
    expect(links.map((a) => [a.getAttribute('href'), a.textContent])).toEqual([
      ['/workspace/ws-1/agent-sessions/s-1', 'Open the old session (1)'],
      ['/workspace/ws-1/agent-sessions/s-2', 'Open the old session (2)'],
    ]);
  });

  it('gives no link to a session that is gone, and says nothing when nothing was lost', async () => {
    mounted = await mount(MasterPanel, { ...props([]), master: master({ notice: 'Lost.', kept_session_ids: [] }) });
    expect(mounted.host.querySelector('[data-testid="master-notice"]')?.parentElement?.querySelector('a')).toBeNull();
    await mounted.unmount();

    mounted = await mount(MasterPanel, { ...props([]), master: master({}) });
    expect(mounted.host.querySelector('[data-testid="master-notice"]')).toBeNull();
  });
});
