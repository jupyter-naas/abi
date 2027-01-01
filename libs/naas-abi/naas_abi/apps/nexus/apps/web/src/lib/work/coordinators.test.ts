// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

import type { WorkClient } from './api';
import {
  answeredRequests,
  approvalsForMe,
  OFF_IDLE,
  coordinatorState,
  coordinatorTitle,
  createCoordinatorsApi,
  entryAuthor,
  firstUnread,
  keptSession,
  kindLabel,
  inPlainSight,
  masterAction,
  masterState,
  mergeEntries,
  myRequests,
  newestEntry,
  panelQueryString,
  panelReadsOf,
  anyRead,
  parsePanelQuery,
  profileOf,
  requestPlace,
  settingsErrors,
  sortCoordinators,
  threadEnded,
  type Coordinator,
  type CoordinatorRequest,
  type CoordinatorSettings,
  type LogEntry,
  type MasterState,
} from './coordinators';
import type { BoardChange } from './types';
import { registerTestCatalog, testText } from '@/i18n/testing';

registerTestCatalog();

function fakeClient() {
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const answer = (method: string) =>
    vi.fn(async (path: string, body?: unknown) => {
      calls.push({ method, path, ...(method === 'get' ? {} : { body }) });
      return {} as never;
    });
  const client = { get: answer('get'), put: answer('put'), post: answer('post'), patch: answer('patch'), delete: answer('delete') };
  return { client: client as unknown as WorkClient, calls };
}

const coordinator = (over: Partial<Coordinator>): Coordinator =>
  ({
    key: 'project:1',
    kind: 'project',
    label: 'Alpha',
    enabled: false,
    live: false,
    starting: false,
    error: null,
    unread: 0,
    requests: 0,
    escalations: 0,
    recipe: { provider: 'profile-a', model: null, effort: null },
    inherits: true,
    ...over,
  }) as Coordinator;

const entry = (id: number, kind = 'coordinator'): LogEntry => ({ id, kind, text: `t${id}`, at: '2026-12-15T10:00:00Z', task_id: null }) as LogEntry;

const request = (over: Partial<CoordinatorRequest>): CoordinatorRequest =>
  ({ id: 1, yours: true, state: 'open', may_approve: false, may_decline: true, steps: [], needs: [], ...over }) as CoordinatorRequest;

const change = (documents: BoardChange['documents'], over: Partial<BoardChange> = {}): BoardChange => ({
  workspace: 'ws',
  project: null,
  documents,
  ...over,
});

describe('createCoordinatorsApi', () => {
  it('reads a project coordinator by its key, and an organisation one through the workspace', async () => {
    const { client, calls } = fakeClient();
    const api = createCoordinatorsApi(client);
    await api.list('ws 1');
    await api.get('ws1', 'project:4');
    await api.get('ws1', 'organisation:org-1');
    await api.log('ws1', 'workspace:ws1', { threadId: 3, before: 40 });
    await api.markRead('ws1', 'project:4', 12);
    await api.markRead('ws1', 'project:4', 12, 3);
    expect(calls.map((c) => c.path)).toEqual([
      '/coordinators?workspace_id=ws+1',
      '/coordinators/project%3A4',
      '/coordinators/organisation%3Aorg-1?workspace_id=ws1',
      '/coordinators/workspace%3Aws1/log?thread_id=3&before=40',
      '/coordinators/project%3A4/read',
      '/coordinators/project%3A4/read',
    ]);
    expect(calls[4].body).toEqual({ up_to: 12 });
    expect(calls[5].body).toEqual({ up_to: 12, thread_id: 3 });
  });

  it('switches on with the recipe chosen, or the default of its kind', async () => {
    const { client, calls } = fakeClient();
    const api = createCoordinatorsApi(client);
    await api.configure('ws1', 'project:4', true);
    await api.configure('ws1', 'project:4', false, { provider: 'profile-b', model: 'm', effort: null });
    expect(calls.map((c) => c.body)).toEqual([{ enabled: true }, { enabled: false, recipe: { provider: 'profile-b', model: 'm', effort: null } }]);
  });

  it('writes, wakes, and opens and closes a thread', async () => {
    const { client, calls } = fakeClient();
    const api = createCoordinatorsApi(client);
    await api.send('ws1', 'project:4', 'hello');
    await api.send('ws1', 'project:4', 'in it', 2);
    await api.wake('ws1', 'project:4');
    await api.openThread('ws1', 'project:4', { title: 'T', text: 'go' });
    await api.closeThread('ws1', 'project:4', 2);
    expect(calls).toEqual([
      { method: 'post', path: '/coordinators/project%3A4/messages', body: { text: 'hello' } },
      { method: 'post', path: '/coordinators/project%3A4/messages', body: { text: 'in it', thread_id: 2 } },
      { method: 'post', path: '/coordinators/project%3A4/wake', body: undefined },
      { method: 'post', path: '/coordinators/project%3A4/threads', body: { title: 'T', text: 'go' } },
      { method: 'post', path: '/coordinators/project%3A4/threads/2/close', body: undefined },
    ]);
  });

  it('settles requests and Master requests from the workspace', async () => {
    const { client, calls } = fakeClient();
    const api = createCoordinatorsApi(client);
    await api.approve('ws1', 7);
    await api.decline('ws1', 7);
    await api.decline('ws1', 7, 'not now');
    await api.approveMaster('ws1', 8);
    await api.denyMaster('ws1', 8, 'no');
    await api.masterOutput('ws1', 8);
    await api.startMaster('ws1');
    await api.newMaster('ws1');
    await api.requests('ws1');
    await api.stopMaster('ws1');
    expect(calls.map((c) => `${c.method} ${c.path} ${JSON.stringify(c.body ?? null)}`)).toEqual([
      'post /coordinators/requests/7/approve?workspace_id=ws1 null',
      'post /coordinators/requests/7/decline?workspace_id=ws1 {}',
      'post /coordinators/requests/7/decline?workspace_id=ws1 {"reason":"not now"}',
      'post /masters/requests/8/approve?workspace_id=ws1 {}',
      'post /masters/requests/8/deny?workspace_id=ws1 {"comment":"no"}',
      'get /masters/requests/8/output?workspace_id=ws1 null',
      'post /masters/start?workspace_id=ws1 null',
      'post /masters/new?workspace_id=ws1 null',
      'get /coordinators/requests?workspace_id=ws1&answered=20 null',
      'post /masters/stop?workspace_id=ws1 null',
    ]);
  });
});

