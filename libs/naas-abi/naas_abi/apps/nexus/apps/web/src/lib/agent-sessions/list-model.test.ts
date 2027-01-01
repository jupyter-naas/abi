// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { appendPage, firstWords, groupSessions, happeningOf, happensWords, mergeFirstPage, sessionLabel, sessionTitle, signOf, upsertSession, waitingBadge } from './list-model';
import type { AgentSession, SessionState } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

function session(id: string, state: SessionState, minutesAgo = 0, title: string | null = null): AgentSession {
  const at = new Date(Date.UTC(2026, 11, 7, 10, 0) - minutesAgo * 60_000).toISOString();
  return {
    id,
    owner: 'u1',
    workspace_id: 'w1',
    profile_id: 'fake',
    title,
    state,
    mode: null,
    agent: null,
    current_turn_id: null,
    open_requests: [],
    last_seq: 0,
    created_at: at,
    updated_at: at,
    last_activity_at: at,
    machine_id: null,
    direct: false,
    environment_id: null,
    repository: null,
    branch: null,
  };
}

describe('groupSessions', () => {
  it('groups Needs you, At work and Earlier, newest first', () => {
    const groups = groupSessions([
      session('a', 'idle', 5),
      session('b', 'waiting', 3),
      session('c', 'starting', 1),
      session('d', 'running', 2),
      session('e', 'closed', 1),
      session('f', 'stopped', 10),
      session('g', 'failed', 0),
    ]);
    expect(groups.map((g) => [g.label, g.items.map((s) => s.id)])).toEqual([
      ['Needs you', ['b']],
      ['At work', ['c', 'd']],
      ['Earlier', ['g', 'e', 'a', 'f']],
    ]);
  });

  it('leaves out an empty group', () => {
    expect(groupSessions([session('a', 'idle')]).map((g) => g.key)).toEqual(['earlier']);
    expect(groupSessions([])).toEqual([]);
  });
});

describe('sessionLabel', () => {
  it('is the title, else the profile and the start time', () => {
    expect(sessionLabel(session('a', 'idle', 0, ' Fix the build '))).toBe('Fix the build');
    const label = sessionLabel(session('a', 'idle'), {
      fake: { id: 'fake', name: 'Fake agent', description: null, program: 'fake', model: 'm', builtin: true, workspace_id: null, usable: true, model_offered: true },
    });
    expect(label.startsWith('Fake agent · Dec 7')).toBe(true);
  });
});

describe('what happens in a session', () => {
  const at = (state: SessionState, over: Partial<AgentSession> = {}) => {
    const each = { ...session('a', state), ...over };
    return [happensWords(each), signOf(happeningOf(each))];
  };

  it('a turn that failed is red, whether the agent still runs or not', () => {
    expect(at('idle', { last_stop_reason: 'error' })).toEqual(['Turn failed', 'fail']);
    expect(at('stopped', { last_stop_reason: 'error' })).toEqual(['Turn failed', 'fail']);
    expect(at('failed')).toEqual(['Did not start', 'fail']);
    // The next turn runs: no failure any more.
    expect(at('running', { last_stop_reason: 'error' })).toEqual(['Works', 'run']);
  });

  it('only what waits for the person is amber, and it says what', () => {
    expect(at('waiting', { open_requests: [{ request_id: 'r', kind: 'question' }] as never })).toEqual(['Asks a question', 'need']);
    expect(at('waiting', { open_requests: [{ request_id: 'r', kind: 'permission' }] as never })).toEqual(['Asks permission', 'need']);
    expect(at('waiting')).toEqual(['Waits for you', 'need']);
    for (const state of ['starting', 'running', 'taken_over', 'idle', 'stopped', 'closed', 'failed'] as const) expect(at(state)[1]).not.toBe('need');
  });

  it('a usage limit says when the session goes on', () => {
    const [words, sign] = at('stopped', { last_stop_reason: 'error', usage_wait_until: '2026-12-08T15:05:00Z' });
    expect(words).toMatch(/^Waits until .*\d:05/);
    expect(sign).toBe('wait');
  });

  it('a session from before the last end was kept shows as before', () => {
    expect(at('idle')).toEqual(['Ready', 'done']);
    expect(at('stopped')).toEqual(['Stopped', 'wait']);
    expect(at('idle', { last_stop_reason: 'end_turn' })).toEqual(['Done', 'done']);
  });
});

describe('the title of a session', () => {
  it('is whole, however long', () => {
    const title = `Find why ${'the checkout page is slow and '.repeat(8)}fix it`;
    expect(sessionTitle(session('a', 'idle', 0, title), 'Builder')).toBe(title);
    expect(sessionLabel(session('a', 'idle', 0, title))).toBe(title);
    expect(sessionTitle(session('a', 'idle'), 'Builder')).toBe('Builder');
  });

  it('from the first words of a text ends at a word', () => {
    expect(firstWords('\n  Fix   the title \nplease')).toBe('Fix the title');
    const long = firstWords('word '.repeat(60));
    expect(long.length).toBeLessThanOrEqual(81);
    expect(long.endsWith('word…')).toBe(true);
    expect(firstWords('  \n ')).toBe('');
  });
});

describe('waitingBadge', () => {
  it('counts the sessions that wait', () => {
    expect(waitingBadge(0, false)).toBeNull();
    expect(waitingBadge(1, false)).toBe('1');
    expect(waitingBadge(50, true)).toBe('50+');
  });
});

describe('list pages', () => {
  it('merges a new first page with the later pages', () => {
    const current = [session('a', 'idle'), session('b', 'idle'), session('c', 'idle'), session('d', 'idle')];
    const first = [session('n', 'starting'), session('a', 'running')];
    // "b" is no longer on the first page: it stays, after the new first page.
    expect(mergeFirstPage(current, first).map((s) => s.id)).toEqual(['n', 'a', 'b', 'c', 'd']);
    expect(mergeFirstPage(current, first)[1].state).toBe('running');
  });

  it('keeps the last item of the first page when a new session pushes it to the next page', () => {
    const a = Array.from({ length: 50 }, (_, i) => session(`a${i + 1}`, 'idle'));
    const b = Array.from({ length: 50 }, (_, i) => session(`b${i + 1}`, 'idle'));
    const poll = [session('n', 'starting'), ...a.slice(0, 49)];
    const merged = mergeFirstPage([...a, ...b], poll).map((s) => s.id);
    expect(merged).toHaveLength(101);
    expect(merged.slice(0, 2)).toEqual(['n', 'a1']);
    expect(merged.slice(49, 52)).toEqual(['a49', 'a50', 'b1']);
    expect(new Set(merged).size).toBe(101);
  });

  it('appends a page and upserts a session', () => {
    const current = [session('a', 'idle')];
    expect(appendPage(current, [session('a', 'idle'), session('b', 'idle')]).map((s) => s.id)).toEqual(['a', 'b']);
    expect(upsertSession(current, session('a', 'waiting'))[0].state).toBe('waiting');
    expect(upsertSession(current, session('z', 'starting')).map((s) => s.id)).toEqual(['z', 'a']);
  });
});
