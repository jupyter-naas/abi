// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { failuresOf, failureText, failureTitle, wayOn } from './failure';
import { emptyView, reduceEvents } from './reducer';
import type { SessionEvent } from './types';

registerTestCatalog();

let seq = 0;
const ev = (kind: string, data: Record<string, unknown>, turn_id: string | null = null): SessionEvent => ({ session_id: 's1', seq: (seq += 1), at: '2026-12-07T10:00:00Z', kind, turn_id, data });
const viewOf = (...events: SessionEvent[]) => reduceEvents(emptyView(), events);
const error = (code: string, message: string, turn: string | null = null) => ev('error', { code, message }, turn);
const start = (id = 't1') => ev('turn_start', { turn_id: id }, id);
const end = (stop_reason: string, id = 't1') => ev('turn_end', { turn_id: id, stop_reason }, id);
const status = (state: string) => ev('status', { state });

describe('the failures of a session', () => {
  it('a turn that failed is one failure, with its error and why', () => {
    const { at, told, last } = failuresOf(viewOf(start(), error('agent_exit', 'exit code 137', 't1'), end('error'), status('stopped')));
    expect(at.size).toBe(1);
    expect(last).toMatchObject({ turnId: 't1', start: false });
    expect(failureTitle(last!)).toBe('The turn failed: the agent’s program stopped');
    expect(told.has(last!.error!.seq)).toBe(true);
  });

  it('a start that failed is one failure: its error comes before the turn that never ran', () => {
    const { at, last } = failuresOf(viewOf(status('starting'), error('start_failed', 'No image'), end('error'), status('failed')));
    expect(at.size).toBe(1);
    expect(last).toMatchObject({ start: true, error: { message: 'No image' } });
    expect(failureTitle(last!)).toBe('The session did not start');
  });

  it('is not one to go on from after the next message', () => {
    const { at, last } = failuresOf(viewOf(start(), error('acp_error', 'no', 't1'), end('error'), start('t2')));
    expect([at.size, last]).toEqual([1, null]);
  });

  it('is none after a turn that worked', () => {
    expect(failuresOf(viewOf(start(), end('end_turn'), status('idle')))).toMatchObject({ last: null });
  });
});

describe('the way on', () => {
  const message = (over: Record<string, unknown> = {}) => ev('user_message', { content: [{ type: 'text', text: 'Correct the fees' }], ...over }, 't1');
  const way = (...events: SessionEvent[]) => wayOn(failuresOf(viewOf(...events)).last!);

  it.each(['acp_error', 'agent_exit', 'internal_error'])('is to continue, where the agent had the turn: %s', (code) => {
    expect(way(message(), start(), error(code, 'No', 't1'), end('error'), status('idle'))).toBe('continue');
  });

  // The service writes the error, then the turn that it could not run.
  it.each(['resume_failed', 'no_credential', 'internal_error'])('is to send the message again, where no agent had it: %s', (code) => {
    const { last } = failuresOf(viewOf(status('starting'), error(code, 'No'), start(), message(), end('error'), status('stopped')));
    expect(last?.lost?.text).toBe('Correct the fees');
    expect(wayOn(last!)).toBe('again');
  });

  it('is none for a message that the page has only a part of', () => {
    expect(way(error('resume_failed', 'No'), start(), message({ truncated: true }), end('error'), status('stopped'))).toBeNull();
  });

  it('is a new session, where the conversation is lost', () => {
    expect(way(error('conversation_lost', 'No'), start(), message(), end('error'), status('stopped'))).toBe('new');
  });

  it.each(['resume_failed', 'takeover_failed', 'login_removed', 'agent_exit'])('is none where no turn was cut: %s', (code) => {
    expect(way(start(), end('end_turn'), error(code, 'No'), status('stopped'))).toBeNull();
  });
});

describe('the words of a failure', () => {
  const of = (message: string, stderr: string | null = null) => {
    const view = viewOf(start(), ev('error', { code: 'acp_error', message, stderr }, 't1'), end('error'));
    return failureText(failuresOf(view).last!.error);
  };

  it('are the first line; the rest and what the program wrote fold', () => {
    expect(of('Overloaded')).toEqual({ reason: 'Overloaded', output: null });
    expect(of('Overloaded', 'at line 3\n')).toEqual({ reason: 'Overloaded', output: 'at line 3' });
    expect(of('Overloaded\n{"type":"error"}')).toEqual({ reason: 'Overloaded', output: 'Overloaded\n{"type":"error"}' });
  });

  it('cut a long line, which is whole in what folds', () => {
    const { reason, output } = of('x'.repeat(900));
    expect(reason!.length).toBeLessThan(250);
    expect(output).toBe('x'.repeat(900));
  });
});
