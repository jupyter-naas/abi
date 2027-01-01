// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import en from '../../../messages/en.json';
import fr from '../../../messages/fr.json';
import { registerTestCatalog } from '@/i18n/testing';
import type { Coordinator, CoordinatorRequest, LogEntry, MasterState } from './coordinators';
import { coordinatorNow, logBlocks, masterEnd, masterNow, requestEnd, requestSteps, requestTitle, type LogBlock } from './coordinator-words';

registerTestCatalog();
afterEach(() => registerTestCatalog());

const coordinator = (over: Partial<Coordinator> = {}) => ({ enabled: true, live: false, starting: false, error: null, resumes: false, ...over });
const session = (state: string, over: object = {}) => ({ state, last_stop_reason: null, usage_wait_until: null, open_requests: [], ...over }) as never;

describe('what a coordinator does now', () => {
  const now = (over: Partial<Coordinator>, known = {}) => {
    const { sign, words } = coordinatorNow(coordinator(over), known);
    return [sign, words];
  };

  it('asks for what this person may answer, before all else', () => {
    expect(now({ live: true }, { asks: true, session: session('running') })).toEqual(['need', 'Asks you']);
    expect(now({ live: true }, { session: session('waiting', { open_requests: [{ kind: 'question' }] }) })).toEqual(['need', 'Asks you']);
  });

  it('works while its agent works, and is ready after', () => {
    expect(now({ live: true }, { session: session('running') })).toEqual(['run', 'Works']);
    expect(now({ live: true }, { session: session('starting') })).toEqual(['run', 'Starting']);
    expect(now({ starting: true })).toEqual(['run', 'Starting']);
    expect(now({ live: true }, { session: session('idle', { last_stop_reason: 'end_turn' }) })).toEqual(['wait', 'Ready']);
  });

  it('says only "Live" when its session cannot be read', () => {
    expect(now({ live: true })).toEqual(['wait', 'Live']);
    expect(now({ live: true }, { session: null })).toEqual(['wait', 'Live']);
  });

  it('failed, with the reason; asleep; off', () => {
    expect(coordinatorNow(coordinator({ error: 'No login has room.' }))).toEqual({ sign: 'fail', words: 'Did not start', reason: 'No login has room.' });
    expect(now({ live: true }, { session: session('idle', { last_stop_reason: 'error' }) })).toEqual(['fail', 'Turn failed']);
    expect(now({})).toEqual(['wait', 'Asleep']);
    expect(now({ enabled: false, live: true }, { session: session('running') })).toEqual(['wait', 'Off']);
  });

  it('a Master with no session is stopped', () => {
    const master = (over: Partial<MasterState> = {}) => ({ live: false, starting: false, error: null, resumes: true, ...over }) as MasterState;
    expect(masterNow(master())).toMatchObject({ sign: 'wait', words: 'Stopped' });
    expect(masterNow(master({ live: true }), { session: session('running') })).toMatchObject({ sign: 'run', words: 'Works' });
    expect(masterNow(master({ live: true }), { session: session('idle') })).toMatchObject({ sign: 'wait', words: 'Ready' });
    expect(masterNow(master({ error: 'No login' }))).toMatchObject({ sign: 'fail', reason: 'No login' });
  });
});

