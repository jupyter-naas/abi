// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { appendPage, groupSessions, mergeFirstPage, sessionLabel, upsertSession, waitingBadge } from './list-model';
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
  it('groups Waiting, Running and Recent, newest first', () => {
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
      ['Waiting', ['b']],
      ['Running', ['c', 'd']],
      ['Recent', ['g', 'e', 'a', 'f']],
    ]);
  });

  it('leaves out an empty group', () => {
    expect(groupSessions([session('a', 'idle')]).map((g) => g.key)).toEqual(['recent']);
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