describe('coordinators and their states', () => {
  it('puts the organisation first, then the workspace, then the projects by name', () => {
    const sorted = sortCoordinators([
      coordinator({ key: 'project:2', label: 'beta' }),
      coordinator({ key: 'workspace:ws', kind: 'workspace', label: 'Ws' }),
      coordinator({ key: 'project:1', label: 'Alpha' }),
      coordinator({ key: 'organisation:o', kind: 'organisation', label: 'Org' }),
    ]);
    expect(sorted.map((c) => c.key)).toEqual(['organisation:o', 'workspace:ws', 'project:1', 'project:2']);
  });

  it('names a coordinator after its project, this Business workspace, or the service', () => {
    const names = new Map([[4, 'Alpha']]);
    expect(coordinatorTitle(coordinator({ kind: 'project', project_id: 4, label: 'Coordinator · ws/Alpha' }), names)).toBe('Alpha');
    expect(coordinatorTitle(coordinator({ kind: 'project', project_id: 9, label: 'Coordinator · ws/Old' }), names)).toBe('Coordinator · ws/Old');
    expect(coordinatorTitle(coordinator({ kind: 'workspace', project_id: null, label: 'Coordinator · ws' }), names)).toBe('This Business workspace');
    expect(coordinatorTitle(coordinator({ kind: 'organisation', project_id: null, label: 'Organisation coordinator' }), names)).toBe(
      'Organisation coordinator',
    );
  });

  it('shows the profile an agent provider names', () => {
    expect(profileOf('claude', { claude: 'profile-a' })).toBe('profile-a');
    expect(profileOf('profile-b', { claude: 'profile-a' })).toBe('profile-b');
    expect(profileOf('claude', undefined)).toBe('claude');
  });

  it('names the coordinator that asks', () => {
    const names = new Map([[4, 'Alpha']]);
    expect(requestPlace({ coordinator: 'project:4:usr_1', workspace_id: 'ws1' }, 'ws1', names)).toBe('Alpha');
    expect(requestPlace({ coordinator: 'workspace:ws1:usr_1', workspace_id: 'ws1' }, 'ws1', names)).toBe('This Business workspace');
    expect(requestPlace({ coordinator: 'organisation:o:usr_1', workspace_id: null }, 'ws1', names)).toBe('The organisation');
    expect(requestPlace({ coordinator: 'project:7:usr_1', workspace_id: 'ws2' }, 'ws1', names)).toBe('project:7:usr_1');
  });

  it('names a workspace coordinator after the Business workspace', () => {
    expect(kindLabel('workspace')).toBe('Business workspace');
    expect(kindLabel('project')).toBe('Project');
    expect(kindLabel('organisation')).toBe('Organisation');
  });

  it('says off, live, starting, refused with its reason, or asleep', () => {
    expect(coordinatorState(coordinator({ enabled: false, live: true })).state).toBe('off');
    // Switched off with a conversation it resumes: its session stays open, idle, and the panel says so.
    expect(coordinatorState(coordinator({ enabled: false, resumes: true }))).toEqual({
      state: 'off',
      label: 'Off',
      reason: testText()(OFF_IDLE),
    });
    expect(coordinatorState(coordinator({ enabled: false, resumes: false })).reason).toBeNull();
    expect(coordinatorState(coordinator({ enabled: true, live: true })).state).toBe('live');
    expect(coordinatorState(coordinator({ enabled: true, starting: true })).state).toBe('starting');
    expect(coordinatorState(coordinator({ enabled: true, error: 'No login for its profile' }))).toEqual({
      state: 'refused',
      label: 'Did not start',
      reason: 'No login for its profile',
    });
    expect(coordinatorState(coordinator({ enabled: true })).state).toBe('asleep');
  });

  it('says how a Master is', () => {
    const master = (over: Partial<MasterState>) => ({ live: false, starting: false, error: null, ...over }) as MasterState;
    expect(masterState(null).label).toBe('Off');
    expect(masterState(master({ live: true })).state).toBe('live');
    expect(masterState(master({ error: 'refused' })).reason).toBe('refused');
    expect(masterState(master({})).label).toBe('Stopped');
  });

  it('ends a thread wrapped up or closed', () => {
    expect(threadEnded({ status: 'open' })).toBe(false);
    expect(threadEnded({ status: 'wrapped_up' })).toBe(true);
    expect(threadEnded({ status: 'closed' })).toBe(true);
  });
});