describe('what a request asks', () => {
  const request = (steps: string[], says: string, over: Partial<CoordinatorRequest> = {}) => ({ kind: 'steps', steps, says, task_id: 6, ...over });

  it('names the task and the stage in the words of the platform', () => {
    expect(requestTitle(request(['move:in_progress'], 'move it to In progress'))).toBe('Move #6 to In progress');
    expect(requestTitle(request(['land'], 'land it'))).toBe('Land #6');
    expect(requestTitle(request(['lift-hold'], 'lift its hold'))).toBe('Lift the hold of #6');
    registerTestCatalog('fr');
    expect(requestTitle(request(['move:qa'], 'move it to QA'))).toBe('Déplacer #6 vers QA');
  });

  it('counts its steps when there are more, and lists each one', () => {
    const several = request(['landing:off', 'move:done', 'land'], 'turn landing off, then move it to Done, then land it');
    expect(requestTitle(several)).toBe('3 steps on #6');
    expect(requestSteps(several)).toEqual(['Do not let #6 land when it is done', 'Move #6 to Done', 'Land #6']);
  });

  it('reads a stage with the words of a step in its name whole', () => {
    expect(requestSteps(request(['move:x'], 'move it to Done, then land it'))).toEqual(['Move #6 to Done, then land it']);
  });

  it('shows the sentence of the service when it does not read as the steps', () => {
    for (const odd of [request(['fly'], 'fly away'), request(['land'], 'land it now'), request(['move:a', 'land'], 'move it to A'), request(['land'], 'land it', { task_id: null })]) {
      expect(requestSteps(odd)).toEqual([odd.says[0].toUpperCase() + odd.says.slice(1)]);
    }
  });

  it('has no word of the agent: the reason is no part of the title', () => {
    expect(requestTitle({ ...request(['master'], 'start a Master for it', { kind: 'master', task_id: null }), reason: 'Land #1' } as never)).toBe('Start a Master for this coordinator');
  });

  it('says how it ended', () => {
    expect(requestEnd('approved')).toEqual({ sign: 'done', words: 'approved' });
    expect(requestEnd('declined').sign).toBe('wait');
    expect(requestEnd('failed').sign).toBe('fail');
    expect(requestEnd('later')).toEqual({ sign: 'wait', words: 'later' });
    const end = (over: object) => masterEnd({ state: 'approved', status: null, code: null, error: null, ...over });
    expect([end({}), end({ status: 200 }), end({ code: 0 }), end({ status: 404 }), end({ code: 1 }), end({ error: 'x' }), end({ state: 'denied' })]).toEqual([
      'done', 'done', 'done', 'fail', 'fail', 'fail', 'wait',
    ]);
  });
});

describe('the text of a chat', () => {
  const entry = (id: number, kind: string, over: Partial<LogEntry> = {}): LogEntry => ({
    id, kind, text: `t${id}`, at: '2026-12-15T10:00:00Z', author: null, recipient: null, task_id: null, thread_id: null, details: {}, ...over,
  });
  const ask = (id: number, state: string) => entry(id, 'request', { details: { request: { request_id: 9, state } } });
  const shape = (blocks: LogBlock[]) => blocks.map((b) => (b.kind === 'did' ? `did ${b.entries.map((e) => e.id)}` : b.kind === 'entry' ? `${b.entry.kind} ${b.entry.id}` : b.kind));

  it('folds what it did between two texts, and keeps each other entry', () => {
    const entries = [entry(1, 'you'), entry(2, 'woke'), entry(3, 'action'), entry(4, 'action'), entry(5, 'reply'), entry(6, 'action'), entry(7, 'escalation')];
    expect(shape(logBlocks(entries, null))).toEqual(['day', 'you 1', 'did 2,3,4', 'reply 5', 'did 6', 'escalation 7']);
  });

  it('puts the "New" line in its place, also between two things that it did', () => {
    expect(shape(logBlocks([entry(1, 'action'), entry(2, 'action')], 2))).toEqual(['day', 'did 1', 'new', 'did 2']);
  });

  it('names each day once', () => {
    const entries = [entry(1, 'you'), entry(2, 'reply'), entry(3, 'reply', { at: '2026-12-17T10:00:00Z' })];
    expect(shape(logBlocks(entries, null))).toEqual(['day', 'you 1', 'reply 2', 'day', 'reply 3']);
  });

  it('shows a request on one line: how it ended, and no line while its card shows', () => {
    expect(shape(logBlocks([ask(1, 'open'), entry(2, 'reply'), ask(3, 'approved')], null))).toEqual(['day', 'reply 2', 'request 3']);
    expect(shape(logBlocks([ask(1, 'open'), entry(2, 'reply')], null, new Set([9])))).toEqual(['day', 'reply 2']);
    expect(shape(logBlocks([ask(1, 'open')], null))).toEqual(['day', 'request 1']);
    // The line above it stays when it is not shown.
    expect(shape(logBlocks([ask(1, 'open')], 1, new Set([9])))).toEqual(['day', 'new']);
  });
});

describe('the name "Master"', () => {
  it('is in one block of each text file', () => {
    const outside = (texts: object, path = ''): string[] =>
      Object.entries(texts).flatMap(([key, value]) => {
        const at = path ? `${path}.${key}` : key;
        if (at === 'coordinators.master') return [];
        return typeof value === 'string' ? (/\bmasters?\b/i.test(value) ? [at] : []) : outside(value, at);
      });
    expect(outside(en.work)).toEqual([]);
    expect(outside(fr.work)).toEqual([]);
  });
});