describe('the chat', () => {
  it('merges pages in order, once each', () => {
    const merged = mergeEntries([entry(3), entry(5)], [entry(5, 'you'), entry(4), entry(6)]);
    expect(merged.map((e) => e.id)).toEqual([3, 4, 5, 6]);
    expect(merged[2].kind).toBe('you');
    expect(newestEntry(merged)).toBe(6);
    expect(newestEntry([])).toBe(0);
  });

  it('puts the unread mark above the first entry after the read mark', () => {
    expect(firstUnread([entry(1), entry(2), entry(3)], 1)).toBe(2);
    expect(firstUnread([entry(1), entry(2)], 2)).toBeNull();
    // The person's own message is not news to them.
    expect(firstUnread([entry(1), entry(2, 'you'), entry(3)], 1)).toBe(3);
    expect(firstUnread([entry(1), entry(2, 'you')], 1)).toBeNull();
  });

  it('names who wrote', () => {
    expect(entryAuthor(entry(1, 'you'))).toBe('You');
    expect(entryAuthor(entry(1, 'reply'))).toBe('Coordinator');
    expect(entryAuthor(entry(1, 'agent_wait'))).toBe('Agent wait');
    expect(entryAuthor(entry(1, 'lost'))).toBe('Conversation lost');
  });

  it('names the lost session its person can still close, and no other', () => {
    const lost = (details: object, kind = 'lost') => ({ ...entry(1, kind), details: details as LogEntry['details'] });
    expect(keptSession(lost({ lost: { session_id: 's-1', replaced: false } }))).toBe('s-1');
    expect(keptSession(lost({ lost: { session_id: 's-1', replaced: true } }))).toBeNull();
    expect(keptSession(lost({ lost: null }))).toBeNull();
    expect(keptSession(lost({}))).toBeNull();
    expect(keptSession(lost({ lost: { session_id: 's-1', replaced: false } }, 'coordinator'))).toBeNull();
  });
});

describe('panelReadsOf', () => {
  it('reads the coordinators and the chat after a change of a chat', () => {
    expect(panelReadsOf(change([{ collection: 'coordinator_log', id: 'x' }]))).toMatchObject({ coordinators: true, chat: true, requests: false });
    expect(panelReadsOf(change([{ collection: 'coordinator_configs', id: 'x' }]))).toMatchObject({ coordinators: true, chat: false });
  });

  it('reads the requests, the Master and its requests after theirs', () => {
    expect(panelReadsOf(change([{ collection: 'coordinator_requests', id: '7' }]))).toMatchObject({ requests: true, coordinators: true });
    expect(panelReadsOf(change([{ collection: 'master_sessions', id: 'm' }]))).toMatchObject({ master: true, masterRequests: false });
    expect(panelReadsOf(change([{ collection: 'master_requests', id: '8' }]))).toMatchObject({ masterRequests: true, master: false });
  });

  it('reads nothing after a change of the board alone', () => {
    expect(anyRead(panelReadsOf(change([{ collection: 'task_cards', id: '1' }], { project: 4 })))).toBe(false);
  });

  it('reads everything after an organisation change too large to name its documents', () => {
    const reads = panelReadsOf(change([], { organisation: 'org-1', all: true }));
    expect(Object.values(reads).every(Boolean)).toBe(true);
  });
});

describe('the panel URL', () => {
  it('opens a request in the requests, a Master request in the Master', () => {
    expect(parsePanelQuery('request=7')).toMatchObject({ tab: 'approvals', request: 7 });
    expect(parsePanelQuery('master-request=8')).toMatchObject({ tab: 'master', masterRequest: 8 });
    expect(parsePanelQuery('')).toMatchObject({ tab: 'mine', request: null, coordinator: null, thread: null });
  });

  it('keeps a tab asked for, and drops what is not one of its values', () => {
    expect(parsePanelQuery('tab=master&request=7').tab).toBe('master');
    expect(parsePanelQuery('tab=other').tab).toBe('mine');
    expect(parsePanelQuery('request=x&thread=-2').request).toBeNull();
    expect(parsePanelQuery('coordinator=project:4&thread=2')).toMatchObject({ coordinator: 'project:4', thread: 2 });
    expect(parsePanelQuery('coordinator=elsewhere').coordinator).toBeNull();
  });

  it('builds what it parses', () => {
    const query = { tab: 'mine' as const, coordinator: 'project:4', thread: 2, request: null, masterRequest: null };
    expect(parsePanelQuery(panelQueryString(query))).toEqual(query);
    expect(panelQueryString({ tab: 'mine' })).toBe('');
  });
});

describe('requests', () => {
  it('puts the person own requests apart from the approvals asked of them', () => {
    const items = [
      request({ id: 1, yours: true }),
      request({ id: 2, yours: false, may_approve: true }),
      request({ id: 3, yours: false, may_approve: false, may_decline: false }),
    ];
    expect(myRequests(items).map((r) => r.id)).toEqual([1]);
    expect(approvalsForMe(items).map((r) => r.id)).toEqual([2]);
    const settled = [request({ id: 4, state: 'approved', settled_at: '2026-12-15T10:00:00Z' }), request({ id: 5, state: 'stale', settled_at: '2026-12-16T10:00:00Z' })];
    expect(myRequests([...items, ...settled]).map((r) => r.id)).toEqual([1]);
    expect(answeredRequests([...items, ...settled]).map((r) => r.id)).toEqual([5, 4]);
  });

  it('says a Master action in words', () => {
    expect(masterAction({ kind: 'api', method: 'POST', path: '/work/tasks' })).toBe('POST /work/tasks');
    expect(masterAction({ kind: 'git', argv: ['push', 'origin', 'main'] })).toBe('git push origin main');
    expect(masterAction({ kind: 'other' })).toBe('other');
    // One argument reads as one.
    expect(masterAction({ kind: 'git', argv: ['commit', '-m', 'a b', ''] })).toBe('git commit -m "a b" ""');
  });

  it('shows each character that hides or turns the text as its code', () => {
    const unseen = [0x0, 0xd, 0x7f, 0xad, 0x34f, 0x61c, 0x115f, 0x1160, 0x180e, 0x200b, 0x202e, 0x2028, 0x2066, 0x3164, 0xfe00, 0xfe0f, 0xfeff, 0xffa0];
    for (const code of unseen) expect(inPlainSight(`a${String.fromCodePoint(code)}b`)).toBe(`a\\u${code.toString(16).padStart(4, '0')}b`);
    expect(inPlainSight('a\u{e0061}\u{e007f}\u{e0100}b')).toBe('a\\u{e0061}\\u{e007f}\\u{e0100}b');
    // What a person reads stays as it is, with its lines.
    const text = 'Déjà vu: “ok”\n\tمرحبا 日本語 🚀';
    expect(inPlainSight(text)).toBe(text);
  });
});

describe('settingsErrors', () => {
  const settings = (over: Partial<CoordinatorSettings> = {}): CoordinatorSettings =>
    ({
      version: 1,
      wait_timeout_minutes: 30,
      idle_stop_minutes: 30,
      quiet_minutes: 0,
      max_open_threads: 5,
      home_project: null,
      ...over,
    }) as CoordinatorSettings;

  it('accepts the limits in their bounds', () => {
    expect(settingsErrors(settings())).toEqual({});
    expect(settingsErrors(settings({ home_project: 4 }))).toEqual({});
  });

  it('refuses a limit out of its bounds, or no whole number', () => {
    const errors = settingsErrors(settings({ wait_timeout_minutes: 0, max_open_threads: 51, idle_stop_minutes: 1.5, quiet_minutes: NaN }));
    expect(Object.keys(errors).sort()).toEqual(['idle_stop_minutes', 'max_open_threads', 'quiet_minutes', 'wait_timeout_minutes']);
    expect(settingsErrors(settings({ home_project: 0 }))).toHaveProperty('home_project');
  });
});
